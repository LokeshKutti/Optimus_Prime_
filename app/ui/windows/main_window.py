"""The main OPTIMUS PRIME window.

Layout
------
    +--------------------------------------------------------------+
    | OPTIMUS PRIME                [STANDBY -> INTERFACE -> ACTIVE] |
    +---------------+------------------------------+---------------+
    | Status        |                              | Settings      |
    |  state, mic,  |     assistant visualizer     | (read-only)   |
    |  wake engine, |   announcement + hint text   | Simulation    |
    |  last phrase, |                              | (dev only)    |
    |  level meter  |                              |               |
    +---------------+------------------------------+---------------+
    | Event log                  [Mic] [Sleep] [Resume] [Quit] [E-STOP]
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
    ListeningPhrasesChanged,
    MicrophoneStatusChanged,
    VoiceEngineStatusChanged,
    WakeWordScoreUpdated,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import MicrophoneStatus, PhraseId
from app.infrastructure.configuration.settings import Settings
from app.integrations.simulated_voice import SimulatedVoiceInput
from app.ui.components import AssistantVisualizer, LevelMeter, StageTracker, StatusIndicator
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import INDICATOR_OFF, INDICATOR_ON, STATE_COLORS

logger = logging.getLogger(__name__)

_MAX_LOG_ROWS = 200
_ANNOUNCEMENT_MS = 3000

_HINTS: dict[AppState, str] = {
    AppState.INITIALIZING: "Starting up…",
    AppState.STANDBY: "Waiting for {wake}…",
    AppState.INTERFACE_READY: "Awaiting activation phrase… (say “{activation}”)",
    AppState.AUTHENTICATING: "Verifying speaker…",
    AppState.ACTIVE: "Assistant ready.",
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
_QUIET_EVENTS = (WakeWordScoreUpdated,)


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        state_manager: StateManager,
        activation: ActivationService,
        bridge: QtEventBridge,
        simulator: SimulatedVoiceInput | None,
        microphone: MicrophoneControl | None = None,
    ) -> None:
        super().__init__()
        self._settings = settings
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
        subtitle = QLabel("Personal voice & gesture desktop assistant · Phase 2: voice activation")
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
        for button in (self.mic_button, self.sleep_button, self.resume_button, self.quit_button):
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
        self.listening_indicator = StatusIndicator("Listening for")
        self.speaker_indicator = StatusIndicator("Speaker check")
        self.last_phrase_indicator = StatusIndicator("Last phrase")
        self.camera_indicator = StatusIndicator("Camera")
        self.mic_indicator.set_status("off", INDICATOR_OFF)
        self.engine_indicator.set_status("starting…", INDICATOR_OFF)
        self.listening_indicator.set_status("nothing", INDICATOR_OFF)
        self.speaker_indicator.set_status("not checked", INDICATOR_OFF)
        self.last_phrase_indicator.set_status("none yet", INDICATOR_OFF)
        self.camera_indicator.set_status("disconnected (phone camera: Phase 4)", INDICATOR_OFF)
        self.level_meter = LevelMeter()
        self.error_label = QLabel("")
        self.error_label.setObjectName("errorText")
        self.error_label.setWordWrap(True)
        for widget in (self.state_indicator, self.mic_indicator, self.engine_indicator,
                       self.listening_indicator, self.speaker_indicator, self.last_phrase_indicator,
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
        form.addRow("Speaker check:", QLabel(self._settings.speaker_verification.mode))
        data = QLabel(str(self._settings.data_dir))
        data.setWordWrap(True)
        form.addRow("Data folder:", data)
        note = QLabel("Edit config/settings.toml to change these.")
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
        self.sim_verify_button = QPushButton("Simulate speaker ACCEPTED")
        self.sim_verify_button.clicked.connect(lambda: self._run(lambda: sim.speaker_verification(True)))
        self.sim_reject_button = QPushButton("Simulate speaker REJECTED")
        self.sim_reject_button.clicked.connect(lambda: self._run(lambda: sim.speaker_verification(False)))
        for button in (self.sim_wake_button, self.sim_activation_button,
                       self.sim_verify_button, self.sim_reject_button):
            layout.addWidget(button)
        return box

    # -------------------------------------------------------------- behaviour

    def _run(self, action: Callable[[], None]) -> None:
        """Run a service call; show expected errors to the user instead of crashing."""
        try:
            action()
        except OptimusError as exc:
            logger.warning("Action rejected: %s", exc)
            self.statusBar().showMessage(f"Not allowed: {exc}", 6000)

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
        elif isinstance(event, SpeakerVerificationCompleted):
            if event.bypassed:
                self.speaker_indicator.set_status("BYPASSED (not implemented until Phase 3)",
                                                  STATE_COLORS[AppState.INTERFACE_READY])
            else:
                text = f"{'accepted' if event.verified else 'REJECTED'} (score {event.score:.2f})"
                if event.source == "simulation":
                    text += " [simulated]"
                color = STATE_COLORS[AppState.ACTIVE] if event.verified else STATE_COLORS[AppState.SUSPENDED]
                self.speaker_indicator.set_status(text, color)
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
        elif isinstance(event, ListeningPhrasesChanged):
            names = ", ".join(self._labels[p] for p in event.phrases)
            self.listening_indicator.set_status(names or "nothing (mic closed)",
                                                INDICATOR_ON if event.phrases else INDICATOR_OFF)
            if not event.phrases:
                self.level_meter.clear()
        elif isinstance(event, ErrorOccurred):
            self.error_label.setText(f"⚠ {event.message} {event.details}".strip())
        self._refresh_mic_button()

    def _apply_engine_status(self, event: VoiceEngineStatusChanged) -> None:
        self._voice_available = event.available
        if not event.available:
            self.engine_indicator.set_status(f"unavailable: {event.message}", STATE_COLORS[AppState.SUSPENDED])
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
        if state is AppState.STANDBY and not self._voice_available:
            hint += " (voice unavailable: use the SIMULATION panel)"
        self.hint_label.setText(hint)
        if state in (AppState.STANDBY, AppState.SUSPENDED):
            self.speaker_indicator.set_status("not checked", INDICATOR_OFF)
        if state is AppState.STANDBY:
            self.error_label.setText("")

        # Enable only the buttons whose action is legal right now.
        self.sleep_button.setEnabled(state is AppState.ACTIVE)
        self.resume_button.setEnabled(state in (AppState.SUSPENDED, AppState.ERROR))
        self.emergency_button.setEnabled(self._state_manager.can_transition_to(AppState.SUSPENDED))
        if self._simulator is not None:
            self.sim_wake_button.setEnabled(state is AppState.STANDBY)
            self.sim_activation_button.setEnabled(state is AppState.INTERFACE_READY)
            self.sim_verify_button.setEnabled(state is AppState.AUTHENTICATING)
            self.sim_reject_button.setEnabled(state is AppState.AUTHENTICATING)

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
