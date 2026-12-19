"""Audit trail contract.

The application layer depends on this Protocol, not on SQLite. Tests can pass
an in-memory fake; production passes ``SqliteAuditRepository``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class AuditEntry:
    """One important action, e.g. a state change or an emergency stop."""

    occurred_at: datetime
    category: str   # e.g. "state", "security", "error"
    action: str     # e.g. "StateChanged"
    source: str     # which module caused it
    details: str    # short human-readable description (no raw audio/video!)


class AuditRepository(Protocol):
    """Anything that can store and list audit entries."""

    def record(self, entry: AuditEntry) -> None: ...

    def recent(self, limit: int = 50) -> list[AuditEntry]: ...
