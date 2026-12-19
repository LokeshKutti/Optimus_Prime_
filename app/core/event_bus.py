"""In-process publish/subscribe event bus.

How it works
------------
* ``subscribe(EventType, handler)`` registers a function for an event type.
* ``publish(event)`` calls every handler registered for ``type(event)``
  **and for its parent classes**: subscribing to ``Event`` receives everything,
  which is how the audit log and the UI event list work.
* Handlers run synchronously on the publisher's thread. Qt widgets must only
  be touched on the GUI thread, so the UI subscribes through
  ``app/ui/qt_event_bridge.py``, which hops threads safely.

Error policy
------------
If one handler raises, the bus logs the full traceback and keeps calling the
remaining handlers, so one faulty subscriber cannot silence the others. The
error is *logged*, not swallowed, and ``publish`` returns the number of
handlers that failed so callers and tests can check it.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Callable
from typing import TypeVar

from app.domain.events.base import Event

logger = logging.getLogger(__name__)

E = TypeVar("E", bound=Event)
Handler = Callable[[E], None]


class EventBus:
    """Thread-safe synchronous event bus."""

    def __init__(self) -> None:
        self._handlers: dict[type[Event], list[Callable[[Event], None]]] = defaultdict(list)
        self._lock = threading.RLock()

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> Callable[[], None]:
        """Register ``handler`` for ``event_type`` and its subclasses.

        Returns an *unsubscribe* function; call it to stop receiving events.
        """
        with self._lock:
            self._handlers[event_type].append(handler)  # type: ignore[arg-type]

        def unsubscribe() -> None:
            with self._lock:
                handlers = self._handlers.get(event_type, [])
                if handler in handlers:
                    handlers.remove(handler)  # type: ignore[arg-type]

        return unsubscribe

    def publish(self, event: Event) -> int:
        """Deliver ``event`` to all matching handlers. Returns the number of handler failures."""
        # Copy the handler list under the lock, then call handlers *outside* it,
        # so a handler may itself subscribe or publish without deadlocking.
        with self._lock:
            matching = [
                handler
                for event_type in type(event).__mro__  # the class and all its parents
                if isinstance(event_type, type) and issubclass(event_type, Event)
                for handler in self._handlers.get(event_type, [])
            ]

        logger.debug("Publishing %s from %s to %d handler(s)", event.name, event.source, len(matching))
        failures = 0
        for handler in matching:
            try:
                handler(event)
            except Exception:  # noqa: BLE001 - isolate faulty subscribers, but log loudly
                failures += 1
                logger.exception(
                    "Event handler %r failed while handling %s", handler, event.name
                )
        return failures
