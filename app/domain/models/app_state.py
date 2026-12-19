"""Application states and the rules for moving between them.

This module is the single source of truth for the assistant's lifecycle.
It is deliberately *pure data*: no threads, no I/O, no Qt. That makes the
rules trivial to test and impossible to bypass accidentally.

Lifecycle (happy path):

    INITIALIZING -> STANDBY --"OPTIMUS PRIME!"--> INTERFACE_READY
        --"ROLL ON!"--> AUTHENTICATING --speaker verified--> ACTIVE
        ACTIVE <-> EXECUTING (while a command runs)
        ACTIVE --"sleep"--> STANDBY
    Any running state --emergency stop--> SUSPENDED --resume--> STANDBY
    Any state --> SHUTDOWN (terminal)
"""

from __future__ import annotations

from enum import Enum


class AppState(str, Enum):
    """Every state the assistant can be in.

    Inheriting from ``str`` means ``AppState.ACTIVE == "ACTIVE"`` is True,
    which makes logging and database storage simple.
    """

    INITIALIZING = "INITIALIZING"      # bootstrap is wiring components
    STANDBY = "STANDBY"                # only the wake-word listener may run
    INTERFACE_READY = "INTERFACE_READY"  # UI open, waiting for "ROLL ON!"
    AUTHENTICATING = "AUTHENTICATING"  # verifying the enrolled speaker
    ACTIVE = "ACTIVE"                  # commands, gestures, automation allowed
    EXECUTING = "EXECUTING"            # a command is currently running
    SUSPENDED = "SUSPENDED"            # emergency stop: everything paused
    ERROR = "ERROR"                    # unrecoverable error in a component
    SHUTDOWN = "SHUTDOWN"              # terminal state, app is closing


# Which states may follow which. Anything not listed is forbidden.
# ``frozenset`` = immutable, so no module can modify the rules at runtime.
ALLOWED_TRANSITIONS: dict[AppState, frozenset[AppState]] = {
    AppState.INITIALIZING: frozenset(
        {AppState.STANDBY, AppState.ERROR, AppState.SHUTDOWN}
    ),
    AppState.STANDBY: frozenset(
        {AppState.INTERFACE_READY, AppState.SUSPENDED, AppState.ERROR, AppState.SHUTDOWN}
    ),
    AppState.INTERFACE_READY: frozenset(
        {
            AppState.AUTHENTICATING,  # "ROLL ON!" heard -> verify who said it
            AppState.STANDBY,         # timeout or cancel
            AppState.SUSPENDED,
            AppState.ERROR,
            AppState.SHUTDOWN,
        }
    ),
    AppState.AUTHENTICATING: frozenset(
        {
            AppState.ACTIVE,           # speaker verified
            AppState.INTERFACE_READY,  # verification failed, may retry
            AppState.STANDBY,          # too many failures
            AppState.SUSPENDED,
            AppState.ERROR,
            AppState.SHUTDOWN,
        }
    ),
    AppState.ACTIVE: frozenset(
        {
            AppState.EXECUTING,
            AppState.STANDBY,    # "sleep" command
            AppState.SUSPENDED,
            AppState.ERROR,
            AppState.SHUTDOWN,
        }
    ),
    AppState.EXECUTING: frozenset(
        {AppState.ACTIVE, AppState.SUSPENDED, AppState.ERROR, AppState.SHUTDOWN}
    ),
    # After an emergency stop the user must go through the full activation
    # sequence again (SUSPENDED -> STANDBY), never straight back to ACTIVE.
    AppState.SUSPENDED: frozenset(
        {AppState.STANDBY, AppState.ERROR, AppState.SHUTDOWN}
    ),
    AppState.ERROR: frozenset(
        {AppState.STANDBY, AppState.SUSPENDED, AppState.SHUTDOWN}
    ),
    AppState.SHUTDOWN: frozenset(),  # terminal: nothing follows
}

# States in which automation, camera streaming and command execution are allowed.
OPERATIONAL_STATES: frozenset[AppState] = frozenset({AppState.ACTIVE, AppState.EXECUTING})


def is_transition_allowed(current: AppState, target: AppState) -> bool:
    """Return True if moving from ``current`` to ``target`` is a legal transition."""
    return target in ALLOWED_TRANSITIONS[current]
