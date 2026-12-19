"""Bridges the thread-agnostic EventBus to Qt's GUI thread.

Problem: future voice/camera modules publish events from background threads,
but Qt widgets may ONLY be modified on the GUI (main) thread. Touching a
widget from another thread can crash the app at random.

Solution: this QObject lives on the GUI thread. Its bus handler only *emits a
signal*. When a signal is emitted from a different thread, Qt automatically
queues the call (``Qt.QueuedConnection``), so every connected slot runs safely
on the GUI thread.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QObject, Signal

from app.core.event_bus import EventBus
from app.domain.events.base import Event


class QtEventBridge(QObject):
    event_received = Signal(object)  # carries any Event instance

    def __init__(self, event_bus: EventBus, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._unsubscribe: Callable[[], None] = event_bus.subscribe(Event, self.event_received.emit)

    def close(self) -> None:
        """Stop forwarding events (call before the Qt application quits)."""
        self._unsubscribe()
