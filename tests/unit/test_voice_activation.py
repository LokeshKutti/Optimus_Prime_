"""Tests 5-12 end to end: real StateManager, ActivationService, controller threads;
fake microphone and fake model only."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.application.services.speaker_verification_service import (
    BypassSpeakerVerifier,
    SpeakerVerificationService,
)
from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.base import Event
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    AssistantActivated,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningPhrasesChanged,
    MicrophoneStatusChanged,
    VoiceEngineStatusChanged,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import MicrophoneStatus, PhraseId
from app.voice.audio_capture import AudioCapture
from app.voice.audio_config import AudioConfig
from app.voice.voice_activation import VoiceActivationController, microphone_status_publisher
from app.voice.wake_word_engine import WakeWordEngine
from tests.voice_fakes import (
    ACTIVATION_MARKER,
    WAKE_MARKER,
    FakeAudioBackend,
    FakeWakeWordProvider,
    chunk,
    wait_until,
)


class EventLog:
    def __init__(self, bus: EventBus) -> None:
        self._events: list[Event] = []
        self._lock = threading.Lock()
        bus.subscribe(Event, self._append)

    def _append(self, event: Event) -> None:
        with self._lock:
            self._events.append(event)

    def of(self, kind: type) -> list:
        with self._lock:
            return [e for e in self._events if isinstance(e, kind)]


@dataclass
class Rig:
    bus: EventBus
    state: StateManager
    activation: ActivationService
    backend: FakeAudioBackend
    provider: FakeWakeWordProvider
    capture: AudioCapture
    voice: VoiceActivationController
    log: EventLog

    def say(self, marker: int, frames: int = 3) -> None:
        assert wait_until(lambda: self.backend.open_streams == 1), "microphone not open"
        self.backend.feed(*[chunk(marker) for _ in range(frames)])

    def wait_state(self, state: AppState) -> None:
        assert wait_until(lambda: self.state.state is state), f"still {self.state.state}"


@pytest.fixture
def rig() -> Iterator[Rig]:
    bus = EventBus()
    log = EventLog(bus)
    state = StateManager(bus)
    activation = ActivationService(state, bus, ActivationPolicy(interface_ready_timeout_seconds=30))
    SpeakerVerificationService(bus, BypassSpeakerVerifier()).start()
    backend = FakeAudioBackend()
    provider = FakeWakeWordProvider()
    capture = AudioCapture(backend, AudioConfig(reconnect_interval_seconds=0.02), microphone_status_publisher(bus))
    engine = WakeWordEngine(provider, {PhraseId.WAKE: 0.5, PhraseId.ACTIVATION: 0.5}, cooldown_seconds=1.0)
    voice = VoiceActivationController(
        bus, state, capture, engine,
        phrase_labels={PhraseId.WAKE: "OPTIMUS PRIME", PhraseId.ACTIVATION: "ROLL ON"},
        score_interval_seconds=0.05,
    )
    activation.start()
    voice.start()
    rig = Rig(bus, state, activation, backend, provider, capture, voice, log)
    yield rig
    voice.stop()
    activation.shutdown()


def test_starts_listening_only_for_the_wake_phrase(rig: Rig) -> None:
    assert rig.state.state is AppState.STANDBY
    assert wait_until(lambda: any(e.phrases == (PhraseId.WAKE,) for e in rig.log.of(ListeningPhrasesChanged)))
    status = rig.log.of(VoiceEngineStatusChanged)[0]
    assert status.available and not status.stand_in and status.wake_label == "OPTIMUS PRIME"


def test_first_phrase_opens_interface_but_does_not_activate(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    assert rig.log.of(WakePhraseDetected)[0].source == "voice"
    assert rig.log.of(AssistantActivated) == []


def test_roll_on_is_ignored_in_standby(rig: Rig) -> None:
    rig.say(ACTIVATION_MARKER, frames=10)
    assert wait_until(lambda: rig.provider.predict_calls >= 10)
    assert rig.state.state is AppState.STANDBY
    assert rig.log.of(ActivationPhraseDetected) == []  # never even published


def test_full_two_stage_activation(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    assert wait_until(lambda: any(e.phrases == (PhraseId.ACTIVATION,) for e in rig.log.of(ListeningPhrasesChanged)))
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.ACTIVE)
    assert len(rig.log.of(AssistantActivated)) == 1
    verification = rig.log.of(SpeakerVerificationCompleted)[0]
    assert verification.bypassed  # honestly marked: no real verification in Phase 2


def test_active_is_not_reachable_before_the_second_phrase(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(WAKE_MARKER, frames=10)  # repeating the FIRST phrase never activates
    assert wait_until(lambda: rig.provider.predict_calls >= 13)
    assert rig.state.state is AppState.INTERFACE_READY
    assert rig.log.of(AssistantActivated) == []


def test_one_long_wake_utterance_triggers_once(rig: Rig) -> None:
    rig.say(WAKE_MARKER, frames=15)
    rig.wait_state(AppState.INTERFACE_READY)
    assert wait_until(lambda: rig.provider.predict_calls >= 15)
    assert len(rig.log.of(WakePhraseDetected)) == 1


def test_microphone_is_closed_outside_listening_states(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.ACTIVE)
    assert wait_until(lambda: rig.backend.open_streams == 0)  # no command module yet: mic off
    assert wait_until(lambda: rig.log.of(ListeningPhrasesChanged)[-1].phrases == ())


def test_emergency_stop_closes_microphone_and_resume_reopens(rig: Rig) -> None:
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.activation.request_emergency_stop(source="test")
    rig.wait_state(AppState.SUSPENDED)
    assert wait_until(lambda: rig.backend.open_streams == 0)
    rig.activation.resume()
    assert wait_until(lambda: rig.backend.open_streams == 1)


def test_user_can_switch_microphone_off_and_on(rig: Rig) -> None:
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.voice.set_microphone_enabled(False)
    assert wait_until(lambda: rig.backend.open_streams == 0)
    assert not rig.voice.microphone_enabled
    stopped = [e for e in rig.log.of(MicrophoneStatusChanged) if e.status is MicrophoneStatus.STOPPED]
    assert wait_until(lambda: any("disabled by user" in e.message
                                  for e in rig.log.of(MicrophoneStatusChanged)))
    assert stopped is not None
    rig.voice.set_microphone_enabled(True)
    assert wait_until(lambda: rig.backend.open_streams == 1)


def test_microphone_disconnection_is_reported_and_recovered(rig: Rig) -> None:
    from app.core.errors import AudioDeviceError

    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.backend.feed(AudioDeviceError("unplugged"))
    assert wait_until(lambda: any(e.status is MicrophoneStatus.DISCONNECTED
                                  for e in rig.log.of(MicrophoneStatusChanged)))
    assert rig.state.state is AppState.STANDBY   # a lost mic is not an application error
    assert wait_until(lambda: len(rig.backend.streams) == 2 and rig.backend.open_streams == 1)
    rig.say(WAKE_MARKER)                         # and activation still works afterwards
    rig.wait_state(AppState.INTERFACE_READY)


def test_repeated_inference_failures_enter_error_state_and_resume_recovers(rig: Rig) -> None:
    rig.provider.fail_with = RuntimeError("model crashed")
    rig.wait_state(AppState.ERROR)
    assert any(not e.recoverable for e in rig.log.of(ErrorOccurred))
    assert wait_until(lambda: rig.backend.open_streams == 0)
    rig.provider.fail_with = None
    rig.activation.resume()
    rig.wait_state(AppState.STANDBY)
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)


def test_detection_level_is_published_for_the_ui(rig: Rig) -> None:
    from app.domain.events.voice_events import WakeWordScoreUpdated

    assert wait_until(lambda: len(rig.log.of(WakeWordScoreUpdated)) >= 2)
    update = rig.log.of(WakeWordScoreUpdated)[0]
    assert update.phrase_id is PhraseId.WAKE and update.threshold == 0.5


def test_shutdown_releases_microphone_and_threads(rig: Rig) -> None:
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.voice.stop()
    assert rig.backend.open_streams == 0
    assert not rig.capture.is_running
    assert rig.provider.closed
    assert not any(t.name in ("voice-worker", "audio-capture") and t.is_alive() for t in threading.enumerate())
    rig.voice.stop()  # second call is harmless
