"""Short conversation memory for follow-up instructions.

What it remembers, and only for ``expiry_seconds`` (default 30 s) after the last
command:
* the last application named ("Open Chrome" -> "Close it" means Chrome);
* the open question, if the last command needed an answer ("Which application?");
* the last reply (for "Repeat that").

What it does NOT do:
* keep a history of what was said (only the latest items, in memory);
* assume an application is really open or in front ("Open Chrome" may have failed);
* let old context override a new, complete instruction (the interpreter only uses
  it for pointer words like "it" and for answers).

It is cleared when the assistant leaves ACTIVE, on an emergency stop, and at shutdown.
Thread-safe: the router uses it from the speech thread and the state-change handlers.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from app.domain.models.command import CommandStatus, Target, TargetKind

if TYPE_CHECKING:
    from app.application.command_understanding.interpreter import Interpretation


class ConversationContext:
    def __init__(self, expiry_seconds: float = 30.0, *, clock: Callable[[], float] = time.monotonic) -> None:
        if expiry_seconds <= 0:
            raise ValueError("expiry_seconds must be > 0")
        self._expiry = expiry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._last_application: Target | None = None
        self._pending: Interpretation | None = None
        self._last_response = ""
        self._updated_at = 0.0

    # ----------------------------------------------------------- reading

    def last_application(self) -> Target | None:
        with self._lock:
            self._expire()
            return self._last_application

    def pending(self) -> Interpretation | None:
        with self._lock:
            self._expire()
            return self._pending

    def last_response(self) -> str:
        with self._lock:
            self._expire()
            return self._last_response

    @property
    def is_empty(self) -> bool:
        with self._lock:
            self._expire()
            return self._last_application is None and self._pending is None and not self._last_response

    # ----------------------------------------------------------- writing

    def remember(self, interpretation: Interpretation, response: str) -> None:
        """Called after every understood sentence: keeps what follow-ups may need."""
        command = interpretation.command
        with self._lock:
            self._expire()
            if command.is_complete and command.target is not None \
                    and command.target.kind is TargetKind.APPLICATION:
                self._last_application = command.target
            self._pending = interpretation if command.status is CommandStatus.NEEDS_CLARIFICATION else None
            if response:
                self._last_response = response
            self._updated_at = self._clock()

    def clear_pending(self) -> bool:
        """Drop the open question. Returns True if there was one."""
        with self._lock:
            self._expire()
            had = self._pending is not None
            self._pending = None
            return had

    def clear(self) -> None:
        with self._lock:
            self._last_application = None
            self._pending = None
            self._last_response = ""
            self._updated_at = 0.0

    def _expire(self) -> None:  # caller holds the lock
        if self._updated_at and self._clock() - self._updated_at > self._expiry:
            self._last_application = None
            self._pending = None
            self._last_response = ""
            self._updated_at = 0.0
