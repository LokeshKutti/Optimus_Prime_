"""Phase 2 additions to existing services: event ordering, ERROR handling, verification hook."""

from __future__ import annotations

import pytest

from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.application.services.speaker_verification_service import (
    BypassSpeakerVerifier,
    SpeakerVerificationService,
)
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


def test_bypass_verification_activates_and_is_marked(recorded_events: list[Event], service: ActivationService,
                                                    state_manager: StateManager, event_bus: EventBus) -> None:
    # recorded_events is listed FIRST so it subscribes before the service enters STANDBY
    SpeakerVerificationService(event_bus, BypassSpeakerVerifier()).start()
    event_bus.publish(WakePhraseDetected(source="test", confidence=0.9))
    event_bus.publish(ActivationPhraseDetected(source="test", confidence=0.9))
    assert state_manager.state is AppState.ACTIVE
    result = next(e for e in recorded_events if isinstance(e, SpeakerVerificationCompleted))
    assert result.bypassed and result.source == "speaker-verification:bypass"
    changes = [e for e in recorded_events if isinstance(e, StateChanged)]
    assert "BYPASSED" in changes[-1].reason
    assert [e.current for e in changes] == [
        AppState.STANDBY, AppState.INTERFACE_READY, AppState.AUTHENTICATING, AppState.ACTIVE]
    assert sum(isinstance(e, AssistantActivated) for e in recorded_events) == 1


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
