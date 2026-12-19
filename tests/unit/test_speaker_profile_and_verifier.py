"""Voice profile storage (encrypted) and the embedding verifier, with fake models."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

import json

from app.core.errors import SpeakerProfileError, SpeechModelError
from app.core.interfaces.speaker_verification import EnrollmentSample
from app.domain.models.voice import SpeakerRole
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore
from app.voice.speaker_verification.verifier import NOT_ENROLLED, EmbeddingSpeakerVerifier, cosine
from tests.voice_fakes import (
    MEMBER_VOICE,
    OWNER_VOICE,
    STRANGER_VOICE,
    FakeEmbedder,
    MemoryProtector,
    chunk,
)


def samples(voice: int) -> np.ndarray:
    return np.concatenate([chunk(voice)] * 20)


def recordings(*voices: int, short: bool = False) -> list[EnrollmentSample]:
    return [EnrollmentSample(samples(v), short) for v in voices]


def enroll(verifier: EmbeddingSpeakerVerifier, voice: int = OWNER_VOICE, name: str = "Alex",
           role: SpeakerRole = SpeakerRole.OWNER):  # type: ignore[no-untyped-def]
    return verifier.create_profile(name, role, recordings(*[voice] * 5), 16000)


def profile(profile_id: str = "p1", model_id: str = "fake/ecapa") -> SpeakerProfile:
    return SpeakerProfile(profile_id, "Alex", SpeakerRole.OWNER, (0.6, 0.8), model_id,
                          "2026-12-19T10:00:00", 12, 0.9)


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
    saved = [profile("p1"), SpeakerProfile("p2", "Sam", SpeakerRole.MEMBER, (1.0, 0.0), "fake/ecapa",
                                           "2026-12-19T11:00:00", 12, 0.8)]
    store.save(saved)
    raw = store.path.read_bytes()
    assert b"embedding" not in raw and b"Sam" not in raw   # not stored as plain text
    assert store.load() == saved
    store.save([])                                         # removing the last profile deletes the file
    assert store.load() == [] and not store.exists()


def test_first_release_profile_file_is_still_read(store: SpeakerProfileStore) -> None:
    """A format 1 file (one unnamed owner) keeps working after the upgrade."""
    legacy = {"format": 1, "embedding": [0.6, 0.8], "model_id": "fake/ecapa",
              "created_at": "2026-12-19T10:00:00", "sample_count": 5, "min_sample_score": 0.8}
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_bytes(MemoryProtector().protect(json.dumps(legacy).encode()))
    (loaded,) = store.load()
    assert loaded.name == "Owner" and loaded.role is SpeakerRole.OWNER and loaded.embedding == (0.6, 0.8)


@pytest.mark.parametrize("content", [b"garbage", MemoryProtector().protect(b"{not json"),
                                     MemoryProtector().protect(b'{"format": 99}'),
                                     MemoryProtector().protect(b'{"format": 1, "embedding": []}'),
                                     MemoryProtector().protect(b'{"format": 2, "profiles": [{"name": "x"}]}')])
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
    outcome = enroll(verifier)
    assert outcome.success and len(outcome.sample_scores) == 5
    info = verifier.profile_info()
    assert info.enrolled and [p.name for p in info.profiles] == ["Alex"]
    owner = verifier.verify(samples(OWNER_VOICE), 16000)
    stranger = verifier.verify(samples(STRANGER_VOICE), 16000)
    assert owner.verified and owner.score == pytest.approx(1.0)
    assert owner.speaker_name == "Alex" and owner.speaker_id == outcome.profile_id
    assert not stranger.verified and stranger.score < 0.45 and stranger.speaker_id == ""


def test_several_profiles_identify_the_right_person(verifier: EmbeddingSpeakerVerifier) -> None:
    enroll(verifier, OWNER_VOICE, "Alex", SpeakerRole.OWNER)
    member = enroll(verifier, MEMBER_VOICE, "Sam", SpeakerRole.MEMBER)
    assert len(verifier.profile_info().profiles) == 2
    assert verifier.verify(samples(MEMBER_VOICE), 16000).speaker_name == "Sam"
    assert verifier.verify(samples(OWNER_VOICE), 16000).speaker_name == "Alex"
    assert not verifier.verify(samples(STRANGER_VOICE), 16000).verified
    verifier.delete_profile(member.profile_id)
    assert not verifier.verify(samples(MEMBER_VOICE), 16000).verified   # removed: no longer accepted
    assert [p.name for p in verifier.profile_info().profiles] == ["Alex"]


def test_re_enrolling_replaces_only_that_profile(verifier: EmbeddingSpeakerVerifier) -> None:
    alex = enroll(verifier, OWNER_VOICE, "Alex")
    enroll(verifier, MEMBER_VOICE, "Sam", SpeakerRole.MEMBER)
    again = verifier.create_profile("Alex", SpeakerRole.OWNER, recordings(*[OWNER_VOICE] * 5), 16000,
                                    replace_id=alex.profile_id)
    assert again.success and again.profile_id == alex.profile_id
    assert sorted(p.name for p in verifier.profile_info().profiles) == ["Alex", "Sam"]


def test_short_recordings_use_their_own_consistency_bar(store: SpeakerProfileStore) -> None:
    """Short commands give noisier voiceprints: they may be less similar than long sentences."""

    class Noisy(FakeEmbedder):
        def embed(self, samples, sample_rate):  # type: ignore[no-untyped-def]
            vector = super().embed(samples, sample_rate)
            vector[5] = 2.0 if len(samples) < 20000 else 0.0   # a short recording points partly elsewhere
            return vector

    v = EmbeddingSpeakerVerifier(Noisy(), store, threshold=0.45, min_enrollment_consistency=0.8,
                                 min_short_consistency=0.4)
    mixed = recordings(*[OWNER_VOICE] * 4) + [EnrollmentSample(samples(OWNER_VOICE)[:16000], True)]  # ~0.45
    assert v.create_profile("Alex", SpeakerRole.OWNER, mixed, 16000).success
    strict = EmbeddingSpeakerVerifier(Noisy(), store, threshold=0.45, min_enrollment_consistency=0.8)
    assert not strict.create_profile(
        "Alex", SpeakerRole.OWNER, [EnrollmentSample(s.samples, False) for s in mixed], 16000).success


@pytest.mark.parametrize("strangers", [1, 2])
def test_mixed_enrollment_is_rejected_and_nothing_saved(verifier: EmbeddingSpeakerVerifier,
                                                       store: SpeakerProfileStore, strangers: int) -> None:
    """Someone else's voice mixed into enrollment must not produce a profile."""
    mixed = recordings(*[OWNER_VOICE] * (5 - strangers), *[STRANGER_VOICE] * strangers)
    outcome = verifier.create_profile("Alex", SpeakerRole.OWNER, mixed, 16000)
    assert not outcome.success and "one person" in outcome.message
    assert not store.exists()


def test_corrupted_profile_fails_safe(verifier: EmbeddingSpeakerVerifier, store: SpeakerProfileStore) -> None:
    enroll(verifier)
    store.path.write_bytes(b"tampered")
    result = verifier.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and "UNUSABLE" in result.message


def test_profile_from_another_model_is_not_used(verifier: EmbeddingSpeakerVerifier,
                                                store: SpeakerProfileStore) -> None:
    store.save([profile(model_id="other/model")])
    result = verifier.verify(samples(OWNER_VOICE), 16000)
    assert not result.verified and "different model" in result.message


def test_embedding_errors_fail_safe(store: SpeakerProfileStore) -> None:
    class Broken(FakeEmbedder):
        def embed(self, samples, sample_rate):  # type: ignore[no-untyped-def]
            raise SpeechModelError("model crashed")

    v = EmbeddingSpeakerVerifier(Broken(), store, threshold=0.45, min_enrollment_consistency=0.5)
    enroll(EmbeddingSpeakerVerifier(FakeEmbedder(), store, threshold=0.45, min_enrollment_consistency=0.5))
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
