"""The whole back end, wired by the REAL bootstrap, with fake hardware and models.

Used by the Phase 2 and Phase 3 pipeline tests: real EventBus, StateManager,
services, threads, segmenter and verifier logic; fake microphone, wake-word
model, speaker embedder, transcriber and encryption.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.bootstrap import Container, build_container
from app.domain.events.base import Event
from app.domain.events.voice_events import ListeningModeChanged
from app.domain.models.app_state import AppState
from app.domain.models.voice import ListeningMode, mode_for_state
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore
from tests.voice_fakes import (
    OWNER_VOICE,
    FakeAudioBackend,
    FakeEmbedder,
    FakeTranscriber,
    FakeWakeWordProvider,
    MemoryProtector,
    chunk,
    sentence,
    voice_vector,
    wait_until,
)

TEST_SETTINGS = """
[ui]
simulation_enabled = true
[audio]
reconnect_interval_seconds = 0.05
# The fake microphone delivers scripted audio instantly (a real one: in real time),
# so allow a larger buffer than the production default of ~4 s.
queue_max_chunks = 500
[wake_word]
cooldown_seconds = 1.0
[speaker_verification]
sample_timeout_seconds = {sample_timeout}
"""


class EventLog:
    def __init__(self, container: Container) -> None:
        self._events: list[Event] = []
        self._lock = threading.Lock()
        container.event_bus.subscribe(Event, self._append)

    def _append(self, event: Event) -> None:
        with self._lock:
            self._events.append(event)

    def of(self, kind: type) -> list:
        with self._lock:
            return [e for e in self._events if isinstance(e, kind)]


@dataclass
class Rig:
    container: Container
    backend: FakeAudioBackend
    provider: FakeWakeWordProvider
    embedder: FakeEmbedder
    transcriber: FakeTranscriber
    log: EventLog

    @property
    def state(self) -> AppState:
        return self.container.state_manager.state

    def say(self, marker: int, frames: int = 3) -> None:
        """A wake phrase (scored by the fake wake-word model)."""
        assert wait_until(lambda: self.backend.open_streams == 1), "microphone not open"
        self.backend.feed(*[chunk(marker) for _ in range(frames)])

    def speak(self, voice: int = OWNER_VOICE, seconds: float = 2.0) -> None:
        """A sentence (cut by the segmenter, checked by the fake embedder)."""
        assert wait_until(lambda: self.backend.open_streams == 1), "microphone not open"
        self.backend.feed(*sentence(voice, seconds))
        assert wait_until(lambda: self.backend.current.items.empty()), "audio not consumed"

    def wait_state(self, state: AppState, timeout: float = 3.0) -> None:
        """Wait for the state AND for the microphone to switch to that state's mode.

        The fake microphone delivers a whole sentence instantly, so speaking before the
        voice-worker has switched modes would put the sentence in the previous mode.
        """
        assert wait_until(lambda: self.state is state, timeout), f"still {self.state}"
        mode = mode_for_state(state)
        if mode in (ListeningMode.VERIFICATION, ListeningMode.DICTATION):
            assert wait_until(lambda: bool(self.log.of(ListeningModeChanged))
                              and self.log.of(ListeningModeChanged)[-1].mode is mode, timeout), \
                f"microphone not in {mode.value} mode"

    def wait_models_ready(self) -> None:
        verification = self.container.speaker_verification
        assert wait_until(lambda: self.container.speech_recognition.ready
                          and (verification is None or verification.ready)), "models not loaded"


def enroll_owner_profile(project_root: Path) -> None:
    """Write an encrypted owner profile as if enrollment had already happened."""
    store = SpeakerProfileStore(project_root / "data" / "voice_profile.bin", MemoryProtector())
    store.save(SpeakerProfile(embedding=tuple(float(v) for v in voice_vector(OWNER_VOICE)),
                              model_id=FakeEmbedder.model_id, created_at="2026-12-19T10:00:00",
                              sample_count=5, min_sample_score=0.99))


def make_rig(project_root: Path, *, enrolled: bool = True, sample_timeout: float = 5.0,
             extra_settings: str = "") -> Iterator[Rig]:
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "settings.toml").write_text(
        TEST_SETTINGS.format(sample_timeout=sample_timeout) + extra_settings, encoding="utf-8")
    if enrolled:
        enroll_owner_profile(project_root)
    backend, provider = FakeAudioBackend(), FakeWakeWordProvider()
    embedder, transcriber = FakeEmbedder(), FakeTranscriber()
    container = build_container(
        project_root, environ={}, configure_logs=False, audio_backend=backend,
        wake_word_provider=provider, speaker_embedder=embedder, transcriber=transcriber,
        data_protector=MemoryProtector())
    log = EventLog(container)
    container.start()
    rig = Rig(container, backend, provider, embedder, transcriber, log)
    rig.wait_models_ready()
    try:
        yield rig
    finally:
        container.shutdown()
