"""Integration tests: real components wired together by bootstrap, UI offscreen."""

from pathlib import Path

import pytest

from app.bootstrap import build_container
from app.domain.models.app_state import AppState

pytestmark = pytest.mark.integration


def test_container_runs_activation_and_writes_audit_log(project_root: Path) -> None:
    container = build_container(project_root, environ={}, configure_logs=False)
    container.start()
    assert container.simulator is not None
    sim = container.simulator

    sim.wake_phrase()
    sim.activation_phrase()
    sim.speaker_verification(True)
    assert container.state_manager.state is AppState.ACTIVE
    container.activation_service.request_emergency_stop(source="test")
    container.shutdown()

    actions = [e.details for e in reversed(container.audit_repository.recent())]
    assert actions[0].startswith("INITIALIZING -> STANDBY")
    assert any(d.startswith("ACTIVE -> SUSPENDED") for d in actions)
    assert actions[-1].startswith("SUSPENDED -> SHUTDOWN")
    assert container.database.path == project_root / "data" / "optimus.db"


def test_simulation_can_be_disabled(project_root: Path) -> None:
    container = build_container(project_root, environ={"OPTIMUS_SIMULATION_ENABLED": "false"}, configure_logs=False)
    assert container.simulator is None


def test_main_window_reflects_state_changes(project_root: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication([])
    container = build_container(project_root, environ={}, configure_logs=False)
    bridge = QtEventBridge(container.event_bus)
    window = MainWindow(container.settings, container.state_manager, container.activation_service,
                        bridge, container.simulator)
    container.start()
    qt_app.processEvents()

    assert "STANDBY" in window.state_indicator.text
    assert window.sim_wake_button.isEnabled()
    assert not window.sleep_button.isEnabled()
    assert "Phase 2" in window.mic_indicator.text  # honest "not implemented" status

    window.sim_wake_button.click()
    qt_app.processEvents()
    assert "INTERFACE_READY" in window.state_indicator.text
    assert window.sim_activation_button.isEnabled()

    window.emergency_button.click()
    qt_app.processEvents()
    assert container.state_manager.state is AppState.SUSPENDED
    assert window.resume_button.isEnabled()
    assert window.event_log.count() >= 3

    bridge.close()
    container.shutdown()
    window.close()
