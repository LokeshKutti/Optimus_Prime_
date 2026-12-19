"""The sentence detector: pure NumPy, no microphone."""

from __future__ import annotations

import numpy as np

from app.voice.utterance_segmenter import SegmenterConfig, UtteranceSegmenter, frame_dbfs
from tests.voice_fakes import BACKGROUND, CLIPPED_VOICE, OWNER_VOICE, chunk, sentence


def run(frames: list, config: SegmenterConfig | None = None) -> tuple[list, list[bool]]:
    activity: list[bool] = []
    segmenter = UtteranceSegmenter(config or SegmenterConfig(), on_activity=activity.append)
    utterances = [u for u in (segmenter.process(f) for f in frames) if u is not None]
    return utterances, activity


def test_frame_loudness() -> None:
    assert frame_dbfs(chunk(0)) == -120.0
    assert -21.0 < frame_dbfs(chunk(3000)) < -20.0
    assert frame_dbfs(chunk(32767)) > -0.01


def test_one_sentence_becomes_one_utterance_with_measurements() -> None:
    quiet = [chunk(BACKGROUND)] * 10
    utterances, activity = run(quiet + sentence(OWNER_VOICE, seconds=2.0))
    assert len(utterances) == 1
    u = utterances[0]
    assert 1.9 <= u.speech_seconds <= 2.1
    assert u.samples.dtype == np.int16 and u.sample_rate == 16000
    assert -21.0 < u.level_dbfs < -20.0 and u.snr_db > 30 and u.clipped_ratio == 0.0
    assert activity == [True, False]
    assert "samples" not in repr(u).split("(")[1].split(",")[0]   # audio is kept out of repr/logs


def test_silence_and_background_noise_produce_nothing() -> None:
    assert run([chunk(0)] * 100)[0] == []
    noise = np.random.default_rng(0).normal(0, 40, 1280 * 100).astype(np.int16)
    assert run([noise[i:i + 1280] for i in range(0, len(noise), 1280)])[0] == []


def test_short_blips_are_discarded() -> None:
    utterances, activity = run([chunk(BACKGROUND)] * 5 + sentence(OWNER_VOICE, seconds=0.16))
    assert utterances == [] and activity == [True, False]


def test_two_sentences_are_split_by_the_pause() -> None:
    utterances, _ = run(sentence(OWNER_VOICE, 1.0) + sentence(OWNER_VOICE, 1.5))
    assert len(utterances) == 2
    assert abs(utterances[0].speech_seconds - 1.0) <= 0.08 and abs(utterances[1].speech_seconds - 1.5) <= 0.08


def test_long_speech_is_cut_at_the_maximum_length() -> None:
    config = SegmenterConfig(max_utterance_seconds=3.0)
    utterances, _ = run([chunk(OWNER_VOICE)] * 100, config)
    assert len(utterances) >= 2 and all(u.duration_seconds <= 3.0 for u in utterances)


def test_clipping_is_measured() -> None:
    utterances, _ = run(sentence(CLIPPED_VOICE, 1.0))
    assert utterances[0].clipped_ratio > 0.5


def test_reset_drops_a_partial_sentence() -> None:
    activity: list[bool] = []
    segmenter = UtteranceSegmenter(SegmenterConfig(), on_activity=activity.append)
    for frame in [chunk(OWNER_VOICE)] * 5:
        segmenter.process(frame)
    assert segmenter.speaking
    segmenter.reset()
    assert not segmenter.speaking and activity == [True, False]
    assert all(segmenter.process(chunk(BACKGROUND)) is None for _ in range(20))
