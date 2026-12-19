"""Voice profile storage (encrypted) and the embedding verifier, with fake models."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

from app.core.errors import SpeakerProfileError, SpeechModelError
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore
from app.voice.speaker_verification.verifier import NOT_ENROLLED, EmbeddingSpeakerVerifier, cosine
from tests.voice_fakes import (
    OWNER_VOICE,
    STRANGER_VOICE,
    FakeEmbedder,
    MemoryProtector,
    chunk,
)


def samples(voice: int) -> np.ndarray:
    return np.concatenate([chunk(voice)] * 20)


@pytest.fixture
def store(tmp_path: Path) -> SpeakerProfileStore:
    return SpeakerProfileStore(tmp_path / "data" / "voice_profile.bin", MemoryProtector())


@pytest.fixture
def verifier(store: SpeakerProfileStore) -> EmbeddingSpeakerVerifier:
    v = EmbeddingSpeakerVerifier(FakeEmbedder(), store, threshold=0.45, min_enrollment_consistency=0.5)
    v.load()
    return v


def test_cosine_similarity() -> None:
    a = np.array([1.0, 0.0], dtype=np.float32)
    assert cosine(a, a) == pytest.approx(1.0)
    assert cosine(a, np.array([0.0, 1.0], dtype=np.float32)) == pytest.approx(0.0)
    assert cosine(a, np.zeros(2, dtype=np.float32)) == 0.0


def test_profile_round_trip_is_encrypted(store: SpeakerProfileStore) -> None:
    profile = SpeakerProfile((0.6, 0.8), "fake/ecapa", "2026-12-19T10:00:00", 5, 0.9)
    store.save(profile)
    raw = store.path.read_bytes()
    assert b"embedding" not in raw                      # not stored as plain text
    assert store.load() == profile
    store.delete()
    assert store.load() is None and not store.exists()


@pytest.mark.parametrize("content", [b"garbage", MemoryProtector().protect(b"{not json"),
                                     MemoryProtector().protect(b'{"format": 99}'),
                                     MemoryProtector().protect(b'{"format": 1, "embedding": []}')])
def test_corrupted_or_tampered_profile_is_reported(store: SpeakerProfileStore, content: bytes) -> None:
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(content)
    with pytest.raises(SpeakerProfileError):
        store.load()


def test_missing_profile_is_not_verified(verifier: EmbeddingSpeakerVerifier) -> None:
    result = verifier.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and result.message == NOT_ENROLLED
    assert verifier.profile_info().enrolled is False


def test_enroll_then_verify_owner_and_reject_stranger(verifier: EmbeddingSpeakerVerifier) -> None:
    outcome = verifier.create_profile([samples(OWNER_VOICE)] * 5, 16000)
    assert outcome.success and len(outcome.sample_scores) == 5
    assert verifier.profile_info().enrolled
    owner = verifier.verify(samples(OWNER_VOICE), 16000)
    stranger = verifier.verify(samples(STRANGER_VOICE), 16000)
    assert owner.verified and owner.score == pytest.approx(1.0)
    assert not stranger.verified and stranger.score < 0.45


@pytest.mark.parametrize("strangers", [1, 2])
def test_mixed_enrollment_is_rejected_and_nothing_saved(verifier: EmbeddingSpeakerVerifier,
                                                       store: SpeakerProfileStore, strangers: int) -> None:
    """Someone else's voice mixed into enrollment must not produce a profile."""
    mixed = [samples(OWNER_VOICE)] * (5 - strangers) + [samples(STRANGER_VOICE)] * strangers
    outcome = verifier.create_profile(mixed, 16000)
    assert not outcome.success and "consistent" in outcome.message
    assert not store.exists()


def test_corrupted_profile_fails_safe(verifier: EmbeddingSpeakerVerifier, store: SpeakerProfileStore) -> None:
    verifier.create_profile([samples(OWNER_VOICE)] * 5, 16000)
    store.path.write_bytes(b"tampered")
    result = verifier.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and "UNUSABLE" in result.message


def test_profile_from_another_model_is_not_used(verifier: EmbeddingSpeakerVerifier,
                                                store: SpeakerProfileStore) -> None:
    store.save(SpeakerProfile((1.0,) + (0.0,) * 7, "other/model", "2026-12-19T10:00:00", 5, 0.9))
    result = verifier.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and "different model" in result.message


def test_embedding_errors_fail_safe(store: SpeakerProfileStore) -> None:
    class Broken(FakeEmbedder):
        def embed(self, samples, sample_rate):  # type: ignore[no-untyped-def]
            raise SpeechModelError("model crashed")

    v = EmbeddingSpeakerVerifier(Broken(), store, threshold=0.45, min_enrollment_consistency=0.5)
    EmbeddingSpeakerVerifier(FakeEmbedder(), store, threshold=0.45,
                             min_enrollment_consistency=0.5).create_profile([samples(OWNER_VOICE)] * 5, 16000)
    result = v.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and "model crashed" in result.message


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")
def test_real_dpapi_round_trip_and_tamper_detection() -> None:
    from app.infrastructure.security.dpapi import DpapiProtector

    protector = DpapiProtector()
    secret = b'{"embedding": [0.1, 0.2]}'
    encrypted = protector.protect(secret)
    assert secret not in encrypted and protector.unprotect(encrypted) == secret
    with pytest.raises(SpeakerProfileError):
        protector.unprotect(encrypted[:-4] + b"XXXX")
    with pytest.raises(SpeakerProfileError):
        DpapiProtector("another purpose").unprotect(encrypted)   # different entropy
