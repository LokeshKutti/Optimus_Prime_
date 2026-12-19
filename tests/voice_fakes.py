"""Test doubles for the voice pipeline: no microphone, no model files needed.

FakeAudioBackend  - scripted microphone: feed chunks or errors, change devices.
FakeWakeWordProvider - scores chunks by their content:
      samples == WAKE_MARKER       -> wake score 0.9
      samples == ACTIVATION_MARKER -> activation score 0.9
      anything else                -> 0.01
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable, Mapping

import numpy as np
from numpy.typing import NDArray

from app.core.errors import AudioDeviceError
from app.domain.models.voice import PhraseId
from app.voice.audio_devices import InputDevice

CHUNK = 1280
WAKE_MARKER = 1000
ACTIVATION_MARKER = 2000
BACKGROUND = 3  # quiet but non-zero "room noise"


def chunk(value: int = BACKGROUND, size: int = CHUNK) -> NDArray[np.int16]:
    return np.full(size, value, dtype=np.int16)


def wait_until(predicate: Callable[[], bool], timeout: float = 3.0, interval: float = 0.01) -> bool:
    """Poll until ``predicate()`` is true. Tests use it for background-thread results."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


class FakeStream:
    """Returns scripted items; when empty, background noise every ``period`` seconds."""

    def __init__(self, period: float = 0.002, background: int = BACKGROUND) -> None:
        self.background = background
        self.items: queue.Queue[object] = queue.Queue()
        self.closed = False
        self.reads = 0
        self._period = period

    def read(self, frames: int) -> tuple[NDArray[np.int16], bool]:
        if self.closed:
            raise AudioDeviceError("stream closed")
        self.reads += 1
        try:
            item = self.items.get(timeout=self._period)
        except queue.Empty:
            return chunk(self.background, frames), False
        if isinstance(item, Exception):
            raise item
        return item, False  # type: ignore[return-value]

    def close(self) -> None:
        self.closed = True


class FakeAudioBackend:
    def __init__(self, devices: list[InputDevice] | None = None) -> None:
        self.devices = devices if devices is not None else [
            InputDevice(0, "Sound Mapper", 2, 44100.0, is_default=False),
            InputDevice(1, "Microphone Array (Realtek)", 2, 44100.0, is_default=True),
        ]
        self.open_error: Exception | None = None
        self.background = BACKGROUND  # value of the "room noise" between scripted chunks; 0 = silence
        self.streams: list[FakeStream] = []
        self.refresh_calls = 0
        self.opened_with: list[tuple[int, int, int, int]] = []
        self._lock = threading.Lock()

    @property
    def current(self) -> FakeStream:
        return self.streams[-1]

    def list_input_devices(self, refresh: bool = False) -> list[InputDevice]:
        if refresh:
            self.refresh_calls += 1
        return list(self.devices)

    def open_input_stream(
        self, device: InputDevice, *, sample_rate: int, channels: int, chunk_samples: int
    ) -> FakeStream:
        with self._lock:
            if self.open_error is not None:
                raise self.open_error
            stream = FakeStream(background=self.background)
            self.streams.append(stream)
            self.opened_with.append((device.index, sample_rate, channels, chunk_samples))
            return stream

    def feed(self, *items: object) -> None:
        for item in items:
            self.current.items.put(item)

    @property
    def open_streams(self) -> int:
        return sum(1 for s in self.streams if not s.closed)


class FakeWakeWordProvider:
    name = "fake"
    sample_rate = 16000
    frame_samples = CHUNK

    def __init__(self, *, stand_in: bool = False) -> None:
        self.stand_in = stand_in
        self.reset_calls = 0
        self.predict_calls = 0
        self.closed = False
        self.fail_with: Exception | None = None
        self.scores_override: dict[str, float] | None = None

    @property
    def phrase_ids(self) -> frozenset[str]:
        return frozenset(p.value for p in PhraseId)

    def model_label(self, phrase_id: str) -> str:
        return f"fake_{phrase_id}"

    def is_stand_in(self, phrase_id: str) -> bool:
        return self.stand_in

    def predict(self, samples: NDArray[np.int16]) -> Mapping[str, float]:
        self.predict_calls += 1
        if self.fail_with is not None:
            raise self.fail_with
        if self.scores_override is not None:
            return dict(self.scores_override)
        value = int(samples[0])
        return {
            PhraseId.WAKE.value: 0.9 if value == WAKE_MARKER else 0.01,
            PhraseId.ACTIVATION.value: 0.9 if value == ACTIVATION_MARKER else 0.01,
        }

    def reset(self) -> None:
        self.reset_calls += 1

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------- Phase 3 fakes
#
# "Voices" are constant-amplitude chunks: the fake embedder recognises the
# speaker from the loudest sample, the fake transcriber returns scripted text.

OWNER_VOICE = 3000
MEMBER_VOICE = 4500
STRANGER_VOICE = 6000
CLIPPED_VOICE = 32767
DIMENSIONS = 8


def voice_vector(value: int) -> np.ndarray:
    vector = np.zeros(DIMENSIONS, dtype=np.float32)
    vector[{OWNER_VOICE: 0, STRANGER_VOICE: 1, MEMBER_VOICE: 3}.get(value, 2)] = 1.0
    return vector


def sentence(voice: int = OWNER_VOICE, seconds: float = 2.0, silence_seconds: float = 1.0) -> list:
    """Chunks of 'speech' followed by enough quiet to end the sentence."""
    speech = [chunk(voice) for _ in range(int(seconds / 0.08))]
    return speech + [chunk(BACKGROUND) for _ in range(int(silence_seconds / 0.08))]


class FakeEmbedder:
    name = "fake-ecapa"
    model_id = "fake/ecapa"

    def __init__(self) -> None:
        self.loaded = False
        self.closed = False
        self.load_error: Exception | None = None
        self.embed_calls = 0

    def load(self) -> None:
        if self.load_error is not None:
            raise self.load_error
        self.loaded = True

    def embed(self, samples: NDArray[np.int16], sample_rate: int) -> np.ndarray:
        self.embed_calls += 1
        return voice_vector(int(np.max(np.abs(samples.astype(np.int32)))))

    def close(self) -> None:
        self.closed = True


class MemoryProtector:
    """Stand-in for DPAPI: reversible, and detects tampering via a prefix."""

    PREFIX = b"FAKE-ENCRYPTED:"

    def protect(self, data: bytes) -> bytes:
        return self.PREFIX + data[::-1]

    def unprotect(self, data: bytes) -> bytes:
        from app.core.errors import SpeakerProfileError

        if not data.startswith(self.PREFIX):
            raise SpeakerProfileError("integrity check failed")
        return data[len(self.PREFIX):][::-1]


class FakeTranscriber:
    name = "fake-whisper"

    def __init__(self, text: str = "Open Google Chrome.") -> None:
        self.text = text
        self.delay = 0.0
        self.load_error: Exception | None = None
        self.fail_with: Exception | None = None
        self.loaded = False
        self.closed = False
        self.calls = 0
        self.hotwords: list[str] = []

    def load(self) -> None:
        if self.load_error is not None:
            raise self.load_error
        self.loaded = True

    def transcribe(self, samples: NDArray[np.int16], sample_rate: int, *,  # type: ignore[no-untyped-def]
                   hotwords: str = "", prompt: str = ""):
        from app.core.interfaces.speech_recognition import Transcript

        self.calls += 1
        self.hotwords.append(hotwords)
        if self.delay:
            time.sleep(self.delay)
        if self.fail_with is not None:
            raise self.fail_with
        return Transcript(self.text, "en")

    def close(self) -> None:
        self.closed = True
