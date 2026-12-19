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

    def transcribe(self, samples: NDArray[np.int16], sample_rate: int, *, hotwords: str = "",
                   prompt: str = "") -> Transcript:
        """``hotwords`` / ``prompt``: phrases to expect (e.g. app names), so they are spelled correctly."""
        ...

    def close(self) -> None: ...
