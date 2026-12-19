"""Centralized, thread-safe application state manager.

Rules
-----
* This is the ONLY object allowed to change the application state.
* Every request is validated against ``ALLOWED_TRANSITIONS`` (domain layer).
* After a successful change it publishes ``StateChanged`` on the event bus,
  which is how the UI, audit log and future modules learn about it.
"""

from __future__ import annotations

import logging
import threading

from app.core.errors import InvalidStateTransitionError
from app.core.event_bus import EventBus
from app.domain.events.system_events import StateChanged
from app.domain.models.app_state import OPERATIONAL_STATES, AppState, is_transition_allowed

logger = logging.getLogger(__name__)


class StateManager:
    """Owns the current ``AppState`` and enforces legal transitions."""

    def __init__(self, event_bus: EventBus, initial_state: AppState = AppState.INITIALIZING) -> None:
        self._bus = event_bus
        self._state = initial_state
        self._lock = threading.Lock()

    @property
    def state(self) -> AppState:
        """The current state (read-only from outside)."""
        with self._lock:
            return self._state

    @property
    def is_operational(self) -> bool:
        """True when commands, gestures and automation may run."""
        return self.state in OPERATIONAL_STATES

    def can_transition_to(self, target: AppState) -> bool:
        """Check a transition without performing it (useful for enabling UI buttons)."""
        return is_transition_allowed(self.state, target)

    def transition_to(self, target: AppState, *, reason: str, source: str) -> StateChanged:
        """Move to ``target`` or raise ``InvalidStateTransitionError``.

        ``reason`` and ``source`` are required keyword arguments so every state
        change in the audit log explains *why* and *who* asked for it.
        """
        # Check and change under one lock so two threads cannot both pass the
        # check and then both change the state.
        with self._lock:
            previous = self._state
            if not is_transition_allowed(previous, target):
                logger.warning(
                    "Rejected transition %s -> %s (source=%s, reason=%s)",
                    previous.value, target.value, source, reason,
                )
                raise InvalidStateTransitionError(previous.value, target.value)
            self._state = target

        event = StateChanged(source=source, previous=previous, current=target, reason=reason)
        logger.info("State %s -> %s (%s)", previous.value, target.value, reason)
        # Publish outside the lock: subscribers may read ``state`` without deadlocking.
        self._bus.publish(event)
        return event
