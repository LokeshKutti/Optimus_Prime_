"""The command router (planned since Phase 1 as ADR-009, built in Phase 4).

    SpeechRecognized (Phase 3: verified speaker, ACTIVE only)
      -> CommandRouter.handle_text()
           1. state must be ACTIVE, the speaker must be verified   (else CommandRejected)
           2. CommandInterpreter: text -> StructuredCommand          (with the conversation context)
           3. validate again against the catalog                    (else CommandRejected)
           4. ResponseGenerator: the reply in words
      -> CommandCreated | CommandNeedsClarification | CommandUnsupported | CommandRejected

PHASE 4 EXECUTES NOTHING on the computer. Commands are understood, validated and
shown. The only effects are inside the assistant itself:
* "Stop listening" puts the assistant to sleep (ACTIVE -> STANDBY), like the Sleep button;
* "Cancel that" drops an open question;
* "Help", "Status", "Repeat that" and "What applications…" only produce a reply.

A future execution layer (Phase 5) must validate every command AGAIN before it runs
anything: understanding a command is not permission to run it.

Privacy: the log and the audit trail get the intent, the status and the registry id of
the target, never the transcript or the search words.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.application.command_understanding.catalog import CommandCatalog
from app.application.command_understanding.context import ConversationContext
from app.application.command_understanding.interpreter import CommandInterpreter, Interpretation
from app.application.command_understanding.responses import ResponseGenerator
from app.core.errors import OptimusError
from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.command_events import (
    CommandCreated,
    CommandEvent,
    CommandNeedsClarification,
    CommandRejected,
    CommandUnsupported,
)
from app.domain.events.system_events import EmergencyStopRequested, StateChanged
from app.domain.events.voice_events import SpeechRecognized
from app.domain.models.app_state import OPERATIONAL_STATES, AppState
from app.domain.models.command import (
    CommandStatus,
    Intent,
    InvalidCommandError,
    StructuredCommand,
    TargetKind,
)

logger = logging.getLogger(__name__)

SOURCE = "command-router"
_EVENTS: dict[CommandStatus, type[CommandEvent]] = {
    CommandStatus.READY: CommandCreated,
    CommandStatus.REQUIRES_CONFIRMATION: CommandCreated,
    CommandStatus.NEEDS_CLARIFICATION: CommandNeedsClarification,
    CommandStatus.UNSUPPORTED: CommandUnsupported,
    CommandStatus.REJECTED: CommandRejected,
}


class CommandRouter:
    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        interpreter: CommandInterpreter,
        context: ConversationContext,
        responses: ResponseGenerator,
        *,
        speaker_threshold: float,
        allow_unverified: bool = False,
        stop_listening: Callable[[], None] | None = None,
    ) -> None:
        self._bus = event_bus
        self._state = state_manager
        self._interpreter = interpreter
        self._catalog: CommandCatalog = interpreter.catalog
        self._context = context
        self._responses = responses
        self._threshold = speaker_threshold
        self._allow_unverified = allow_unverified  # only the developer "simulated" verification mode
        self._stop_listening = stop_listening
        self._unsubscribers: list[Callable[[], None]] = []

    def start(self) -> None:
        self._unsubscribers = [
            self._bus.subscribe(SpeechRecognized, self._on_speech),
            self._bus.subscribe(StateChanged, self._on_state),
            self._bus.subscribe(EmergencyStopRequested, lambda _e: self._context.clear()),
        ]

    def stop(self) -> None:
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._context.clear()

    # ------------------------------------------------------------ input

    def _on_speech(self, event: SpeechRecognized) -> None:
        self.handle_text(event.text, speaker=event.speaker_name, speaker_score=event.speaker_score)

    def _on_state(self, event: StateChanged) -> None:
        if event.current not in OPERATIONAL_STATES:
            self._context.clear()  # sleeping, stopped or shutting down: forget the conversation

    def handle_text(self, text: str, *, speaker: str = "", speaker_score: float | None = None,
                    source: str = "voice") -> CommandEvent:
        """Understand one sentence and publish the result. Returns the published event."""
        if self._state.state is not AppState.ACTIVE:
            return self._publish(self._rejected("not active", speaker, source), text)
        verified = speaker_score is not None and speaker_score >= self._threshold
        if not (verified or self._allow_unverified):
            return self._publish(self._rejected("unverified", speaker, source), text)

        had_question = self._context.pending()
        interpretation = self._interpreter.interpret(text, context=self._context, speaker=speaker,
                                                     source=source)
        problem = self.validate(interpretation.command)
        if problem:
            logger.warning("Command rejected by validation: %s", problem)
            return self._publish(self._rejected("invalid", speaker, source), text)

        command = interpretation.command
        if command.intent is Intent.UNKNOWN and had_question is not None:
            # Not an answer we understood: ask the open question again, keep it open.
            response = f"Sorry, I didn't get that. {self._responses.question(had_question.command)}"
            return self._publish(interpretation, text, response=response)
        if command.intent is Intent.REPEAT_LAST_RESPONSE:
            # Repeat without changing the conversation (an open question stays open).
            return self._publish(interpretation, text,
                                 response=self._responses.respond(
                                     interpretation, last_response=self._context.last_response()))

        cancelled = command.intent is Intent.CANCEL_COMMAND and self._context.clear_pending()
        response = self._responses.respond(interpretation, cancelled=cancelled,
                                           status_text=self._status_text(speaker))
        self._context.remember(interpretation, response)
        published = self._publish(interpretation, text, response=response)
        if command.intent is Intent.STOP_LISTENING and command.is_complete:
            self._sleep()
        return published

    # -------------------------------------------------------- validation

    def validate(self, command: StructuredCommand) -> str:
        """Check a command against the catalog again. Returns the problem, or "" if valid.

        The interpreter already builds valid commands; this second check makes sure that
        nothing outside the catalog can pass, even if a bug or a future input path creates
        a command some other way.
        """
        try:
            if command.intent is Intent.UNKNOWN:
                return "" if command.status in (CommandStatus.UNSUPPORTED, CommandStatus.REJECTED) \
                    else "an UNKNOWN intent must be UNSUPPORTED or REJECTED"
            spec = self._catalog.intents.get(command.intent)
            if spec is None:
                return f"{command.intent.value} is not in the catalog"
            if command.is_complete and command.requires_confirmation != spec.sensitive:
                return f"{command.intent.value}: confirmation flag does not match the catalog"
            target = command.target
            if target is not None and target.kind is TargetKind.APPLICATION \
                    and self._catalog.application(target.id) is None:
                return f"unknown application id {target.id!r}"
            allowed = {"direction"} if spec.direction is not None else set()
            if command.intent is Intent.WEB_SEARCH:
                allowed.add("query")
            if command.intent is Intent.OPEN_WEBSITE:
                allowed.add("url")
            extra = set(command.parameters) - allowed
            if extra:
                return f"{command.intent.value} does not take {sorted(extra)}"
            if spec.direction is not None and command.parameters.get("direction") != spec.direction.value:
                return f"{command.intent.value}: wrong direction"
            if "url" in command.parameters:
                if target is None or target.kind is not TargetKind.WEBSITE \
                        or command.parameters["url"] != f"https://{target.id}":
                    return "url does not match the website target"
            return ""
        except (InvalidCommandError, AttributeError, KeyError) as exc:  # pragma: no cover - defensive
            return f"malformed command: {exc}"

    # ----------------------------------------------------------- helpers

    def _rejected(self, reason: str, speaker: str, source: str) -> Interpretation:
        return Interpretation(StructuredCommand(intent=Intent.UNKNOWN, status=CommandStatus.REJECTED,
                                                speaker=speaker[:40], source=source), rejection=reason)

    def _status_text(self, speaker: str) -> str:
        who = f" Your voice is verified as {speaker}." if speaker else ""
        return (f"I'm active and listening.{who} I understand commands, but running them comes "
                f"in a later phase.")

    def _publish(self, interpretation: Interpretation, transcript: str, *, response: str | None = None
                 ) -> CommandEvent:
        command = interpretation.command
        if response is None:
            response = self._responses.respond(interpretation)
        spec = self._catalog.intents.get(command.intent)
        event_type = _EVENTS[command.status]
        event = event_type(source=SOURCE, command=command, transcript=transcript if isinstance(transcript, str)
                           else "", response=response, action=self._responses.action(command),
                           handled_internally=bool(spec and spec.internal and command.is_complete))
        target = (command.target.id or command.target.kind.value) if command.target else "-"
        logger.info("Command %s: %s target=%s confidence=%.2f (transcript %d characters)",
                    command.status.value, command.intent.value, target, command.confidence,
                    len(transcript) if isinstance(transcript, str) else 0)
        self._bus.publish(event)
        return event

    def _sleep(self) -> None:
        if self._stop_listening is None:
            return
        try:
            self._stop_listening()
        except OptimusError as exc:
            logger.warning("Stop listening failed: %s", exc)
