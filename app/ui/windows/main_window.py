"""The main OPTIMUS PRIME window.

Layout
------
    +------------------------------------------------------------+
    | OPTIMUS PRIME              [STANDBY -> INTERFACE -> ACTIVE] |
    +-------------+------------------------------+---------------+
    | Status      |                              | Settings      |
    |  mic        |     assistant visualizer     | (read-only)   |
    |  camera     |                              | Simulation    |
    |  speaker    |      hint text               | (dev only)    |
    +-------------+------------------------------+---------------+
    | Event log                         [Sleep] [Resume] [E-STOP] |
    +------------------------------------------------------------+

The window only *displays* state and *forwards* user clicks to application
services. It reacts to events through ``QtEventBridge`` (GUI-thread safe).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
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
from app.core.state_manager import StateManager
from app.domain.events.base import Event
from app.domain.events.system_events import SpeakerVerificationCompleted, StateChanged
from app.domain.models.app_state import AppState
from app.infrastructure.configuration.settings import Settings
from app.integrations.simulated_voice import SimulatedVoiceInput
from app.ui.components import AssistantVisualizer, StageTracker, StatusIndicator
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import INDICATOR_OFF, STATE_COLORS

logger = logging.getLogger(__name__)

_MAX_LOG_ROWS = 200

_HINTS: dict[AppState, str] = {
    AppState.INITIALIZING: "Starting up…",
    AppState.STANDBY: "Standby. Waiting for the wake phrase “{wake}!”",
    AppState.INTERFACE_READY: "Interface ready. Say “{activation}!” to activate.",
    AppState.AUTHENTICATING: "Verifying the enrolled speaker…",
    AppState.ACTIVE: "Active. Commands and gestures will be available here in later phases.",
    AppState.EXECUTING: "Executing a command…",
    AppState.SUSPENDED: "EMERGENCY STOP: everything is paused. Press Resume to return to standby.",
    AppState.ERROR: "An error occurred. Check the event log, then press Resume.",
    AppState.SHUTDOWN: "Shutting down…",
}


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        state_manager: StateManager,
        activation: ActivationService,
        bridge: QtEventBridge,
        simulator: SimulatedVoiceInput | None,
    ) -> None:
        super().__init__()
        self._settings = settings
        self._state_manager = state_manager  # read-only use: current state for button enabling
        self._activation = activation
        self._simulator = simulator

        self.setWindowTitle(settings.app.name)
        self.resize(settings.ui.window_width, settings.ui.window_height)

        self.setCentralWidget(self._build_body())
        self.statusBar().showMessage("Ready")

        # Emergency stop also works from the keyboard, even if the mouse is busy.
        QShortcut(QKeySequence("Ctrl+Shift+X"), self, activated=self._on_emergency_stop)

        bridge.event_received.connect(self._on_event)
        self._apply_state(state_manager.state)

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
        subtitle = QLabel("Personal voice & gesture desktop assistant · foundation build")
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
        self.hint_label = QLabel()
        self.hint_label.setObjectName("hint")
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint_label.setWordWrap(True)
        centre.addWidget(self.visualizer, stretch=1)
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
        self.sleep_button = QPushButton("Sleep")
        self.sleep_button.clicked.connect(lambda: self._run(self._activation.sleep))
        self.resume_button = QPushButton("Resume")
        self.resume_button.clicked.connect(lambda: self._run(self._activation.resume))
        self.emergency_button = QPushButton("■  EMERGENCY STOP")
        self.emergency_button.setObjectName("emergencyStop")
        self.emergency_button.setToolTip("Immediately pause all automation and input (Ctrl+Shift+X)")
        self.emergency_button.clicked.connect(self._on_emergency_stop)
        row = QHBoxLayout()
        row.addWidget(self.sleep_button)
        row.addWidget(self.resume_button)
        controls.addLayout(row)
        controls.addWidget(self.emergency_button)
        footer.addLayout(controls)
        layout.addLayout(footer)
        return root

    def _build_status_panel(self) -> QGroupBox:
        box = QGroupBox("Status")
        box.setMinimumWidth(240)
        layout = QVBoxLayout(box)
        self.state_indicator = StatusIndicator("State")
        self.mic_indicator = StatusIndicator("Microphone")
        self.camera_indicator = StatusIndicator("Camera")
        self.speaker_indicator = StatusIndicator("Speaker")
        # Honest status: these modules do not exist yet.
        self.mic_indicator.set_status("not connected (voice module: Phase 2)", INDICATOR_OFF)
        self.camera_indicator.set_status("disconnected (phone camera: Phase 4)", INDICATOR_OFF)
        self.speaker_indicator.set_status("not verified", INDICATOR_OFF)
        for widget in (self.state_indicator, self.mic_indicator, self.camera_indicator, self.speaker_indicator):
            layout.addWidget(widget)
        layout.addStretch(1)
        return box

    def _build_settings_panel(self) -> QGroupBox:
        box = QGroupBox("Settings (read-only)")
        form = QFormLayout(box)
        activation = self._settings.activation
        form.addRow("Wake phrase:", QLabel(f"“{activation.wake_phrase}!”"))
        form.addRow("Activation phrase:", QLabel(f"“{activation.activation_phrase}!”"))
        form.addRow("Ready timeout:", QLabel(f"{activation.interface_ready_timeout_seconds} s"))
        form.addRow("Max auth attempts:", QLabel(str(activation.max_authentication_attempts)))
        form.addRow("Log level:", QLabel(self._settings.logging.level))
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
        warning = QLabel("⚠ Simulated input. No real voice recognition is running.")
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

    def _on_event(self, event: Event) -> None:
        """Runs on the GUI thread (via QtEventBridge) for every published event."""
        if isinstance(event, StateChanged):
            self._apply_state(event.current)
            self._append_log(f"{event.previous.value} → {event.current.value}  ({event.reason})  [{event.source}]")
        else:
            self._append_log(f"{event.name}  [{event.source}]")
        if isinstance(event, SpeakerVerificationCompleted):
            text = f"{'verified' if event.verified else 'REJECTED'} (score {event.score:.2f})"
            if event.source == "simulation":
                text += " [simulated]"
            color = STATE_COLORS[AppState.ACTIVE] if event.verified else STATE_COLORS[AppState.SUSPENDED]
            self.speaker_indicator.set_status(text, color)

    def _append_log(self, text: str) -> None:
        self.event_log.insertItem(0, text)
        while self.event_log.count() > _MAX_LOG_ROWS:
            self.event_log.takeItem(self.event_log.count() - 1)

    def _apply_state(self, state: AppState) -> None:
        color = STATE_COLORS[state]
        self.state_indicator.set_status(state.value, color)
        self.stage_tracker.set_state(state)
        self.visualizer.set_state(state)
        self.hint_label.setText(
            _HINTS[state].format(
                wake=self._settings.activation.wake_phrase,
                activation=self._settings.activation.activation_phrase,
            )
        )
        if state in (AppState.STANDBY, AppState.SUSPENDED):
            self.speaker_indicator.set_status("not verified", INDICATOR_OFF)

        # Enable only the buttons whose action is legal right now.
        self.sleep_button.setEnabled(state is AppState.ACTIVE)
        self.resume_button.setEnabled(state in (AppState.SUSPENDED, AppState.ERROR))
        self.emergency_button.setEnabled(self._state_manager.can_transition_to(AppState.SUSPENDED))
        if self._simulator is not None:
            self.sim_wake_button.setEnabled(state is AppState.STANDBY)
            self.sim_activation_button.setEnabled(state is AppState.INTERFACE_READY)
            self.sim_verify_button.setEnabled(state is AppState.AUTHENTICATING)
            self.sim_reject_button.setEnabled(state is AppState.AUTHENTICATING)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        logger.info("Main window closed by user")
        super().closeEvent(event)
