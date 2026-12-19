"""Phase 2 additions to existing services: event ordering, ERROR handling, verification hook."""

from __future__ import annotations

import pytest

from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.core.errors import InvalidStateTransitionError
from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.base import Event
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    AssistantActivated,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    StateChanged,
    WakePhraseDetected,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import PhraseId, phrases_for_state
from tests.conftest import FakeScheduler


@pytest.fixture
def service(state_manager: StateManager, event_bus: EventBus, fake_scheduler: FakeScheduler) -> ActivationService:
    svc = ActivationService(state_manager, event_bus, ActivationPolicy(), scheduler=fake_scheduler)
    svc.start()
    return svc


def test_nested_events_are_delivered_in_publish_order(event_bus: EventBus, state_manager: StateManager) -> None:
    """The bug this guards against: a handler causing a second transition made late
    subscribers see '-> ACTIVE' before '-> AUTHENTICATING'."""
    early: list[AppState] = []
    late: list[AppState] = []
    event_bus.subscribe(StateChanged, lambda e: early.append(e.current))

    def chain(e: StateChanged) -> None:
        if e.current is AppState.STANDBY:
            state_manager.transition_to(AppState.INTERFACE_READY, reason="", source="test")

    event_bus.subscribe(StateChanged, chain)
    event_bus.subscribe(StateChanged, lambda e: late.append(e.current))
    state_manager.transition_to(AppState.STANDBY, reason="", source="test")
    assert early == late == [AppState.STANDBY, AppState.INTERFACE_READY]


def test_listening_plan_matches_the_activation_design() -> None:
    assert phrases_for_state(AppState.STANDBY) == {PhraseId.WAKE}
    assert phrases_for_state(AppState.INTERFACE_READY) == {PhraseId.ACTIVATION}
    for state in AppState:
        if state not in (AppState.STANDBY, AppState.INTERFACE_READY):
            assert phrases_for_state(state) == frozenset(), state  # microphone closed


def test_simulated_verification_is_ignored_unless_simulated_mode(
        recorded_events: list[Event], state_manager: StateManager, event_bus: EventBus,
        fake_scheduler: FakeScheduler) -> None:
    """Phase 3: no button may authenticate anyone while real verification is enabled."""
    real = ActivationService(state_manager, event_bus, ActivationPolicy(), scheduler=fake_scheduler)
    real.start()
    event_bus.publish(WakePhraseDetected(source="simulation", confidence=1.0))
    event_bus.publish(ActivationPhraseDetected(source="simulation", confidence=1.0))
    event_bus.publish(SpeakerVerificationCompleted(source="simulation", verified=True, score=0.95))
    assert state_manager.state is AppState.AUTHENTICATING          # still waiting for a REAL check
    assert not any(isinstance(e, AssistantActivated) for e in recorded_events)


def test_simulated_mode_lets_the_simulation_panel_decide(
        state_manager: StateManager, event_bus: EventBus, fake_scheduler: FakeScheduler) -> None:
    dev = ActivationService(state_manager, event_bus, ActivationPolicy(allow_simulated_verification=True),
                            scheduler=fake_scheduler)
    dev.start()
    event_bus.publish(WakePhraseDetected(source="simulation", confidence=1.0))
    event_bus.publish(ActivationPhraseDetected(source="simulation", confidence=1.0))
    event_bus.publish(SpeakerVerificationCompleted(source="simulation", verified=True, score=0.95))
    assert state_manager.state is AppState.ACTIVE


def test_unrecoverable_error_enters_error_state(service: ActivationService, state_manager: StateManager,
                                                event_bus: EventBus) -> None:
    event_bus.publish(ErrorOccurred(source="voice", message="mic driver crashed", recoverable=True))
    assert state_manager.state is AppState.STANDBY       # recoverable: just reported
    event_bus.publish(ErrorOccurred(source="voice", message="model crashed", recoverable=False))
    assert state_manager.state is AppState.ERROR
    service.resume()
    assert state_manager.state is AppState.STANDBY


@pytest.mark.parametrize(
    ("path", "target"),
    [
        ([], AppState.ACTIVE),                                   # STANDBY -> ACTIVE
        ([AppState.INTERFACE_READY], AppState.ACTIVE),           # skip AUTHENTICATING
        ([AppState.INTERFACE_READY], AppState.EXECUTING),
    ],
)
def test_invalid_activation_shortcuts_raise(service: ActivationService, state_manager: StateManager,
                                            path: list[AppState], target: AppState) -> None:
    for state in path:
        state_manager.transition_to(state, reason="", source="test")
    with pytest.raises(InvalidStateTransitionError):
        state_manager.transition_to(target, reason="shortcut", source="test")
