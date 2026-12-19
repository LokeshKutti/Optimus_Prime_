"""Concrete events used by the foundation.

Future modules (voice, camera, gestures, browser) will add their own event
modules next to this one. Keep each event small and descriptive.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domain.events.base import Event
from app.domain.models.app_state import AppState


@dataclass(frozen=True, kw_only=True)
class StateChanged(Event):
    """Published by the StateManager after every successful transition."""

    previous: AppState
    current: AppState
    reason: str


@dataclass(frozen=True, kw_only=True)
class WakePhraseDetected(Event):
    """The first phrase ("OPTIMUS PRIME!") was heard. Today only the UI simulation publishes it."""

    confidence: float


@dataclass(frozen=True, kw_only=True)
class ActivationPhraseDetected(Event):
    """The second phrase ("ROLL ON!") was heard."""

    confidence: float


@dataclass(frozen=True, kw_only=True)
class SpeakerVerificationCompleted(Event):
    """Result of speaker verification.

    ``score`` is probabilistic similarity, NOT proof of identity
    (see docs/ARCHITECTURE_DECISIONS.md, ADR-008).
    """

    verified: bool
    score: float
    # True when NO real verification ran (Phase 2 bypass). Never treat a bypassed
    # result as authentication; the UI and audit log show it as "BYPASSED".
    bypassed: bool = False


@dataclass(frozen=True, kw_only=True)
class AssistantActivated(Event):
    """Published once each time the assistant enters ACTIVE."""


@dataclass(frozen=True, kw_only=True)
class EmergencyStopRequested(Event):
    """The user asked to stop everything immediately."""

    reason: str = "User pressed emergency stop"


@dataclass(frozen=True, kw_only=True)
class ErrorOccurred(Event):
    """A component hit an error the user should know about.

    ``recoverable=False`` asks the ActivationService to enter the ERROR state.
    """

    message: str
    details: str = ""
    recoverable: bool = True
