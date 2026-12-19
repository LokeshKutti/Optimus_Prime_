"""Integration tests: real components wired together by bootstrap, UI offscreen."""

from pathlib import Path

import pytest

from app.bootstrap import build_container
from app.domain.models.app_state import AppState
from tests.voice_fakes import FakeAudioBackend

pytestmark = pytest.mark.integration


def test_container_runs_activation_and_writes_audit_log(project_root: Path) -> None:
    # Developer "simulated" mode: the SIMULATION panel may decide verification.
    container = build_container(project_root, environ={"OPTIMUS_SPEAKER_VERIFICATION_MODE": "simulated"},
                                configure_logs=False, audio_backend=FakeAudioBackend())
    container.start()
    assert container.simulator is not None
    sim = container.simulator

    sim.wake_phrase()
    sim.activation_phrase()
    sim.speaker_verification(True)
    assert container.state_manager.state is AppState.ACTIVE
    container.activation_service.request_emergency_stop(source="test")
    container.shutdown()

    actions = [e.details for e in reversed(container.audit_repository.recent()) if e.category == "state"]
    assert actions[0].startswith("INITIALIZING -> STANDBY")
    assert any(d.startswith("ACTIVE -> SUSPENDED") for d in actions)
    assert actions[-1].startswith("SUSPENDED -> SHUTDOWN")
    assert container.database.path == project_root / "data" / "optimus.db"


def test_simulation_can_be_disabled(project_root: Path) -> None:
    container = build_container(project_root, environ={"OPTIMUS_SIMULATION_ENABLED": "false"},
                                configure_logs=False, audio_backend=FakeAudioBackend())
    assert container.simulator is None


def test_simulation_panel_cannot_authenticate_with_real_verification(project_root: Path) -> None:
    container = build_container(project_root, environ={}, configure_logs=False, audio_backend=FakeAudioBackend())
    container.start()
    try:
        sim = container.simulator
        assert sim is not None
        sim.wake_phrase()
        sim.activation_phrase()
        sim.speaker_verification(True)            # ignored: real verification is enabled
        assert container.state_manager.state is not AppState.ACTIVE
    finally:
        container.shutdown()


def test_main_window_reflects_state_changes(project_root: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication([])
    container = build_container(project_root, environ={}, configure_logs=False, audio_backend=FakeAudioBackend())
    bridge = QtEventBridge(container.event_bus)
    window = MainWindow(container.settings, container.state_manager, container.activation_service,
                        bridge, container.simulator)
    container.start()
    qt_app.processEvents()

    assert "STANDBY" in window.state_indicator.text
    assert window.sim_wake_button.isEnabled()
    assert not window.sleep_button.isEnabled()
    assert "voice unavailable" in window.mic_indicator.text  # honest status: no model installed
    assert "not found" in window.engine_indicator.text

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


def test_voice_pipeline_reveals_window_verifies_and_shows_transcripts(tmp_path: Path) -> None:
    """Whole app wired by bootstrap with fake microphone + fake models, UI offscreen."""
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.main_window import MainWindow
    from tests.voice_fakes import ACTIVATION_MARKER, WAKE_MARKER
    from tests.voice_fakes import wait_until as _wait
    from tests.voice_rig import make_rig

    qt_app = QApplication.instance() or QApplication([])

    def wait_until(predicate) -> bool:  # keep Qt processing queued signals while waiting
        return _wait(lambda: (qt_app.processEvents(), predicate())[1], timeout=5.0)

    rigs = make_rig(tmp_path)
    rig = next(rigs)
    container, backend = rig.container, rig.backend
    bridge = QtEventBridge(container.event_bus)
    window = MainWindow(container.settings, container.state_manager, container.activation_service,
                        bridge, container.simulator, microphone=container.voice,
                        enrollment=container.speaker_enrollment)
    container.speaker_enrollment.publish_profile_status()
    try:
        assert not window.isVisible()                         # started quietly
        assert wait_until(lambda: backend.open_streams == 1)  # listening in STANDBY
        assert wait_until(lambda: "enrolled" in window.profile_indicator.text)
        assert "Waiting for OPTIMUS PRIME" in window.hint_label.text()

        rig.say(WAKE_MARKER)
        assert wait_until(lambda: window.isVisible())         # interface appears
        assert "INTERFACE_READY" in window.state_indicator.text
        assert "OPTIMUS PRIME" in window.last_phrase_indicator.text

        rig.say(ACTIVATION_MARKER)
        assert wait_until(lambda: "AUTHENTICATING" in window.state_indicator.text)
        assert wait_until(lambda: "VERIFYING SPEAKER" in window.speaker_indicator.text)
        assert wait_until(lambda: "Say a short sentence" in window.hint_label.text())
        rig.speak()
        assert wait_until(lambda: "ACTIVE" in window.state_indicator.text)
        assert "IDENTITY VERIFIED" in window.speaker_indicator.text
        assert wait_until(lambda: "LISTENING" in window.listening_indicator.text)

        rig.speak()                                            # an instruction
        assert wait_until(lambda: window.transcript_list.count() == 1)
        assert "Recognized: Open Google Chrome." in window.transcript_list.item(0).text()
        assert "TRANSCRIPTION COMPLETE" in window.speech_status_label.text()

        details = [e.details for e in container.audit_repository.recent(100)]
        assert any("microphone CONNECTED" in d for d in details)
        assert any("verified=True" in d for d in details)
        assert not any("Google" in d for d in details)        # transcripts are never audited
    finally:
        bridge.close()
        rigs.close()                                           # container.shutdown()
        window.close()
    assert backend.open_streams == 0
