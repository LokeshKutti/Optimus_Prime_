"""Live wake-word detection level with its threshold, for tuning and feedback."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QProgressBar, QVBoxLayout, QWidget


class LevelMeter(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(8)
        self._label = QLabel("Detection level: (not listening)")
        self._label.setObjectName("subtitle")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(3)
        layout.addWidget(self._label)
        layout.addWidget(self._bar)

    def set_level(self, phrase: str, score: float, threshold: float) -> None:
        self._bar.setValue(int(round(score * 100)))
        color = "#27c281" if score >= threshold else "#3d7bd9"
        self._bar.setStyleSheet(f"QProgressBar::chunk {{ background-color: {color}; border-radius: 3px; }}")
        self._label.setText(f"Detection level ({phrase}): {score:.2f} / threshold {threshold:.2f}")

    def clear(self, text: str = "(not listening)") -> None:
        self._bar.setValue(0)
        self._label.setText(f"Detection level: {text}")

    @property
    def text(self) -> str:
        return self._label.text()
