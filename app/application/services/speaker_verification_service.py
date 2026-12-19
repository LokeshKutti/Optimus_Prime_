"""Speaker verification step of the activation sequence (Phase 3 integration point).

    INTERFACE_READY --"ROLL ON!"--> AUTHENTICATING --[this service]--> SpeakerVerificationCompleted
                                                                         -> ActivationService -> ACTIVE

PHASE 2: there is NO biometric verification. ``BypassSpeakerVerifier`` returns
"verified" with ``bypassed=True``, and the UI and audit log show "BYPASSED" so
nobody mistakes it for authentication. Phase 3 replaces the verifier with a
SpeechBrain implementation of the same ``SpeakerVerifier`` Protocol. Nothing
else changes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.core.event_bus import EventBus
from app.core.interfaces.speaker_verification import SpeakerVerifier, VerificationResult
from app.domain.events.system_events import SpeakerVerificationCompleted, StateChanged
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)


class BypassSpeakerVerifier:
    """Performs NO verification. Phase 2 placeholder, clearly marked as such."""

    def verify(self, utterance: object | None) -> VerificationResult:
        return VerificationResult(verified=True, score=0.0, bypassed=True, method="bypass")


class SpeakerVerificationService:
    SOURCE = "speaker-verification"

    def __init__(self, event_bus: EventBus, verifier: SpeakerVerifier) -> None:
        self._bus = event_bus
        self._verifier = verifier
        self._unsubscribe: Callable[[], None] | None = None

    def start(self) -> None:
        self._unsubscribe = self._bus.subscribe(StateChanged, self._on_state_changed)

    def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def _on_state_changed(self, event: StateChanged) -> None:
        if event.current is not AppState.AUTHENTICATING:
            return
        # Phase 3: pass the in-memory "ROLL ON" utterance and run on a worker thread
        # (real verification takes ~100-300 ms).
        result = self._verifier.verify(None)
        if result.bypassed:
            logger.warning("Speaker verification BYPASSED (not implemented until Phase 3)")
        self._bus.publish(
            SpeakerVerificationCompleted(
                source=f"{self.SOURCE}:{result.method}",
                verified=result.verified,
                score=result.score,
                bypassed=result.bypassed,
            )
        )
