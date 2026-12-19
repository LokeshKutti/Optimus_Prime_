"""SIMULATED voice input - for development only.

THIS IS NOT VOICE RECOGNITION. It publishes the same events as the real voice
module, so the workflow can be tested without trained wake-word models.
The speaker ACCEPTED/REJECTED buttons are only offered in the developer
``speaker_verification.mode = "simulated"``; with real verification enabled
the SIMULATION panel cannot authenticate anyone. Every event it publishes carries
``source="simulation"`` so the audit log never confuses it with real input.
"""

from __future__ import annotations

from app.core.event_bus import EventBus
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    SpeakerVerificationCompleted,
    WakePhraseDetected,
)

SOURCE = "simulation"


class SimulatedVoiceInput:
    def __init__(self, event_bus: EventBus) -> None:
        self._bus = event_bus

    def wake_phrase(self) -> None:
        self._bus.publish(WakePhraseDetected(source=SOURCE, confidence=1.0))

    def activation_phrase(self) -> None:
        self._bus.publish(ActivationPhraseDetected(source=SOURCE, confidence=1.0))

    def speaker_verification(self, verified: bool) -> None:
        self._bus.publish(
            SpeakerVerificationCompleted(source=SOURCE, verified=verified, score=0.95 if verified else 0.20,
                                         message="SIMULATED")
        )
