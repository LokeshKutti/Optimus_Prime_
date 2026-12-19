"""Voice enrollment: build the owner's voice profile from prompted sentences.

    user presses "Enroll my voice"  -> start_enrollment()
      -> SpeakerEnrollmentStarted (the voice module switches to ENROLLMENT mode)
      -> for each prompted sentence: quality check -> accepted / "please repeat"
      -> after N good sentences: [voice-inference thread] build + save profile
      -> SpeakerEnrollmentCompleted, SpeakerProfileStatusChanged

Security rules
* Enrollment only starts from an explicit user action; ordinary speech is never used.
* The FIRST enrollment is allowed when no profile exists. Re-enrolling or
  deleting an existing profile requires ACTIVE after a REAL speaker check,
  so a stranger cannot replace the owner's voice.
* Enrollment audio is kept in memory only and discarded once the profile is built.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from app.application.services.utterance_quality import QualityRequirements, quality_problem
from app.core.background_worker import BackgroundWorker
from app.core.errors import OptimusError
from app.core.event_bus import EventBus
from app.core.interfaces.speaker_verification import SpeakerProfileManager
from app.core.interfaces.utterance import Utterance
from app.core.state_manager import StateManager
from app.domain.events.system_events import SpeakerVerificationCompleted, StateChanged
from app.domain.events.voice_events import (
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentProgress,
    SpeakerEnrollmentStarted,
    SpeakerProfileStatusChanged,
)
from app.domain.models.app_state import AppState

logger = logging.getLogger(__name__)

# Varied sentences (different sounds) give a more robust voiceprint.
ENROLLMENT_PROMPTS: tuple[str, ...] = (
    "Optimus Prime, this is my voice and I am the owner of this computer.",
    "The quick brown fox jumps over the lazy dog near the river bank.",
    "Please open my documents and show me the schedule for today.",
    "Seven bright stars shine above the quiet mountain village tonight.",
    "Roll on, systems active, verify my voice and get ready to work.",
    "My favourite music plays softly while I finish my work in the evening.",
)

_FIRST_ENROLLMENT_STATES = frozenset({AppState.STANDBY, AppState.INTERFACE_READY, AppState.ACTIVE})


class EnrollmentNotAllowedError(OptimusError):
    """Enrollment (or profile deletion) is not allowed right now; the message says why."""


@dataclass(frozen=True)
class EnrollmentPolicy:
    samples: int = 5
    quality: QualityRequirements = QualityRequirements(min_speech_seconds=1.5, min_snr_db=10.0)


class SpeakerEnrollmentService:
    SOURCE = "speaker-enrollment"

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        profiles: SpeakerProfileManager | None,
        worker: BackgroundWorker,
        policy: EnrollmentPolicy = EnrollmentPolicy(),
        *,
        is_ready: Callable[[], bool] = lambda: True,
        unavailable_reason: Callable[[], str] = lambda: "",
    ) -> None:
        if not 1 <= policy.samples <= len(ENROLLMENT_PROMPTS):
            raise ValueError(f"enrollment samples must be 1..{len(ENROLLMENT_PROMPTS)}")
        self._bus = event_bus
        self._state = state_manager
        self._profiles = profiles
        self._worker = worker
        self._policy = policy
        self._is_ready = is_ready
        self._unavailable_reason = unavailable_reason
        self._lock = threading.Lock()
        self._session = 0              # increments per enrollment; 0 = none yet
        self._active = False
        self._samples: list[Utterance] = []
        self._owner_verified = False   # a REAL speaker check passed for the current ACTIVE period
        self._unsubscribers: list[Callable[[], None]] = []

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._unsubscribers = [
            self._bus.subscribe(StateChanged, self._on_state_changed),
            self._bus.subscribe(SpeakerVerificationCompleted, self._on_verification),
        ]
        self.publish_profile_status()

    def stop(self) -> None:
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        with self._lock:
            self._active = False
            self._samples.clear()

    # ------------------------------------------------------------ queries

    @property
    def enrolling(self) -> bool:
        with self._lock:
            return self._active

    def is_enrolled(self) -> bool:
        return self._profiles is not None and self._profiles.profile_info().enrolled

    def can_enroll(self) -> tuple[bool, str]:
        if self._profiles is None or not self._is_ready():
            return False, f"Speaker model unavailable: {self._unavailable_reason() or 'not loaded'}"
        state = self._state.state
        if self.is_enrolled():
            with self._lock:
                verified = self._owner_verified
            if state is not AppState.ACTIVE or not verified:
                return False, ("A voice profile already exists: activate the assistant with your "
                               "verified voice first, then re-enroll.")
        elif state not in _FIRST_ENROLLMENT_STATES:
            return False, f"Enrollment is not possible in state {state.value}"
        return True, ""

    # ------------------------------------------------------------ commands

    def start_enrollment(self) -> None:
        allowed, reason = self.can_enroll()
        if not allowed:
            raise EnrollmentNotAllowedError(reason)
        with self._lock:
            if self._active:
                return
            self._session += 1
            self._active = True
            self._samples = []
        logger.info("Voice enrollment started (%d samples)", self._policy.samples)
        self._bus.publish(SpeakerEnrollmentStarted(
            source=self.SOURCE, total_samples=self._policy.samples, prompt=ENROLLMENT_PROMPTS[0]))

    def cancel_enrollment(self, reason: str = "Enrollment cancelled") -> None:
        with self._lock:
            if not self._active:
                return
            self._active = False
            self._samples.clear()
        logger.info("%s", reason)
        self._bus.publish(SpeakerEnrollmentCompleted(source=self.SOURCE, success=False, message=reason))

    def delete_profile(self) -> None:
        if self._profiles is None:
            raise EnrollmentNotAllowedError("Speaker verification is unavailable")
        with self._lock:
            verified = self._owner_verified
        if self._state.state is not AppState.ACTIVE or not verified:
            raise EnrollmentNotAllowedError("Only the verified owner can delete the voice profile (while ACTIVE)")
        self._profiles.delete_profile()
        self.publish_profile_status()

    def publish_profile_status(self) -> None:
        if self._profiles is None:
            message = f"unavailable: {self._unavailable_reason() or 'speaker verification disabled'}"
            self._bus.publish(SpeakerProfileStatusChanged(source=self.SOURCE, enrolled=False, message=message))
            return
        info = self._profiles.profile_info()
        self._bus.publish(SpeakerProfileStatusChanged(source=self.SOURCE, enrolled=info.enrolled,
                                                      message=info.message))

    # ------------------------------------------------------------ samples

    def handle_sample(self, utterance: Utterance) -> None:
        """A sentence captured in ENROLLMENT mode (called on the voice-worker thread)."""
        total = self._policy.samples
        problem = quality_problem(utterance, self._policy.quality)
        with self._lock:
            if not self._active:
                return
            session = self._session
            done = len(self._samples)
            if problem is None:
                self._samples.append(utterance)
                done += 1
            finished = done >= total
            if finished:
                samples, self._samples = self._samples, []
        if problem is not None:
            self._bus.publish(SpeakerEnrollmentProgress(
                source=self.SOURCE, accepted=False, samples_done=done, total_samples=total,
                message=f"Sample rejected: {problem} Please read the sentence again.",
                next_prompt=ENROLLMENT_PROMPTS[done]))
            return
        self._bus.publish(SpeakerEnrollmentProgress(
            source=self.SOURCE, accepted=True, samples_done=done, total_samples=total,
            message=f"Sample {done} of {total} accepted.",
            next_prompt="" if finished else ENROLLMENT_PROMPTS[done]))
        if finished:
            self._worker.submit("create voice profile", lambda: self._create_profile(session, samples))

    def _create_profile(self, session: int, samples: list[Utterance]) -> None:
        assert self._profiles is not None
        try:
            outcome = self._profiles.create_profile([u.samples for u in samples], samples[0].sample_rate)
        finally:
            samples.clear()  # enrollment audio is not kept
        with self._lock:
            current = self._active and session == self._session
            if current:
                self._active = False
        if not current:
            logger.info("Enrollment result discarded (cancelled meanwhile)")
            return
        message = outcome.message
        if outcome.sample_scores:
            message += " | sample similarity: " + ", ".join(f"{s:.2f}" for s in outcome.sample_scores)
        self._bus.publish(SpeakerEnrollmentCompleted(source=self.SOURCE, success=outcome.success, message=message))
        self.publish_profile_status()

    # ------------------------------------------------------------ events

    def _on_verification(self, event: SpeakerVerificationCompleted) -> None:
        # Only results from the REAL verifier count (not the SIMULATION panel).
        if event.verified and event.source.startswith("speaker-verification"):
            with self._lock:
                self._owner_verified = True

    def _on_state_changed(self, event: StateChanged) -> None:
        if event.current is not AppState.ACTIVE:
            with self._lock:
                self._owner_verified = False
        if self.enrolling:
            self.cancel_enrollment(f"Enrollment cancelled: state changed to {event.current.value}")
