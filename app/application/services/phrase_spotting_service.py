"""Hears "OPTIMUS PRIME" and "ROLL ON" with the local speech model.

Used when no trained wake-word models are installed (the usual case): the
voice module cuts STANDBY / INTERFACE_READY audio into recordings and this
service transcribes each one on the voice-inference thread and looks for the
phrases (tolerating small mishearings, see phrase_matcher.py).

    STANDBY          "Optimus Prime"            -> WakePhraseDetected
    STANDBY          "Optimus Prime, roll on"   -> WakePhraseDetected + ActivationPhraseDetected
    INTERFACE_READY  "Roll on"                  -> ActivationPhraseDetected

The recording that contained "ROLL ON" is handed to speaker verification
BEFORE ActivationPhraseDetected is published, so the activation phrase itself
proves the voice: the user does not say anything extra.

Privacy: these transcripts are used only for matching. They are never
published, displayed, logged or stored; only "phrase heard" events are.
Everything runs locally; nothing is executed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.application.services.phrase_matcher import PhraseMatcher
from app.application.services.speaker_verification_service import SpeakerVerificationService
from app.application.services.utterance_quality import QualityRequirements, quality_problem
from app.core.background_worker import BackgroundWorker
from app.core.event_bus import EventBus
from app.core.interfaces.speech_recognition import SpeechTranscriber
from app.core.interfaces.utterance import Utterance
from app.core.state_manager import StateManager
from app.domain.events.system_events import ActivationPhraseDetected, WakePhraseDetected
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)

_LISTENING_STATES = frozenset({AppState.STANDBY, AppState.INTERFACE_READY})


class PhraseSpottingService:
    SOURCE = "voice"

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        transcriber: SpeechTranscriber | None,
        worker: BackgroundWorker,
        *,
        wake_phrase: str,
        activation_phrase: str,
        verification: SpeakerVerificationService | None,
        is_ready: Callable[[], bool],
        min_similarity: float = 0.8,
        quality: QualityRequirements = QualityRequirements(min_speech_seconds=0.3, min_snr_db=6.0),
    ) -> None:
        self._bus = event_bus
        self._state = state_manager
        self._transcriber = transcriber
        self._worker = worker
        self._verification = verification
        self._is_ready = is_ready
        self._quality = quality
        self._wake = PhraseMatcher(wake_phrase, min_similarity)
        self._activation = PhraseMatcher(activation_phrase, min_similarity)
        # Telling the model which words to expect makes it spell them correctly. Measured on
        # fast synthetic speech: hotwords alone still gave "Off team is Prime, roll on";
        # hotwords + prompt recognised every case, with 0 false matches in 231 other recordings.
        wake, act = wake_phrase.title(), activation_phrase.lower()
        self._hotwords = f"{wake}, {act}."
        self._prompt = f"{wake}. {wake}, {act}. {act.capitalize()}."

    @property
    def available(self) -> bool:
        return self._transcriber is not None

    def handle_utterance(self, utterance: Utterance) -> None:
        """A recording captured in WAKE_PHRASE mode (called on the voice-worker thread)."""
        if self._transcriber is None or self._state.state not in _LISTENING_STATES or not self._is_ready():
            return
        if quality_problem(utterance, self._quality) is not None:
            return  # clicks, coughs, very quiet sounds: not worth transcribing
        self._worker.submit("spot phrases", lambda: self._spot(utterance))

    def _spot(self, utterance: Utterance) -> None:
        if self._state.state not in _LISTENING_STATES:
            return
        assert self._transcriber is not None
        try:
            text = self._transcriber.transcribe(utterance.samples, utterance.sample_rate,
                                                hotwords=self._hotwords, prompt=self._prompt).text
        except Exception:  # noqa: BLE001 - a model error must not stop listening
            logger.exception("Phrase spotting failed")
            return
        wake = self._wake.find(text)
        activation = self._activation.find(text, start=wake.end if wake else 0)
        state = self._state.state
        if state is AppState.STANDBY:
            if wake is None:
                return
            logger.info("Wake phrase heard by speech recognition (similarity %.2f)", wake.score)
            self._bus.publish(WakePhraseDetected(source=self.SOURCE, confidence=wake.score))
            if activation is None or self._state.state is not AppState.INTERFACE_READY:
                return
        elif state is not AppState.INTERFACE_READY or activation is None:
            return
        logger.info("Activation phrase heard by speech recognition (similarity %.2f)", activation.score)
        if self._verification is not None:
            self._verification.offer_phrase_sample(utterance)
        self._bus.publish(ActivationPhraseDetected(source=self.SOURCE, confidence=activation.score))
