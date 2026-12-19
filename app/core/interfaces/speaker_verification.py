"""Speaker verification contracts (Phase 3).

A speaker check is PROBABILISTIC: a similarity score compared with a
threshold. It is not proof of identity and can be fooled by recordings or
voice cloning (see docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    score: float        # cosine similarity with the enrolled profile (-1..1); 0 when not computed
    method: str         # e.g. "speechbrain-ecapa", "unavailable"
    message: str = ""   # human-readable reason, e.g. "VOICE PROFILE NOT ENROLLED"


@dataclass(frozen=True)
class ProfileInfo:
    enrolled: bool
    message: str        # e.g. "enrolled 2026-12-19 (5 samples)" or why not


@dataclass(frozen=True)
class EnrollmentOutcome:
    success: bool
    message: str
    sample_scores: tuple[float, ...] = ()  # each sample's similarity with the new profile


class SpeakerVerifier(Protocol):
    def verify(self, utterance: NDArray[np.int16], sample_rate: int) -> VerificationResult:
        """Compare in-memory audio with the enrolled speaker. Never raises for "not enrolled"."""
        ...


class SpeakerProfileManager(Protocol):
    def profile_info(self) -> ProfileInfo: ...

    def create_profile(self, samples: Sequence[NDArray[np.int16]], sample_rate: int) -> EnrollmentOutcome:
        """Build and save a new profile from enrollment sentences (replaces any old one)."""
        ...

    def delete_profile(self) -> None: ...


class SpeechModel(Protocol):
    """Lifecycle shared by the heavy models: load once, close at shutdown."""

    @property
    def name(self) -> str: ...

    def load(self) -> None:
        """Load into memory (slow: seconds). Raises SpeechModelError with a clear message."""
        ...

    def close(self) -> None: ...


class SpeakerVerifierModel(SpeakerVerifier, SpeakerProfileManager, SpeechModel, Protocol):
    """The full speaker component: verifies, manages the profile, loads/closes the model."""
