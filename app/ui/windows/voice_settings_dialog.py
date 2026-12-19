"""Voice Settings: enroll the owner's voice; choose the speech model and language.

The dialog only calls ``SpeakerEnrollmentService`` and a settings-saving
callback; it never touches the microphone or models itself. Progress arrives
as events through ``QtEventBridge`` (GUI-thread safe).
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.application.services.speaker_enrollment_service import SpeakerEnrollmentService
from app.core.errors import OptimusError
from app.domain.events.base import Event
from app.domain.events.voice_events import (
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentProgress,
    SpeakerEnrollmentStarted,
    SpeakerProfileStatusChanged,
    SpeechActivityChanged,
    SpeechEngineStatusChanged,
)
from app.domain.models.app_state import AppState
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import STATE_COLORS

logger = logging.getLogger(__name__)

SaveSettings = Callable[[str, Mapping[str, str | int | float | bool]], Path]

_OK = STATE_COLORS[AppState.ACTIVE]
_WARN = STATE_COLORS[AppState.INTERFACE_READY]
_BAD = STATE_COLORS[AppState.SUSPENDED]


class VoiceSettingsDialog(QDialog):
    def __init__(
        self,
        *,
        enrollment: SpeakerEnrollmentService,
        bridge: QtEventBridge,
        whisper_models: tuple[str, ...],
        current_model: str,
        current_language: str,
        current_threshold: float,
        save_settings: SaveSettings | None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voice Settings")
        self.setMinimumWidth(560)
        self._enrollment = enrollment
        self._save_settings = save_settings

        layout = QVBoxLayout(self)
        layout.addWidget(self._build_profile_box())
        layout.addWidget(self._build_speech_box(whisper_models, current_model, current_language, current_threshold))
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)

        bridge.event_received.connect(self._on_event)
        self.refresh()

    # ------------------------------------------------------------ layout

    def _build_profile_box(self) -> QGroupBox:
        box = QGroupBox("Voice profile")
        layout = QVBoxLayout(box)
        self.profile_label = QLabel("checking...")
        self.profile_label.setWordWrap(True)
        explanation = QLabel(
            "Enrollment records 5 short sentences, checks their quality, and stores ONE encrypted "
            "voiceprint on this computer. No recordings are kept. Speak normally, at your usual "
            "distance from the microphone, in a quiet room.")
        explanation.setObjectName("subtitle")
        explanation.setWordWrap(True)
        self.prompt_label = QLabel("")
        self.prompt_label.setObjectName("announcement")
        self.prompt_label.setWordWrap(True)
        self.prompt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.feedback_label = QLabel("")
        self.feedback_label.setWordWrap(True)
        self.enroll_button = QPushButton("Enroll my voice")
        self.enroll_button.clicked.connect(self._start)
        self.cancel_button = QPushButton("Cancel enrollment")
        self.cancel_button.clicked.connect(lambda: self._enrollment.cancel_enrollment("Enrollment cancelled by user"))
        self.delete_button = QPushButton("Delete profile")
        self.delete_button.clicked.connect(self._delete)
        buttons = QHBoxLayout()
        for button in (self.enroll_button, self.cancel_button, self.delete_button):
            buttons.addWidget(button)
        for widget in (self.profile_label, explanation, self.prompt_label, self.progress, self.feedback_label):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        return box

    def _build_speech_box(self, models: tuple[str, ...], model: str, language: str,
                          threshold: float) -> QGroupBox:
        box = QGroupBox("Speech recognition and verification")
        form = QFormLayout(box)
        self.model_combo = QComboBox()
        self.model_combo.addItems(list(models))
        self.model_combo.setCurrentText(model)
        self.language_edit = QLineEdit(language)
        self.language_edit.setPlaceholderText('e.g. "en"; empty = auto-detect (multilingual models only)')
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.10, 0.95)
        self.threshold_spin.setSingleStep(0.05)
        self.threshold_spin.setDecimals(2)
        self.threshold_spin.setValue(threshold)
        self.save_button = QPushButton("Save (applies after restart)")
        self.save_button.clicked.connect(self._save)
        self.save_button.setEnabled(self._save_settings is not None)
        self.save_label = QLabel(
            "Saved to config/settings.local.toml. A new model must be downloaded first: "
            "python scripts/download_speech_models.py --whisper <model>")
        self.save_label.setObjectName("subtitle")
        self.save_label.setWordWrap(True)
        form.addRow("Speech model:", self.model_combo)
        form.addRow("Language:", self.language_edit)
        form.addRow("Speaker threshold:", self.threshold_spin)
        form.addRow(self.save_button)
        form.addRow(self.save_label)
        return box

    # ------------------------------------------------------------ behaviour

    def refresh(self) -> None:
        allowed, reason = self._enrollment.can_enroll()
        enrolling = self._enrollment.enrolling
        enrolled = self._enrollment.is_enrolled()
        self.enroll_button.setText("Re-enroll my voice" if enrolled else "Enroll my voice")
        self.enroll_button.setEnabled(allowed and not enrolling)
        self.enroll_button.setToolTip(reason)
        self.cancel_button.setEnabled(enrolling)
        self.delete_button.setEnabled(enrolled and allowed and not enrolling)
        if not allowed and not enrolling and reason:
            self.feedback_label.setText(reason)

    def _start(self) -> None:
        try:
            self._enrollment.start_enrollment()
        except OptimusError as exc:
            self.feedback_label.setText(str(exc))
        self.refresh()

    def _delete(self) -> None:
        try:
            self._enrollment.delete_profile()
            self.feedback_label.setText("Voice profile deleted.")
        except OptimusError as exc:
            self.feedback_label.setText(str(exc))
        self.refresh()

    def _save(self) -> None:
        if self._save_settings is None:
            return
        language = self.language_edit.text().strip()
        model = self.model_combo.currentText()
        if model.endswith(".en") and language not in ("", "en"):
            self.save_label.setText(f"{model} is English-only: choose a multilingual model for {language!r}.")
            return
        try:
            self._save_settings("speech_recognition", {"model": model, "language": language or "en"
                                                       if model.endswith(".en") else language})
            path = self._save_settings("speaker_verification", {"threshold": round(self.threshold_spin.value(), 2)})
        except (OSError, OptimusError) as exc:
            self.save_label.setText(f"Could not save: {exc}")
            return
        self.save_label.setText(f"Saved to {path}. Restart OPTIMUS PRIME to apply.")

    def _on_event(self, event: Event) -> None:
        if isinstance(event, SpeakerProfileStatusChanged):
            color = _OK if event.enrolled else _BAD
            self.profile_label.setText(f'<span style="color:{color}">\u25cf</span> {event.message}')
        elif isinstance(event, SpeakerEnrollmentStarted):
            self.progress.setRange(0, event.total_samples)
            self.progress.setValue(0)
            self.progress.setVisible(True)
            self.feedback_label.setText("ENROLLING VOICE... Read the sentence below aloud.")
            self.prompt_label.setText(f"\u201c{event.prompt}\u201d")
        elif isinstance(event, SpeakerEnrollmentProgress):
            self.progress.setValue(event.samples_done)
            color = _OK if event.accepted else _WARN
            self.feedback_label.setText(f'<span style="color:{color}">{event.message}</span>')
            self.prompt_label.setText(f"\u201c{event.next_prompt}\u201d" if event.next_prompt
                                      else "Building your voice profile...")
        elif isinstance(event, SpeakerEnrollmentCompleted):
            self.progress.setVisible(False)
            self.prompt_label.setText("")
            color = _OK if event.success else _BAD
            title = "ENROLLMENT COMPLETE" if event.success else "ENROLLMENT NOT COMPLETED"
            self.feedback_label.setText(f'<span style="color:{color}">{title}</span>: {event.message}')
        elif isinstance(event, SpeechActivityChanged) and self._enrollment.enrolling:
            self.feedback_label.setText("Hearing you..." if event.speaking else self.feedback_label.text())
        elif not isinstance(event, SpeechEngineStatusChanged):
            return
        self.refresh()
