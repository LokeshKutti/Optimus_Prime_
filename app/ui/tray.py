"""System-tray icon: lets the app run 'quietly' with no window open.

The tray icon colour follows the state, so microphone/assistant status stays
visible even when the window is hidden. Its menu gives the essential controls:
show window, voice profiles, microphone on/off, emergency stop, quit.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from app.core.interfaces.voice_control import MicrophoneControl
from app.domain.events.base import Event
from app.domain.events.system_events import StateChanged
from app.domain.models.app_state import AppState
from app.ui.qt_event_bridge import QtEventBridge
from app.ui.theme import STATE_COLORS


def _icon(color: str) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    painter.drawEllipse(6, 6, 52, 52)
    painter.setBrush(QColor("#10131a"))
    painter.drawEllipse(22, 22, 20, 20)
    painter.end()
    return QIcon(pixmap)


class AssistantTray(QSystemTrayIcon):
    def __init__(
        self,
        app_name: str,
        bridge: QtEventBridge,
        show_window: Callable[[], None],
        emergency_stop: Callable[[], None],
        quit_app: Callable[[], None],
        microphone: MicrophoneControl | None,
        parent: QWidget | None = None,
        open_profiles: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(_icon(STATE_COLORS[AppState.INITIALIZING]), parent)
        self._app_name = app_name
        self._microphone = microphone
        self.setToolTip(app_name)

        menu = QMenu()
        menu.addAction("Show window", show_window)
        if open_profiles is not None:
            menu.addAction("Voice profiles\u2026", open_profiles)
        self._mic_action: QAction | None = None
        if microphone is not None:
            self._mic_action = menu.addAction("", self._toggle_microphone)
            self._refresh_mic_action()
        menu.addAction("EMERGENCY STOP", emergency_stop)
        menu.addSeparator()
        menu.addAction("Quit", quit_app)
        self.setContextMenu(menu)
        self._menu = menu  # keep a Python reference (Qt does not own it)

        self.activated.connect(
            lambda reason: show_window() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
        )
        bridge.event_received.connect(self._on_event)

    def _on_event(self, event: Event) -> None:
        if isinstance(event, StateChanged):
            self.setIcon(_icon(STATE_COLORS[event.current]))
            self.setToolTip(f"{self._app_name}: {event.current.value}")

    def _toggle_microphone(self) -> None:
        assert self._microphone is not None
        self._microphone.set_microphone_enabled(not self._microphone.microphone_enabled)
        self._refresh_mic_action()

    def _refresh_mic_action(self) -> None:
        if self._mic_action is not None and self._microphone is not None:
            self._mic_action.setText(
                "Turn microphone OFF" if self._microphone.microphone_enabled else "Turn microphone ON"
            )
