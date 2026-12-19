"""Speaker verification step of the activation sequence (Phase 3).

    INTERFACE_READY --"ROLL ON!"--> AUTHENTICATING
        the recording that contained "ROLL ON" (offered by the phrase spotter)
        -> [voice-inference thread] compare with every enrolled profile
        -> SpeakerVerificationCompleted(verified, score, message, speaker)
        -> ActivationService: ACTIVE, or back to INTERFACE_READY / STANDBY

The activation phrase itself is the voice sample: no extra sentence. Only
when there is no recording of it (the SIMULATION button, or a wake-word
engine that gives no audio) does this service ask the user to say
"Optimus Prime, roll on" once more and verify that.

Safety rules (an unverified speaker must never reach ACTIVE):
* No model, no profile, an unreadable profile, a timeout or any error all
  produce ``verified=False`` with a clear message. There is no bypass.
* Results that arrive late (the state moved on) are discarded, and the
  ActivationService ignores results outside AUTHENTICATING anyway.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.application.services.activation_service import Cancellable, Scheduler, thread_timer_scheduler
from app.application.services.utterance_quality import QualityRequirements, quality_problem
from app.core.background_worker import BackgroundWorker
from app.core.errors import OptimusError
from app.core.event_bus import EventBus
from app.core.interfaces.speaker_verification import SpeakerVerifierModel, VerificationResult
from app.core.interfaces.utterance import Utterance
from app.core.state_manager import StateManager
from app.domain.events.system_events import SpeakerVerificationCompleted, StateChanged
from app.domain.events.voice_events import (
    SpeakerVerificationStarted,
    SpeechEngineStatusChanged,
    VoicePrompt,
)
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VerificationPolicy:
    sample_timeout_seconds: float = 10.0   # time to start speaking (only when no phrase recording exists)
    quality: QualityRequirements = QualityRequirements(min_speech_seconds=0.4)
    prompt: str = "Say \u201cOptimus Prime, roll on\u201d once more to verify your voice."
    phrase_sample_max_age_seconds: float = 5.0  # a phrase recording older than this is not used


class SpeakerVerificationService:
    SOURCE = "speaker-verification"

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        verifier: SpeakerVerifierModel | None,
        worker: BackgroundWorker,
        policy: VerificationPolicy = VerificationPolicy(),
        *,
        unavailable_reason: str = "",
        scheduler: Scheduler = thread_timer_scheduler,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._state = state_manager
        self._verifier = verifier
        self._worker = worker
        self._policy = policy
        self._schedule = scheduler
        self._lock = threading.Lock()
        self._ready = False
        self._reason = unavailable_reason or "speaker model not loaded yet"
        self._attempt = 0
        self._awaiting = False
        self._timer: Cancellable | None = None
        self._clock = clock
        self._phrase_sample: tuple[Utterance, float] | None = None
        self._unsubscribe: Callable[[], None] | None = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._unsubscribe = self._bus.subscribe(StateChanged, self._on_state_changed)
        if self._verifier is None:
            self._publish_status(False, self._reason)
        else:
            self._publish_status(False, "loading speaker model...")
            self._worker.submit("load speaker model", self._load)

    def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._cancel_timer()
        if self._verifier is not None:
            self._verifier.close()

    @property
    def ready(self) -> bool:
        with self._lock:
            return self._ready

    @property
    def unavailable_reason(self) -> str:
        with self._lock:
            return "" if self._ready else self._reason

    def _load(self) -> None:
        assert self._verifier is not None
        try:
            self._verifier.load()
        except OptimusError as exc:
            logger.error("Speaker verification unavailable: %s", exc)
            with self._lock:
                self._reason = str(exc)
            self._publish_status(False, str(exc))
            return
        with self._lock:
            self._ready = True
        self._publish_status(True, f"{self._verifier.name} ready")

    def _publish_status(self, available: bool, message: str) -> None:
        self._bus.publish(SpeechEngineStatusChanged(
            source=self.SOURCE, component="speaker", available=available, message=message))

    # ------------------------------------------------------------ checks

    def check(self, utterance: Utterance) -> VerificationResult:
        """Synchronous speaker check. Call ONLY on the voice-inference thread."""
        with self._lock:
            ready, reason = self._ready, self._reason
        if not ready or self._verifier is None:
            return VerificationResult(False, 0.0, "unavailable", f"Speaker verification unavailable: {reason}")
        return self._verifier.verify(utterance.samples, utterance.sample_rate)

    def offer_phrase_sample(self, utterance: Utterance) -> None:
        """The recording in which the activation phrase was heard (call BEFORE publishing
        ActivationPhraseDetected). It becomes the verification sample, so the user does
        not have to say anything else."""
        with self._lock:
            self._phrase_sample = (utterance, self._clock())

    def _take_phrase_sample(self) -> Utterance | None:
        with self._lock:
            offered, self._phrase_sample = self._phrase_sample, None
        if offered is None:
            return None
        utterance, at = offered
        if self._clock() - at > self._policy.phrase_sample_max_age_seconds:
            return None
        return utterance

    def handle_sample(self, utterance: Utterance) -> None:
        """A recording captured in VERIFICATION mode (called on the voice-worker thread)."""
        with self._lock:
            if not self._awaiting:
                return
            attempt = self._attempt
        problem = quality_problem(utterance, self._policy.quality)
        if problem is not None:
            # Not a failed attempt: e.g. a cough. Keep waiting.
            self._bus.publish(VoicePrompt(source=self.SOURCE, message=f"{problem} {self._policy.prompt}"))
            return
        with self._lock:
            if not self._awaiting or attempt != self._attempt:
                return
            self._awaiting = False
        self._cancel_timer()
        self._bus.publish(SpeakerVerificationStarted(source=self.SOURCE, message="Checking your voice..."))
        self._worker.submit("verify speaker", lambda: self._finish(attempt, self.check(utterance)))

    # ------------------------------------------------------------ events

    def _on_state_changed(self, event: StateChanged) -> None:
        if event.current is not AppState.AUTHENTICATING:
            with self._lock:
                self._awaiting = False
            self._cancel_timer()
            return
        with self._lock:
            self._attempt += 1
            attempt = self._attempt
            ready, reason = self._ready, self._reason
        if not ready or self._verifier is None:
            self._finish(attempt, VerificationResult(False, 0.0, "unavailable",
                                                     f"Speaker verification unavailable: {reason}"))
            return
        info = self._verifier.profile_info()
        if not info.enrolled:
            self._take_phrase_sample()
            self._finish(attempt, VerificationResult(False, 0.0, "no-profile", info.message))
            return
        sample = self._take_phrase_sample()
        if sample is not None and quality_problem(sample, self._policy.quality) is None:
            self._bus.publish(SpeakerVerificationStarted(source=self.SOURCE, message="VERIFYING SPEAKER..."))
            self._worker.submit("verify speaker", lambda: self._finish(attempt, self.check(sample)))
            return
        with self._lock:
            self._awaiting = True
        self._bus.publish(SpeakerVerificationStarted(source=self.SOURCE, message="VERIFYING SPEAKER..."))
        self._bus.publish(VoicePrompt(source=self.SOURCE, message=self._policy.prompt))
        self._cancel_timer()
        timer = self._schedule(self._policy.sample_timeout_seconds, lambda: self._on_timeout(attempt))
        with self._lock:
            self._timer = timer

    def _on_timeout(self, attempt: int) -> None:
        with self._lock:
            if not self._awaiting or attempt != self._attempt:
                return
            self._awaiting = False
            self._timer = None
        self._finish(attempt, VerificationResult(False, 0.0, "timeout",
                                                 "No speech heard: say \u201cOptimus Prime, roll on\u201d again."))

    def _finish(self, attempt: int, result: VerificationResult) -> None:
        with self._lock:
            stale = attempt != self._attempt
        if stale or self._state.state is not AppState.AUTHENTICATING:
            logger.info("Discarding a late speaker-verification result")
            return
        self._bus.publish(SpeakerVerificationCompleted(
            source=f"{self.SOURCE}:{result.method}",
            verified=result.verified,
            score=result.score,
            message=result.message,
            speaker_id=result.speaker_id,
            speaker_name=result.speaker_name,
        ))

    def _cancel_timer(self) -> None:
        with self._lock:
            timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()
