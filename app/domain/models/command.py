"""Phase 4: the structured command model.

A spoken instruction such as "Open Google Chrome." is turned into a
``StructuredCommand``: a small, typed, validated object that says WHAT the user
wants (the intent), on WHAT (the target), with WHICH details (parameters), and
whether it is complete (the status).

Why a typed model instead of plain strings or dictionaries?
* Enums (``Intent``, ``CommandStatus``) only allow known values, so a typo or a
  strange transcript can never invent a new kind of command.
* Validation runs when the object is created (``__post_init__``), so a malformed
  command cannot exist anywhere in the program.
* The objects are frozen (read-only), so they can be shared between threads.

This module is pure Python. It knows nothing about Qt, the microphone, Windows or
how a command would be executed. Nothing in it runs anything.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from types import MappingProxyType


class InvalidCommandError(ValueError):
    """A command object was given values that break the model's rules."""


class IntentCategory(str, Enum):
    APPLICATION = "application"
    BROWSER = "browser"
    SYSTEM = "system"
    ASSISTANT = "assistant"
    NONE = "none"


class Intent(str, Enum):
    """Every action the assistant can understand. Nothing outside this list exists."""

    # Application management
    LAUNCH_APPLICATION = "LAUNCH_APPLICATION"
    CLOSE_APPLICATION = "CLOSE_APPLICATION"
    MINIMIZE_WINDOW = "MINIMIZE_WINDOW"
    MAXIMIZE_WINDOW = "MAXIMIZE_WINDOW"
    RESTORE_WINDOW = "RESTORE_WINDOW"
    SWITCH_APPLICATION = "SWITCH_APPLICATION"
    # Browser management
    OPEN_NEW_TAB = "OPEN_NEW_TAB"
    CLOSE_CURRENT_TAB = "CLOSE_CURRENT_TAB"
    SWITCH_NEXT_TAB = "SWITCH_NEXT_TAB"
    SWITCH_PREVIOUS_TAB = "SWITCH_PREVIOUS_TAB"
    MOVE_TAB_LEFT = "MOVE_TAB_LEFT"
    MOVE_TAB_RIGHT = "MOVE_TAB_RIGHT"
    WEB_SEARCH = "WEB_SEARCH"
    OPEN_WEBSITE = "OPEN_WEBSITE"
    # System interaction
    SHOW_DESKTOP = "SHOW_DESKTOP"
    VOLUME_UP = "VOLUME_UP"
    VOLUME_DOWN = "VOLUME_DOWN"
    MUTE_VOLUME = "MUTE_VOLUME"
    LOCK_SCREEN = "LOCK_SCREEN"
    # Assistant control
    STOP_LISTENING = "STOP_LISTENING"
    CANCEL_COMMAND = "CANCEL_COMMAND"
    REPEAT_LAST_RESPONSE = "REPEAT_LAST_RESPONSE"
    HELP = "HELP"
    SHOW_STATUS = "SHOW_STATUS"
    LIST_APPLICATIONS = "LIST_APPLICATIONS"
    # Nothing recognised
    UNKNOWN = "UNKNOWN"


class CommandStatus(str, Enum):
    READY = "READY"                                  # complete and valid
    NEEDS_CLARIFICATION = "NEEDS_CLARIFICATION"      # something is missing or ambiguous
    REQUIRES_CONFIRMATION = "REQUIRES_CONFIRMATION"  # complete, but sensitive: must be confirmed
    UNSUPPORTED = "UNSUPPORTED"                      # not a command the assistant knows
    REJECTED = "REJECTED"                            # refused (unverified speaker, wrong state, bad input)


class TargetKind(str, Enum):
    APPLICATION = "application"      # a registered application, e.g. google_chrome
    ACTIVE_WINDOW = "active_window"  # whatever window is in front (found out only when executing)
    BROWSER = "browser"              # the browser window in front
    SEARCH_QUERY = "search_query"    # a web search
    WEBSITE = "website"              # a website (domain name)
    SYSTEM = "system"                # Windows itself (desktop, volume, lock screen)
    ASSISTANT = "assistant"          # the assistant itself (help, status, stop listening)


class Direction(str, Enum):
    LEFT = "LEFT"
    RIGHT = "RIGHT"
    NEXT = "NEXT"
    PREVIOUS = "PREVIOUS"


# Slot names: the pieces of information an intent can need.
SLOT_APP = "app"
SLOT_QUERY = "query"
SLOT_WEBSITE = "website"
SLOTS = frozenset({SLOT_APP, SLOT_QUERY, SLOT_WEBSITE})

# The only parameter names a command may carry. Values are always short plain text.
PARAMETER_NAMES = frozenset({"query", "url", "direction"})
MAX_PARAMETER_CHARS = 200

_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_URL_PATTERN = re.compile(r"^https://[a-z0-9.-]{1,253}$")


def _plain_text(value: str, limit: int, what: str) -> str:
    if not isinstance(value, str):
        raise InvalidCommandError(f"{what} must be text")
    if len(value) > limit:
        raise InvalidCommandError(f"{what} is longer than {limit} characters")
    if any(not ch.isprintable() for ch in value):
        raise InvalidCommandError(f"{what} contains control characters")
    return value


@dataclass(frozen=True)
class Target:
    """What a command acts on. ``id`` is a registry id (never a path or a program name)."""

    kind: TargetKind
    id: str = ""
    name: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.kind, TargetKind):
            raise InvalidCommandError("target kind must be a TargetKind")
        if self.id and not _ID_PATTERN.match(self.id):
            raise InvalidCommandError(f"target id {self.id!r} is not a registry id")
        if self.kind is TargetKind.APPLICATION and not self.id:
            raise InvalidCommandError("an application target needs its registry id")
        _plain_text(self.name, 80, "target name")


@dataclass(frozen=True)
class StructuredCommand:
    """One understood (or not understood) instruction. Never executed in Phase 4."""

    intent: Intent
    status: CommandStatus
    target: Target | None = None
    parameters: Mapping[str, str] = field(default_factory=dict)
    confidence: float = 0.0
    source: str = "voice"
    requires_confirmation: bool = False
    missing: tuple[str, ...] = ()            # slots still needed, e.g. ("app",)
    alternatives: tuple[Target, ...] = ()    # possible meanings when ambiguous
    speaker: str = ""                        # the verified speaker's name, if any
    command_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if not isinstance(self.intent, Intent):
            raise InvalidCommandError("intent must be an Intent")
        if not isinstance(self.status, CommandStatus):
            raise InvalidCommandError("status must be a CommandStatus")
        if self.target is not None and not isinstance(self.target, Target):
            raise InvalidCommandError("target must be a Target")
        if not isinstance(self.confidence, int | float) or not 0.0 <= self.confidence <= 1.0:
            raise InvalidCommandError("confidence must be between 0 and 1")
        if not self.command_id:
            raise InvalidCommandError("command_id must not be empty")
        _plain_text(self.source, 40, "source")
        _plain_text(self.speaker, 40, "speaker")
        if not all(slot in SLOTS for slot in self.missing):
            raise InvalidCommandError(f"unknown missing slot in {self.missing}")
        if not all(isinstance(t, Target) for t in self.alternatives):
            raise InvalidCommandError("alternatives must be Targets")

        # Parameters: known names only, short plain text, stored read-only.
        params = dict(self.parameters)
        for name, value in params.items():
            if name not in PARAMETER_NAMES:
                raise InvalidCommandError(f"unknown parameter {name!r}")
            _plain_text(value, MAX_PARAMETER_CHARS, f"parameter {name!r}")
            if not value.strip():
                raise InvalidCommandError(f"parameter {name!r} is empty")
        if "direction" in params and params["direction"] not in Direction.__members__:
            raise InvalidCommandError("direction must be LEFT, RIGHT, NEXT or PREVIOUS")
        if "url" in params and not _URL_PATTERN.match(params["url"]):
            raise InvalidCommandError("url must be https:// followed by a domain name")
        object.__setattr__(self, "parameters", MappingProxyType(params))

        # The status must agree with the rest of the command.
        status = self.status
        if status in (CommandStatus.READY, CommandStatus.REQUIRES_CONFIRMATION):
            if self.intent is Intent.UNKNOWN:
                raise InvalidCommandError(f"an UNKNOWN intent cannot be {status.value}")
            if self.missing or self.alternatives:
                raise InvalidCommandError(f"a {status.value} command cannot have missing or ambiguous parts")
            if self.target is None:
                raise InvalidCommandError(f"a {status.value} command needs a target")
        if status is CommandStatus.READY and self.requires_confirmation:
            raise InvalidCommandError("a command that requires confirmation is not READY")
        if status is CommandStatus.REQUIRES_CONFIRMATION and not self.requires_confirmation:
            raise InvalidCommandError("REQUIRES_CONFIRMATION needs requires_confirmation=True")
        if status is CommandStatus.NEEDS_CLARIFICATION and not (self.missing or self.alternatives):
            raise InvalidCommandError("NEEDS_CLARIFICATION must say what is missing or ambiguous")

    @property
    def is_complete(self) -> bool:
        """True for READY and REQUIRES_CONFIRMATION: the meaning is fully understood."""
        return self.status in (CommandStatus.READY, CommandStatus.REQUIRES_CONFIRMATION)
