"""Tests for the pure transition rules (domain layer)."""

import pytest

from app.domain.models.app_state import ALLOWED_TRANSITIONS, AppState, is_transition_allowed


def test_every_state_has_a_rule() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(AppState)


def test_happy_path_activation_sequence_is_allowed() -> None:
    path = [
        AppState.INITIALIZING, AppState.STANDBY, AppState.INTERFACE_READY,
        AppState.AUTHENTICATING, AppState.ACTIVE, AppState.EXECUTING, AppState.ACTIVE,
    ]
    for current, target in zip(path, path[1:]):
        assert is_transition_allowed(current, target), f"{current} -> {target}"


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (AppState.STANDBY, AppState.ACTIVE),            # cannot skip "ROLL ON!" + verification
        (AppState.INTERFACE_READY, AppState.ACTIVE),    # cannot skip verification
        (AppState.SUSPENDED, AppState.ACTIVE),          # emergency stop needs full re-activation
        (AppState.STANDBY, AppState.EXECUTING),
    ],
)
def test_security_relevant_shortcuts_are_forbidden(current: AppState, target: AppState) -> None:
    assert not is_transition_allowed(current, target)


def test_shutdown_is_terminal() -> None:
    assert ALLOWED_TRANSITIONS[AppState.SHUTDOWN] == frozenset()


def test_every_non_terminal_state_can_shut_down() -> None:
    for state in AppState:
        if state is not AppState.SHUTDOWN:
            assert is_transition_allowed(state, AppState.SHUTDOWN)
