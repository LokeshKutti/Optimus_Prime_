"""A coloured dot with a label, e.g. 'Microphone: not connected'."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from app.ui.theme import INDICATOR_OFF


class StatusIndicator(QWidget):
    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._name = name
        self._dot = QLabel()
        self._dot.setFixedSize(12, 12)
        self._text = QLabel()
        self._text.setWordWrap(True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.addWidget(self._dot)
        layout.addWidget(self._text, stretch=1)
        self.set_status("Unknown", INDICATOR_OFF)

    def set_status(self, text: str, color: str) -> None:
        self._dot.setStyleSheet(f"background-color: {color}; border-radius: 6px;")
        self._text.setText(f"<b>{self._name}:</b> {text}")

    @property
    def text(self) -> str:
        return self._text.text()
