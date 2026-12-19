"""One spoken sentence, held in memory only (Phase 3).

The voice module cuts the microphone stream into ``Utterance`` objects and
hands them to an ``UtteranceSink``. They are NEVER written to disk and never
travel on the event bus (see app/domain/events/voice_events.py).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

from app.domain.models.voice import ListeningMode

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


@dataclass(frozen=True)
class Utterance:
    """A sentence of mono int16 audio plus simple quality measurements.

    ``repr=False`` on the samples keeps audio out of logs and error messages.
    """

    samples: NDArray[np.int16] = field(repr=False)
    sample_rate: int
    speech_seconds: float     # time above the speech threshold (excludes pauses)
    level_dbfs: float         # loudness of the speech frames (0 = max, -90 = silence)
    snr_db: float             # speech level above the background-noise level
    clipped_ratio: float      # share of samples at the int16 limit (distortion)

    @property
    def duration_seconds(self) -> float:
        return len(self.samples) / self.sample_rate


class UtteranceSink(Protocol):
    def __call__(self, mode: ListeningMode, utterance: Utterance) -> None:
        """Receive a sentence captured in ``mode``. Called on the voice-worker thread: return quickly."""
        ...
