"""Cuts the continuous microphone stream into sentences ("utterances").

How it decides what is speech
-----------------------------
Each 80 ms frame gets a loudness in dBFS (0 = the loudest possible signal,
about -90 = digital silence). The segmenter keeps a running estimate of the
room's background-noise level and treats a frame as SPEECH when it is both

* at least ``speech_above_noise_db`` louder than the background, and
* louder than ``min_speech_dbfs`` (so a silent room's tiny noise is never "speech").

    idle --(start_frames loud frames)--> speaking --(end_silence quiet)--> utterance
                                                 --(max length)------------> utterance

A little audio from before the start (``pre_roll_frames``) is kept so the first
syllable is not cut off. This is deliberately simple (pure NumPy, no extra
model). faster-whisper additionally runs its own Silero VAD on each sentence.

Privacy: frames live only in this object's memory until the sentence is handed
over; nothing is written to disk.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from app.core.interfaces.utterance import Utterance

_SILENCE_DBFS = -120.0
_INT16_FULL_SCALE = 32768.0


def frame_dbfs(samples: NDArray[np.int16]) -> float:
    """Loudness of a frame in dBFS (RMS relative to int16 full scale)."""
    if samples.size == 0:
        return _SILENCE_DBFS
    rms = math.sqrt(float(np.mean(np.square(samples.astype(np.float64)))))
    if rms <= 0.0:
        return _SILENCE_DBFS
    return 20.0 * math.log10(rms / _INT16_FULL_SCALE)


@dataclass(frozen=True)
class SegmenterConfig:
    sample_rate: int = 16000
    frame_samples: int = 1280
    min_speech_dbfs: float = -45.0
    speech_above_noise_db: float = 10.0
    start_frames: int = 2                # loud frames in a row needed to start a sentence
    end_silence_seconds: float = 0.7     # quiet time that ends a sentence
    max_utterance_seconds: float = 15.0  # longer sentences are cut here
    min_speech_seconds: float = 0.3      # shorter blips (clicks, coughs) are discarded
    pre_roll_frames: int = 3
    initial_noise_dbfs: float = -60.0

    @property
    def frame_seconds(self) -> float:
        return self.frame_samples / self.sample_rate


class UtteranceSegmenter:
    """Feed frames with ``process``; it returns an ``Utterance`` when a sentence ends."""

    def __init__(self, config: SegmenterConfig,
                 on_activity: Callable[[bool], None] | None = None) -> None:
        self._config = config
        self._on_activity = on_activity
        self._noise_db = config.initial_noise_dbfs
        self._history: deque[NDArray[np.int16]] = deque(maxlen=config.pre_roll_frames + config.start_frames)
        self._reset_sentence()

    # ------------------------------------------------------------- public

    @property
    def speaking(self) -> bool:
        return self._speaking

    @property
    def noise_dbfs(self) -> float:
        return self._noise_db

    def reset(self) -> None:
        """Forget any partial sentence (e.g. when the listening mode changes)."""
        was_speaking = self._speaking
        self._history.clear()
        self._reset_sentence()
        if was_speaking:
            self._notify(False)

    def process(self, frame: NDArray[np.int16]) -> Utterance | None:
        level = frame_dbfs(frame)
        loud = level >= self._threshold_db()
        if not self._speaking:
            return self._process_idle(frame, level, loud)
        return self._process_speaking(frame, level, loud)

    # ------------------------------------------------------------ internals

    def _threshold_db(self) -> float:
        return max(self._config.min_speech_dbfs, self._noise_db + self._config.speech_above_noise_db)

    def _reset_sentence(self) -> None:
        self._speaking = False
        self._loud_run = 0
        self._frames: list[NDArray[np.int16]] = []
        self._speech_frames = 0
        self._speech_energy = 0.0   # sum of mean-square values of speech frames
        self._silent_run = 0

    def _process_idle(self, frame: NDArray[np.int16], level: float, loud: bool) -> None:
        # Track the background level. Adapt fast to quieter rooms, slowly to louder
        # ones, so the start of speech does not immediately raise the threshold.
        alpha = 0.01 if loud else 0.1
        self._noise_db = (1 - alpha) * self._noise_db + alpha * max(level, -100.0)
        self._history.append(frame)
        self._loud_run = self._loud_run + 1 if loud else 0
        if self._loud_run < self._config.start_frames:
            return None
        # Sentence starts: include the pre-roll and the loud frames that triggered it.
        self._speaking = True
        self._frames = list(self._history)
        self._history.clear()
        recent = self._frames[-self._config.start_frames:]
        self._speech_frames = len(recent)
        self._speech_energy = sum(self._mean_square(f) for f in recent)
        self._notify(True)
        return None

    def _process_speaking(self, frame: NDArray[np.int16], level: float, loud: bool) -> Utterance | None:
        self._frames.append(frame)
        if loud:
            self._speech_frames += 1
            self._speech_energy += self._mean_square(frame)
            self._silent_run = 0
        else:
            self._silent_run += 1
        cfg = self._config
        too_long = len(self._frames) >= int(cfg.max_utterance_seconds / cfg.frame_seconds)
        ended = self._silent_run * cfg.frame_seconds >= cfg.end_silence_seconds
        if not (too_long or ended):
            return None
        if ended:  # keep a short tail of the silence, drop the rest
            keep = max(len(self._frames) - self._silent_run + 2, 1)
            self._frames = self._frames[:keep]
        utterance = self._build_utterance()
        self._reset_sentence()
        self._notify(False)
        return utterance

    def _build_utterance(self) -> Utterance | None:
        cfg = self._config
        speech_seconds = self._speech_frames * cfg.frame_seconds
        if speech_seconds < cfg.min_speech_seconds:
            return None
        samples = np.concatenate(self._frames).astype(np.int16, copy=False)
        mean_square = self._speech_energy / max(self._speech_frames, 1)
        level = (20.0 * math.log10(math.sqrt(mean_square) / _INT16_FULL_SCALE)
                 if mean_square > 0 else _SILENCE_DBFS)
        clipped = float(np.count_nonzero((samples >= 32767) | (samples <= -32768))) / samples.size
        return Utterance(
            samples=samples,
            sample_rate=cfg.sample_rate,
            speech_seconds=round(speech_seconds, 3),
            level_dbfs=round(level, 1),
            snr_db=round(level - self._noise_db, 1),
            clipped_ratio=clipped,
        )

    @staticmethod
    def _mean_square(frame: NDArray[np.int16]) -> float:
        return float(np.mean(np.square(frame.astype(np.float64))))

    def _notify(self, speaking: bool) -> None:
        if self._on_activity is not None:
            self._on_activity(speaking)
