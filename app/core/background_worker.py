"""A single background thread that runs submitted jobs one at a time.

Phase 3 uses ONE worker ("voice-inference") for both models, because:
* the UI thread must never wait for a model (seconds of CPU);
* two models running at once on a 4-core laptop would slow each other down;
* each model object is then only ever used by one thread.

If jobs pile up (the CPU is too slow), the OLDEST pending job is dropped,
so the assistant reacts to what was said most recently.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable

logger = logging.getLogger(__name__)

Job = Callable[[], None]


class BackgroundWorker:
    def __init__(self, name: str, max_pending: int = 4) -> None:
        self._name = name
        self._max_pending = max_pending
        self._jobs: deque[tuple[str, Job]] = deque()
        self._condition = threading.Condition()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self.dropped_jobs = 0

    def start(self) -> None:
        with self._condition:
            if self._thread is not None:
                return
            self._stopping = False
            self._thread = threading.Thread(target=self._run, name=self._name, daemon=True)
            self._thread.start()

    def submit(self, label: str, job: Job) -> bool:
        """Queue ``job``. Returns False if the worker is stopping (job not queued)."""
        with self._condition:
            if self._stopping:
                return False
            if len(self._jobs) >= self._max_pending:
                dropped, _ = self._jobs.popleft()
                self.dropped_jobs += 1
                logger.warning("%s overloaded: dropped pending job %r", self._name, dropped)
            self._jobs.append((label, job))
            self._condition.notify()
        return True

    def stop(self, timeout: float = 10.0) -> None:
        """Discard pending jobs, let the current one finish, and stop the thread."""
        with self._condition:
            self._stopping = True
            self._jobs.clear()
            self._condition.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout)
            if thread.is_alive():
                logger.error("%s did not stop within %.1f s (a model call is still running)",
                             self._name, timeout)
        self._thread = None

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._jobs and not self._stopping:
                    self._condition.wait()
                if self._stopping:
                    return
                label, job = self._jobs.popleft()
            try:
                job()
            except Exception:  # noqa: BLE001 - one failing job must not kill the worker
                logger.exception("%s: job %r failed", self._name, label)
