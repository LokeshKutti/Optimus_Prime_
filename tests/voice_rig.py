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
from app.domain.models.voice import ListeningMode, SpeakerRole, mode_for_state
from app.voice.speaker_verification.profile_store import SpeakerProfile, SpeakerProfileStore
from tests.conftest import copy_command_catalog
from tests.voice_fakes import (
    MEMBER_VOICE,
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

    def speak(self, voice: int = OWNER_VOICE, seconds: float = 2.0, text: str | None = None) -> None:
        """A recording (cut by the segmenter, checked by the fake embedder).

        ``text`` is what the fake speech model will "hear" in it.
        """
        assert wait_until(lambda: self.backend.open_streams == 1), "microphone not open"
        if text is not None:
            self.transcriber.text = text
        self.backend.feed(*sentence(voice, seconds))
        assert wait_until(lambda: self.backend.current.items.empty()), "audio not consumed"

    def wait_state(self, state: AppState, timeout: float = 3.0) -> None:
        """Wait for the state AND for the microphone to switch to that state's mode.

        The fake microphone delivers a whole sentence instantly, so speaking before the
        voice-worker has switched modes would put the sentence in the previous mode.
        """
        assert wait_until(lambda: self.state is state, timeout), f"still {self.state}"
        mode = mode_for_state(state)
        if mode in (ListeningMode.VERIFICATION, ListeningMode.DICTATION, ListeningMode.WAKE_PHRASE):
            assert wait_until(lambda: bool(self.log.of(ListeningModeChanged))
                              and self.log.of(ListeningModeChanged)[-1].mode is mode, timeout), \
                f"microphone not in {mode.value} mode"

    def wait_models_ready(self) -> None:
        verification = self.container.speaker_verification
        assert wait_until(lambda: self.container.speech_recognition.ready
                          and (verification is None or verification.ready)), "models not loaded"


OWNER_ID, MEMBER_ID = "owner-test", "member-test"


def _profile(profile_id: str, name: str, role: SpeakerRole, voice: int) -> SpeakerProfile:
    return SpeakerProfile(profile_id=profile_id, name=name, role=role,
                          embedding=tuple(float(v) for v in voice_vector(voice)),
                          model_id=FakeEmbedder.model_id, created_at="2026-12-19T10:00:00",
                          sample_count=12, min_sample_score=0.99)


def enroll_owner_profile(project_root: Path, *, with_member: bool = False) -> None:
    """Write encrypted profiles as if enrollment had already happened."""
    store = SpeakerProfileStore(project_root / "data" / "voice_profile.bin", MemoryProtector())
    profiles = [_profile(OWNER_ID, "Alex", SpeakerRole.OWNER, OWNER_VOICE)]
    if with_member:
        profiles.append(_profile(MEMBER_ID, "Sam", SpeakerRole.MEMBER, MEMBER_VOICE))
    store.save(profiles)


def make_rig(project_root: Path, *, enrolled: bool = True, sample_timeout: float = 5.0,
             extra_settings: str = "", with_member: bool = False, wake_engine: bool = True) -> Iterator[Rig]:
    """``wake_engine=False``: no wake-word models, so the phrases are heard by the (fake) speech model."""
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "settings.toml").write_text(
        TEST_SETTINGS.format(sample_timeout=sample_timeout) + extra_settings, encoding="utf-8")
    copy_command_catalog(project_root)
    if enrolled:
        enroll_owner_profile(project_root, with_member=with_member)
    backend, provider = FakeAudioBackend(), FakeWakeWordProvider()
    embedder, transcriber = FakeEmbedder(), FakeTranscriber()
    environ = {} if wake_engine else {"OPTIMUS_PHRASE_DETECTION": "speech"}
    container = build_container(
        project_root, environ=environ, configure_logs=False, audio_backend=backend,
        wake_word_provider=provider if wake_engine else None, speaker_embedder=embedder,
        transcriber=transcriber,
        data_protector=MemoryProtector())
    log = EventLog(container)
    container.start()
    rig = Rig(container, backend, provider, embedder, transcriber, log)
    rig.wait_models_ready()
    try:
        yield rig
    finally:
        container.shutdown()
