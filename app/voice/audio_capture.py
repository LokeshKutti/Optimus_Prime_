"""Microphone capture on a background thread with automatic reconnection.

Lifecycle
---------
    start() --> [capture thread]
                  loop until stop():
                      find + open device   (fails -> UNAVAILABLE, wait, retry)
                      CONNECTED
                      read chunks -> validate -> queue   (all zeros -> SILENT)
                      read error -> DISCONNECTED, close, retry
                  close stream -> STOPPED
    stop()  --> signal + join (microphone released before stop() returns)

Consumers call ``get_chunk(timeout)`` from their own thread. ``start()`` never
blocks on hardware, so it is safe to call from the UI thread.

Privacy: audio exists only in this bounded in-memory queue (a few seconds at
most). Nothing is written to disk.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from app.core.errors import AudioDeviceError
from app.domain.models.voice import MicrophoneStatus
from app.voice.audio_config import AudioConfig
from app.voice.audio_devices import AudioBackend, AudioInputStream, select_input_device

logger = logging.getLogger(__name__)

# (status, device_name, message) -> None. Called from the capture thread.
StatusCallback = Callable[[MicrophoneStatus, str, str], None]


@dataclass(frozen=True)
class AudioChunk:
    samples: NDArray[np.int16]   # mono, length == AudioConfig.chunk_samples
    captured_at: float           # time.monotonic() when read


def validate_chunk(samples: object, expected_samples: int) -> NDArray[np.int16] | None:
    """Return a clean mono int16 array, or None if the chunk is unusable.

    We do NOT silently convert float audio: the model needs raw int16 PCM, and
    a float array would give meaningless scores without any error.
    """
    if not isinstance(samples, np.ndarray) or samples.size == 0:
        return None
    if samples.dtype != np.int16:
        return None
    samples = samples.reshape(-1)
    if samples.shape[0] != expected_samples:
        return None
    return samples


class AudioCapture:
    """Owns the one microphone stream of the application."""

    # Only one AudioCapture may hold a stream at a time, process-wide, so two
    # components can never compete for the microphone.
    _microphone_lock = threading.Lock()

    def __init__(
        self,
        backend: AudioBackend,
        config: AudioConfig,
        on_status: StatusCallback,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._backend = backend
        self._config = config
        self._on_status = on_status
        self._clock = clock
        self._queue: queue.Queue[AudioChunk] = queue.Queue(maxsize=config.queue_max_chunks)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lifecycle_lock = threading.Lock()
        self._owns_microphone = False
        self._last_status: MicrophoneStatus | None = None
        self._stop_reason = "Microphone closed"
        self.device_name = ""
        self.dropped_chunks = 0     # invalid chunks (diagnostics)
        self.overflow_chunks = 0    # chunks discarded because the consumer fell behind

    # ------------------------------------------------------------- control

    @property
    def is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def start(self) -> None:
        """Start capturing in the background. No-op if already running."""
        with self._lifecycle_lock:
            if self.is_running:
                return
            if not AudioCapture._microphone_lock.acquire(blocking=False):
                raise AudioDeviceError("Another AudioCapture is already using the microphone")
            self._owns_microphone = True
            self._stop.clear()
            self._clear_queue()
            self._last_status = None  # report the first status of this run even if it repeats
            self._thread = threading.Thread(target=self._run, name="audio-capture", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 3.0, reason: str = "Microphone closed") -> None:
        """Stop capturing and release the microphone. Safe to call repeatedly.

        ``reason`` becomes the message of the final STOPPED status.
        """
        with self._lifecycle_lock:
            thread = self._thread
            self._stop_reason = reason
            self._stop.set()
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout)
                if thread.is_alive():
                    logger.error("Audio capture thread did not stop within %.1f s", timeout)
            self._thread = None
            self._clear_queue()
            if self._owns_microphone:
                self._owns_microphone = False
                AudioCapture._microphone_lock.release()

    def get_chunk(self, timeout: float) -> AudioChunk | None:
        """Next captured chunk, or None if none arrived within ``timeout`` seconds."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    # ------------------------------------------------------- capture thread

    def _run(self) -> None:
        refresh = False
        try:
            while not self._stop.is_set():
                stream = self._open(refresh)
                if stream is None:
                    refresh = True  # rescan hardware on the next attempt
                    self._stop.wait(self._config.reconnect_interval_seconds)
                    continue
                refresh = False
                try:
                    self._read_loop(stream)
                finally:
                    stream.close()
                if not self._stop.is_set():
                    refresh = True
                    self._stop.wait(self._config.reconnect_interval_seconds)
        except Exception as exc:  # noqa: BLE001 - last line of defence for this thread
            logger.exception("Audio capture thread crashed")
            self._report(MicrophoneStatus.UNAVAILABLE, f"Audio capture crashed: {exc}")
        finally:
            self._report(MicrophoneStatus.STOPPED, self._stop_reason)

    def _open(self, refresh: bool) -> AudioInputStream | None:
        self._report(MicrophoneStatus.CONNECTING, "Opening microphone...")
        try:
            devices = self._backend.list_input_devices(refresh=refresh)
            device = select_input_device(devices, self._config.device)
            stream = self._backend.open_input_stream(
                device,
                sample_rate=self._config.sample_rate,
                channels=self._config.channels,
                chunk_samples=self._config.chunk_samples,
            )
        except AudioDeviceError as exc:
            logger.warning("Microphone unavailable: %s", exc)
            self._report(MicrophoneStatus.UNAVAILABLE, str(exc))
            return None
        self.device_name = device.name
        self._report(MicrophoneStatus.CONNECTED, f"Listening on {device.name}")
        return stream

    def _read_loop(self, stream: AudioInputStream) -> None:
        expected = self._config.chunk_samples
        silent_since: float | None = None
        while not self._stop.is_set():
            try:
                raw, overflowed = stream.read(expected)
            except AudioDeviceError as exc:
                logger.warning("Microphone disconnected: %s", exc)
                self._report(MicrophoneStatus.DISCONNECTED, f"Microphone lost ({exc}); reconnecting...")
                return
            if overflowed:
                logger.debug("Input overflow reported by the audio driver")

            samples = validate_chunk(raw, expected)
            if samples is None:
                self.dropped_chunks += 1
                if self.dropped_chunks in (1, 10, 100) or self.dropped_chunks % 1000 == 0:
                    logger.warning("Dropped invalid audio chunk (total %d)", self.dropped_chunks)
                continue

            now = self._clock()
            if not samples.any():  # every sample is exactly 0: muted / blocked microphone
                silent_since = silent_since if silent_since is not None else now
                if now - silent_since >= self._config.silence_warning_seconds:
                    self._report(
                        MicrophoneStatus.SILENT,
                        "Microphone delivers only silence: check mute switch and Windows microphone privacy",
                    )
            else:
                silent_since = None
                self._report(MicrophoneStatus.CONNECTED, f"Listening on {self.device_name}")

            self._enqueue(AudioChunk(samples=samples, captured_at=now))

    def _enqueue(self, chunk: AudioChunk) -> None:
        try:
            self._queue.put_nowait(chunk)
        except queue.Full:
            # Consumer fell behind: drop the OLDEST chunk so latency stays bounded.
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self.overflow_chunks += 1
            if self.overflow_chunks in (1, 10, 100) or self.overflow_chunks % 1000 == 0:
                logger.warning("Audio queue full; dropped oldest chunk (total %d)", self.overflow_chunks)
            self._queue.put_nowait(chunk)

    # ------------------------------------------------------------ helpers

    def _report(self, status: MicrophoneStatus, message: str) -> None:
        """Notify only on CHANGES, so a stream does not emit an event per chunk."""
        if status is self._last_status:
            return
        self._last_status = status
        try:
            self._on_status(status, self.device_name, message)
        except Exception:  # noqa: BLE001 - a broken listener must not kill capture
            logger.exception("Microphone status callback failed")

    def _clear_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return
