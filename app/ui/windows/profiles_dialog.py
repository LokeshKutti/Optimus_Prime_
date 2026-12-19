"""Voice Profiles: a small window to see who is enrolled, and to enroll people.

Shows how many people are enrolled, who they are (owner / member), who is
verified right now, and the enrollment prompts. All rules (who may add,
re-enroll or remove) live in ``SpeakerEnrollmentService``; this window only
shows what the service allows. Progress arrives as events through
``QtEventBridge`` (GUI-thread safe).
"""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.application.services.speaker_enrollment_service import SpeakerEnrollmentService
from app.core.errors import OptimusError
from app.core.interfaces.speaker_verification import ProfileSummary
from app.domain.events.base import Event
from app.domain.events.system_events import SpeakerVerificationCompleted, StateChanged
from app.domain.events.voice_events import (
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentProgress,
    SpeakerEnrollmentStarted,
    SpeakerProfileStatusChanged,
    SpeechActivityChanged,
    SpeechEngineStatusChanged,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import SpeakerRole
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import STATE_COLORS

logger = logging.getLogger(__name__)

_OK = STATE_COLORS[AppState.ACTIVE]
_WARN = STATE_COLORS[AppState.INTERFACE_READY]
_BAD = STATE_COLORS[AppState.SUSPENDED]


def _enrolled_on(created_at: str) -> str:
    try:
        return datetime.fromisoformat(created_at).strftime("%d %b %Y")
    except ValueError:
        return created_at[:10]


class ProfilesDialog(QDialog):
    def __init__(self, *, enrollment: SpeakerEnrollmentService, bridge: QtEventBridge, activation_hint: str,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Voice profiles")
        self.setMinimumWidth(460)
        self._enrollment = enrollment
        self._activation_hint = activation_hint

        self.count_label = QLabel("")
        self.count_label.setObjectName("title")
        self.verified_label = QLabel("")
        self.verified_label.setWordWrap(True)
        self.profile_list = QListWidget()
        self.profile_list.setMaximumHeight(140)
        self.profile_list.currentItemChanged.connect(lambda *_: self.refresh())

        self.add_button = QPushButton("Enroll my voice")
        self.add_button.clicked.connect(self._add)
        self.reenroll_button = QPushButton("Re-enroll")
        self.reenroll_button.clicked.connect(self._reenroll)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self._remove)
        buttons = QHBoxLayout()
        for button in (self.add_button, self.reenroll_button, self.remove_button):
            buttons.addWidget(button)

        self.prompt_label = QLabel("")
        self.prompt_label.setObjectName("announcement")
        self.prompt_label.setWordWrap(True)
        self.prompt_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        self.feedback_label = QLabel("")
        self.feedback_label.setWordWrap(True)
        self.cancel_button = QPushButton("Cancel enrollment")
        self.cancel_button.clicked.connect(lambda: self._enrollment.cancel_enrollment("Enrollment cancelled"))
        note = QLabel("Enrollment asks for 12 short recordings (about one minute). Only an encrypted "
                      "voiceprint is kept on this computer, never the recordings.")
        note.setObjectName("subtitle")
        note.setWordWrap(True)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.cancel_button)
        bottom.addStretch(1)
        bottom.addWidget(close)

        layout = QVBoxLayout(self)
        for widget in (self.count_label, self.verified_label, self.profile_list):
            layout.addWidget(widget)
        layout.addLayout(buttons)
        for widget in (self.prompt_label, self.progress, self.feedback_label, note):
            layout.addWidget(widget)
        layout.addLayout(bottom)

        bridge.event_received.connect(self._on_event)
        self.refresh()

    # ------------------------------------------------------------ display

    def _selected(self) -> ProfileSummary | None:
        item = self.profile_list.currentItem()
        if item is None:
            return None
        return self._enrollment.profile_info().find(str(item.data(Qt.ItemDataRole.UserRole)))

    def refresh(self) -> None:
        info = self._enrollment.profile_info()
        enrolling = self._enrollment.enrolling
        count = len(info.profiles)
        if count:
            self.count_label.setText(f"{count} {'person' if count == 1 else 'people'} enrolled")
        else:
            self.count_label.setText("Nobody enrolled yet")

        selected_id = getattr(self._selected(), "profile_id", "")
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for profile in info.profiles:
            star = "\u2605" if profile.role is SpeakerRole.OWNER else "\u25cf"
            item = QListWidgetItem(f"{star}  {profile.name}  \u00b7  {profile.role.value}  \u00b7  "
                                   f"enrolled {_enrolled_on(profile.created_at)}")
            item.setData(Qt.ItemDataRole.UserRole, profile.profile_id)
            self.profile_list.addItem(item)
            if profile.profile_id == selected_id:
                self.profile_list.setCurrentItem(item)
        self.profile_list.blockSignals(False)
        if not info.enrolled and info.message and "UNUSABLE" in info.message:
            self.feedback_label.setText(f'<span style="color:{_BAD}">{info.message}</span>')

        speaker = self._enrollment.verified_speaker()
        if speaker is not None:
            self.verified_label.setText(
                f'<span style="color:{_OK}">\u25cf</span> Verified now: <b>{speaker.name}</b> ({speaker.role.value})')
        elif count:
            self.verified_label.setText(
                f"To add, re-enroll or remove people, the owner says \u201c{self._activation_hint}\u201d first.")
        else:
            self.verified_label.setText("The first person to enroll becomes the owner of this computer.")

        add_allowed, add_reason = self._enrollment.can_add_person()
        self.add_button.setText("Add person\u2026" if count else "Enroll my voice")
        self.add_button.setEnabled(add_allowed and not enrolling)
        self.add_button.setToolTip(add_reason)
        selected = self._selected()
        re_allowed, re_reason = (self._enrollment.can_reenroll(selected.profile_id) if selected
                                 else (False, "Select a person first"))
        rm_allowed, rm_reason = (self._enrollment.can_remove(selected.profile_id) if selected
                                 else (False, "Select a person first"))
        self.reenroll_button.setEnabled(re_allowed and not enrolling)
        self.reenroll_button.setToolTip(re_reason)
        self.remove_button.setEnabled(rm_allowed and not enrolling)
        self.remove_button.setToolTip(rm_reason)
        self.cancel_button.setVisible(enrolling)

    # ------------------------------------------------------------ actions

    def _add(self) -> None:
        first = not self._enrollment.is_enrolled()
        title = "Your name" if first else "Add person"
        label = "Your name (you will be the owner):" if first else "Name of the person to enroll:"
        name, ok = QInputDialog.getText(self, title, label)
        if not ok:
            return
        self._run(lambda: self._enrollment.start_enrollment(name))

    def _reenroll(self) -> None:
        selected = self._selected()
        if selected is not None:
            self._run(lambda: self._enrollment.start_enrollment(profile_id=selected.profile_id))

    def _remove(self) -> None:
        selected = self._selected()
        if selected is None:
            return
        answer = QMessageBox.question(self, "Remove voice profile",
                                      f"Remove {selected.name}'s voice profile? They will no longer be able "
                                      "to activate the assistant.")
        if answer == QMessageBox.StandardButton.Yes:
            self._run(lambda: self._enrollment.delete_profile(selected.profile_id))
            self.feedback_label.setText(f"{selected.name}'s voice profile was removed.")

    def _run(self, action) -> None:  # type: ignore[no-untyped-def]
        try:
            action()
        except OptimusError as exc:
            self.feedback_label.setText(f'<span style="color:{_WARN}">{exc}</span>')
        self.refresh()

    # ------------------------------------------------------------ events

    def _on_event(self, event: Event) -> None:
        if isinstance(event, SpeakerEnrollmentStarted):
            self.progress.setRange(0, event.total_samples)
            self.progress.setValue(0)
            self.progress.setVisible(True)
            self.feedback_label.setText(f"Recording {event.name}'s voice. Say the words below, normally:")
            self.prompt_label.setText(f"\u201c{event.prompt}\u201d")
        elif isinstance(event, SpeakerEnrollmentProgress):
            self.progress.setValue(event.samples_done)
            color = _OK if event.accepted else _WARN
            self.feedback_label.setText(f'<span style="color:{color}">{event.message}</span>')
            self.prompt_label.setText(f"\u201c{event.next_prompt}\u201d" if event.next_prompt
                                      else "Building the voice profile\u2026")
        elif isinstance(event, SpeakerEnrollmentCompleted):
            self.progress.setVisible(False)
            self.prompt_label.setText("")
            color = _OK if event.success else _BAD
            title = "Enrollment complete" if event.success else "Enrollment not completed"
            detail = event.message.split(" | ")[0]  # the consistency numbers stay in the log
            self.feedback_label.setText(f'<span style="color:{color}">{title}</span>: {detail}')
        elif isinstance(event, SpeechActivityChanged):
            if self._enrollment.enrolling and event.speaking:
                self.feedback_label.setText("Hearing you\u2026")
            return
        elif not isinstance(event, (SpeakerProfileStatusChanged, SpeechEngineStatusChanged,
                                    SpeakerVerificationCompleted, StateChanged)):
            return
        self.refresh()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt naming
        # Closing the window stops a running enrollment (it must never continue unseen).
        self._enrollment.cancel_enrollment("Enrollment cancelled: the profiles window was closed")
        super().closeEvent(event)
