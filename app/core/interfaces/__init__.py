"""Contracts (``typing.Protocol``) that infrastructure and modules implement."""

from app.core.interfaces.audit import AuditEntry, AuditRepository
from app.core.interfaces.data_protection import DataProtector
from app.core.interfaces.speaker_verification import (
    EnrollmentOutcome,
    EnrollmentSample,
    ProfileInfo,
    ProfileSummary,
    SpeakerProfileManager,
    SpeakerVerifier,
    SpeakerVerifierModel,
    SpeechModel,
    VerificationResult,
)
from app.core.interfaces.speech_recognition import SpeechTranscriber, Transcript
from app.core.interfaces.utterance import Utterance, UtteranceSink
from app.core.interfaces.voice_control import MicrophoneControl
from app.core.interfaces.wake_word import WakeWordProvider

__all__ = [
    "AuditEntry",
    "AuditRepository",
    "DataProtector",
    "EnrollmentOutcome",
    "EnrollmentSample",
    "MicrophoneControl",
    "ProfileInfo",
    "ProfileSummary",
    "SpeakerProfileManager",
    "SpeakerVerifier",
    "SpeakerVerifierModel",
    "SpeechModel",
    "SpeechTranscriber",
    "Transcript",
    "Utterance",
    "UtteranceSink",
    "VerificationResult",
    "WakeWordProvider",
]
