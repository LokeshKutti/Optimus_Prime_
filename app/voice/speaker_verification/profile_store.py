"""Stores the owner's voice profile, encrypted, on this computer.

What is stored: ONE averaged embedding (192 numbers) plus small metadata.
What is NOT stored: any audio. Enrollment recordings exist only in memory
and are discarded after the profile is built.

The file is encrypted with an injected ``DataProtector`` (Windows DPAPI in
production): only the same Windows user on the same computer can decrypt it,
and tampering makes decryption fail. That protects against other accounts and
copying the file elsewhere; it does NOT protect against malware running as you.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core.errors import OptimusError, SpeakerProfileError
from app.core.interfaces.data_protection import DataProtector

FORMAT_VERSION = 1


@dataclass(frozen=True)
class SpeakerProfile:
    embedding: tuple[float, ...]
    model_id: str
    created_at: str          # ISO-8601 local time
    sample_count: int
    min_sample_score: float  # weakest enrollment sample vs the profile (calibration aid)


class SpeakerProfileStore:
    def __init__(self, path: Path, protector: DataProtector) -> None:
        self._path = path
        self._protector = protector

    @property
    def path(self) -> Path:
        return self._path

    def exists(self) -> bool:
        return self._path.is_file()

    def load(self) -> SpeakerProfile | None:
        """Return the profile, None if none is enrolled, or raise SpeakerProfileError if unusable."""
        if not self._path.is_file():
            return None
        try:
            raw = self._protector.unprotect(self._path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
        except (OSError, OptimusError, ValueError, UnicodeDecodeError) as exc:
            raise SpeakerProfileError(f"voice profile is unreadable or was tampered with ({exc})") from exc
        return _parse(data)

    def save(self, profile: SpeakerProfile) -> None:
        payload = json.dumps({"format": FORMAT_VERSION, **asdict(profile)}).encode("utf-8")
        encrypted = self._protector.protect(payload)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_suffix(self._path.suffix + ".tmp")
        temp.write_bytes(encrypted)
        os.replace(temp, self._path)  # atomic: never a half-written profile

    def delete(self) -> None:
        self._path.unlink(missing_ok=True)


def _parse(data: object) -> SpeakerProfile:
    if not isinstance(data, dict) or data.get("format") != FORMAT_VERSION:
        raise SpeakerProfileError("voice profile has an unknown format")
    try:
        embedding = tuple(float(v) for v in data["embedding"])
        profile = SpeakerProfile(
            embedding=embedding,
            model_id=str(data["model_id"]),
            created_at=str(data["created_at"]),
            sample_count=int(data["sample_count"]),
            min_sample_score=float(data["min_sample_score"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise SpeakerProfileError(f"voice profile is incomplete ({exc})") from exc
    if not embedding or not all(math.isfinite(v) for v in embedding):
        raise SpeakerProfileError("voice profile contains invalid numbers")
    return profile
