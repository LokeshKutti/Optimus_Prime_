"""The multi-stage activation workflow.

    STANDBY --WakePhraseDetected--> INTERFACE_READY
    INTERFACE_READY --ActivationPhraseDetected--> AUTHENTICATING
    AUTHENTICATING --SpeakerVerificationCompleted(verified)--> ACTIVE
    AUTHENTICATING --(not verified, attempts left)--> INTERFACE_READY
    AUTHENTICATING --(not verified, no attempts left)--> STANDBY
    INTERFACE_READY --timeout--> STANDBY
    any running state --EmergencyStopRequested--> SUSPENDED
    any state --ErrorOccurred(recoverable=False)--> ERROR

The service does not care WHO publishes those events: the voice module, the
speaker-verification service, or the SIMULATION panel in development.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    AssistantActivated,
    EmergencyStopRequested,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    WakePhraseDetected,
)
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)

SOURCE = "activation"
SIMULATION_SOURCE = "simulation"


@dataclass(frozen=True)
class ActivationPolicy:
    """The tunable numbers of the workflow.

    Defined here (not imported from infrastructure settings) so the application
    layer never depends on how configuration is loaded. bootstrap.py builds
    this from ``Settings``.
    """

    interface_ready_timeout_seconds: float = 30.0
    max_authentication_attempts: int = 3
    # Only in the developer "simulated" verification mode may the SIMULATION
    # panel decide verification. Otherwise its results are ignored, so a button
    # can never authenticate anyone.
    allow_simulated_verification: bool = False


class Cancellable(Protocol):
    def cancel(self) -> None: ...


# A function that runs ``callback`` after ``seconds`` and returns a handle to cancel it.
# Injected so tests can control time instead of really waiting.
Scheduler = Callable[[float, Callable[[], None]], Cancellable]


def thread_timer_scheduler(seconds: float, callback: Callable[[], None]) -> Cancellable:
    timer = threading.Timer(seconds, callback)
    timer.daemon = True  # never keep the process alive just for a timer
    timer.start()
    return timer


class ActivationService:
    """Coordinates the activation sequence, sleep, emergency stop and shutdown."""

    def __init__(
        self,
        state_manager: StateManager,
        event_bus: EventBus,
        policy: ActivationPolicy,
        scheduler: Scheduler = thread_timer_scheduler,
    ) -> None:
        self._state = state_manager
        self._bus = event_bus
        self._policy = policy
        self._schedule = scheduler
        self._failed_attempts = 0
        self._timeout: Cancellable | None = None
        self._lock = threading.Lock()
        self._unsubscribers: list[Callable[[], None]] = []

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        """Subscribe to events and enter STANDBY. Called once by bootstrap."""
        self._unsubscribers = [
            self._bus.subscribe(WakePhraseDetected, self._on_wake_phrase),
            self._bus.subscribe(ActivationPhraseDetected, self._on_activation_phrase),
            self._bus.subscribe(SpeakerVerificationCompleted, self._on_verification),
            self._bus.subscribe(EmergencyStopRequested, self._on_emergency_stop),
            self._bus.subscribe(ErrorOccurred, self._on_error),
        ]
        self._state.transition_to(AppState.STANDBY, reason="Initialization complete", source=SOURCE)

    def shutdown(self) -> None:
        """Enter the terminal SHUTDOWN state and stop listening to events."""
        self._cancel_timeout()
        if self._state.state is not AppState.SHUTDOWN:
            self._state.transition_to(AppState.SHUTDOWN, reason="Application closing", source=SOURCE)
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()

    # ------------------------------------------------------ user commands

    def request_emergency_stop(self, source: str) -> None:
        """Publish an emergency stop so EVERY module (not just this one) can react."""
        self._bus.publish(EmergencyStopRequested(source=source))

    def resume(self) -> None:
        """Leave SUSPENDED or ERROR. The user must say the full activation sequence again."""
        self._state.transition_to(AppState.STANDBY, reason="User resumed", source=SOURCE)

    def sleep(self) -> None:
        """'Sleep' command: return from ACTIVE to STANDBY."""
        self._state.transition_to(AppState.STANDBY, reason="Sleep requested", source=SOURCE)

    # ------------------------------------------------------ event handlers

    def _on_wake_phrase(self, event: WakePhraseDetected) -> None:
        if self._state.state is not AppState.STANDBY:
            # Expected and harmless (e.g. saying the wake phrase while already active).
            logger.info("Wake phrase ignored in state %s", self._state.state.value)
            return
        with self._lock:
            self._failed_attempts = 0
        self._state.transition_to(
            AppState.INTERFACE_READY,
            reason=f"Wake phrase detected (confidence {event.confidence:.2f})",
            source=event.source,
        )
        self._start_timeout()

    def _on_activation_phrase(self, event: ActivationPhraseDetected) -> None:
        if self._state.state is not AppState.INTERFACE_READY:
            logger.info("Activation phrase ignored in state %s", self._state.state.value)
            return
        self._cancel_timeout()
        self._state.transition_to(
            AppState.AUTHENTICATING,
            reason=f"Activation phrase detected (confidence {event.confidence:.2f})",
            source=event.source,
        )

    def _on_verification(self, event: SpeakerVerificationCompleted) -> None:
        if self._state.state is not AppState.AUTHENTICATING:
            logger.warning("Verification result ignored in state %s", self._state.state.value)
            return
        if event.source == SIMULATION_SOURCE and not self._policy.allow_simulated_verification:
            logger.warning("Simulated verification result ignored: real speaker verification is enabled")
            return
        if event.verified:
            with self._lock:
                self._failed_attempts = 0
            self._state.transition_to(
                AppState.ACTIVE, reason=f"Speaker verified (score {event.score:.2f})", source=event.source)
            self._bus.publish(AssistantActivated(source=SOURCE))
            return

        with self._lock:
            self._failed_attempts += 1
            attempts = self._failed_attempts
        limit = self._policy.max_authentication_attempts
        why = f": {event.message}" if event.message else ""
        if attempts >= limit:
            self._state.transition_to(
                AppState.STANDBY,
                reason=f"Speaker verification failed {attempts}/{limit} times{why}",
                source=event.source,
            )
        else:
            self._state.transition_to(
                AppState.INTERFACE_READY,
                reason=f"Speaker not verified (attempt {attempts}/{limit}){why}",
                source=event.source,
            )
            self._start_timeout()

    def _on_emergency_stop(self, event: EmergencyStopRequested) -> None:
        self._cancel_timeout()
        if not self._state.can_transition_to(AppState.SUSPENDED):
            logger.info("Emergency stop: nothing to stop in state %s", self._state.state.value)
            return
        self._state.transition_to(AppState.SUSPENDED, reason=event.reason, source=event.source)

    def _on_error(self, event: ErrorOccurred) -> None:
        if event.recoverable:
            return
        self._cancel_timeout()
        if self._state.can_transition_to(AppState.ERROR):
            self._state.transition_to(AppState.ERROR, reason=event.message, source=event.source)
        else:
            logger.error("Unrecoverable error in state %s: %s", self._state.state.value, event.message)

    # ------------------------------------------------------ timeout

    def _start_timeout(self) -> None:
        self._cancel_timeout()
        seconds = float(self._policy.interface_ready_timeout_seconds)
        with self._lock:
            self._timeout = self._schedule(seconds, self._on_timeout)

    def _cancel_timeout(self) -> None:
        with self._lock:
            if self._timeout is not None:
                self._timeout.cancel()
                self._timeout = None

    def _on_timeout(self) -> None:
        with self._lock:
            self._timeout = None
        # Only act if we are STILL waiting; the user may have moved on meanwhile.
        if self._state.state is AppState.INTERFACE_READY:
            self._state.transition_to(
                AppState.STANDBY, reason="Timed out waiting for activation phrase", source=SOURCE
            )
