"""Speech-to-text contract (Phase 3)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


@dataclass(frozen=True)
class Transcript:
    text: str           # "" when no words were recognized
    language: str


class SpeechTranscriber(Protocol):
    @property
    def name(self) -> str: ...

    def load(self) -> None:
        """Load the model once (slow). Raises SpeechModelError with a clear message."""
        ...

    def transcribe(self, samples: NDArray[np.int16], sample_rate: int) -> Transcript: ...

    def close(self) -> None: ...
