"""Speaker verification contract: Phase 3 integration point.

Phase 2 ships ONLY a bypass implementation (no biometric check at all).
Phase 3 will add a SpeechBrain implementation of this same Protocol.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    score: float        # similarity score; meaningless when bypassed
    bypassed: bool      # True = no verification was performed
    method: str         # e.g. "bypass", "speechbrain-ecapa"


class SpeakerVerifier(Protocol):
    def verify(self, utterance: NDArray[np.int16] | None) -> VerificationResult:
        """Compare the utterance with the enrolled speaker.

        ``utterance`` is the in-memory audio of the activation phrase (never
        written to disk). Phase 2 passes ``None``.
        """
        ...
