"""Stores the enrolled voice profiles, encrypted, on this computer.

What is stored, per person: a name, a role (owner/member), ONE averaged
embedding (192 numbers) and small metadata. What is NOT stored: any audio.
Enrollment recordings exist only in memory and are discarded once the
profile is built.

The file is encrypted with an injected ``DataProtector`` (Windows DPAPI in
production): only the same Windows user on the same computer can decrypt it,
and tampering makes decryption fail. That protects against other accounts and
copying the file elsewhere; it does NOT protect against malware running as you.

File format 2 holds a list of profiles. A format 1 file (one unnamed owner
profile, from the first Phase 3 release) is still read: it appears as one
profile named "Owner" and is rewritten as format 2 on the next change.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core.errors import OptimusError, SpeakerProfileError
from app.core.interfaces.data_protection import DataProtector
from app.domain.models.voice import SpeakerRole

FORMAT_VERSION = 2
LEGACY_PROFILE_ID = "owner"


@dataclass(frozen=True)
class SpeakerProfile:
    profile_id: str
    name: str
    role: SpeakerRole
    embedding: tuple[float, ...]
    model_id: str
    created_at: str          # ISO-8601 local time
    sample_count: int
    min_sample_score: float  # weakest enrollment sample vs the others (calibration aid)


class SpeakerProfileStore:
    def __init__(self, path: Path, protector: DataProtector) -> None:
        self._path = path
        self._protector = protector

    @property
    def path(self) -> Path:
        return self._path

    def exists(self) -> bool:
        return self._path.is_file()

    def load(self) -> list[SpeakerProfile]:
        """Return all profiles ([] if none), or raise SpeakerProfileError if the file is unusable."""
        if not self._path.is_file():
            return []
        try:
            raw = self._protector.unprotect(self._path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
        except (OSError, OptimusError, ValueError, UnicodeDecodeError) as exc:
            raise SpeakerProfileError(f"voice profiles are unreadable or were tampered with ({exc})") from exc
        return _parse(data)

    def save(self, profiles: list[SpeakerProfile]) -> None:
        """Write all profiles atomically; an empty list deletes the file."""
        if not profiles:
            self.delete()
            return
        items = [{**asdict(p), "role": p.role.value} for p in profiles]
        payload = json.dumps({"format": FORMAT_VERSION, "profiles": items}).encode("utf-8")
        encrypted = self._protector.protect(payload)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_suffix(self._path.suffix + ".tmp")
        temp.write_bytes(encrypted)
        os.replace(temp, self._path)  # atomic: never a half-written file

    def delete(self) -> None:
        self._path.unlink(missing_ok=True)


def _parse(data: object) -> list[SpeakerProfile]:
    if not isinstance(data, dict):
        raise SpeakerProfileError("voice profile file has an unknown format")
    if data.get("format") == 1:  # first Phase 3 release: one unnamed owner profile
        return [_parse_profile({**data, "profile_id": LEGACY_PROFILE_ID, "name": "Owner",
                                "role": SpeakerRole.OWNER.value})]
    if data.get("format") != FORMAT_VERSION or not isinstance(data.get("profiles"), list):
        raise SpeakerProfileError("voice profile file has an unknown format")
    profiles = [_parse_profile(item) for item in data["profiles"]]
    if len({p.profile_id for p in profiles}) != len(profiles):
        raise SpeakerProfileError("voice profile file contains duplicate profiles")
    return profiles


def _parse_profile(item: object) -> SpeakerProfile:
    if not isinstance(item, dict):
        raise SpeakerProfileError("voice profile entry is not an object")
    try:
        embedding = tuple(float(v) for v in item["embedding"])
        profile = SpeakerProfile(
            profile_id=str(item["profile_id"]),
            name=str(item["name"]),
            role=SpeakerRole(item["role"]),
            embedding=embedding,
            model_id=str(item["model_id"]),
            created_at=str(item["created_at"]),
            sample_count=int(item["sample_count"]),
            min_sample_score=float(item["min_sample_score"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise SpeakerProfileError(f"voice profile is incomplete ({exc})") from exc
    if not embedding or not all(math.isfinite(v) for v in embedding):
        raise SpeakerProfileError("voice profile contains invalid numbers")
    return profile
