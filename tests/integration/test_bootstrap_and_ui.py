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
    assert [window.tabs.tabText(i) for i in range(window.tabs.count())] == ["Home", "Advanced"]
    assert window.tabs.currentIndex() == 0                   # opens on the simple Home tab
    # The window can be made small (the tabs scroll): it must fit a scaled laptop screen.
    assert window.minimumSizeHint().height() <= 480, window.minimumSizeHint()
    assert window.minimumSizeHint().width() <= 900, window.minimumSizeHint()
    screen = window.screen().availableGeometry()
    assert window.height() <= screen.height() and window.width() <= screen.width()
    assert window.sim_wake_button.isEnabled()
    assert not window.sleep_button.isEnabled() and window.sleep_button.isHidden()
    assert window.resume_button.isHidden()                   # only shown when it can be used
    assert "voice unavailable" in window.mic_indicator.text  # honest status: no model installed
    assert "not found" in window.engine_indicator.text

    window.sim_wake_button.click()
    qt_app.processEvents()
    assert "INTERFACE_READY" in window.state_indicator.text
    assert window.sim_activation_button.isEnabled()

    window.emergency_button.click()
    qt_app.processEvents()
    assert container.state_manager.state is AppState.SUSPENDED
    assert window.resume_button.isEnabled() and not window.resume_button.isHidden()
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
        assert wait_until(lambda: window.people_label.text() == "1 person enrolled")
        assert window.verified_label.text() == "Not verified yet"
        assert wait_until(lambda: window.home_mic_indicator.text.endswith("on"))
        assert "Say \u201cOPTIMUS PRIME, ROLL ON" in window.hint_label.text()

        rig.say(WAKE_MARKER)
        assert wait_until(lambda: window.isVisible())         # interface appears
        assert "INTERFACE_READY" in window.state_indicator.text
        assert "OPTIMUS PRIME" in window.last_phrase_indicator.text

        rig.say(ACTIVATION_MARKER)
        assert wait_until(lambda: "AUTHENTICATING" in window.state_indicator.text)
        assert wait_until(lambda: "VERIFYING SPEAKER" in window.speaker_indicator.text)
        # The wake-word engine gives no recording, so the phrase is asked for once more.
        assert wait_until(lambda: "roll on\u201d once more" in window.hint_label.text())
        rig.speak()
        assert wait_until(lambda: "ACTIVE" in window.state_indicator.text)
        assert "IDENTITY VERIFIED: Alex" in window.speaker_indicator.text
        assert wait_until(lambda: window.verified_label.text() == "✔ Verified: Alex")
        assert wait_until(lambda: not window.sleep_button.isHidden())
        assert wait_until(lambda: "LISTENING" in window.listening_indicator.text)

        rig.speak()                                            # an instruction
        assert wait_until(lambda: window.transcript_list.count() == 1)
        assert "Recognized (Alex): Open Google Chrome." in window.transcript_list.item(0).text()
        assert "TRANSCRIPTION COMPLETE" in window.speech_status_label.text()
        assert wait_until(lambda: "say another instruction" in window.feedback_label.text())

        details = [e.details for e in container.audit_repository.recent(100)]
        assert any("microphone CONNECTED" in d for d in details)
        assert any("verified=True" in d for d in details)
        assert not any("Google" in d for d in details)        # transcripts are never audited
    finally:
        bridge.close()
        rigs.close()                                           # container.shutdown()
        window.close()
    assert backend.open_streams == 0


def test_profiles_window_shows_people_and_only_allows_what_the_rules_allow(tmp_path: Path) -> None:
    """The small Voice profiles window: count, names, who is verified, permitted buttons."""
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.profiles_dialog import ProfilesDialog
    from tests.voice_fakes import MEMBER_VOICE
    from tests.voice_fakes import wait_until as _wait
    from tests.voice_rig import make_rig

    qt_app = QApplication.instance() or QApplication([])

    def wait_until(predicate) -> bool:  # keep Qt processing queued signals while waiting
        return _wait(lambda: (qt_app.processEvents(), predicate())[1], timeout=5.0)

    rigs = make_rig(tmp_path, wake_engine=False, with_member=True)
    rig = next(rigs)
    bridge = QtEventBridge(rig.container.event_bus)
    dialog = ProfilesDialog(enrollment=rig.container.speaker_enrollment, bridge=bridge,
                            activation_hint="Optimus Prime, roll on")
    try:
        assert dialog.count_label.text() == "2 people enrolled"
        rows = [dialog.profile_list.item(i).text() for i in range(dialog.profile_list.count())]
        assert "Alex" in rows[0] and "owner" in rows[0] and "Sam" in rows[1] and "member" in rows[1]
        assert "says \u201cOptimus Prime, roll on\u201d first" in dialog.verified_label.text()
        assert not dialog.add_button.isEnabled()              # nobody verified: nothing may change
        dialog.profile_list.setCurrentRow(1)
        assert not dialog.remove_button.isEnabled()

        rig.speak(MEMBER_VOICE, seconds=1.2, text="Optimus Prime, roll on.")   # Sam (member) activates
        assert wait_until(lambda: "Verified now: <b>Sam</b>" in dialog.verified_label.text())
        dialog.profile_list.setCurrentRow(1)
        assert dialog.reenroll_button.isEnabled()             # own profile
        assert not dialog.add_button.isEnabled() and not dialog.remove_button.isEnabled()

        rig.container.activation_service.sleep()
        rig.wait_state(AppState.STANDBY)                      # microphone back on the phrases
        rig.speak(text="Optimus Prime, roll on.")             # Alex (owner) activates
        assert wait_until(lambda: "Verified now: <b>Alex</b>" in dialog.verified_label.text())
        dialog.profile_list.setCurrentRow(1)
        assert dialog.add_button.isEnabled() and dialog.remove_button.isEnabled()
        dialog.profile_list.setCurrentRow(0)
        assert not dialog.remove_button.isEnabled()           # the owner is removed last
        assert dialog.add_button.text() == "Add person\u2026"
    finally:
        dialog.close()
        bridge.close()
        rigs.close()
