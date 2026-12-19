"""Phase 3 support code: quality rules, transcript filter, worker, settings, local overrides."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np
import pytest

from app.application.services.utterance_quality import QualityRequirements, quality_problem
from app.core.background_worker import BackgroundWorker
from app.core.errors import ConfigurationError
from app.core.interfaces.utterance import Utterance
from app.infrastructure.configuration import load_settings, save_local_settings
from app.voice.speech_recognition.transcript_filter import clean_text, is_hallucination
from tests.voice_fakes import wait_until


def utterance(**overrides: float) -> Utterance:
    values = dict(speech_seconds=2.0, level_dbfs=-20.0, snr_db=30.0, clipped_ratio=0.0)
    values.update(overrides)
    return Utterance(samples=np.zeros(16000, dtype=np.int16), sample_rate=16000, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(("overrides", "expected"), [
    ({}, None),
    ({"speech_seconds": 0.5}, "Too short"),
    ({"level_dbfs": -55.0}, "Too quiet"),
    ({"clipped_ratio": 0.2}, "Too loud"),
    ({"snr_db": 3.0}, "background noise"),
])
def test_quality_rules(overrides: dict, expected: str | None) -> None:
    problem = quality_problem(utterance(**overrides), QualityRequirements(min_speech_seconds=1.0))
    assert problem is None if expected is None else expected in problem


@pytest.mark.parametrize("text", ["", "  ", "Thank you.", "thanks for watching!", "[Music]", "(silence)", "you"])
def test_whisper_hallucinations_are_rejected(text: str) -> None:
    assert is_hallucination(text)


@pytest.mark.parametrize("text", ["Open Google Chrome.", "Thank you, now open my documents."])
def test_real_sentences_pass_the_filter(text: str) -> None:
    assert not is_hallucination(text)
    assert clean_text(f"  {text}   ") == text


def test_worker_runs_jobs_in_order_and_survives_failures() -> None:
    worker = BackgroundWorker("test-worker")
    worker.start()
    done: list[int] = []
    worker.submit("one", lambda: done.append(1))
    worker.submit("boom", lambda: 1 / 0)
    worker.submit("two", lambda: done.append(2))
    assert wait_until(lambda: done == [1, 2])
    worker.stop()
    assert not worker.is_running
    assert not worker.submit("late", lambda: done.append(3))


def test_worker_drops_the_oldest_job_when_overloaded() -> None:
    worker = BackgroundWorker("test-worker", max_pending=2)
    gate = threading.Event()
    done: list[str] = []
    worker.start()
    worker.submit("blocker", gate.wait)
    assert wait_until(lambda: not worker._jobs)  # blocker is running
    for name in ("a", "b", "c"):
        worker.submit(name, lambda n=name: done.append(n))
    gate.set()
    assert wait_until(lambda: done == ["b", "c"])
    assert worker.dropped_jobs == 1
    worker.stop()


def test_worker_stop_waits_for_the_running_job() -> None:
    worker = BackgroundWorker("test-worker")
    worker.start()
    finished = threading.Event()
    worker.submit("slow", lambda: (time.sleep(0.2), finished.set()))
    time.sleep(0.05)
    worker.stop()
    assert finished.is_set()


def _write(root: Path, text: str) -> None:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "settings.toml").write_text(text, encoding="utf-8")


def test_phase3_defaults(tmp_path: Path) -> None:
    settings = load_settings(tmp_path, {})
    assert settings.speaker_verification.mode == "speechbrain"
    assert settings.speaker_verification.verify_each_utterance
    assert settings.speech_recognition.model == "base.en"
    assert settings.whisper_model_dir == tmp_path / "models" / "whisper" / "base.en"
    assert settings.voice_profile_file == tmp_path / "data" / "voice_profile.bin"


@pytest.mark.parametrize(("toml", "message"), [
    ('[speaker_verification]\nmode = "bypass"', "removed in Phase 3"),
    ('[speaker_verification]\nthreshold = 1.5', "between 0 and 1"),
    ('[speech_recognition]\nmodel = "large-v3"', "must be one of"),
    ('[speech_recognition]\nmodel = "base.en"\nlanguage = "de"', "English-only"),
    ('[speech_recognition]\ncompute_type = "float16"', "compute_type"),
])
def test_invalid_phase3_settings_are_rejected(tmp_path: Path, toml: str, message: str) -> None:
    _write(tmp_path, toml)
    with pytest.raises(ConfigurationError, match=message):
        load_settings(tmp_path, {})


def test_multilingual_model_allows_other_languages(tmp_path: Path) -> None:
    _write(tmp_path, '[speech_recognition]\nmodel = "small"\nlanguage = "de"')
    assert load_settings(tmp_path, {}).speech_recognition.language == "de"


def test_voice_settings_are_saved_to_the_local_override_file(tmp_path: Path) -> None:
    _write(tmp_path, '[speech_recognition]\nmodel = "base.en"')
    save_local_settings(tmp_path, "speech_recognition", {"model": "small.en", "language": "en"})
    path = save_local_settings(tmp_path, "speaker_verification", {"threshold": 0.5})
    assert path == tmp_path / "config" / "settings.local.toml"
    settings = load_settings(tmp_path, {})
    assert settings.speech_recognition.model == "small.en"
    assert settings.speaker_verification.threshold == 0.5
    assert "base.en" in (tmp_path / "config" / "settings.toml").read_text()   # committed file untouched
