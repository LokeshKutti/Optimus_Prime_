"""Application exception hierarchy.

Having one base class (``OptimusError``) lets the top level catch "our"
errors separately from unexpected Python bugs, and give clearer messages.
"""

from __future__ import annotations


class OptimusError(Exception):
    """Base class for all expected application errors."""


class ConfigurationError(OptimusError):
    """Settings are missing, malformed or contain invalid values."""


class InvalidStateTransitionError(OptimusError):
    """A component requested a state change the rules do not allow."""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(f"Invalid state transition: {current} -> {target}")
        self.current = current
        self.target = target


class DatabaseError(OptimusError):
    """The local database could not be opened, migrated or written."""


class AudioDeviceError(OptimusError):
    """A microphone could not be opened or stopped working."""


class MicrophoneNotFoundError(AudioDeviceError):
    """No input device matches the configuration (or none is connected)."""


class WakeWordModelError(OptimusError):
    """A wake-word model is missing, unreadable, or its runtime is not installed."""


class SpeechModelError(OptimusError):
    """A Phase 3 model (speaker or speech) is missing, unreadable, or its runtime is not installed."""


class SpeakerProfileError(OptimusError):
    """The stored voice profile is unreadable, corrupted, or was made by a different model."""
