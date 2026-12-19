"""Events published by the voice module (Phase 2)."""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.events.base import Event
from app.domain.models.voice import MicrophoneStatus, PhraseId


@dataclass(frozen=True, kw_only=True)
class MicrophoneStatusChanged(Event):
    status: MicrophoneStatus
    device_name: str = ""
    message: str = ""


@dataclass(frozen=True, kw_only=True)
class VoiceEngineStatusChanged(Event):
    """Whether real voice activation is available, and what it listens for.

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
class ListeningPhrasesChanged(Event):
    """Which phrases are currently being listened for (empty = microphone closed)."""

    phrases: tuple[PhraseId, ...]


@dataclass(frozen=True, kw_only=True)
class WakeWordScoreUpdated(Event):
    """Throttled (a few per second) peak detection score, for the UI level meter."""

    phrase_id: PhraseId
    score: float
    threshold: float
