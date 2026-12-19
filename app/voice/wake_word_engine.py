"""Turns raw provider scores into reliable, de-duplicated detections.

Rules, in order, for each chunk:
1. Only ENABLED phrases may trigger (STANDBY enables only WAKE, etc.).
2. A score must reach the phrase threshold for ``patience_frames`` chunks in a row.
3. After a detection, the same phrase is ignored for ``cooldown_seconds`` and
   the provider buffers are reset, so one utterance can never fire twice.

The engine is NOT thread-safe on purpose: only the voice-worker thread uses it.
"""

from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from app.core.errors import ConfigurationError
from app.core.interfaces.wake_word import WakeWordProvider
from app.domain.models.voice import PhraseId

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Detection:
    phrase_id: PhraseId
    score: float


@dataclass(frozen=True)
class EngineResult:
    detections: list[Detection] = field(default_factory=list)
    scores: dict[PhraseId, float] = field(default_factory=dict)  # enabled phrases only


class WakeWordEngine:
    def __init__(
        self,
        provider: WakeWordProvider,
        thresholds: Mapping[PhraseId, float],
        *,
        patience_frames: int = 1,
        cooldown_seconds: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        missing = {p.value for p in thresholds} - set(provider.phrase_ids)
        if missing:
            raise ConfigurationError(f"Provider {provider.name!r} has no model for phrase(s): {sorted(missing)}")
        self._provider = provider
        self._thresholds = dict(thresholds)
        self._patience = patience_frames
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._enabled: frozenset[PhraseId] = frozenset()
        self._streaks: dict[PhraseId, int] = {}
        self._last_detection: dict[PhraseId, float] = {}

    @property
    def provider(self) -> WakeWordProvider:
        return self._provider

    @property
    def enabled_phrases(self) -> frozenset[PhraseId]:
        return self._enabled

    def threshold(self, phrase_id: PhraseId) -> float:
        return self._thresholds[phrase_id]

    def set_enabled_phrases(self, phrases: Iterable[PhraseId]) -> None:
        """Change what may trigger. Clears buffers so old audio cannot leak into the new context."""
        new = frozenset(phrases)
        unknown = new - set(self._thresholds)
        if unknown:
            raise ValueError(f"No threshold configured for {sorted(p.value for p in unknown)}")
        if new != self._enabled:
            self._enabled = new
            self.reset()

    def reset(self) -> None:
        self._streaks.clear()
        self._provider.reset()

    def process(self, samples: NDArray[np.int16]) -> EngineResult:
        """Score one chunk. Provider exceptions propagate to the caller."""
        if not self._enabled:
            return EngineResult()

        raw = self._provider.predict(samples)
        now = self._clock()
        result = EngineResult()
        for phrase_id in self._enabled:
            score = _sanitize(raw.get(phrase_id.value, 0.0))
            result.scores[phrase_id] = score

            if score >= self._thresholds[phrase_id]:
                self._streaks[phrase_id] = self._streaks.get(phrase_id, 0) + 1
            else:
                self._streaks[phrase_id] = 0
                continue
            if self._streaks[phrase_id] < self._patience:
                continue

            last = self._last_detection.get(phrase_id)
            if last is not None and now - last < self._cooldown:
                logger.debug("Suppressed repeat %s detection (cooldown)", phrase_id.value)
                self._streaks[phrase_id] = 0
                continue

            self._last_detection[phrase_id] = now
            result.detections.append(Detection(phrase_id, score))
            logger.info("Detected %s phrase (score %.2f)", phrase_id.value, score)

        if result.detections:
            self.reset()  # flush the model's rolling buffer: one utterance = one detection
        return result

    def close(self) -> None:
        self._provider.close()


def _sanitize(value: float) -> float:
    """Clamp to 0..1 and turn NaN/inf (corrupted inference output) into 0."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return 0.0
    if math.isnan(value) or math.isinf(value):
        return 0.0
    return min(max(value, 0.0), 1.0)
