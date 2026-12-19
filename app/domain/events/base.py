"""Base class for all events.

An *event* is an immutable record of something that already happened
("the wake phrase was detected"). Events are named in the past tense.
Modules publish events instead of calling each other directly, which keeps
them decoupled: the voice module does not need to know the UI exists.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, kw_only=True)
class Event:
    """Common fields every event carries.

    ``frozen=True``  -> fields cannot be changed after creation (safe to share between threads).
    ``kw_only=True`` -> fields must be passed by name, so subclasses can add
                        required fields without ordering problems.
    """

    source: str  # which module published it, e.g. "voice", "ui", "simulation"
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    occurred_at: datetime = field(default_factory=_utc_now)

    @property
    def name(self) -> str:
        """Human-readable event type name, e.g. ``"StateChanged"``."""
        return type(self).__name__
