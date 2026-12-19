"""Phase 2 activation, end to end through the real bootstrap: real services and
threads; fake microphone and fake models (tests/voice_rig.py).

Phase 3 changes two expectations: "ROLL ON" now requires a VERIFIED sentence
before ACTIVE, and the microphone stays open while ACTIVE (speech-to-text).
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.domain.events.system_events import (
    ActivationPhraseDetected,
    AssistantActivated,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningModeChanged,
    MicrophoneStatusChanged,
    VoiceEngineStatusChanged,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import ListeningMode, MicrophoneStatus, PhraseId
from tests.voice_fakes import ACTIVATION_MARKER, WAKE_MARKER, wait_until
from tests.voice_rig import Rig, make_rig


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    yield from make_rig(tmp_path)


def test_starts_listening_only_for_the_wake_phrase(rig: Rig) -> None:
    assert rig.state is AppState.STANDBY
    assert wait_until(lambda: any(e.phrases == (PhraseId.WAKE,) for e in rig.log.of(ListeningModeChanged)))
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
    assert rig.state is AppState.STANDBY
    assert rig.log.of(ActivationPhraseDetected) == []  # never even published


def test_full_two_stage_activation_with_verified_speaker(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    assert wait_until(lambda: any(e.phrases == (PhraseId.ACTIVATION,) for e in rig.log.of(ListeningModeChanged)))
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.AUTHENTICATING)
    rig.speak()                              # the owner's verification sentence
    rig.wait_state(AppState.ACTIVE)
    assert wait_until(lambda: len(rig.log.of(AssistantActivated)) == 1)
    verification = rig.log.of(SpeakerVerificationCompleted)[0]
    assert verification.verified and verification.score > 0.9
    assert verification.source == "speaker-verification:fake-ecapa"   # a REAL comparison ran


def test_active_is_not_reachable_before_the_second_phrase(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(WAKE_MARKER, frames=10)  # repeating the FIRST phrase never activates
    assert wait_until(lambda: rig.provider.predict_calls >= 13)
    assert rig.state is AppState.INTERFACE_READY
    assert rig.log.of(AssistantActivated) == []


def test_one_long_wake_utterance_triggers_once(rig: Rig) -> None:
    rig.say(WAKE_MARKER, frames=15)
    rig.wait_state(AppState.INTERFACE_READY)
    assert wait_until(lambda: rig.provider.predict_calls >= 15)
    assert len(rig.log.of(WakePhraseDetected)) == 1


def test_microphone_mode_follows_the_state(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.AUTHENTICATING)
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.VERIFICATION)
    rig.speak()
    rig.wait_state(AppState.ACTIVE)
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.DICTATION)
    assert rig.log.of(ListeningModeChanged)[-1].phrases == ()   # wake phrases are not scored while ACTIVE
    rig.container.activation_service.request_emergency_stop(source="test")
    rig.wait_state(AppState.SUSPENDED)
    assert wait_until(lambda: rig.backend.open_streams == 0)      # every other state: microphone closed
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.OFF)


def test_emergency_stop_closes_microphone_and_resume_reopens(rig: Rig) -> None:
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.container.activation_service.request_emergency_stop(source="test")
    rig.wait_state(AppState.SUSPENDED)
    assert wait_until(lambda: rig.backend.open_streams == 0)
    rig.container.activation_service.resume()
    assert wait_until(lambda: rig.backend.open_streams == 1)


def test_user_can_switch_microphone_off_and_on(rig: Rig) -> None:
    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.container.voice.set_microphone_enabled(False)
    assert wait_until(lambda: rig.backend.open_streams == 0)
    assert not rig.container.voice.microphone_enabled
    stopped = [e for e in rig.log.of(MicrophoneStatusChanged) if e.status is MicrophoneStatus.STOPPED]
    assert wait_until(lambda: any("disabled by user" in e.message
                                  for e in rig.log.of(MicrophoneStatusChanged)))
    assert stopped is not None
    rig.container.voice.set_microphone_enabled(True)
    assert wait_until(lambda: rig.backend.open_streams == 1)


def test_microphone_disconnection_is_reported_and_recovered(rig: Rig) -> None:
    from app.core.errors import AudioDeviceError

    assert wait_until(lambda: rig.backend.open_streams == 1)
    rig.backend.feed(AudioDeviceError("unplugged"))
    assert wait_until(lambda: any(e.status is MicrophoneStatus.DISCONNECTED
                                  for e in rig.log.of(MicrophoneStatusChanged)))
    assert rig.state is AppState.STANDBY   # a lost mic is not an application error
    assert wait_until(lambda: len(rig.backend.streams) == 2 and rig.backend.open_streams == 1)
    rig.say(WAKE_MARKER)                         # and activation still works afterwards
    rig.wait_state(AppState.INTERFACE_READY)


def test_repeated_inference_failures_enter_error_state_and_resume_recovers(rig: Rig) -> None:
    rig.provider.fail_with = RuntimeError("model crashed")
    rig.wait_state(AppState.ERROR)
    assert any(not e.recoverable for e in rig.log.of(ErrorOccurred))
    assert wait_until(lambda: rig.backend.open_streams == 0)
    rig.provider.fail_with = None
    rig.container.activation_service.resume()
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
    rig.container.voice.stop()
    assert rig.backend.open_streams == 0
    assert not rig.container.voice._capture.is_running
    assert rig.provider.closed
    assert not any(t.name in ("voice-worker", "audio-capture") and t.is_alive() for t in threading.enumerate())
    rig.container.voice.stop()  # second call is harmless
