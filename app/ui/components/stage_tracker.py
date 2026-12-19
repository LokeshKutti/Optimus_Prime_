"""Shows the three activation stages: STANDBY -> INTERFACE READY -> ACTIVE."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from app.domain.models.app_state import AppState
from app.ui.theme import STATE_COLORS

_STAGES: list[tuple[str, set[AppState]]] = [
    ("STANDBY", {AppState.STANDBY}),
    ("INTERFACE READY", {AppState.INTERFACE_READY, AppState.AUTHENTICATING}),
    ("ACTIVE", {AppState.ACTIVE, AppState.EXECUTING}),
]


class StageTracker(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._labels: list[QLabel] = []
        for index, (title, _) in enumerate(_STAGES):
            if index:
                arrow = QLabel("→")
                arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
                layout.addWidget(arrow)
            label = QLabel(title)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMinimumWidth(130)
            layout.addWidget(label)
            self._labels.append(label)

    def set_state(self, state: AppState) -> None:
        for label, (_, states) in zip(self._labels, _STAGES):
            if state in states:
                color = STATE_COLORS[state]
                label.setStyleSheet(
                    f"border: 2px solid {color}; color: {color}; border-radius: 6px;"
                    " padding: 6px; font-weight: 700;"
                )
            else:
                label.setStyleSheet(
                    "border: 1px solid #2a3040; color: #4f5668; border-radius: 6px; padding: 6px;"
                )
