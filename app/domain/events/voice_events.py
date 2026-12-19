"""Events published by the voice modules (Phase 2 activation, Phase 3 speaker + speech).

Privacy rule: NO event carries audio. Audio travels only through the
in-memory ``UtteranceSink`` (app/core/interfaces/utterance.py), so the audit
log, the UI and any future subscriber can never record it by accident.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.events.base import Event
from app.domain.models.voice import ListeningMode, MicrophoneStatus, PhraseId

# ------------------------------------------------------------ Phase 2: activation


@dataclass(frozen=True, kw_only=True)
class MicrophoneStatusChanged(Event):
    status: MicrophoneStatus
    device_name: str = ""
    message: str = ""


@dataclass(frozen=True, kw_only=True)
class VoiceEngineStatusChanged(Event):
    """Whether wake-phrase detection is available, and what it listens for.

    ``stand_in`` is True when generic pretrained models (e.g. "hey jarvis") are
    used in place of the real custom phrases, for pipeline testing only.
    """

    available: bool
    provider: str
    message: str
    wake_label: str = ""
    activation_label: str = ""
    stand_in: bool = False


@dataclass(frozen=True, kw_only=True)
class ListeningModeChanged(Event):
    """What the microphone is used for now (OFF = microphone closed).

    ``phrases`` lists the wake phrases scored in WAKE_PHRASE mode (empty otherwise).
    """

    mode: ListeningMode
    phrases: tuple[PhraseId, ...] = ()


@dataclass(frozen=True, kw_only=True)
class WakeWordScoreUpdated(Event):
    """Throttled (a few per second) peak detection score, for the UI level meter."""

    phrase_id: PhraseId
    score: float
    threshold: float


@dataclass(frozen=True, kw_only=True)
class SpeechActivityChanged(Event):
    """Speech started (``speaking=True``) or ended in a sentence-capturing mode."""

    mode: ListeningMode
    speaking: bool


@dataclass(frozen=True, kw_only=True)
class VoicePrompt(Event):
    """An instruction for the user, e.g. "Too short: please say a full sentence"."""

    message: str


# ------------------------------------------------------------ Phase 3: models


@dataclass(frozen=True, kw_only=True)
class SpeechEngineStatusChanged(Event):
    """Availability of a Phase 3 model. ``component`` is "speaker" or "speech"."""

    component: str
    available: bool
    message: str


# ------------------------------------------------------------ Phase 3: speaker


@dataclass(frozen=True, kw_only=True)
class SpeakerProfileStatusChanged(Event):
    """The set of enrolled voice profiles changed (or was read at start-up)."""

    enrolled: bool
    message: str
    profile_count: int = 0


@dataclass(frozen=True, kw_only=True)
class SpeakerEnrollmentStarted(Event):
    total_samples: int
    prompt: str  # the first sentence to read
    name: str = ""          # whose profile is being recorded


@dataclass(frozen=True, kw_only=True)
class SpeakerEnrollmentProgress(Event):
    """One enrollment sentence was accepted or rejected (with the reason)."""

    accepted: bool
    samples_done: int
    total_samples: int
    message: str
    next_prompt: str = ""


@dataclass(frozen=True, kw_only=True)
class SpeakerEnrollmentCompleted(Event):
    success: bool
    message: str


@dataclass(frozen=True, kw_only=True)
class SpeakerVerificationStarted(Event):
    """Waiting for, or processing, the verification sentence."""

    message: str = ""


# (The verification RESULT is the existing ``SpeakerVerificationCompleted`` in system_events.)

# ------------------------------------------------------------ Phase 3: speech-to-text


@dataclass(frozen=True, kw_only=True)
class SpeechRecognitionStarted(Event):
    audio_seconds: float


@dataclass(frozen=True, kw_only=True)
class SpeechRecognized(Event):
    """A final transcript of a verified speaker. NOTHING is executed: the Phase 4 command
    router only turns it into a structured command.

    ``speaker_score`` is None when the per-sentence speaker check did not run
    (only possible in the developer "simulated" verification mode).
    """

    text: str
    language: str
    audio_seconds: float
    processing_seconds: float
    speaker_score: float | None
    speaker_name: str = ""


@dataclass(frozen=True, kw_only=True)
class SpeechRecognitionFailed(Event):
    reason: str
