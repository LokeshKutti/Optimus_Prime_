"""The main OPTIMUS PRIME window.

Layout
------
    +--------------------------------------------------------------+
    | OPTIMUS PRIME                [STANDBY -> INTERFACE -> ACTIVE] |
    +---------------+------------------------------+---------------+
    | Status        |     assistant visualizer     | Settings      |
    |  state, mic,  |   announcement + hint text   | (read-only)   |
    |  wake engine, |------------------------------| Simulation    |
    |  voice prof., |  Recognized speech           | (dev only)    |
    |  speech, ...  |  (display only, never run)   |               |
    +---------------+------------------------------+---------------+
    | Event log       [Voice Settings] [Mic] [Sleep] [Resume] [Quit] [E-STOP]
    +--------------------------------------------------------------+

The window only *displays* state and *forwards* user clicks to application
services. It reacts to events through ``QtEventBridge`` (GUI-thread safe), so
audio processing on other threads never waits for painting or animations.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.application.services.activation_service import ActivationService
from app.application.services.speaker_enrollment_service import SpeakerEnrollmentService
from app.core.errors import OptimusError
from app.core.interfaces.voice_control import MicrophoneControl
from app.core.state_manager import StateManager
from app.domain.events.base import Event
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    StateChanged,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningModeChanged,
    MicrophoneStatusChanged,
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentStarted,
    SpeakerProfileStatusChanged,
    SpeakerVerificationStarted,
    SpeechActivityChanged,
    SpeechEngineStatusChanged,
    SpeechRecognitionFailed,
    SpeechRecognitionStarted,
    SpeechRecognized,
    VoiceEngineStatusChanged,
    VoicePrompt,
    WakeWordScoreUpdated,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import ListeningMode, MicrophoneStatus, PhraseId
from app.infrastructure.configuration.settings import WHISPER_MODELS, Settings
from app.integrations.simulated_voice import SimulatedVoiceInput
from app.ui.components import AssistantVisualizer, LevelMeter, StageTracker, StatusIndicator
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import INDICATOR_OFF, INDICATOR_ON, STATE_COLORS
from app.ui.windows.profiles_dialog import ProfilesDialog
from app.ui.windows.voice_settings_dialog import SaveSettings, VoiceSettingsDialog

logger = logging.getLogger(__name__)

_MAX_LOG_ROWS = 200
_MAX_TRANSCRIPTS = 50
_WARN = STATE_COLORS[AppState.INTERFACE_READY]
_BAD = STATE_COLORS[AppState.SUSPENDED]
_GOOD = STATE_COLORS[AppState.ACTIVE]
_ANNOUNCEMENT_MS = 3000

_HINTS: dict[AppState, str] = {
    AppState.INITIALIZING: "Starting up…",
    AppState.STANDBY: "Say “{wake}, {activation}”…",
    AppState.INTERFACE_READY: "Awaiting activation phrase… (say “{activation}”)",
    AppState.AUTHENTICATING: "Verifying your voice…",
    AppState.ACTIVE: "Assistant ready. Speak an instruction: it is shown below, never executed (Phase 3).",
    AppState.EXECUTING: "Executing a command…",
    AppState.SUSPENDED: "EMERGENCY STOP: everything is paused. Press Resume to return to standby.",
    AppState.ERROR: "An error occurred. Check the status panel, then press Resume.",
    AppState.SHUTDOWN: "Shutting down…",
}

_MIC_COLORS: dict[MicrophoneStatus, str] = {
    MicrophoneStatus.CONNECTED: INDICATOR_ON,
    MicrophoneStatus.CONNECTING: STATE_COLORS[AppState.INTERFACE_READY],
    MicrophoneStatus.SILENT: STATE_COLORS[AppState.INTERFACE_READY],
    MicrophoneStatus.DISCONNECTED: STATE_COLORS[AppState.SUSPENDED],
    MicrophoneStatus.UNAVAILABLE: STATE_COLORS[AppState.SUSPENDED],
    MicrophoneStatus.STOPPED: INDICATOR_OFF,
}

# Events shown as rows in the event log (score updates arrive several times a second).
_QUIET_EVENTS = (WakeWordScoreUpdated, SpeechActivityChanged)

_MODE_TEXT: dict[ListeningMode, str] = {
    ListeningMode.OFF: "nothing (mic closed)",
    ListeningMode.VERIFICATION: "LISTENING... (verification phrase)",
    ListeningMode.DICTATION: "LISTENING... (instructions)",
    ListeningMode.ENROLLMENT: "LISTENING... (enrollment)",
}


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        state_manager: StateManager,
        activation: ActivationService,
        bridge: QtEventBridge,
        simulator: SimulatedVoiceInput | None,
        microphone: MicrophoneControl | None = None,
        enrollment: SpeakerEnrollmentService | None = None,
        save_settings: SaveSettings | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._bridge = bridge
        self._enrollment = enrollment
        self._save_settings = save_settings
        self._voice_dialog: VoiceSettingsDialog | None = None
        self._profiles_dialog: ProfilesDialog | None = None
        self._listening_mode = ListeningMode.OFF
        self._listening_phrases: tuple[PhraseId, ...] = ()
        self._simulated_verification = settings.speaker_verification.mode == "simulated"
        self._state_manager = state_manager  # read-only use: current state for button enabling
        self._activation = activation
        self._simulator = simulator
        self._microphone = microphone
        self._hide_on_close = False
        self._close_hint_shown = False
        self._on_hidden_to_tray: Callable[[], None] | None = None
        self._voice_available = microphone is not None
        self._labels = {
            PhraseId.WAKE: settings.activation.wake_phrase,
            PhraseId.ACTIVATION: settings.activation.activation_phrase,
        }

        self.setWindowTitle(settings.app.name)
        self.resize(settings.ui.window_width, settings.ui.window_height)
        self.setCentralWidget(self._build_body())
        self.statusBar().showMessage("Ready")

        self._announcement_timer = QTimer(self)
        self._announcement_timer.setSingleShot(True)
        self._announcement_timer.timeout.connect(lambda: self.announcement_label.setText(""))

        # Emergency stop also works from the keyboard, even if the mouse is busy.
        QShortcut(QKeySequence("Ctrl+Shift+X"), self, activated=self._on_emergency_stop)

        bridge.event_received.connect(self._on_event)
        self._apply_state(state_manager.state)

    # --------------------------------------------------------------- public

    def reveal(self) -> None:
        """Bring the window to the front (called when the wake phrase is heard)."""
        if self.isMinimized() or not self.isVisible():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def enable_hide_to_tray(self, on_hidden: Callable[[], None] | None = None) -> None:
        """Closing the window hides it (the app keeps listening) instead of quitting."""
        self._hide_on_close = True
        self._on_hidden_to_tray = on_hidden

    # --------------------------------------------------------------- layout

    def _build_body(self) -> QWidget:
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(18, 14, 18, 14)

        # Header
        header = QHBoxLayout()
        titles = QVBoxLayout()
        title = QLabel(self._settings.app.name)
        title.setObjectName("title")
        subtitle = QLabel("Personal voice & gesture desktop assistant · "
                          "Phase 3: speaker verification & speech-to-text")
        subtitle.setObjectName("subtitle")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        self.stage_tracker = StageTracker()
        header.addWidget(self.stage_tracker)
        layout.addLayout(header)

        # Body: status | visualizer | settings+simulation
        body = QHBoxLayout()
        body.addWidget(self._build_status_panel(), stretch=0)
        centre = QVBoxLayout()
        self.visualizer = AssistantVisualizer()
        self.announcement_label = QLabel("")
        self.announcement_label.setObjectName("announcement")
        self.announcement_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label = QLabel()
        self.hint_label.setObjectName("hint")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        centre.addWidget(self.visualizer, stretch=1)
        centre.addWidget(self.announcement_label)
        centre.addWidget(self.hint_label)
        centre.addWidget(self._build_transcript_panel())
        body.addLayout(centre, stretch=1)
        side_panel = QWidget()
        side_panel.setFixedWidth(330)  # long values (e.g. paths) wrap instead of widening the window
        side = QVBoxLayout(side_panel)
        side.setContentsMargins(0, 0, 0, 0)
        side.addWidget(self._build_settings_panel())
        if self._simulator is not None:
            side.addWidget(self._build_simulation_panel())
        side.addStretch(1)
        body.addWidget(side_panel, stretch=0)
        layout.addLayout(body, stretch=1)

        # Footer: event log + controls
        footer = QHBoxLayout()
        self.event_log = QListWidget()
        self.event_log.setMaximumHeight(130)
        footer.addWidget(self.event_log, stretch=1)
        controls = QVBoxLayout()
        self.profiles_button = QPushButton("Voice profiles")
        self.profiles_button.setToolTip("See who is enrolled; enroll your voice or add a person")
        self.profiles_button.clicked.connect(self.open_profiles)
        self.profiles_button.setEnabled(self._enrollment is not None)
        self.voice_settings_button = QPushButton("Voice Settings")
        self.voice_settings_button.setToolTip("Choose the speech model, language and speaker threshold")
        self.voice_settings_button.clicked.connect(self.open_voice_settings)
        self.mic_button = QPushButton()
        self.mic_button.clicked.connect(self._toggle_microphone)
        self.sleep_button = QPushButton("Sleep")
        self.sleep_button.clicked.connect(lambda: self._run(self._activation.sleep))
        self.resume_button = QPushButton("Resume")
        self.resume_button.clicked.connect(lambda: self._run(self._activation.resume))
        self.quit_button = QPushButton("Quit")
        self.quit_button.setToolTip("Stop listening and exit the application")
        self.quit_button.clicked.connect(QApplication.quit)
        self.emergency_button = QPushButton("■  EMERGENCY STOP")
        self.emergency_button.setObjectName("emergencyStop")
        self.emergency_button.setToolTip("Immediately pause all automation and input (Ctrl+Shift+X)")
        self.emergency_button.clicked.connect(self._on_emergency_stop)
        row = QHBoxLayout()
        for button in (self.profiles_button, self.voice_settings_button, self.mic_button, self.sleep_button,
                       self.resume_button, self.quit_button):
            row.addWidget(button)
        controls.addLayout(row)
        controls.addWidget(self.emergency_button)
        footer.addLayout(controls)
        layout.addLayout(footer)
        self._refresh_mic_button()
        return root

    def _build_status_panel(self) -> QGroupBox:
        box = QGroupBox("Status")
        box.setFixedWidth(280)
        layout = QVBoxLayout(box)
        self.state_indicator = StatusIndicator("State")
        self.mic_indicator = StatusIndicator("Microphone")
        self.engine_indicator = StatusIndicator("Wake engine")
        self.listening_indicator = StatusIndicator("Listening")
        self.profile_indicator = StatusIndicator("Voice profile")
        self.speaker_indicator = StatusIndicator("Speaker check")
        self.speech_indicator = StatusIndicator("Speech")
        self.last_phrase_indicator = StatusIndicator("Last phrase")
        self.camera_indicator = StatusIndicator("Camera")
        self.mic_indicator.set_status("off", INDICATOR_OFF)
        self.engine_indicator.set_status("starting…", INDICATOR_OFF)
        self.listening_indicator.set_status("nothing", INDICATOR_OFF)
        self.profile_indicator.set_status("checking...", INDICATOR_OFF)
        self.speaker_indicator.set_status("not checked", INDICATOR_OFF)
        self.speech_indicator.set_status("starting...", INDICATOR_OFF)
        self.last_phrase_indicator.set_status("none yet", INDICATOR_OFF)
        self.camera_indicator.set_status("disconnected (phone camera: Phase 4)", INDICATOR_OFF)
        self.level_meter = LevelMeter()
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        for widget in (self.state_indicator, self.mic_indicator, self.engine_indicator,
                       self.listening_indicator, self.profile_indicator, self.speaker_indicator,
                       self.speech_indicator, self.last_phrase_indicator,
                       self.camera_indicator, self.level_meter, self.error_label):
            layout.addWidget(widget)
        layout.addStretch(1)
        return box

    def _build_settings_panel(self) -> QGroupBox:
        box = QGroupBox("Settings (read-only)")
        form = QFormLayout(box)
        activation = self._settings.activation
        wake = self._settings.wake_word
        form.addRow("Wake phrase:", QLabel(f"“{activation.wake_phrase}!”"))
        form.addRow("Activation phrase:", QLabel(f"“{activation.activation_phrase}!”"))
        form.addRow("Thresholds:", QLabel(f"{wake.wake_threshold:.2f} / {wake.activation_threshold:.2f}"))
        form.addRow("Cooldown:", QLabel(f"{wake.cooldown_seconds:.1f} s"))
        form.addRow("Ready timeout:", QLabel(f"{activation.interface_ready_timeout_seconds} s"))
        form.addRow("Microphone:", QLabel(self._settings.audio.device or "Windows default"))
        speaker = self._settings.speaker_verification
        form.addRow("Speaker check:", QLabel(f"{speaker.mode} (threshold {speaker.threshold:.2f})"))
        speech = self._settings.speech_recognition
        form.addRow("Speech model:", QLabel(f"{speech.model} · {speech.language or 'auto'} · {speech.compute_type}"
                                            if speech.enabled else "disabled"))
        data = QLabel(str(self._settings.data_dir))
        data.setWordWrap(True)
        form.addRow("Data folder:", data)
        note = QLabel("Edit config/settings.toml (or use Voice Settings) to change these.")
        note.setObjectName("subtitle")
        form.addRow(note)
        return box

    def _build_simulation_panel(self) -> QGroupBox:
        assert self._simulator is not None
        sim = self._simulator
        box = QGroupBox("SIMULATION · developer controls")
        layout = QVBoxLayout(box)
        warning = QLabel("⚠ Simulated input: publishes the same events as the voice module.")
        warning.setObjectName("simulationWarning")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        self.sim_wake_button = QPushButton(f"Simulate “{self._settings.activation.wake_phrase}!”")
        self.sim_wake_button.clicked.connect(lambda: self._run(sim.wake_phrase))
        self.sim_activation_button = QPushButton(f"Simulate “{self._settings.activation.activation_phrase}!”")
        self.sim_activation_button.clicked.connect(lambda: self._run(sim.activation_phrase))
        for button in (self.sim_wake_button, self.sim_activation_button):
            layout.addWidget(button)
        # Speaker accept/reject buttons ONLY in the developer "simulated" mode: with real
        # verification no button may authenticate anyone (the ActivationService ignores them too).
        self.sim_verify_button: QPushButton | None = None
        self.sim_reject_button: QPushButton | None = None
        if self._simulated_verification:
            self.sim_verify_button = QPushButton("Simulate speaker ACCEPTED")
            self.sim_verify_button.clicked.connect(lambda: self._run(lambda: sim.speaker_verification(True)))
            self.sim_reject_button = QPushButton("Simulate speaker REJECTED")
            self.sim_reject_button.clicked.connect(lambda: self._run(lambda: sim.speaker_verification(False)))
            layout.addWidget(self.sim_verify_button)
            layout.addWidget(self.sim_reject_button)
        else:
            note = QLabel("Speaker verification is REAL: these buttons cannot verify anyone. "
                          "After the activation button, say “Optimus Prime, roll on”.")
            note.setObjectName("subtitle")
            note.setWordWrap(True)
            layout.addWidget(note)
        return box

    def _build_transcript_panel(self) -> QGroupBox:
        box = QGroupBox("Recognized speech · display only, nothing is executed")
        layout = QVBoxLayout(box)
        self.speech_status_label = QLabel("")
        self.speech_status_label.setObjectName("hint")
        self.transcript_list = QListWidget()
        self.transcript_list.setObjectName("transcripts")
        self.transcript_list.setMaximumHeight(110)
        layout.addWidget(self.speech_status_label)
        layout.addWidget(self.transcript_list)
        return box

    # -------------------------------------------------------------- behaviour

    def _run(self, action: Callable[[], None]) -> None:
        """Run a service call; show expected errors to the user instead of crashing."""
        try:
            action()
        except OptimusError as exc:
            logger.warning("Action rejected: %s", exc)
            self.statusBar().showMessage(f"Not allowed: {exc}", 6000)

    def open_profiles(self) -> None:
        if self._enrollment is None:
            return
        if self._profiles_dialog is None:
            activation = self._settings.activation
            self._profiles_dialog = ProfilesDialog(
                enrollment=self._enrollment, bridge=self._bridge,
                activation_hint=f"{activation.wake_phrase.title()}, {activation.activation_phrase.lower()}",
                parent=self)
        self._profiles_dialog.refresh()
        self._profiles_dialog.show()
        self._profiles_dialog.raise_()
        self._profiles_dialog.activateWindow()

    def open_voice_settings(self) -> None:
        if self._voice_dialog is None:
            speech = self._settings.speech_recognition
            self._voice_dialog = VoiceSettingsDialog(
                whisper_models=WHISPER_MODELS,
                current_model=speech.model, current_language=speech.language,
                current_threshold=self._settings.speaker_verification.threshold,
                save_settings=self._save_settings, parent=self)
        self._voice_dialog.show()
        self._voice_dialog.raise_()
        self._voice_dialog.activateWindow()

    def _on_emergency_stop(self) -> None:
        self._run(lambda: self._activation.request_emergency_stop(source="ui"))

    def _toggle_microphone(self) -> None:
        if self._microphone is None:
            return
        self._microphone.set_microphone_enabled(not self._microphone.microphone_enabled)
        self._refresh_mic_button()

    def _refresh_mic_button(self) -> None:
        if self._microphone is None:
            self.mic_button.setText("Mic: n/a")
            self.mic_button.setEnabled(False)
            self.mic_button.setToolTip("Voice activation is unavailable (see Wake engine status)")
            return
        enabled = self._microphone.microphone_enabled
        self.mic_button.setText("Mic OFF" if enabled else "Mic ON")
        self.mic_button.setToolTip("Turn the microphone off completely" if enabled
                                   else "Allow the microphone to listen again")

    def _announce(self, text: str) -> None:
        self.announcement_label.setText(text)
        self._announcement_timer.start(_ANNOUNCEMENT_MS)

    def _on_event(self, event: Event) -> None:
        """Runs on the GUI thread (via QtEventBridge) for every published event."""
        if isinstance(event, WakeWordScoreUpdated):
            self.level_meter.set_level(self._labels[event.phrase_id], event.score, event.threshold)
            return  # not logged: arrives several times per second
        if isinstance(event, SpeechActivityChanged):
            if event.speaking:
                self.listening_indicator.set_status("HEARING SPEECH...", INDICATOR_ON)
            else:
                self._show_listening_mode()
            return

        if isinstance(event, StateChanged):
            self._apply_state(event.current)
            if event.current is AppState.INTERFACE_READY:
                self.reveal()
            self._append_log(f"{event.previous.value} → {event.current.value}  ({event.reason})  [{event.source}]")
        else:
            self._append_log(f"{event.name}  [{event.source}]")

        if isinstance(event, WakePhraseDetected):
            self._announce("System awakened.")
            self._set_last_phrase(PhraseId.WAKE, event.confidence, event.source)
        elif isinstance(event, ActivationPhraseDetected):
            self._announce("Roll on. Systems active.")
            self._set_last_phrase(PhraseId.ACTIVATION, event.confidence, event.source)
        elif isinstance(event, SpeakerVerificationStarted):
            self.speaker_indicator.set_status(event.message or "VERIFYING SPEAKER...", _WARN)
        elif isinstance(event, SpeakerVerificationCompleted):
            simulated = " [SIMULATED]" if event.source == "simulation" else ""
            if event.verified:
                who = f": {event.speaker_name}" if event.speaker_name else ""
                self.speaker_indicator.set_status(
                    f"IDENTITY VERIFIED{who} (score {event.score:.2f}){simulated}", _GOOD)
                self._announce(f"Welcome, {event.speaker_name}." if event.speaker_name else "Identity verified.")
            else:
                why = f": {event.message}" if event.message else ""
                self.speaker_indicator.set_status(
                    f"IDENTITY VERIFICATION FAILED (score {event.score:.2f}){why}{simulated}", _BAD)
                self._announce("Identity verification failed.")
        elif isinstance(event, VoicePrompt):
            self.hint_label.setText(event.message)
        elif isinstance(event, SpeakerProfileStatusChanged):
            if event.enrolled:
                count = event.profile_count
                self.profile_indicator.set_status(f"{count} {'person' if count == 1 else 'people'} enrolled", _GOOD)
            else:
                self.profile_indicator.set_status(event.message, _BAD)
        elif isinstance(event, SpeakerEnrollmentStarted):
            self.profile_indicator.set_status("ENROLLING VOICE...", _WARN)
        elif isinstance(event, SpeakerEnrollmentCompleted) and not event.success:
            self._enrollment_finished_hint(event.message)
        elif isinstance(event, SpeechEngineStatusChanged):
            self._apply_speech_engine_status(event)
        elif isinstance(event, SpeechRecognitionStarted):
            self.speech_status_label.setText(f"PROCESSING SPEECH... ({event.audio_seconds:.1f} s of audio)")
        elif isinstance(event, SpeechRecognized):
            checked = (f"speaker {event.speaker_score:.2f}" if event.speaker_score is not None
                       else "speaker NOT checked [SIMULATED mode]")
            self.speech_status_label.setText(
                f"TRANSCRIPTION COMPLETE in {event.processing_seconds:.1f} s ({checked})")
            who = f" ({event.speaker_name})" if event.speaker_name else ""
            self._add_transcript(f"Recognized{who}: {event.text}")
        elif isinstance(event, SpeechRecognitionFailed):
            self.speech_status_label.setText(event.reason)
        elif isinstance(event, MicrophoneStatusChanged):
            device = f" · {event.device_name}" if event.device_name else ""
            self.mic_indicator.set_status(f"{event.status.value.lower()}{device}", _MIC_COLORS[event.status])
            if event.status in (MicrophoneStatus.UNAVAILABLE, MicrophoneStatus.DISCONNECTED,
                                MicrophoneStatus.SILENT):
                self.error_label.setText(f"⚠ {event.message}")
            elif event.status is MicrophoneStatus.CONNECTED:
                self.error_label.setText("")
            if event.status is MicrophoneStatus.STOPPED:
                self.level_meter.clear("(microphone off)")
        elif isinstance(event, VoiceEngineStatusChanged):
            self._apply_engine_status(event)
        elif isinstance(event, ListeningModeChanged):
            self._listening_mode = event.mode
            self._listening_phrases = event.phrases
            self._show_listening_mode()
            if not event.phrases:
                self.level_meter.clear("(not scoring wake phrases)" if event.mode is not ListeningMode.OFF
                                       else "")
        elif isinstance(event, ErrorOccurred):
            self.error_label.setText(f"⚠ {event.message} {event.details}".strip())
        self._refresh_mic_button()

    def _show_listening_mode(self) -> None:
        mode = self._listening_mode
        if mode is ListeningMode.WAKE_PHRASE:
            names = ", ".join(self._labels[p] for p in self._listening_phrases)
            self.listening_indicator.set_status(f"wake phrase: {names}", INDICATOR_ON)
        else:
            self.listening_indicator.set_status(
                _MODE_TEXT[mode], INDICATOR_OFF if mode is ListeningMode.OFF else INDICATOR_ON)

    def _apply_speech_engine_status(self, event: SpeechEngineStatusChanged) -> None:
        loading = not event.available and "loading" in event.message
        if event.available:
            text, color = event.message, _GOOD
        elif loading:
            text, color = event.message, _WARN
        else:
            text, color = f"unavailable: {event.message}", _BAD
        if event.component == "speech":
            self.speech_indicator.set_status(text, color)
        else:
            self.speaker_indicator.set_status("ready (not checked yet)" if event.available else text,
                                              INDICATOR_OFF if event.available else color)

    def _enrollment_finished_hint(self, message: str) -> None:
        if self._enrollment is not None:
            self._enrollment.publish_profile_status()
        self.statusBar().showMessage(message, 8000)

    def _add_transcript(self, text: str) -> None:
        """Transcripts live only in this widget (memory): never saved to disk."""
        self.transcript_list.insertItem(0, f"{datetime.now():%H:%M:%S}  {text}")
        while self.transcript_list.count() > _MAX_TRANSCRIPTS:
            self.transcript_list.takeItem(self.transcript_list.count() - 1)

    def _apply_engine_status(self, event: VoiceEngineStatusChanged) -> None:
        self._voice_available = event.available
        if not event.available:
            self.engine_indicator.set_status(f"unavailable: {event.message}", STATE_COLORS[AppState.SUSPENDED])
            if self._microphone is None:
                self.mic_indicator.set_status("off (voice unavailable)", INDICATOR_OFF)
                self.listening_indicator.set_status("nothing (use SIMULATION panel)", INDICATOR_OFF)
        else:
            self._labels[PhraseId.WAKE] = event.wake_label or self._labels[PhraseId.WAKE]
            self._labels[PhraseId.ACTIVATION] = event.activation_label or self._labels[PhraseId.ACTIVATION]
            if event.stand_in:
                self.engine_indicator.set_status(
                    f"{event.provider}: STAND-IN models (not the real phrases)",
                    STATE_COLORS[AppState.INTERFACE_READY])
            else:
                self.engine_indicator.set_status(f"{event.provider}: {event.message}", INDICATOR_ON)
        self._apply_state(self._state_manager.state)

    def _set_last_phrase(self, phrase: PhraseId, confidence: float, source: str) -> None:
        when = datetime.now().strftime("%H:%M:%S")
        tag = " [simulated]" if source == "simulation" else ""
        self.last_phrase_indicator.set_status(
            f"{self._labels[phrase]} ({confidence:.2f}) at {when}{tag}", INDICATOR_ON)

    def _append_log(self, text: str) -> None:
        self.event_log.insertItem(0, f"{datetime.now():%H:%M:%S}  {text}")
        while self.event_log.count() > _MAX_LOG_ROWS:
            self.event_log.takeItem(self.event_log.count() - 1)

    def _apply_state(self, state: AppState) -> None:
        color = STATE_COLORS[state]
        self.state_indicator.set_status(state.value, color)
        self.stage_tracker.set_state(state)
        self.visualizer.set_state(state)
        hint = _HINTS[state].format(wake=self._labels[PhraseId.WAKE], activation=self._labels[PhraseId.ACTIVATION])
        if state in (AppState.STANDBY, AppState.INTERFACE_READY) and not self._voice_available:
            hint += " (wake-word detection unavailable: use the SIMULATION panel)"
        self.hint_label.setText(hint)
        if state in (AppState.STANDBY, AppState.SUSPENDED):
            self.speaker_indicator.set_status("not checked", INDICATOR_OFF)
        if state is AppState.STANDBY:
            self.error_label.setText("")
        if state is not AppState.ACTIVE:
            self.speech_status_label.setText("Speech-to-text runs only while ACTIVE (after verification).")
        elif not self.speech_status_label.text() or "only while ACTIVE" in self.speech_status_label.text():
            self.speech_status_label.setText("LISTENING... speak an instruction.")

        # Enable only the buttons whose action is legal right now.
        self.sleep_button.setEnabled(state is AppState.ACTIVE)
        self.resume_button.setEnabled(state in (AppState.SUSPENDED, AppState.ERROR))
        self.emergency_button.setEnabled(self._state_manager.can_transition_to(AppState.SUSPENDED))
        if self._simulator is not None:
            self.sim_wake_button.setEnabled(state is AppState.STANDBY)
            self.sim_activation_button.setEnabled(state is AppState.INTERFACE_READY)
            for button in (self.sim_verify_button, self.sim_reject_button):
                if button is not None:
                    button.setEnabled(state is AppState.AUTHENTICATING)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802 - Qt naming
        self._refresh_mic_button()
        super().showEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        if self._hide_on_close:
            event.ignore()
            self.hide()
            logger.info("Window hidden to tray; still listening in the background")
            if self._on_hidden_to_tray is not None and not self._close_hint_shown:
                self._close_hint_shown = True
                self._on_hidden_to_tray()
            return
        logger.info("Main window closed by user")
        super().closeEvent(event)
