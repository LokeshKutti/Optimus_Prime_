"""Speaker verification contracts (Phase 3).

A speaker check is PROBABILISTIC: a similarity score compared with a
threshold. It is not proof of identity and can be fooled by recordings or
voice cloning (see docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md).

Several people can be enrolled on one computer (named voice profiles). A
check compares the voice with EVERY profile and reports the best match.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from app.domain.models.voice import SpeakerRole

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray


@dataclass(frozen=True)
class VerificationResult:
    verified: bool
    score: float        # cosine similarity with the best-matching profile (-1..1); 0 when not computed
    method: str         # e.g. "speechbrain-ecapa", "unavailable"
    message: str = ""   # human-readable reason, e.g. "VOICE PROFILE NOT ENROLLED"
    speaker_id: str = ""    # the matched profile (only when verified)
    speaker_name: str = ""


@dataclass(frozen=True)
class ProfileSummary:
    """What the UI may show about one enrolled person (never the voiceprint itself)."""

    profile_id: str
    name: str
    role: SpeakerRole
    created_at: str          # ISO-8601 local time
    sample_count: int
    consistency: float       # weakest enrollment sample vs the others (quality indicator)


@dataclass(frozen=True)
class ProfileInfo:
    enrolled: bool                               # at least one usable profile
    message: str                                 # e.g. "2 voice profiles" or why none is usable
    profiles: tuple[ProfileSummary, ...] = ()

    def find(self, profile_id: str) -> ProfileSummary | None:
        return next((p for p in self.profiles if p.profile_id == profile_id), None)


@dataclass(frozen=True)
class EnrollmentSample:
    """One enrollment recording (memory only) and the kind of prompt it answered."""

    samples: NDArray[np.int16]
    short: bool        # a short phrase or command (< ~2 s), checked with a lower consistency bar


@dataclass(frozen=True)
class EnrollmentOutcome:
    success: bool
    message: str
    sample_scores: tuple[float, ...] = ()  # each sample's similarity with the other samples
    profile_id: str = ""


class SpeakerVerifier(Protocol):
    def verify(self, utterance: NDArray[np.int16], sample_rate: int) -> VerificationResult:
        """Compare in-memory audio with every enrolled profile. Never raises for "not enrolled"."""
        ...


class SpeakerProfileManager(Protocol):
    def profile_info(self) -> ProfileInfo: ...

    def create_profile(self, name: str, role: SpeakerRole, samples: Sequence[EnrollmentSample],
                       sample_rate: int, *, replace_id: str = "") -> EnrollmentOutcome:
        """Build and save a profile from enrollment recordings (``replace_id`` re-enrolls one)."""
        ...

    def delete_profile(self, profile_id: str) -> None: ...


class SpeechModel(Protocol):
    """Lifecycle shared by the heavy models: load once, close at shutdown."""

    @property
    def name(self) -> str: ...

    def load(self) -> None:
        """Load into memory (slow: seconds). Raises SpeechModelError with a clear message."""
        ...

    def close(self) -> None: ...


class SpeakerVerifierModel(SpeakerVerifier, SpeakerProfileManager, SpeechModel, Protocol):
    """The full speaker component: verifies, manages profiles, loads/closes the model."""
