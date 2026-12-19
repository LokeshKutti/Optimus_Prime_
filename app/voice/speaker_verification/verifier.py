"""Enrollment and verification by comparing voice embeddings.

    enrollment:  N sentences -> N embeddings -> consistency check -> average (the profile)
    verification: 1 sentence -> embedding -> cosine similarity with the profile
                  similarity >= threshold  -> verified

Cosine similarity is 1.0 for identical directions and around 0 for unrelated
voices. It is a PROBABILITY-LIKE score, not proof of identity: a recording of
the owner's voice, or a cloned voice, can score high (no anti-spoofing yet).

Every failure path returns "not verified" with a reason. Nothing here can
return verified=True without a real comparison against a real profile.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from app.core.errors import OptimusError, SpeakerProfileError
from app.core.interfaces.speaker_verification import EnrollmentOutcome, ProfileInfo, VerificationResult
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore

logger = logging.getLogger(__name__)

NOT_ENROLLED = "VOICE PROFILE NOT ENROLLED"


class Embedder(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def model_id(self) -> str: ...

    def load(self) -> None: ...

    def embed(self, samples: NDArray[np.int16], sample_rate: int) -> NDArray[np.float32]: ...

    def close(self) -> None: ...


def cosine(a: NDArray[np.float32], b: NDArray[np.float32]) -> float:
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator == 0.0:
        return 0.0
    return float(np.dot(a, b) / denominator)


class EmbeddingSpeakerVerifier:
    """Implements SpeakerVerifier, SpeakerProfileManager and SpeechModel."""

    def __init__(self, embedder: Embedder, store: SpeakerProfileStore, *,
                 threshold: float, min_enrollment_consistency: float) -> None:
        self._embedder = embedder
        self._store = store
        self._threshold = threshold
        self._min_consistency = min_enrollment_consistency

    @property
    def name(self) -> str:
        return self._embedder.name

    @property
    def threshold(self) -> float:
        return self._threshold

    def load(self) -> None:
        self._embedder.load()

    def close(self) -> None:
        self._embedder.close()

    # ---------------------------------------------------------- verification

    def verify(self, utterance: NDArray[np.int16], sample_rate: int) -> VerificationResult:
        method = self._embedder.name
        try:
            profile = self._load_profile()
        except SpeakerProfileError as exc:
            return VerificationResult(False, 0.0, method, f"VOICE PROFILE UNUSABLE: {exc}. Please re-enroll.")
        if profile is None:
            return VerificationResult(False, 0.0, method, NOT_ENROLLED)
        try:
            embedding = self._embedder.embed(utterance, sample_rate)
        except OptimusError as exc:
            return VerificationResult(False, 0.0, method, f"Speaker check failed: {exc}")
        reference = np.asarray(profile.embedding, dtype=np.float32)
        if reference.shape != embedding.shape:
            return VerificationResult(False, 0.0, method, "VOICE PROFILE UNUSABLE: size mismatch. Please re-enroll.")
        score = cosine(embedding, reference)
        verified = score >= self._threshold
        message = "IDENTITY VERIFIED" if verified else "Voice does not match the enrolled owner"
        logger.info("Speaker check: score %.3f (threshold %.2f) -> %s", score, self._threshold,
                    "verified" if verified else "rejected")
        return VerificationResult(verified, score, method, message)

    # ---------------------------------------------------------- profile

    def profile_info(self) -> ProfileInfo:
        try:
            profile = self._load_profile()
        except SpeakerProfileError as exc:
            return ProfileInfo(False, f"VOICE PROFILE UNUSABLE ({exc}): please re-enroll")
        if profile is None:
            return ProfileInfo(False, NOT_ENROLLED)
        return ProfileInfo(True, f"enrolled {profile.created_at[:16].replace('T', ' ')} "
                                 f"({profile.sample_count} samples)")

    def create_profile(self, samples: Sequence[NDArray[np.int16]], sample_rate: int) -> EnrollmentOutcome:
        if not samples:
            return EnrollmentOutcome(False, "No enrollment samples")
        try:
            embeddings = [self._embedder.embed(s, sample_rate) for s in samples]
        except OptimusError as exc:
            return EnrollmentOutcome(False, f"Enrollment failed: {exc}")
        stacked = np.stack(embeddings)
        centroid = np.mean(stacked, axis=0)
        centroid = centroid / float(np.linalg.norm(centroid))
        # Consistency: compare each sample with the average of the OTHER samples
        # ("leave one out"). Comparing with an average that includes the sample
        # itself would let a mixed enrollment (owner + someone else) pass.
        total = stacked.sum(axis=0)
        scores = tuple(round(cosine(e, (total - e) / (len(embeddings) - 1)), 3) if len(embeddings) > 1 else 1.0
                       for e in embeddings)
        weakest = min(scores)
        if weakest < self._min_consistency:
            return EnrollmentOutcome(
                False,
                f"The samples do not sound consistent (weakest {weakest:.2f} < {self._min_consistency:.2f}). "
                "Enroll again in a quiet room, at your normal distance from the microphone.",
                scores,
            )
        profile = SpeakerProfile(
            embedding=tuple(float(v) for v in centroid),
            model_id=self._embedder.model_id,
            created_at=datetime.now().isoformat(timespec="seconds"),
            sample_count=len(samples),
            min_sample_score=weakest,
        )
        try:
            self._store.save(profile)
        except (OSError, OptimusError) as exc:
            return EnrollmentOutcome(False, f"Could not save the voice profile: {exc}", scores)
        logger.info("Voice profile saved (%d samples, weakest sample %.2f)", len(samples), weakest)
        return EnrollmentOutcome(True, f"Voice profile saved ({len(samples)} samples)", scores)

    def delete_profile(self) -> None:
        self._store.delete()
        logger.info("Voice profile deleted")

    def _load_profile(self) -> SpeakerProfile | None:
        profile = self._store.load()
        if profile is not None and profile.model_id != self._embedder.model_id:
            raise SpeakerProfileError(f"made with a different model ({profile.model_id})")
        return profile
