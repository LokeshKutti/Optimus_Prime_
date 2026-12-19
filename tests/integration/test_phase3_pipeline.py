"""Phase 3 end to end: enrollment, verification, speech-to-text.

Real bootstrap, services, threads, segmenter and verifier logic; fake
microphone, wake-word model, speaker embedder, transcriber and encryption
(tests/voice_rig.py). Numbers in the test names refer to the Phase 3
specification's required test list.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import webbrowser
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.application.services.speaker_enrollment_service import ENROLLMENT_SCRIPT, EnrollmentNotAllowedError
from app.bootstrap import build_container
from app.core.errors import AudioDeviceError, SpeechModelError
from app.domain.events.system_events import AssistantActivated, SpeakerVerificationCompleted, StateChanged
from app.domain.events.voice_events import (
    ListeningModeChanged,
    MicrophoneStatusChanged,
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentProgress,
    SpeakerProfileStatusChanged,
    SpeechEngineStatusChanged,
    SpeechRecognitionFailed,
    SpeechRecognized,
    VoicePrompt,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import ListeningMode, MicrophoneStatus
from tests.voice_fakes import (
    ACTIVATION_MARKER,
    CLIPPED_VOICE,
    OWNER_VOICE,
    STRANGER_VOICE,
    WAKE_MARKER,
    FakeAudioBackend,
    FakeTranscriber,
    FakeWakeWordProvider,
    MemoryProtector,
    chunk,
    wait_until,
)
from tests.voice_rig import OWNER_ID, Rig, make_rig

pytestmark = pytest.mark.integration


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    yield from make_rig(tmp_path)


@pytest.fixture
def new_user(tmp_path: Path) -> Iterator[Rig]:
    yield from make_rig(tmp_path, enrolled=False)


def activate(rig: Rig, voice: int = OWNER_VOICE) -> None:
    """Wake phrase, activation phrase, then a verification sentence in ``voice``."""
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.AUTHENTICATING)
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.VERIFICATION)
    rig.speak(voice)


def last_verification(rig: Rig) -> SpeakerVerificationCompleted:
    assert wait_until(lambda: bool(rig.log.of(SpeakerVerificationCompleted)))
    return rig.log.of(SpeakerVerificationCompleted)[-1]


# ------------------------------------------------------------------ enrollment

def test_01_successful_voice_enrollment(new_user: Rig) -> None:
    rig = new_user
    enrollment = rig.container.speaker_enrollment
    assert not enrollment.is_enrolled()
    assert rig.log.of(SpeakerProfileStatusChanged)[-1].message == "VOICE PROFILE NOT ENROLLED"
    enrollment.start_enrollment("Alex")
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.ENROLLMENT)
    for _ in ENROLLMENT_SCRIPT:
        rig.speak(OWNER_VOICE, seconds=2.0)
    assert wait_until(lambda: bool(rig.log.of(SpeakerEnrollmentCompleted)))
    completed = rig.log.of(SpeakerEnrollmentCompleted)[-1]
    assert completed.success, completed.message
    assert enrollment.is_enrolled()
    (owner,) = enrollment.profile_info().profiles
    assert owner.name == "Alex" and owner.role.value == "owner"     # the first person is the owner
    assert sum(p.accepted for p in rig.log.of(SpeakerEnrollmentProgress)) == len(ENROLLMENT_SCRIPT)
    assert wait_until(lambda: rig.log.of(SpeakerProfileStatusChanged)[-1].profile_count == 1)
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.WAKE_PHRASE)
    assert not list((rig.container.settings.data_dir).glob("*.wav"))   # no recordings stored
    activate(rig)                                       # the new profile works
    rig.wait_state(AppState.ACTIVE)


def test_02_poor_audio_is_rejected_during_enrollment(new_user: Rig) -> None:
    rig = new_user
    rig.container.speaker_enrollment.start_enrollment("Alex")
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.ENROLLMENT)
    rig.speak(OWNER_VOICE, seconds=0.35)                # too short, even for "Roll on"
    rig.speak(CLIPPED_VOICE, seconds=2.0)               # distorted
    assert wait_until(lambda: len(rig.log.of(SpeakerEnrollmentProgress)) == 2)
    progress = rig.log.of(SpeakerEnrollmentProgress)
    assert [p.accepted for p in progress] == [False, False]
    assert "Too short" in progress[0].message and "Too loud" in progress[1].message
    assert progress[0].next_prompt                      # asks to read the same sentence again
    rig.container.speaker_enrollment.cancel_enrollment()
    assert not rig.container.speaker_enrollment.is_enrolled()


def test_02b_mixed_voices_do_not_create_a_profile(new_user: Rig) -> None:
    rig = new_user
    rig.container.speaker_enrollment.start_enrollment("Alex")
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.ENROLLMENT)
    voices = [OWNER_VOICE] * (len(ENROLLMENT_SCRIPT) - 3) + [STRANGER_VOICE] * 3
    for voice in voices:
        rig.speak(voice)
    assert wait_until(lambda: bool(rig.log.of(SpeakerEnrollmentCompleted)))
    assert not rig.log.of(SpeakerEnrollmentCompleted)[-1].success
    assert not rig.container.speaker_enrollment.is_enrolled()


def test_re_enrollment_requires_the_verified_owner(rig: Rig) -> None:
    enrollment = rig.container.speaker_enrollment
    with pytest.raises(EnrollmentNotAllowedError, match="verified"):
        enrollment.start_enrollment(profile_id=OWNER_ID)     # a profile exists, nobody verified
    with pytest.raises(EnrollmentNotAllowedError, match="owner"):
        enrollment.start_enrollment("Mallory")                # nobody may add themselves
    with pytest.raises(EnrollmentNotAllowedError):
        enrollment.delete_profile(OWNER_ID)
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    assert enrollment.verified_speaker().name == "Alex"  # type: ignore[union-attr]
    assert enrollment.can_reenroll(OWNER_ID) == (True, "")
    enrollment.start_enrollment(profile_id=OWNER_ID)          # now allowed
    enrollment.cancel_enrollment()


# ------------------------------------------------------------------ verification

def test_03_owner_is_verified_and_activates(rig: Rig) -> None:
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    result = last_verification(rig)
    assert result.verified and result.source == "speaker-verification:fake-ecapa"
    assert result.speaker_name == "Alex" and result.speaker_id == OWNER_ID
    assert wait_until(lambda: len(rig.log.of(AssistantActivated)) == 1)


def test_04_stranger_is_rejected_and_stays_inactive(rig: Rig) -> None:
    activate(rig, STRANGER_VOICE)
    result = last_verification(rig)
    assert not result.verified and "does not match" in result.message and result.speaker_name == ""
    rig.wait_state(AppState.INTERFACE_READY)            # may retry with "ROLL ON"
    assert rig.log.of(AssistantActivated) == []


def test_05_missing_profile_never_activates(new_user: Rig) -> None:
    new_user.say(WAKE_MARKER)
    new_user.wait_state(AppState.INTERFACE_READY)
    new_user.say(ACTIVATION_MARKER)                     # rejected at once: nothing to compare with
    result = last_verification(new_user)
    assert not result.verified and result.message == "VOICE PROFILE NOT ENROLLED"
    new_user.wait_state(AppState.INTERFACE_READY)
    assert new_user.log.of(AssistantActivated) == []


def test_verification_tail_of_roll_on_is_not_a_failed_attempt(rig: Rig) -> None:
    rig.say(WAKE_MARKER)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.say(ACTIVATION_MARKER)
    rig.wait_state(AppState.AUTHENTICATING)
    rig.speak(OWNER_VOICE, seconds=0)                   # one second of silence after "ROLL ON"
    rig.speak(OWNER_VOICE, seconds=0.35)                # too short for verification
    assert wait_until(lambda: any("Too short" in p.message for p in rig.log.of(VoicePrompt)))
    assert rig.state is AppState.AUTHENTICATING         # still waiting, no attempt used
    rig.speak(OWNER_VOICE)
    rig.wait_state(AppState.ACTIVE)


def test_no_speech_times_out_as_not_verified(tmp_path: Path) -> None:
    for rig in make_rig(tmp_path, sample_timeout=0.3):
        rig.say(WAKE_MARKER)
        rig.wait_state(AppState.INTERFACE_READY)
        rig.say(ACTIVATION_MARKER)
        result = last_verification(rig)
        assert not result.verified and "No speech heard" in result.message
        rig.wait_state(AppState.INTERFACE_READY)


def test_three_failed_attempts_return_to_standby(rig: Rig) -> None:
    activate(rig, STRANGER_VOICE)                       # attempt 1
    for attempt in (2, 3):
        rig.wait_state(AppState.INTERFACE_READY)
        time.sleep(1.05)                                # wake-word repeat cooldown (test config: 1 s)
        rig.say(ACTIVATION_MARKER)                      # "ROLL ON" again
        rig.wait_state(AppState.AUTHENTICATING)
        rig.speak(STRANGER_VOICE)
        assert wait_until(lambda n=attempt: len(rig.log.of(SpeakerVerificationCompleted)) == n)
    rig.wait_state(AppState.STANDBY)
    assert rig.log.of(AssistantActivated) == []


# ------------------------------------------------------------------ speech-to-text

def test_06_owner_speech_is_transcribed_and_displayed(rig: Rig) -> None:
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.DICTATION)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognized)))
    recognized = rig.log.of(SpeechRecognized)[0]
    assert recognized.text == "Open Google Chrome." and recognized.speaker_score == pytest.approx(1.0)
    assert recognized.speaker_name == "Alex"
    assert "Chrome" in rig.transcriber.hotwords[-1]     # the app-name vocabulary is passed to the model
    assert rig.state is AppState.ACTIVE                 # ACTIVE -> transcript -> ACTIVE


def test_07_empty_transcript_is_reported(rig: Rig) -> None:
    rig.transcriber.text = ""
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: any("No words recognized" in f.reason for f in rig.log.of(SpeechRecognitionFailed)))
    assert rig.log.of(SpeechRecognized) == []


def test_08_noise_and_strangers_are_not_transcribed(rig: Rig) -> None:
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(CLIPPED_VOICE)                            # unusable audio
    rig.speak(STRANGER_VOICE)                           # someone else speaking
    assert wait_until(lambda: len(rig.log.of(SpeechRecognitionFailed)) == 2)
    reasons = [f.reason for f in rig.log.of(SpeechRecognitionFailed)]
    assert "Too loud" in reasons[0] and "speaker not verified" in reasons[1]
    # The stranger's words were transcribed (to tell speech from noise) but never published.
    assert rig.log.of(SpeechRecognized) == [] and rig.transcriber.calls == 1


def test_duplicate_transcripts_are_suppressed(rig: Rig) -> None:
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(OWNER_VOICE)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: rig.transcriber.calls == 2)
    time.sleep(0.1)
    assert len(rig.log.of(SpeechRecognized)) == 1


def test_transcription_errors_are_reported_not_fatal(rig: Rig) -> None:
    rig.transcriber.fail_with = RuntimeError("decoder crashed")
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: any("decoder crashed" in f.reason for f in rig.log.of(SpeechRecognitionFailed)))
    rig.transcriber.fail_with = None
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognized)))   # recovers on the next sentence
    assert rig.state is AppState.ACTIVE


# ------------------------------------------------------------------ availability

def _container_without_models(tmp_path: Path, transcriber: FakeTranscriber | None = None):  # type: ignore[no-untyped-def]
    backend = FakeAudioBackend()
    container = build_container(tmp_path, environ={}, configure_logs=False, audio_backend=backend,
                                wake_word_provider=FakeWakeWordProvider(), transcriber=transcriber,
                                data_protector=MemoryProtector())
    return container, backend


def test_09_missing_speaker_model_fails_safe(tmp_path: Path) -> None:
    container, backend = _container_without_models(tmp_path)
    events: list = []
    container.event_bus.subscribe(SpeechEngineStatusChanged, events.append)
    container.event_bus.subscribe(SpeakerVerificationCompleted, events.append)
    container.start()
    try:
        assert any(e.component == "speaker" and not e.available and "not installed" in e.message
                   for e in events if isinstance(e, SpeechEngineStatusChanged))
        assert container.speaker_enrollment.can_add_person()[0] is False
        assert wait_until(lambda: backend.open_streams == 1)
        backend.feed(*[chunk(WAKE_MARKER)] * 3)
        assert wait_until(lambda: container.state_manager.state is AppState.INTERFACE_READY)
        backend.feed(*[chunk(ACTIVATION_MARKER)] * 3)
        assert wait_until(lambda: any(isinstance(e, SpeakerVerificationCompleted) for e in events))
        result = next(e for e in events if isinstance(e, SpeakerVerificationCompleted))
        assert not result.verified and "unavailable" in result.message
        assert wait_until(lambda: container.state_manager.state is AppState.INTERFACE_READY)
    finally:
        container.shutdown()


def test_09b_speech_model_load_failure_is_reported(tmp_path: Path) -> None:
    broken = FakeTranscriber()
    broken.load_error = SpeechModelError("Not enough memory to load the speech model")
    container, _ = _container_without_models(tmp_path, transcriber=broken)
    events: list[SpeechEngineStatusChanged] = []
    container.event_bus.subscribe(SpeechEngineStatusChanged, events.append)
    container.start()
    try:
        assert wait_until(lambda: any(e.component == "speech" and "memory" in e.message for e in events))
        assert not container.speech_recognition.ready
    finally:
        container.shutdown()


# ------------------------------------------------------------------ robustness

def test_10_microphone_disconnection_while_active(rig: Rig) -> None:
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.backend.feed(AudioDeviceError("unplugged"))
    assert wait_until(lambda: any(e.status is MicrophoneStatus.DISCONNECTED
                                  for e in rig.log.of(MicrophoneStatusChanged)))
    assert rig.state is AppState.ACTIVE                 # a lost microphone is not an application error
    assert wait_until(lambda: len(rig.backend.streams) == 2 and rig.backend.open_streams == 1)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognized)))


def test_11_ui_stays_responsive_during_slow_inference(rig: Rig) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication([])
    bridge = QtEventBridge(rig.container.event_bus)
    window = MainWindow(rig.container.settings, rig.container.state_manager,
                        rig.container.activation_service, bridge, rig.container.simulator,
                        microphone=rig.container.voice, enrollment=rig.container.speaker_enrollment)
    ticks: list[float] = []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(time.monotonic()))
    timer.start(20)
    try:
        activate(rig)
        rig.wait_state(AppState.ACTIVE)
        rig.transcriber.delay = 1.0                     # a slow CPU / big model
        rig.speak(OWNER_VOICE)

        def processing() -> bool:
            qt_app.processEvents()
            return "PROCESSING SPEECH" in window.speech_status_label.text()

        assert wait_until(processing, timeout=5)
        started = time.monotonic()
        while time.monotonic() - started < 0.6:          # inference is running right now
            qt_app.processEvents()
            time.sleep(0.005)
        during = [t for t in ticks if t >= started]
        assert len(during) >= 10, "the GUI event loop was blocked during inference"
        assert max(b - a for a, b in zip(during, during[1:])) < 0.25
        assert wait_until(lambda: (qt_app.processEvents(), window.transcript_list.count() == 1)[1], timeout=5)
    finally:
        timer.stop()
        bridge.close()
        window.close()


def test_12_unverified_speakers_can_never_reach_active(rig: Rig) -> None:
    """Every rejection path stays out of ACTIVE (strangers, simulation buttons, late results)."""
    observed: list[AppState] = []
    rig.container.event_bus.subscribe(StateChanged, lambda e: observed.append(e.current))
    activate(rig, STRANGER_VOICE)
    rig.wait_state(AppState.INTERFACE_READY)
    rig.container.simulator.activation_phrase()  # type: ignore[union-attr]
    rig.wait_state(AppState.AUTHENTICATING)
    rig.container.simulator.speaker_verification(True)  # type: ignore[union-attr]  # ignored
    time.sleep(0.2)
    assert rig.state is AppState.AUTHENTICATING
    assert AppState.ACTIVE not in observed


def test_13_recognized_speech_never_executes_commands(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    for target, name in ((subprocess, "Popen"), (subprocess, "run"), (os, "system"),
                         (os, "startfile"), (webbrowser, "open")):
        if hasattr(target, name):
            monkeypatch.setattr(target, name, lambda *a, _n=name, **k: calls.append(_n))
    rig.transcriber.text = "Open Google Chrome."
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(OWNER_VOICE)
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognized)))
    time.sleep(0.2)
    assert calls == []
    assert rig.state is AppState.ACTIVE                 # never EXECUTING


def test_13b_app_code_contains_no_command_execution() -> None:
    """Static guard: Phase 3 code must not import process/browser launching APIs."""
    import ast

    forbidden_modules = {"subprocess", "webbrowser"}
    forbidden_calls = {"system", "startfile", "popen", "spawnl", "execv"}
    offenders: list[str] = []
    for path in Path("app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                offenders += [f"{path}: import {n}" for n in names if n.split(".")[0] in forbidden_modules]
            if (isinstance(node, ast.Attribute) and node.attr in forbidden_calls
                    and isinstance(node.value, ast.Name) and node.value.id == "os"):
                offenders.append(f"{path}: os.{node.attr}")
    assert offenders == []


def test_14_shutdown_releases_microphone_models_and_threads(tmp_path: Path) -> None:
    rigs = make_rig(tmp_path)
    rig = next(rigs)
    activate(rig)
    rig.wait_state(AppState.ACTIVE)
    assert rig.backend.open_streams == 1
    rigs.close()                                        # container.shutdown()
    assert rig.backend.open_streams == 0
    assert rig.embedder.closed and rig.transcriber.closed and rig.provider.closed
    alive = {t.name for t in threading.enumerate() if t.is_alive()}
    assert not alive & {"voice-worker", "audio-capture", "voice-inference"}
    rig.container.shutdown()                            # second call is harmless
