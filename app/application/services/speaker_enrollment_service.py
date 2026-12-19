"""Voice enrollment: build a person's voice profile from prompted recordings.

    user presses "Enroll" / "Add person"  -> start_enrollment(name)
      -> SpeakerEnrollmentStarted (the voice module switches to ENROLLMENT mode)
      -> for each prompt: quality check -> accepted / "please repeat"
      -> after the whole script: [voice-inference thread] build + save the profile
      -> SpeakerEnrollmentCompleted, SpeakerProfileStatusChanged

The script mixes the activation phrase, short commands and two sentences,
because the assistant mostly hears short commands ("Open Chrome") and must
recognise the voice in them (see verifier.py for the measurements).

Security rules
* Enrollment only starts from an explicit user action; ordinary speech is never used.
* The FIRST person enrolled on this computer becomes the OWNER. That is allowed
  while no usable profile exists.
* Adding or removing people requires the OWNER, verified by voice (ACTIVE
  after a REAL speaker check), so a stranger cannot add themselves or remove anyone.
* A verified person may re-enroll their own voice; the owner may re-enroll anyone.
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
from app.core.interfaces.speaker_verification import (
    EnrollmentSample,
    ProfileInfo,
    ProfileSummary,
    SpeakerProfileManager,
)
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
from app.domain.models.voice import SpeakerRole

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EnrollmentPrompt:
    text: str
    short: bool   # a phrase or command: shorter recordings are accepted


ENROLLMENT_SCRIPT: tuple[EnrollmentPrompt, ...] = (
    EnrollmentPrompt("Optimus Prime, roll on.", True),
    EnrollmentPrompt("Optimus Prime, roll on.", True),
    EnrollmentPrompt("Optimus Prime.", True),
    EnrollmentPrompt("Roll on.", True),
    EnrollmentPrompt("Open Chrome.", True),
    EnrollmentPrompt("Open Edge.", True),
    EnrollmentPrompt("Open Brave.", True),
    EnrollmentPrompt("Open Notepad.", True),
    EnrollmentPrompt("Close this window.", True),
    # Closing commands are very short, so the voice check needs examples of them (Phase 4 test).
    EnrollmentPrompt("Close Chrome.", True),
    EnrollmentPrompt("Close this application.", True),
    EnrollmentPrompt("Close it.", True),
    EnrollmentPrompt("Quit Chrome.", True),  # a bare "Quit." can be too short to record
    EnrollmentPrompt("Open another tab.", True),
    EnrollmentPrompt("Volume up.", True),
    EnrollmentPrompt("The quick brown fox jumps over the lazy dog near the river bank.", False),
    EnrollmentPrompt("Please open my documents and show me the schedule for today.", False),
)

MAX_NAME_LENGTH = 30
_FIRST_ENROLLMENT_STATES = frozenset({AppState.STANDBY, AppState.INTERFACE_READY, AppState.ACTIVE})


class EnrollmentNotAllowedError(OptimusError):
    """Enrollment (or profile removal) is not allowed right now; the message says why."""


@dataclass(frozen=True)
class EnrollmentPolicy:
    short_quality: QualityRequirements = QualityRequirements(min_speech_seconds=0.4, min_snr_db=10.0)
    long_quality: QualityRequirements = QualityRequirements(min_speech_seconds=1.5, min_snr_db=10.0)
    script: tuple[EnrollmentPrompt, ...] = ENROLLMENT_SCRIPT


@dataclass
class _Session:
    number: int
    name: str
    role: SpeakerRole
    replace_id: str
    samples: list[EnrollmentSample]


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
        if not policy.script:
            raise ValueError("the enrollment script must not be empty")
        self._bus = event_bus
        self._state = state_manager
        self._profiles = profiles
        self._worker = worker
        self._policy = policy
        self._is_ready = is_ready
        self._unavailable_reason = unavailable_reason
        self._lock = threading.Lock()
        self._counter = 0
        self._session: _Session | None = None
        self._verified_id = ""         # who a REAL speaker check verified for the current ACTIVE period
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
            self._session = None

    # ------------------------------------------------------------ queries

    @property
    def enrolling(self) -> bool:
        with self._lock:
            return self._session is not None

    @property
    def total_samples(self) -> int:
        return len(self._policy.script)

    def profile_info(self) -> ProfileInfo:
        if self._profiles is None:
            return ProfileInfo(False, f"unavailable: {self._unavailable_reason() or 'speaker verification disabled'}")
        return self._profiles.profile_info()

    def is_enrolled(self) -> bool:
        return self.profile_info().enrolled

    def verified_speaker(self) -> ProfileSummary | None:
        """The person verified by voice for the current ACTIVE period, if any."""
        with self._lock:
            verified_id = self._verified_id
        if not verified_id or self._state.state is not AppState.ACTIVE:
            return None
        return self.profile_info().find(verified_id)

    def can_add_person(self) -> tuple[bool, str]:
        """May a NEW profile be recorded now? (The first one becomes the owner.)"""
        problem = self._model_problem()
        if problem:
            return False, problem
        if not self.is_enrolled():
            state = self._state.state
            if state not in _FIRST_ENROLLMENT_STATES:
                return False, f"Enrollment is not possible in state {state.value}"
            return True, ""
        return self._owner_check("add a person")

    def can_reenroll(self, profile_id: str) -> tuple[bool, str]:
        problem = self._model_problem()
        if problem:
            return False, problem
        speaker = self.verified_speaker()
        if speaker is None:
            return False, "Say the activation phrase first so your voice is verified, then re-enroll."
        if speaker.profile_id != profile_id and speaker.role is not SpeakerRole.OWNER:
            return False, "Only the owner can re-enroll someone else."
        return True, ""

    def can_remove(self, profile_id: str) -> tuple[bool, str]:
        if self._profiles is None:
            return False, "Speaker verification is unavailable"
        allowed, reason = self._owner_check("remove a profile")
        if not allowed:
            return False, reason
        info = self.profile_info()
        target = info.find(profile_id)
        if target is None:
            return False, "That profile no longer exists"
        if target.role is SpeakerRole.OWNER and len(info.profiles) > 1:
            return False, "Remove the other people first: the owner's profile must be removed last."
        return True, ""

    # ------------------------------------------------------------ commands

    def start_enrollment(self, name: str = "", *, profile_id: str = "") -> None:
        """Record a new person (``profile_id`` empty) or re-enroll an existing one."""
        info = self.profile_info()
        if profile_id:
            allowed, reason = self.can_reenroll(profile_id)
            target = info.find(profile_id)
            if allowed and target is None:
                allowed, reason = False, "That profile no longer exists"
            name, role = (target.name, target.role) if target is not None else (name, SpeakerRole.MEMBER)
        else:
            allowed, reason = self.can_add_person()
            role = SpeakerRole.MEMBER if info.enrolled else SpeakerRole.OWNER
            name = name.strip() or ("Owner" if role is SpeakerRole.OWNER else "")
            if allowed:
                allowed, reason = self._check_name(name, info)
        if not allowed:
            raise EnrollmentNotAllowedError(reason)
        with self._lock:
            if self._session is not None:
                return
            self._counter += 1
            self._session = _Session(self._counter, name, role, profile_id, [])
        logger.info("Voice enrollment started (%d recordings, %s)", self.total_samples, role.value)
        self._bus.publish(SpeakerEnrollmentStarted(
            source=self.SOURCE, total_samples=self.total_samples, prompt=self._policy.script[0].text, name=name))

    def cancel_enrollment(self, reason: str = "Enrollment cancelled") -> None:
        with self._lock:
            if self._session is None:
                return
            self._session.samples.clear()
            self._session = None
        logger.info("%s", reason)
        self._bus.publish(SpeakerEnrollmentCompleted(source=self.SOURCE, success=False, message=reason))

    def delete_profile(self, profile_id: str) -> None:
        allowed, reason = self.can_remove(profile_id)
        if not allowed:
            raise EnrollmentNotAllowedError(reason)
        assert self._profiles is not None
        self._profiles.delete_profile(profile_id)
        with self._lock:
            if self._verified_id == profile_id:
                self._verified_id = ""
        self.publish_profile_status()

    def publish_profile_status(self) -> None:
        info = self.profile_info()
        self._bus.publish(SpeakerProfileStatusChanged(
            source=self.SOURCE, enrolled=info.enrolled, message=info.message, profile_count=len(info.profiles)))

    # ------------------------------------------------------------ samples

    def handle_sample(self, utterance: Utterance) -> None:
        """A recording captured in ENROLLMENT mode (called on the voice-worker thread)."""
        script = self._policy.script
        total = len(script)
        with self._lock:
            session = self._session
            if session is None:
                return
            prompt = script[len(session.samples)]
            quality = self._policy.short_quality if prompt.short else self._policy.long_quality
            problem = quality_problem(utterance, quality)
            if problem is None:
                session.samples.append(EnrollmentSample(utterance.samples, prompt.short))
            done = len(session.samples)
            finished = done >= total
            if finished:
                self._session = None
        if problem is not None:
            self._bus.publish(SpeakerEnrollmentProgress(
                source=self.SOURCE, accepted=False, samples_done=done, total_samples=total,
                message=f"Recording rejected: {problem} Please say it again.", next_prompt=prompt.text))
            return
        self._bus.publish(SpeakerEnrollmentProgress(
            source=self.SOURCE, accepted=True, samples_done=done, total_samples=total,
            message=f"Recording {done} of {total} accepted.",
            next_prompt="" if finished else script[done].text))
        if finished:
            self._worker.submit("create voice profile",
                                lambda: self._create_profile(session, utterance.sample_rate))

    def _create_profile(self, session: _Session, sample_rate: int) -> None:
        assert self._profiles is not None
        try:
            outcome = self._profiles.create_profile(session.name, session.role, session.samples, sample_rate,
                                                    replace_id=session.replace_id)
        finally:
            session.samples.clear()  # enrollment audio is not kept
        message = outcome.message
        if outcome.sample_scores:
            message += " | consistency: " + ", ".join(f"{s:.2f}" for s in outcome.sample_scores)
        self._bus.publish(SpeakerEnrollmentCompleted(source=self.SOURCE, success=outcome.success, message=message))
        self.publish_profile_status()

    # ------------------------------------------------------------ helpers

    def _model_problem(self) -> str:
        if self._profiles is None or not self._is_ready():
            return f"Speaker model unavailable: {self._unavailable_reason() or 'not loaded'}"
        return ""

    def _owner_check(self, action: str) -> tuple[bool, str]:
        speaker = self.verified_speaker()
        if speaker is None:
            return False, f"Only the owner can {action}: say the activation phrase first so your voice is verified."
        if speaker.role is not SpeakerRole.OWNER:
            return False, f"Only the owner can {action} ({speaker.name} is not the owner)."
        return True, ""

    @staticmethod
    def _check_name(name: str, info: ProfileInfo) -> tuple[bool, str]:
        if not name:
            return False, "Enter the person's name."
        if len(name) > MAX_NAME_LENGTH or not name.isprintable():
            return False, f"The name must be at most {MAX_NAME_LENGTH} ordinary characters."
        if any(p.name.casefold() == name.casefold() for p in info.profiles):
            return False, f"A profile named {name!r} already exists."
        return True, ""

    # ------------------------------------------------------------ events

    def _on_verification(self, event: SpeakerVerificationCompleted) -> None:
        # Only results from the REAL verifier count (not the SIMULATION panel).
        if event.verified and event.speaker_id and event.source.startswith("speaker-verification"):
            with self._lock:
                self._verified_id = event.speaker_id

    def _on_state_changed(self, event: StateChanged) -> None:
        if event.current is not AppState.ACTIVE:
            with self._lock:
                self._verified_id = ""
        if self.enrolling:
            self.cancel_enrollment(f"Enrollment cancelled: state changed to {event.current.value}")
