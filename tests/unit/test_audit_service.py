"""Tests that important events reach the audit trail."""

import logging

import pytest

from app.application.services.audit_service import AuditService
from app.core.errors import DatabaseError
from app.core.event_bus import EventBus
from app.core.interfaces.audit import AuditEntry
from app.core.state_manager import StateManager
from app.domain.events.system_events import EmergencyStopRequested, WakePhraseDetected
from app.domain.models.app_state import AppState
from tests.conftest import InMemoryAuditRepository


def test_state_changes_and_security_events_are_audited(event_bus: EventBus, state_manager: StateManager) -> None:
    repo = InMemoryAuditRepository()
    AuditService(event_bus, repo).start()

    state_manager.transition_to(AppState.STANDBY, reason="boot", source="test")
    event_bus.publish(EmergencyStopRequested(source="ui"))
    event_bus.publish(WakePhraseDetected(source="test", confidence=1.0))  # not audited

    assert [(e.category, e.action) for e in repo.entries] == [
        ("state", "StateChanged"),
        ("security", "EmergencyStopRequested"),
    ]
    assert repo.entries[0].details == "INITIALIZING -> STANDBY: boot"


def test_repository_failure_is_logged_not_raised(event_bus: EventBus, caplog: pytest.LogCaptureFixture) -> None:
    class BrokenRepo(InMemoryAuditRepository):
        def record(self, entry: AuditEntry) -> None:
            raise DatabaseError("disk full")

    AuditService(event_bus, BrokenRepo()).start()
    with caplog.at_level(logging.ERROR):
        event_bus.publish(EmergencyStopRequested(source="ui"))
    assert "disk full" in caplog.text


def test_stop_unsubscribes(event_bus: EventBus) -> None:
    repo = InMemoryAuditRepository()
    service = AuditService(event_bus, repo)
    service.start()
    service.stop()
    event_bus.publish(EmergencyStopRequested(source="ui"))
    assert repo.entries == []
