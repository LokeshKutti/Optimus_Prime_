"""Tests 3 and 11: audio capture lifecycle, invalid chunks, disconnection and recovery."""

from __future__ import annotations

import threading
from collections.abc import Iterator

import numpy as np
import pytest

from app.core.errors import AudioDeviceError, MicrophoneNotFoundError
from app.domain.models.voice import MicrophoneStatus
from app.voice.audio_capture import AudioCapture, validate_chunk
from app.voice.audio_config import AudioConfig
from tests.voice_fakes import CHUNK, FakeAudioBackend, chunk, wait_until


class StatusLog:
    def __init__(self) -> None:
        self.items: list[tuple[MicrophoneStatus, str, str]] = []
        self._lock = threading.Lock()

    def __call__(self, status: MicrophoneStatus, device: str, message: str) -> None:
        with self._lock:
            self.items.append((status, device, message))

    @property
    def statuses(self) -> list[MicrophoneStatus]:
        with self._lock:
            return [s for s, _, _ in self.items]


CONFIG = AudioConfig(reconnect_interval_seconds=0.02, silence_warning_seconds=0.05, queue_max_chunks=5)


@pytest.fixture
def backend() -> FakeAudioBackend:
    return FakeAudioBackend()


@pytest.fixture
def status() -> StatusLog:
    return StatusLog()


@pytest.fixture
def capture(backend: FakeAudioBackend, status: StatusLog) -> Iterator[AudioCapture]:
    cap = AudioCapture(backend, CONFIG, status)
    yield cap
    cap.stop()


# ---- validation ----

def test_validate_chunk_accepts_int16_of_right_length() -> None:
    assert validate_chunk(chunk(5), CHUNK) is not None
    assert validate_chunk(chunk(5).reshape(-1, 1), CHUNK) is not None  # (frames, 1) column is flattened


@pytest.mark.parametrize(
    "bad",
    [np.array([], dtype=np.int16), np.zeros(CHUNK, dtype=np.float32), np.zeros(100, dtype=np.int16), None, b"raw"],
)
def test_validate_chunk_rejects_corrupted_input(bad: object) -> None:
    assert validate_chunk(bad, CHUNK) is None


# ---- lifecycle ----

def test_start_opens_default_device_with_model_format(capture: AudioCapture, backend: FakeAudioBackend,
                                                     status: StatusLog) -> None:
    capture.start()
    assert wait_until(lambda: MicrophoneStatus.CONNECTED in status.statuses)
    assert backend.opened_with == [(1, 16000, 1, 1280)]
    assert capture.device_name == "Microphone Array (Realtek)"
    assert capture.get_chunk(timeout=1.0) is not None


def test_stop_releases_microphone_and_reports_reason(capture: AudioCapture, backend: FakeAudioBackend,
                                                     status: StatusLog) -> None:
    capture.start()
    assert wait_until(lambda: backend.open_streams == 1)
    capture.stop(reason="Microphone off (test)")
    assert not capture.is_running
    assert backend.open_streams == 0
    assert status.items[-1][0] is MicrophoneStatus.STOPPED
    assert status.items[-1][2] == "Microphone off (test)"


def test_start_twice_does_not_open_a_second_stream(capture: AudioCapture, backend: FakeAudioBackend) -> None:
    capture.start()
    capture.start()
    assert wait_until(lambda: backend.open_streams == 1)
    assert len(backend.streams) == 1


def test_two_captures_cannot_share_the_microphone(capture: AudioCapture, backend: FakeAudioBackend,
                                                  status: StatusLog) -> None:
    capture.start()
    other = AudioCapture(backend, CONFIG, status)
    with pytest.raises(AudioDeviceError, match="already using"):
        other.start()
    capture.stop()
    other.start()  # allowed once the first one released it
    other.stop()


def test_stop_and_restart(capture: AudioCapture, backend: FakeAudioBackend) -> None:
    capture.start()
    capture.stop()
    capture.start()
    assert wait_until(lambda: len(backend.streams) == 2 and backend.open_streams == 1)


def test_invalid_chunks_are_dropped_not_forwarded(capture: AudioCapture, backend: FakeAudioBackend) -> None:
    capture.start()
    assert wait_until(lambda: backend.open_streams == 1)
    backend.feed(np.zeros(CHUNK, dtype=np.float32), np.array([], dtype=np.int16), chunk(77))
    assert wait_until(lambda: capture.dropped_chunks == 2)
    seen = [capture.get_chunk(0.5) for _ in range(20)]
    assert any(c is not None and c.samples[0] == 77 for c in seen)


def test_full_queue_drops_oldest_chunks(backend: FakeAudioBackend, status: StatusLog) -> None:
    cap = AudioCapture(backend, CONFIG, status)
    cap.start()
    try:
        assert wait_until(lambda: cap.overflow_chunks > 0)  # nobody consumes -> queue (5) overflows
    finally:
        cap.stop()


def test_all_zero_audio_reports_silent_microphone(capture: AudioCapture, backend: FakeAudioBackend,
                                                  status: StatusLog) -> None:
    backend.background = 0  # a muted microphone: continuous zeros, in real time
    capture.start()
    assert wait_until(lambda: MicrophoneStatus.SILENT in status.statuses)
    assert "privacy" in [m for s, _, m in status.items if s is MicrophoneStatus.SILENT][0]


# ---- missing / disconnected microphone ----

def test_missing_microphone_reports_unavailable_and_retries(backend: FakeAudioBackend, status: StatusLog) -> None:
    backend.devices = []
    cap = AudioCapture(backend, CONFIG, status)
    cap.start()  # must not raise or block
    try:
        assert wait_until(lambda: MicrophoneStatus.UNAVAILABLE in status.statuses)
        assert wait_until(lambda: backend.refresh_calls >= 2)  # keeps rescanning hardware
        backend.devices = [FakeAudioBackend().devices[1]]   # user plugs a mic in
        assert wait_until(lambda: MicrophoneStatus.CONNECTED in status.statuses)
    finally:
        cap.stop()


def test_disconnection_mid_stream_reconnects(capture: AudioCapture, backend: FakeAudioBackend,
                                            status: StatusLog) -> None:
    capture.start()
    assert wait_until(lambda: backend.open_streams == 1)
    first = backend.current
    backend.feed(AudioDeviceError("device unplugged"))
    assert wait_until(lambda: MicrophoneStatus.DISCONNECTED in status.statuses)
    assert first.closed
    assert wait_until(lambda: len(backend.streams) == 2 and backend.open_streams == 1)
    assert status.statuses[-1] is MicrophoneStatus.CONNECTED
    assert backend.refresh_calls >= 1


def test_open_failure_is_reported_with_message(backend: FakeAudioBackend, status: StatusLog) -> None:
    backend.open_error = AudioDeviceError("Device busy")
    cap = AudioCapture(backend, CONFIG, status)
    cap.start()
    try:
        assert wait_until(lambda: any("Device busy" in m for _, _, m in status.items))
    finally:
        cap.stop()


def test_wrong_configured_device_is_unavailable(backend: FakeAudioBackend, status: StatusLog) -> None:
    cap = AudioCapture(backend, AudioConfig(device="Blue Yeti", reconnect_interval_seconds=0.02), status)
    cap.start()
    try:
        assert wait_until(lambda: MicrophoneStatus.UNAVAILABLE in status.statuses)
        assert "Blue Yeti" in [m for s, _, m in status.items if s is MicrophoneStatus.UNAVAILABLE][0]
    finally:
        cap.stop()
    assert isinstance(MicrophoneNotFoundError("x"), AudioDeviceError)  # selection errors are device errors
