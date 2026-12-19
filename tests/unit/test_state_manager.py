"""Tests for the centralized state manager."""

import pytest

from app.core.errors import InvalidStateTransitionError
from app.core.state_manager import StateManager
from app.domain.events.base import Event
from app.domain.events.system_events import StateChanged
from app.domain.models.app_state import AppState


def test_starts_in_initializing(state_manager: StateManager) -> None:
    assert state_manager.state is AppState.INITIALIZING


def test_valid_transition_changes_state_and_publishes_event(
    state_manager: StateManager, recorded_events: list[Event]
) -> None:
    state_manager.transition_to(AppState.STANDBY, reason="ready", source="test")

    assert state_manager.state is AppState.STANDBY
    assert len(recorded_events) == 1
    event = recorded_events[0]
    assert isinstance(event, StateChanged)
    assert (event.previous, event.current, event.reason, event.source) == (
        AppState.INITIALIZING, AppState.STANDBY, "ready", "test",
    )


def test_invalid_transition_raises_and_keeps_state(
    state_manager: StateManager, recorded_events: list[Event]
) -> None:
    with pytest.raises(InvalidStateTransitionError):
        state_manager.transition_to(AppState.ACTIVE, reason="skip ahead", source="test")
    assert state_manager.state is AppState.INITIALIZING
    assert recorded_events == []


def test_is_operational_only_when_active_or_executing(state_manager: StateManager) -> None:
    for target in (AppState.STANDBY, AppState.INTERFACE_READY, AppState.AUTHENTICATING):
        state_manager.transition_to(target, reason="", source="test")
        assert not state_manager.is_operational
    state_manager.transition_to(AppState.ACTIVE, reason="", source="test")
    assert state_manager.is_operational


def test_subscriber_can_read_new_state_during_notification(state_manager: StateManager, event_bus) -> None:
    seen: list[AppState] = []
    event_bus.subscribe(StateChanged, lambda e: seen.append(state_manager.state))
    state_manager.transition_to(AppState.STANDBY, reason="", source="test")
    assert seen == [AppState.STANDBY]
