"""Delivers each captured sentence to the service for its listening mode.

The voice module calls this (it implements ``UtteranceSink``), so the voice
module never needs to know about application services.
"""

from __future__ import annotations

import logging

from app.application.services.speaker_enrollment_service import SpeakerEnrollmentService
from app.application.services.speaker_verification_service import SpeakerVerificationService
from app.application.services.speech_recognition_service import SpeechRecognitionService
from app.core.interfaces.utterance import Utterance
from app.domain.models.voice import ListeningMode

logger = logging.getLogger(__name__)


class UtteranceRouter:
    def __init__(self, verification: SpeakerVerificationService | None, enrollment: SpeakerEnrollmentService,
                 speech: SpeechRecognitionService) -> None:
        self._verification = verification
        self._enrollment = enrollment
        self._speech = speech

    def __call__(self, mode: ListeningMode, utterance: Utterance) -> None:
        if mode is ListeningMode.VERIFICATION:
            if self._verification is not None:  # None only in the developer "simulated" mode
                self._verification.handle_sample(utterance)
        elif mode is ListeningMode.ENROLLMENT:
            self._enrollment.handle_sample(utterance)
        elif mode is ListeningMode.DICTATION:
            self._speech.handle_utterance(utterance)
        else:
            logger.debug("Sentence ignored in mode %s", mode.value)
