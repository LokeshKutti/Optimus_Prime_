"""Enrollment and verification by comparing voice embeddings.

    enrollment:  N recordings -> N embeddings -> consistency check -> average = one profile
    verification: 1 recording -> embedding -> cosine similarity with EVERY profile
                  best similarity >= threshold  -> verified as that person

Enrollment mixes the activation phrase, short commands ("Open Chrome") and
two longer sentences. Short recordings give noisier embeddings, so a profile
built only from long sentences matches short commands poorly; including them
raises the owner's scores on short commands (measured: lowest score 0.55 ->
0.64 on synthetic voices) without raising other voices' scores.

Every recording is judged ON ITS OWN. Audio from different moments is never
combined, because a stranger's short phrase joined to the owner's earlier
speech would score like the owner.

Cosine similarity is 1.0 for identical directions and around 0 for unrelated
voices. It is a PROBABILITY-LIKE score, not proof of identity: a recording of
an enrolled voice, or a cloned voice, can score high (no anti-spoofing yet).

Every failure path returns "not verified" with a reason. Nothing here can
return verified=True without a real comparison against a real profile.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from app.core.errors import OptimusError, SpeakerProfileError
from app.core.interfaces.speaker_verification import (
    EnrollmentOutcome,
    EnrollmentSample,
    ProfileInfo,
    ProfileSummary,
    VerificationResult,
)
from app.domain.models.voice import SpeakerRole
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore

logger = logging.getLogger(__name__)

NOT_ENROLLED = "VOICE PROFILE NOT ENROLLED"
NOT_MATCHED = "Voice does not match any enrolled profile"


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

    def __init__(self, embedder: Embedder, store: SpeakerProfileStore, *, threshold: float,
                 min_enrollment_consistency: float, min_short_consistency: float | None = None) -> None:
        self._embedder = embedder
        self._store = store
        self._threshold = threshold
        self._min_consistency = min_enrollment_consistency
        self._min_short_consistency = (min_short_consistency if min_short_consistency is not None
                                       else min_enrollment_consistency)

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
            profiles = self._load_profiles()
        except SpeakerProfileError as exc:
            return VerificationResult(False, 0.0, method, f"VOICE PROFILE UNUSABLE: {exc}. Please re-enroll.")
        if not profiles:
            return VerificationResult(False, 0.0, method, NOT_ENROLLED)
        try:
            embedding = self._embedder.embed(utterance, sample_rate)
        except OptimusError as exc:
            return VerificationResult(False, 0.0, method, f"Speaker check failed: {exc}")
        best: SpeakerProfile | None = None
        best_score = -1.0
        for profile in profiles:
            reference = np.asarray(profile.embedding, dtype=np.float32)
            if reference.shape != embedding.shape:
                return VerificationResult(False, 0.0, method,
                                          "VOICE PROFILE UNUSABLE: size mismatch. Please re-enroll.")
            score = cosine(embedding, reference)
            if score > best_score:
                best, best_score = profile, score
        assert best is not None
        verified = best_score >= self._threshold
        logger.info("Speaker check: best score %.3f (threshold %.2f, %d profiles) -> %s", best_score,
                    self._threshold, len(profiles), "verified" if verified else "rejected")
        if not verified:
            return VerificationResult(False, best_score, method, NOT_MATCHED)
        return VerificationResult(True, best_score, method, f"IDENTITY VERIFIED: {best.name}",
                                  speaker_id=best.profile_id, speaker_name=best.name)

    # ---------------------------------------------------------- profiles

    def profile_info(self) -> ProfileInfo:
        try:
            profiles = self._load_profiles()
        except SpeakerProfileError as exc:
            return ProfileInfo(False, f"VOICE PROFILE UNUSABLE ({exc}): please re-enroll")
        if not profiles:
            return ProfileInfo(False, NOT_ENROLLED)
        summaries = tuple(
            ProfileSummary(p.profile_id, p.name, p.role, p.created_at, p.sample_count, p.min_sample_score)
            for p in profiles)
        count = len(profiles)
        return ProfileInfo(True, f"{count} voice profile{'s' if count != 1 else ''}", summaries)

    def create_profile(self, name: str, role: SpeakerRole, samples: Sequence[EnrollmentSample],
                       sample_rate: int, *, replace_id: str = "") -> EnrollmentOutcome:
        if not samples:
            return EnrollmentOutcome(False, "No enrollment samples")
        try:
            existing = self._load_profiles()
        except SpeakerProfileError as exc:
            if replace_id:
                return EnrollmentOutcome(False, f"Cannot re-enroll: {exc}")
            existing = []  # an unusable file is replaced by the first new profile
        try:
            embeddings = [self._embedder.embed(s.samples, sample_rate) for s in samples]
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
        failures = [score for score, sample in zip(scores, samples)
                    if score < (self._min_short_consistency if sample.short else self._min_consistency)]
        weakest = min(scores)
        if failures:
            return EnrollmentOutcome(
                False,
                f"The recordings do not sound like one person (weakest {min(failures):.2f}). "
                "Enroll again in a quiet room, alone, at your normal distance from the microphone.",
                scores,
            )
        profile_id = replace_id or uuid.uuid4().hex[:12]
        profile = SpeakerProfile(
            profile_id=profile_id,
            name=name,
            role=role,
            embedding=tuple(float(v) for v in centroid),
            model_id=self._embedder.model_id,
            created_at=datetime.now().isoformat(timespec="seconds"),
            sample_count=len(samples),
            min_sample_score=weakest,
        )
        updated = [p for p in existing if p.profile_id != profile_id] + [profile]
        try:
            self._store.save(updated)
        except (OSError, OptimusError) as exc:
            return EnrollmentOutcome(False, f"Could not save the voice profile: {exc}", scores)
        logger.info("Voice profile saved (%d samples, weakest sample %.2f, %d profiles)",
                    len(samples), weakest, len(updated))
        return EnrollmentOutcome(True, f"Voice profile for {name} saved ({len(samples)} recordings)",
                                 scores, profile_id)

    def delete_profile(self, profile_id: str) -> None:
        try:
            profiles = self._load_profiles()
        except SpeakerProfileError:
            self._store.delete()  # an unusable file can only be removed as a whole
            logger.info("Unusable voice profile file deleted")
            return
        self._store.save([p for p in profiles if p.profile_id != profile_id])
        logger.info("Voice profile deleted")

    def _load_profiles(self) -> list[SpeakerProfile]:
        profiles = self._store.load()
        for profile in profiles:
            if profile.model_id != self._embedder.model_id:
                raise SpeakerProfileError(f"made with a different model ({profile.model_id})")
        return profiles
