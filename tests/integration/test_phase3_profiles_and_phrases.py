"""Phase 3 rework: phrases heard by speech recognition, named voice profiles.

Real bootstrap, services, threads, segmenter and verifier logic; fake
microphone, speaker embedder, transcriber and encryption (tests/voice_rig.py).
``wake_engine=False`` means no trained wake-word models are installed, so the
phrases are heard by the (fake) speech model, as on a fresh install.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from app.application.services.speaker_enrollment_service import ENROLLMENT_SCRIPT, EnrollmentNotAllowedError
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    AssistantActivated,
    SpeakerVerificationCompleted,
    StateChanged,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningModeChanged,
    SpeakerEnrollmentCompleted,
    SpeakerProfileStatusChanged,
    SpeechRecognitionFailed,
    SpeechRecognized,
    VoiceEngineStatusChanged,
    VoicePrompt,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import ListeningMode, SpeakerRole
from tests.voice_fakes import MEMBER_VOICE, OWNER_VOICE, STRANGER_VOICE, wait_until
from tests.voice_rig import MEMBER_ID, OWNER_ID, Rig, make_rig

pytestmark = pytest.mark.integration

PHRASE = "Optimus Prime, roll on."


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    yield from make_rig(tmp_path, wake_engine=False)


@pytest.fixture
def family(tmp_path: Path) -> Iterator[Rig]:
    """An owner (Alex) and a member (Sam) are enrolled."""
    yield from make_rig(tmp_path, wake_engine=False, with_member=True)


def say_phrase(rig: Rig, voice: int = OWNER_VOICE) -> None:
    rig.wait_state(AppState.STANDBY)
    rig.speak(voice, seconds=1.2, text=PHRASE)


def last_verification(rig: Rig) -> SpeakerVerificationCompleted:
    assert wait_until(lambda: bool(rig.log.of(SpeakerVerificationCompleted)))
    return rig.log.of(SpeakerVerificationCompleted)[-1]


# ------------------------------------------------------------------ phrases by speech

def test_phrases_are_heard_by_speech_when_no_wake_models_exist(rig: Rig) -> None:
    status = rig.log.of(VoiceEngineStatusChanged)[-1]
    assert status.available and status.provider == "speech"
    assert rig.container.wake_word_available                  # the window may start hidden in the tray
    assert wait_until(lambda: bool(rig.log.of(ListeningModeChanged))
                      and rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.WAKE_PHRASE)


def test_one_breath_phrase_activates_without_an_extra_sentence(rig: Rig) -> None:
    say_phrase(rig)
    rig.wait_state(AppState.ACTIVE)
    result = last_verification(rig)
    assert result.verified and result.speaker_name == "Alex"
    assert len(rig.log.of(WakePhraseDetected)) == 1 and len(rig.log.of(ActivationPhraseDetected)) == 1
    assert not any("once more" in p.message for p in rig.log.of(VoicePrompt))  # nothing extra asked
    assert "Optimus Prime" in rig.transcriber.hotwords[0]     # the model was told what to expect


def test_phrases_said_separately_also_work(rig: Rig) -> None:
    rig.speak(OWNER_VOICE, seconds=1.0, text="Optimus Prime.")
    rig.wait_state(AppState.INTERFACE_READY)
    rig.speak(OWNER_VOICE, seconds=0.8, text="Roll on.")
    rig.wait_state(AppState.ACTIVE)
    assert last_verification(rig).verified


def test_a_stranger_saying_the_phrase_is_not_activated(rig: Rig) -> None:
    observed: list[AppState] = []
    rig.container.event_bus.subscribe(StateChanged, lambda e: observed.append(e.current))
    say_phrase(rig, STRANGER_VOICE)
    result = last_verification(rig)
    assert not result.verified and result.speaker_name == ""
    rig.wait_state(AppState.INTERFACE_READY)
    assert AppState.ACTIVE not in observed and rig.log.of(AssistantActivated) == []


def test_ordinary_speech_in_standby_is_never_shown_or_acted_on(rig: Rig) -> None:
    rig.speak(OWNER_VOICE, text="Open Chrome.")
    assert wait_until(lambda: rig.transcriber.calls == 1)
    rig.speak(OWNER_VOICE, text="Roll on.")                # ROLL ON alone does nothing in STANDBY
    assert wait_until(lambda: rig.transcriber.calls == 2)
    assert rig.state is AppState.STANDBY
    assert rig.log.of(SpeechRecognized) == [] and rig.log.of(SpeakerVerificationCompleted) == []
    assert rig.log.of(ActivationPhraseDetected) == []


def test_activation_button_without_audio_asks_for_the_phrase_once_more(rig: Rig) -> None:
    rig.container.simulator.wake_phrase()  # type: ignore[union-attr]
    rig.wait_state(AppState.INTERFACE_READY)
    rig.container.simulator.activation_phrase()  # type: ignore[union-attr]
    rig.wait_state(AppState.AUTHENTICATING)
    assert wait_until(lambda: any("once more" in p.message for p in rig.log.of(VoicePrompt)))
    rig.speak(OWNER_VOICE, seconds=1.2, text=PHRASE)
    rig.wait_state(AppState.ACTIVE)


def test_short_commands_after_activation_are_transcribed(rig: Rig) -> None:
    say_phrase(rig)
    rig.wait_state(AppState.ACTIVE)
    rig.speak(OWNER_VOICE, seconds=0.8, text="Open Brave.")
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognized)))
    recognized = rig.log.of(SpeechRecognized)[-1]
    assert recognized.text == "Open Brave." and recognized.speaker_name == "Alex"


def test_noise_without_words_is_not_reported_as_an_unverified_voice(rig: Rig) -> None:
    say_phrase(rig)
    rig.wait_state(AppState.ACTIVE)
    checks_before = rig.embedder.embed_calls
    rig.speak(STRANGER_VOICE, text="")                     # e.g. a door or a cough: no words
    assert wait_until(lambda: bool(rig.log.of(SpeechRecognitionFailed)))
    assert "No words recognized" in rig.log.of(SpeechRecognitionFailed)[-1].reason
    assert rig.embedder.embed_calls == checks_before        # no speaker check was needed


# ------------------------------------------------------------------ named profiles

def test_each_enrolled_person_is_recognised_by_name(family: Rig) -> None:
    say_phrase(family, MEMBER_VOICE)
    family.wait_state(AppState.ACTIVE)
    assert last_verification(family).speaker_name == "Sam"
    family.speak(MEMBER_VOICE, text="Open Edge.")
    assert wait_until(lambda: bool(family.log.of(SpeechRecognized)))
    assert family.log.of(SpeechRecognized)[-1].speaker_name == "Sam"


def test_a_member_cannot_manage_profiles(family: Rig) -> None:
    enrollment = family.container.speaker_enrollment
    say_phrase(family, MEMBER_VOICE)
    family.wait_state(AppState.ACTIVE)
    allowed, reason = enrollment.can_add_person()
    assert not allowed and "not the owner" in reason
    assert not enrollment.can_remove(OWNER_ID)[0]
    assert enrollment.can_reenroll(MEMBER_ID) == (True, "")   # but may re-enroll their own voice
    assert not enrollment.can_reenroll(OWNER_ID)[0]
    with pytest.raises(EnrollmentNotAllowedError):
        enrollment.start_enrollment("Mallory")


def test_nobody_can_manage_profiles_without_voice_verification(family: Rig) -> None:
    enrollment = family.container.speaker_enrollment
    assert family.state is AppState.STANDBY
    for allowed, _ in (enrollment.can_add_person(), enrollment.can_remove(MEMBER_ID),
                       enrollment.can_reenroll(OWNER_ID)):
        assert not allowed
    with pytest.raises(EnrollmentNotAllowedError):
        enrollment.delete_profile(MEMBER_ID)


def test_the_owner_adds_a_person_who_can_then_activate(rig: Rig) -> None:
    enrollment = rig.container.speaker_enrollment
    say_phrase(rig)
    rig.wait_state(AppState.ACTIVE)
    assert enrollment.can_add_person() == (True, "")
    with pytest.raises(EnrollmentNotAllowedError, match="already exists"):
        enrollment.start_enrollment("alex")                  # names are unique (any case)
    enrollment.start_enrollment("Sam")
    assert wait_until(lambda: rig.log.of(ListeningModeChanged)[-1].mode is ListeningMode.ENROLLMENT)
    for _ in ENROLLMENT_SCRIPT:
        rig.speak(MEMBER_VOICE, seconds=2.0)
    assert wait_until(lambda: bool(rig.log.of(SpeakerEnrollmentCompleted)))
    assert rig.log.of(SpeakerEnrollmentCompleted)[-1].success
    info = enrollment.profile_info()
    assert {(p.name, p.role) for p in info.profiles} == {("Alex", SpeakerRole.OWNER), ("Sam", SpeakerRole.MEMBER)}
    assert wait_until(lambda: rig.log.of(SpeakerProfileStatusChanged)[-1].profile_count == 2)

    rig.container.activation_service.sleep()
    say_phrase(rig, MEMBER_VOICE)
    assert wait_until(lambda: len(rig.log.of(SpeakerVerificationCompleted)) == 2)
    rig.wait_state(AppState.ACTIVE)
    assert last_verification(rig).speaker_name == "Sam"


def test_the_owner_removes_a_person_who_is_then_rejected(family: Rig) -> None:
    enrollment = family.container.speaker_enrollment
    say_phrase(family)
    family.wait_state(AppState.ACTIVE)
    allowed, reason = enrollment.can_remove(OWNER_ID)
    assert not allowed and "last" in reason                  # the owner is removed last
    enrollment.delete_profile(MEMBER_ID)
    assert [p.name for p in enrollment.profile_info().profiles] == ["Alex"]

    family.container.activation_service.sleep()
    say_phrase(family, MEMBER_VOICE)
    assert wait_until(lambda: len(family.log.of(SpeakerVerificationCompleted)) == 2)
    assert not last_verification(family).verified
    family.wait_state(AppState.INTERFACE_READY)
