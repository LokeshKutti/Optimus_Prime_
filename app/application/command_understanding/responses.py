"""Local reply templates: what the assistant says back about a command.

Examples:
    "Open Chrome."   -> "I understood: Launch Google Chrome."
    "Open it."       -> "Which application would you like me to open?"
    "Open Google."   -> "Do you mean the Google Chrome app or the website google.com?"
    "Do something."  -> "I couldn't identify a supported command."

Only fixed sentences with the understood names filled in; no chatbot, nothing online.
"""

from __future__ import annotations

from app.application.command_understanding.catalog import CommandCatalog
from app.application.command_understanding.interpreter import Interpretation
from app.domain.models.command import (
    SLOT_APP,
    SLOT_QUERY,
    SLOT_WEBSITE,
    CommandStatus,
    Intent,
    StructuredCommand,
    Target,
    TargetKind,
)

_APP_VERBS = {
    Intent.LAUNCH_APPLICATION: "open",
    Intent.CLOSE_APPLICATION: "close",
    Intent.SWITCH_APPLICATION: "switch to",
    Intent.MINIMIZE_WINDOW: "minimize",
    Intent.MAXIMIZE_WINDOW: "maximize",
    Intent.RESTORE_WINDOW: "restore",
}
_REJECTIONS = {
    "unverified": "Commands are accepted only from a verified voice.",
    "not active": "I take commands only while I'm active. Say the activation phrase first.",
}
NOT_UNDERSTOOD = "I couldn't identify a supported command."


def _describe(target: Target) -> str:
    if target.kind is TargetKind.APPLICATION:
        return f"the {target.name} app"
    if target.kind is TargetKind.WEBSITE:
        return f"the website {target.name}"
    return target.name


def _either(options: list[str]) -> str:
    return options[0] if len(options) == 1 else ", ".join(options[:-1]) + " or " + options[-1]


class ResponseGenerator:
    def __init__(self, catalog: CommandCatalog, *, wake_phrase: str, activation_phrase: str) -> None:
        self._catalog = catalog
        self._phrase = f"{wake_phrase.title()}, {activation_phrase.lower()}"

    def action(self, command: StructuredCommand) -> str:
        """The understood action in words ("Launch Google Chrome"), or "" if nothing was understood."""
        if command.intent is Intent.UNKNOWN or not command.is_complete:
            return ""
        spec = self._catalog.spec(command.intent)
        return spec.action.format(target=command.target.name if command.target else "",
                                  query=command.parameters.get("query", ""))

    def question(self, command: StructuredCommand) -> str:
        """The clarification question for a NEEDS_CLARIFICATION command."""
        if command.alternatives:
            return f"Do you mean {_either([_describe(t) for t in command.alternatives])}?"
        if SLOT_QUERY in command.missing:
            return "What should I search for?"
        if SLOT_WEBSITE in command.missing:
            return "Which website should I open?"
        if SLOT_APP in command.missing:
            return f"Which application would you like me to {_APP_VERBS.get(command.intent, 'use')}?"
        return "Could you say that again with more detail?"

    def respond(self, interpretation: Interpretation, *, last_response: str = "", status_text: str = "",
                cancelled: bool = False) -> str:
        command = interpretation.command
        status = command.status
        if status is CommandStatus.REJECTED:
            return _REJECTIONS.get(interpretation.rejection, "That input could not be processed.")
        if status is CommandStatus.NEEDS_CLARIFICATION:
            return self.question(command)
        if status is CommandStatus.UNSUPPORTED:
            if interpretation.unknown_name:
                kind = "website" if command.intent is Intent.OPEN_WEBSITE else "application"
                return (f"I don't know {'a' if kind == 'website' else 'an'} {kind} called "
                        f"“{interpretation.unknown_name}” yet.")
            return NOT_UNDERSTOOD

        intent = command.intent
        if intent is Intent.STOP_LISTENING:
            return f"Okay, I'll stop listening. Say “{self._phrase}” when you need me."
        if intent is Intent.CANCEL_COMMAND:
            return "Cancelled." if cancelled else "There is nothing to cancel."
        if intent is Intent.REPEAT_LAST_RESPONSE:
            return last_response or "There is nothing to repeat yet."
        if intent is Intent.HELP:
            return ("You can say things like “Open Chrome”, “Search for Python tutorials”, “Next tab”, "
                    "“Volume up” or “Stop listening”. I understand commands, but I don't run them yet.")
        if intent is Intent.SHOW_STATUS:
            return status_text or "I'm active and listening."
        if intent is Intent.LIST_APPLICATIONS:
            names = [a.name for a in self._catalog.applications]
            if not names:
                return "No applications are configured yet."
            return f"I know these applications: {_either(names)}."

        understood = f"I understood: {self.action(command)}."
        if status is CommandStatus.REQUIRES_CONFIRMATION:
            return f"{understood} This needs your confirmation before it can run."
        return understood
