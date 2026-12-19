"""Central animated 'core' of the assistant, drawn with QPainter.

Purely visual: it pulses slowly in STANDBY and faster when activated. It
receives a state via ``set_state`` and knows nothing else about the app.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget

from app.domain.models.app_state import AppState
from app.ui.theme import STATE_COLORS

# Pulse speed (radians per frame) for each state.
_PULSE_SPEED: dict[AppState, float] = {
    AppState.STANDBY: 0.03,
    AppState.INTERFACE_READY: 0.08,
    AppState.AUTHENTICATING: 0.15,
    AppState.ACTIVE: 0.06,
    AppState.EXECUTING: 0.2,
}


class AssistantVisualizer(QWidget):
    FRAME_MS = 33  # ~30 frames per second

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 320)
        self._state = AppState.INITIALIZING
        self._phase = 0.0
        self._burst = 0.0  # 1.0 right after a state change, fades to 0 (activation flash)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(self.FRAME_MS)

    def set_state(self, state: AppState) -> None:
        self._state = state
        self._burst = 1.0
        self.update()

    def _tick(self) -> None:
        self._phase += _PULSE_SPEED.get(self._state, 0.0)
        self._burst = max(0.0, self._burst - 0.03)
        self.update()  # schedules a repaint; Qt then calls paintEvent

    def paintEvent(self, event: object) -> None:  # noqa: N802 - Qt naming
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(STATE_COLORS[self._state])
        center = QPointF(self.width() / 2, self.height() / 2)
        # Outermost ring reaches about base * 1.7 (+ pulse/burst), so 0.2 keeps it inside the widget.
        base = min(self.width(), self.height()) * 0.2
        pulse = (math.sin(self._phase) + 1) / 2  # 0..1

        # Outer rings
        for i in range(3):
            ring = QColor(color)
            ring.setAlphaF(max(0.0, 0.45 - i * 0.13 + 0.25 * self._burst))
            painter.setPen(QPen(ring, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            radius = base * (1.25 + i * 0.22) + pulse * 6 + self._burst * 20 * (i + 1)
            painter.drawEllipse(center, radius, radius)

        # Glowing core
        gradient = QRadialGradient(center, base)
        inner = QColor(color)
        inner.setAlphaF(0.9)
        outer = QColor(color)
        outer.setAlphaF(0.05)
        gradient.setColorAt(0.0, inner)
        gradient.setColorAt(1.0, outer)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        core = base * (0.85 + 0.1 * pulse)
        painter.drawEllipse(center, core, core)

        # State name
        painter.setPen(QColor("#ffffff"))
        painter.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        painter.drawText(
            QRectF(0, center.y() - 15, self.width(), 30),
            Qt.AlignmentFlag.AlignCenter,
            self._state.value.replace("_", " "),
        )
        painter.end()
