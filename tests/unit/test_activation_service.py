"""Tests for the activation workflow (application layer), using fakes only."""

import pytest

from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.core.errors import InvalidStateTransitionError
from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    SpeakerVerificationCompleted,
    WakePhraseDetected,
)
from app.domain.models.app_state import AppState
from tests.conftest import FakeScheduler


@pytest.fixture
def service(state_manager: StateManager, event_bus: EventBus, fake_scheduler: FakeScheduler) -> ActivationService:
    svc = ActivationService(
        state_manager, event_bus,
        ActivationPolicy(interface_ready_timeout_seconds=30, max_authentication_attempts=2),
        scheduler=fake_scheduler,
    )
    svc.start()
    return svc


def wake(bus: EventBus) -> None:
    bus.publish(WakePhraseDetected(source="test", confidence=0.9))


def roll_on(bus: EventBus) -> None:
    bus.publish(ActivationPhraseDetected(source="test", confidence=0.9))


def verify(bus: EventBus, ok: bool) -> None:
    bus.publish(SpeakerVerificationCompleted(source="test", verified=ok, score=0.9 if ok else 0.1))


def test_start_enters_standby(service: ActivationService, state_manager: StateManager) -> None:
    assert state_manager.state is AppState.STANDBY


def test_full_activation_sequence(service: ActivationService, state_manager: StateManager, event_bus: EventBus) -> None:
    wake(event_bus)
    assert state_manager.state is AppState.INTERFACE_READY
    roll_on(event_bus)
    assert state_manager.state is AppState.AUTHENTICATING
    verify(event_bus, ok=True)
    assert state_manager.state is AppState.ACTIVE


def test_activation_phrase_in_standby_is_ignored(
    service: ActivationService, state_manager: StateManager, event_bus: EventBus
) -> None:
    roll_on(event_bus)  # "ROLL ON!" without "OPTIMUS PRIME!" first
    assert state_manager.state is AppState.STANDBY


def test_failed_verification_allows_retry_then_returns_to_standby(
    service: ActivationService, state_manager: StateManager, event_bus: EventBus
) -> None:
    wake(event_bus)
    roll_on(event_bus)
    verify(event_bus, ok=False)
    assert state_manager.state is AppState.INTERFACE_READY  # attempt 1/2
    roll_on(event_bus)
    verify(event_bus, ok=False)
    assert state_manager.state is AppState.STANDBY  # attempt 2/2 -> locked out


def test_timeout_returns_to_standby(
    service: ActivationService, state_manager: StateManager, event_bus: EventBus, fake_scheduler: FakeScheduler
) -> None:
    wake(event_bus)
    assert fake_scheduler.timers[-1].seconds == 30
    fake_scheduler.fire_latest()
    assert state_manager.state is AppState.STANDBY


def test_activation_phrase_cancels_timeout(
    service: ActivationService, event_bus: EventBus, fake_scheduler: FakeScheduler
) -> None:
    wake(event_bus)
    roll_on(event_bus)
    assert fake_scheduler.timers[-1].cancelled


def test_emergency_stop_suspends_and_requires_full_reactivation(
    service: ActivationService, state_manager: StateManager, event_bus: EventBus
) -> None:
    wake(event_bus)
    roll_on(event_bus)
    verify(event_bus, ok=True)
    service.request_emergency_stop(source="test")
    assert state_manager.state is AppState.SUSPENDED

    wake(event_bus)  # ignored while suspended
    assert state_manager.state is AppState.SUSPENDED
    service.resume()
    assert state_manager.state is AppState.STANDBY


def test_sleep_only_allowed_when_active(service: ActivationService, state_manager: StateManager) -> None:
    with pytest.raises(InvalidStateTransitionError):
        service.sleep()  # STANDBY -> STANDBY is not a transition


def test_shutdown_is_idempotent(service: ActivationService, state_manager: StateManager) -> None:
    service.shutdown()
    service.shutdown()
    assert state_manager.state is AppState.SHUTDOWN
