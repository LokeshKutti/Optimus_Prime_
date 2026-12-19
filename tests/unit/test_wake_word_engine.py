"""Tests 4, 5, 6, 9: provider interface, phrase detection, gating and duplicate prevention."""

from __future__ import annotations

import pytest

from app.core.errors import ConfigurationError
from app.domain.models.voice import PhraseId
from app.voice.wake_word_engine import WakeWordEngine
from tests.voice_fakes import ACTIVATION_MARKER, WAKE_MARKER, FakeWakeWordProvider, chunk


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


THRESHOLDS = {PhraseId.WAKE: 0.5, PhraseId.ACTIVATION: 0.5}


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def provider() -> FakeWakeWordProvider:
    return FakeWakeWordProvider()


def make_engine(provider: FakeWakeWordProvider, clock: FakeClock, **kwargs: float) -> WakeWordEngine:
    return WakeWordEngine(provider, THRESHOLDS, clock=clock, **kwargs)  # type: ignore[arg-type]


def test_fake_provider_satisfies_the_provider_interface(provider: FakeWakeWordProvider) -> None:
    for member in ("name", "sample_rate", "frame_samples", "phrase_ids", "model_label",
                   "is_stand_in", "predict", "reset", "close"):
        assert hasattr(provider, member), member


def test_nothing_enabled_means_no_inference(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    assert engine.process(chunk(WAKE_MARKER)).detections == []
    assert provider.predict_calls == 0  # no CPU spent while not listening


def test_first_phrase_detected_when_enabled(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    result = engine.process(chunk(WAKE_MARKER))
    assert [(d.phrase_id, d.score) for d in result.detections] == [(PhraseId.WAKE, 0.9)]


def test_second_phrase_detected_when_enabled(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.ACTIVATION})
    assert engine.process(chunk(ACTIVATION_MARKER)).detections[0].phrase_id is PhraseId.ACTIVATION


def test_disabled_phrase_never_triggers(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})        # STANDBY plan
    assert engine.process(chunk(ACTIVATION_MARKER)).detections == []  # "ROLL ON" ignored
    assert set(engine.process(chunk()).scores) == {PhraseId.WAKE}


def test_below_threshold_is_not_a_detection(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    provider.scores_override = {"wake": 0.49}
    assert engine.process(chunk()).detections == []


def test_cooldown_prevents_duplicate_detections(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock, cooldown_seconds=2.0)
    engine.set_enabled_phrases({PhraseId.WAKE})
    detections = []
    for _ in range(10):                     # one long utterance = many high-scoring frames
        detections += engine.process(chunk(WAKE_MARKER)).detections
        clock.now += 0.08
    assert len(detections) == 1
    clock.now += 2.0                        # after the cooldown it can trigger again
    assert len(engine.process(chunk(WAKE_MARKER)).detections) == 1


def test_detection_resets_provider_buffers(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    before = provider.reset_calls
    engine.process(chunk(WAKE_MARKER))
    assert provider.reset_calls == before + 1


def test_changing_enabled_phrases_resets_buffers(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    engine.set_enabled_phrases({PhraseId.WAKE})  # unchanged -> no reset
    assert provider.reset_calls == 1
    engine.set_enabled_phrases({PhraseId.ACTIVATION})
    assert provider.reset_calls == 2


def test_patience_requires_consecutive_frames(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock, patience_frames=3)
    engine.set_enabled_phrases({PhraseId.WAKE})
    results = [engine.process(chunk(WAKE_MARKER)).detections for _ in range(3)]
    assert [len(r) for r in results] == [0, 0, 1]


def test_patience_streak_breaks_on_low_frame(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock, patience_frames=2)
    engine.set_enabled_phrases({PhraseId.WAKE})
    engine.process(chunk(WAKE_MARKER))
    engine.process(chunk())  # low score in between
    assert engine.process(chunk(WAKE_MARKER)).detections == []


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -3.0, "x"])
def test_corrupted_scores_are_treated_as_zero_or_clamped(provider: FakeWakeWordProvider, clock: FakeClock,
                                                         bad: object) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    provider.scores_override = {"wake": bad}  # type: ignore[dict-item]
    result = engine.process(chunk())
    assert result.detections == []
    assert 0.0 <= result.scores[PhraseId.WAKE] <= 1.0


def test_provider_without_a_required_model_is_rejected(clock: FakeClock) -> None:
    class OnlyWake(FakeWakeWordProvider):
        @property
        def phrase_ids(self) -> frozenset[str]:
            return frozenset({"wake"})

    with pytest.raises(ConfigurationError, match="activation"):
        make_engine(OnlyWake(), clock)


def test_provider_errors_propagate(provider: FakeWakeWordProvider, clock: FakeClock) -> None:
    engine = make_engine(provider, clock)
    engine.set_enabled_phrases({PhraseId.WAKE})
    provider.fail_with = RuntimeError("onnx exploded")
    with pytest.raises(RuntimeError):
        engine.process(chunk())
