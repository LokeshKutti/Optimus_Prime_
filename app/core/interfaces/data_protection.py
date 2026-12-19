"""Encrypt small secrets at rest (Phase 3: the voice profile)."""

from __future__ import annotations

from typing import Protocol


class DataProtector(Protocol):
    def protect(self, data: bytes) -> bytes: ...

    def unprotect(self, data: bytes) -> bytes:
        """Raises SpeakerProfileError (or another OptimusError) if the data was tampered with."""
        ...
