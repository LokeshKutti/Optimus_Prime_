"""Contracts (``typing.Protocol``) that infrastructure and modules implement."""

from app.core.interfaces.audit import AuditEntry, AuditRepository
from app.core.interfaces.speaker_verification import SpeakerVerifier, VerificationResult
from app.core.interfaces.voice_control import MicrophoneControl
from app.core.interfaces.wake_word import WakeWordProvider

__all__ = [
    "AuditEntry",
    "AuditRepository",
    "MicrophoneControl",
    "SpeakerVerifier",
    "VerificationResult",
    "WakeWordProvider",
]
