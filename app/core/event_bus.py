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

Ordering guarantee
------------------
If a handler publishes a new event while another event is being delivered
(on the same thread), the new event is QUEUED and delivered after the current
one has reached every subscriber. So every subscriber sees events in the order
they were published. Without this, a nested StateChanged(-> ACTIVE) could
reach the UI *before* the outer StateChanged(-> AUTHENTICATING), and the UI
would end up showing the wrong state.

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
from collections import defaultdict, deque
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
        # Per-thread delivery queue: each thread has its own (see "Ordering guarantee").
        self._local = threading.local()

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
        """Deliver ``event`` to all matching handlers. Returns the number of handler failures.

        When called from inside a handler, the event is queued and delivered as
        soon as the current delivery finishes (its failures are then counted by
        the outermost ``publish`` call, so the nested call returns 0).
        """
        queue: deque[Event] | None = getattr(self._local, "queue", None)
        if queue is not None:  # we are already delivering on this thread
            queue.append(event)
            return 0

        queue = deque([event])
        self._local.queue = queue
        failures = 0
        try:
            while queue:
                failures += self._deliver(queue.popleft())
        finally:
            self._local.queue = None
        return failures

    def _deliver(self, event: Event) -> int:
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
