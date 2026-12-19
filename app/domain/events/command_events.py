"""Phase 4 events: the result of understanding one recognised sentence.

The transcript itself arrives as the existing Phase 3 ``SpeechRecognized`` event;
there is no separate "TranscriptReceived" event. The command router answers it
with exactly one of these:

* ``CommandCreated``             READY or REQUIRES_CONFIRMATION (fully understood)
* ``CommandNeedsClarification``  something is missing or ambiguous; ``response`` asks
* ``CommandUnsupported``         not a command the assistant knows
* ``CommandRejected``            refused: unverified speaker, wrong state or invalid input

NOTHING is executed in Phase 4. ``executed`` is always False. It exists so that every
screen and log line says so explicitly. ``handled_internally`` is True only for
assistant-control intents (stop listening, cancel, help, status, repeat, list apps),
which change nothing outside the assistant.

``transcript`` is shown in the window but never written to the log or the audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.events.base import Event
from app.domain.models.command import StructuredCommand


@dataclass(frozen=True, kw_only=True)
class CommandEvent(Event):
    command: StructuredCommand
    transcript: str
    response: str
    action: str = ""                  # "Launch Google Chrome"; empty when nothing was understood
    handled_internally: bool = False
    executed: bool = False            # always False in Phase 4


@dataclass(frozen=True, kw_only=True)
class CommandCreated(CommandEvent):
    """Fully understood: status READY or REQUIRES_CONFIRMATION."""


@dataclass(frozen=True, kw_only=True)
class CommandNeedsClarification(CommandEvent):
    """Missing or ambiguous information; ``response`` is the question to the user."""


@dataclass(frozen=True, kw_only=True)
class CommandUnsupported(CommandEvent):
    """Not a supported command (or an unknown application or website name)."""


@dataclass(frozen=True, kw_only=True)
class CommandRejected(CommandEvent):
    """Refused before understanding: unverified speaker, assistant not ACTIVE, or invalid input."""
