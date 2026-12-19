"""Speech-to-text while ACTIVE (Phase 3): recording -> transcript -> speaker check.

    voice module (DICTATION mode) -> handle_utterance()
      -> [voice-inference thread]
           1. faster-whisper -> text      (no words -> ignored quietly: it was noise)
           2. speaker check: is this an enrolled person?  (no -> text discarded)
      -> SpeechRecognized(text, speaker)   (displayed by the UI)

Transcribing first means a cough, a door or the TV produces "no words"
instead of a confusing "voice not verified". The text of an unverified
speaker is never published: it is discarded in memory.

NOTHING is executed. The Phase 4 command router listens to SpeechRecognized and
turns the text into a structured command (understood and shown, not executed).

Privacy: transcripts are published as events for the UI only. They are not
written to the log file or the audit database (only their length is logged).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.application.services.utterance_quality import QualityRequirements, quality_problem
from app.core.background_worker import BackgroundWorker
from app.core.errors import OptimusError
from app.core.event_bus import EventBus
from app.core.interfaces.speaker_verification import VerificationResult
from app.core.interfaces.speech_recognition import SpeechTranscriber
from app.core.interfaces.utterance import Utterance
from app.core.state_manager import StateManager
from app.domain.events.voice_events import (
    SpeechEngineStatusChanged,
    SpeechRecognitionFailed,
    SpeechRecognitionStarted,
    SpeechRecognized,
)
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)

SpeakerCheck = Callable[[Utterance], VerificationResult]


@dataclass(frozen=True)
class SpeechPolicy:
    verify_each_utterance: bool = True
    timeout_seconds: float = 20.0           # results slower than this are discarded
    duplicate_window_seconds: float = 3.0   # identical text within this time is ignored
    quality: QualityRequirements = QualityRequirements(min_speech_seconds=0.3, min_snr_db=6.0)
    vocabulary: str = ""                    # words to expect, e.g. "Chrome, Edge, Brave" (hotwords)


class SpeechRecognitionService:
    SOURCE = "speech"

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        transcriber: SpeechTranscriber | None,
        worker: BackgroundWorker,
        policy: SpeechPolicy = SpeechPolicy(),
        *,
        speaker_check: SpeakerCheck | None = None,
        unavailable_reason: str = "",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if policy.verify_each_utterance and speaker_check is None:
            raise ValueError("verify_each_utterance requires a speaker_check")
        self._bus = event_bus
        self._state = state_manager
        self._transcriber = transcriber
        self._worker = worker
        self._policy = policy
        self._speaker_check = speaker_check
        self._clock = clock
        self._lock = threading.Lock()
        self._ready = False
        self._reason = unavailable_reason or "speech model not loaded yet"
        self._last_text = ""
        self._last_text_at = -1e9

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        if self._transcriber is None:
            self._publish_status(False, self._reason)
        else:
            self._publish_status(False, "loading speech model...")
            self._worker.submit("load speech model", self._load)

    def stop(self) -> None:
        if self._transcriber is not None:
            self._transcriber.close()

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._ready

    def _load(self) -> None:
        assert self._transcriber is not None
        try:
            self._transcriber.load()
        except OptimusError as exc:
            logger.error("Speech recognition unavailable: %s", exc)
            with self._lock:
                self._reason = str(exc)
            self._publish_status(False, str(exc))
            return
        with self._lock:
            self._ready = True
        self._publish_status(True, f"{self._transcriber.name} ready")

    def _publish_status(self, available: bool, message: str) -> None:
        self._bus.publish(SpeechEngineStatusChanged(
            source=self.SOURCE, component="speech", available=available, message=message))

    # ------------------------------------------------------------ sentences

    def handle_utterance(self, utterance: Utterance) -> None:
        """A sentence captured in DICTATION mode (called on the voice-worker thread)."""
        if self._state.state is not AppState.ACTIVE:
            return
        with self._lock:
            ready, reason = self._ready, self._reason
        if not ready:
            self._fail(f"Speech recognition unavailable: {reason}")
            return
        problem = quality_problem(utterance, self._policy.quality)
        if problem is not None:
            self._fail(f"Not transcribed: {problem}")
            return
        self._worker.submit("transcribe", lambda: self._transcribe(utterance))

    def _transcribe(self, utterance: Utterance) -> None:
        if self._state.state is not AppState.ACTIVE:
            return  # the user left ACTIVE while this sentence was waiting
        assert self._transcriber is not None
        started = self._clock()
        self._bus.publish(SpeechRecognitionStarted(source=self.SOURCE,
                                                   audio_seconds=round(utterance.duration_seconds, 2)))
        speaker_score: float | None = None
        speaker_name = ""
        try:
            transcript = self._transcriber.transcribe(utterance.samples, utterance.sample_rate,
                                                      hotwords=self._policy.vocabulary)
            text = transcript.text.strip()
            if not text:
                self._fail("No words recognized (background noise?)")
                return
            if self._speaker_check is not None:
                check = self._speaker_check(utterance)
                if not check.verified:
                    self._fail(_not_verified_reason(utterance.duration_seconds, check.message, check.score))
                    return
                speaker_score, speaker_name = check.score, check.speaker_name
        except Exception as exc:  # noqa: BLE001 - report any model failure to the user
            logger.exception("Speech recognition failed")
            self._fail(f"Speech recognition error: {exc}")
            return
        elapsed = self._clock() - started
        if elapsed > self._policy.timeout_seconds:
            self._fail(f"Speech recognition took too long ({elapsed:.1f} s): result discarded. "
                       "Choose a smaller model in Voice Settings.")
            return
        if self._state.state is not AppState.ACTIVE:
            logger.info("Transcript discarded: no longer ACTIVE")
            return
        if self._is_duplicate(text):
            logger.info("Duplicate transcript ignored")
            return
        logger.info("Transcribed %.1f s of audio in %.2f s (%d characters)",
                    utterance.duration_seconds, elapsed, len(text))  # never the text itself
        self._bus.publish(SpeechRecognized(
            source=self.SOURCE, text=text, language=transcript.language,
            audio_seconds=round(utterance.duration_seconds, 2), processing_seconds=round(elapsed, 2),
            speaker_score=speaker_score, speaker_name=speaker_name))

    def _is_duplicate(self, text: str) -> bool:
        key = " ".join(text.lower().split())
        now = self._clock()
        with self._lock:
            duplicate = key == self._last_text and now - self._last_text_at < self._policy.duplicate_window_seconds
            self._last_text, self._last_text_at = key, now
        return duplicate

    def _fail(self, reason: str) -> None:
        self._bus.publish(SpeechRecognitionFailed(source=self.SOURCE, reason=reason))


# Below this length the voiceprint has little to go on (real-mic log, Phase 4 test: commands of
# 0.8-1.3 s scored 0.25-0.43, longer sentences mostly 0.47-0.62 against a threshold of 0.45).
SHORT_COMMAND_SECONDS = 1.4


def _not_verified_reason(seconds: float, message: str, score: float) -> str:
    """Why a sentence was ignored. A very short one gets a hint the user can act on."""
    if seconds < SHORT_COMMAND_SECONDS:
        return (f"Ignored: speaker not verified. That was too short ({seconds:.1f} s) to recognise "
                f"your voice: say it a little longer, like “Close Google Chrome”. (score {score:.2f})")
    return f"Ignored: speaker not verified ({message}, score {score:.2f})"
