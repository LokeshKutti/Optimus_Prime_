"""Writes important events to the audit trail.

Only small text descriptions are stored, never audio, transcripts, images or video.
For commands (Phase 4): the intent, status, target registry id and confidence, never
the spoken words, the search words or the website address.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.core.errors import OptimusError
from app.core.event_bus import EventBus
from app.core.interfaces.audit import AuditEntry, AuditRepository
from app.domain.events.base import Event
from app.domain.events.command_events import CommandEvent
from app.domain.events.system_events import (
    EmergencyStopRequested,
    ErrorOccurred,
    SpeakerVerificationCompleted,
    StateChanged,
)
from app.domain.events.voice_events import (
    MicrophoneStatusChanged,
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentStarted,
    SpeakerProfileStatusChanged,
    SpeechEngineStatusChanged,
    VoiceEngineStatusChanged,
)

logger = logging.getLogger(__name__)


def _describe(event: Event) -> tuple[str, str] | None:
    """Return (category, details) for events worth auditing, or None to skip."""
    if isinstance(event, StateChanged):
        return "state", f"{event.previous.value} -> {event.current.value}: {event.reason}"
    if isinstance(event, EmergencyStopRequested):
        return "security", event.reason
    if isinstance(event, SpeakerVerificationCompleted):
        why = f" ({event.message})" if event.message else ""
        return "security", f"verified={event.verified} score={event.score:.2f}{why}"
    if isinstance(event, SpeakerEnrollmentStarted):
        who = f" for {event.name}" if event.name else ""
        return "security", f"voice enrollment started{who} ({event.total_samples} recordings)"
    if isinstance(event, SpeakerEnrollmentCompleted):
        return "security", f"voice enrollment success={event.success}: {event.message}"
    if isinstance(event, SpeakerProfileStatusChanged):
        return "security", f"voice profiles: {event.profile_count} ({event.message})"
    if isinstance(event, SpeechEngineStatusChanged):
        return "voice", f"{event.component} model available={event.available}: {event.message}"
    # SpeechRecognized is deliberately NOT audited: transcripts are private.
    if isinstance(event, CommandEvent):
        command = event.command
        target = command.target
        # Websites and searches are private: only the kind of target is recorded.
        named = target is not None and target.kind.value == "application"
        where = (target.id if named else target.kind.value) if target is not None else "-"
        return "command", (f"{command.status.value} {command.intent.value} target={where} "
                           f"confidence={command.confidence:.2f} confirmation={command.requires_confirmation} "
                           f"executed={event.executed}")
    if isinstance(event, MicrophoneStatusChanged):
        # Privacy trail: when the microphone was opened/closed (never the audio itself).
        return "privacy", f"microphone {event.status.value}: {event.message}"
    if isinstance(event, VoiceEngineStatusChanged):
        return "voice", f"available={event.available} stand_in={event.stand_in}: {event.message}"
    if isinstance(event, ErrorOccurred):
        return "error", event.message
    return None


class AuditService:
    def __init__(self, event_bus: EventBus, repository: AuditRepository) -> None:
        self._bus = event_bus
        self._repository = repository
        self._unsubscribe: Callable[[], None] | None = None

    def start(self) -> None:
        # Subscribing to the base ``Event`` class receives every event.
        self._unsubscribe = self._bus.subscribe(Event, self._on_event)

    def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def _on_event(self, event: Event) -> None:
        described = _describe(event)
        if described is None:
            return
        category, details = described
        entry = AuditEntry(
            occurred_at=event.occurred_at, category=category,
            action=event.name, source=event.source, details=details,
        )
        try:
            self._repository.record(entry)
        except OptimusError:
            # The app keeps running without its audit log, but the failure is reported.
            logger.exception("Failed to write audit entry for %s", event.name)
