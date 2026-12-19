"""Phase 4: understanding sentences (test areas 1-13), using the shipped config/commands.toml.

The table below is the main specification: each row is something a person might say,
and what the assistant must understand from it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.application.command_understanding.context import ConversationContext
from app.application.command_understanding.interpreter import CommandInterpreter, Interpretation
from app.application.command_understanding.responses import ResponseGenerator
from app.domain.models.command import CommandStatus, Intent, TargetKind
from app.infrastructure.configuration.command_catalog_loader import load_command_catalog

CATALOG = load_command_catalog(Path(__file__).resolve().parents[2] / "config" / "commands.toml")
READY, CONFIRM = CommandStatus.READY, CommandStatus.REQUIRES_CONFIRMATION
CLARIFY, UNSUPPORTED, REJECTED = (CommandStatus.NEEDS_CLARIFICATION, CommandStatus.UNSUPPORTED,
                                  CommandStatus.REJECTED)


@pytest.fixture(scope="module")
def interpreter() -> CommandInterpreter:
    return CommandInterpreter(CATALOG)


def understand(interpreter: CommandInterpreter, text: object,
               context: ConversationContext | None = None) -> Interpretation:
    result = interpreter.interpret(text, context=context)
    if context is not None:
        context.remember(result, "reply")
    return result


# sentence -> (intent, status, target id or kind, parameters)
PHRASES = [
    # 1-3. Applications, with different wordings and aliases
    ("Open Google Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Launch Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Start Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Can you open Chrome?", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("I want to use Google Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Hey Optimus, could you please fire up the Chrome browser for me?", Intent.LAUNCH_APPLICATION, READY,
     "google_chrome", {}),
    ("Open Visual Studio Code.", Intent.LAUNCH_APPLICATION, READY, "visual_studio_code", {}),
    ("Open VS Code", Intent.LAUNCH_APPLICATION, READY, "visual_studio_code", {}),
    ("Open Brave.", Intent.LAUNCH_APPLICATION, READY, "brave", {}),
    ("Open Edge.", Intent.LAUNCH_APPLICATION, READY, "microsoft_edge", {}),
    ("Open Claude.", Intent.LAUNCH_APPLICATION, READY, "claude", {}),
    ("Open Crome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),        # misheard name
    # the same meaning, said with "the application (named|called) …"
    ("Open the application Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Just open the application named Chrome.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Open the app called Chrome", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Open the Chrome application.", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Please launch the program Chrome", Intent.LAUNCH_APPLICATION, READY, "google_chrome", {}),
    ("Start a program called Notepad", Intent.LAUNCH_APPLICATION, READY, "notepad", {}),
    ("Launch the application named Visual Studio Code", Intent.LAUNCH_APPLICATION, READY,
     "visual_studio_code", {}),
    ("Close the application named Chrome.", Intent.CLOSE_APPLICATION, CONFIRM, "google_chrome", {}),
    ("Close Chrome application", Intent.CLOSE_APPLICATION, CONFIRM, "google_chrome", {}),
    # closing what is in front (no name, nothing said before): the window in front, after a "yes"
    ("Close this application.", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Close that application", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Close the current application", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Close it.", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Close that window", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Quit.", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Exit", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Open another tab.", Intent.OPEN_NEW_TAB, READY, "browser", {}),
    ("Open one more tab", Intent.OPEN_NEW_TAB, READY, "browser", {}),
    ("Close that tab", Intent.CLOSE_CURRENT_TAB, READY, "browser", {}),
    ("Open the website named YouTube", Intent.OPEN_WEBSITE, READY, "youtube.com",
     {"url": "https://youtube.com"}),
    ("Close Chrome.", Intent.CLOSE_APPLICATION, CONFIRM, "google_chrome", {}),
    ("Quit Spotify", Intent.CLOSE_APPLICATION, CONFIRM, "spotify", {}),
    ("Close this window.", Intent.CLOSE_APPLICATION, CONFIRM, "active_window", {}),
    ("Minimize this window.", Intent.MINIMIZE_WINDOW, READY, "active_window", {}),
    ("Minimise Notepad", Intent.MINIMIZE_WINDOW, READY, "notepad", {}),
    ("Maximize the window", Intent.MAXIMIZE_WINDOW, READY, "active_window", {}),
    ("Restore", Intent.RESTORE_WINDOW, READY, "active_window", {}),
    ("Switch to Edge.", Intent.SWITCH_APPLICATION, READY, "microsoft_edge", {}),
    ("Go back to VS Code", Intent.SWITCH_APPLICATION, READY, "visual_studio_code", {}),
    # Browser
    ("Open a new tab.", Intent.OPEN_NEW_TAB, READY, "browser", {}),
    ("New tab", Intent.OPEN_NEW_TAB, READY, "browser", {}),
    ("Close this tab.", Intent.CLOSE_CURRENT_TAB, READY, "browser", {}),
    ("Switch to the next tab.", Intent.SWITCH_NEXT_TAB, READY, "browser", {"direction": "NEXT"}),
    ("Previous tab", Intent.SWITCH_PREVIOUS_TAB, READY, "browser", {"direction": "PREVIOUS"}),
    ("Go back to the last tab", Intent.SWITCH_PREVIOUS_TAB, READY, "browser", {"direction": "PREVIOUS"}),
    # 5. Direction extraction
    ("Move this tab to the left.", Intent.MOVE_TAB_LEFT, READY, "browser", {"direction": "LEFT"}),
    ("Move tab right", Intent.MOVE_TAB_RIGHT, READY, "browser", {"direction": "RIGHT"}),
    # 4. Search query extraction
    ("Search for Python tutorials.", Intent.WEB_SEARCH, READY, "search_query", {"query": "python tutorials"}),
    ("Look up the weather in Chennai", Intent.WEB_SEARCH, READY, "search_query",
     {"query": "the weather in chennai"}),
    ("Google best laptops 2026", Intent.WEB_SEARCH, READY, "search_query", {"query": "best laptops 2026"}),
    ("Search for C++ tutorials on Google", Intent.WEB_SEARCH, READY, "search_query", {"query": "c++ tutorials"}),
    # Websites
    ("Open YouTube.", Intent.OPEN_WEBSITE, READY, "youtube.com", {"url": "https://youtube.com"}),
    ("Go to youtube dot com", Intent.OPEN_WEBSITE, READY, "youtube.com", {"url": "https://youtube.com"}),
    ("Visit wikipedia.org", Intent.OPEN_WEBSITE, READY, "wikipedia.org", {"url": "https://wikipedia.org"}),
    ("Open Gmail", Intent.OPEN_WEBSITE, READY, "mail.google.com", {"url": "https://mail.google.com"}),
    # System
    ("Show the desktop.", Intent.SHOW_DESKTOP, READY, "system", {}),
    ("Minimize all windows", Intent.SHOW_DESKTOP, READY, "system", {}),
    ("Volume up", Intent.VOLUME_UP, READY, "system", {}),
    ("Turn the volume down", Intent.VOLUME_DOWN, READY, "system", {}),
    ("Mute", Intent.MUTE_VOLUME, READY, "system", {}),
    ("Lock the screen.", Intent.LOCK_SCREEN, CONFIRM, "system", {}),
    # Assistant control
    ("Stop listening.", Intent.STOP_LISTENING, READY, "assistant", {}),
    ("Go to sleep", Intent.STOP_LISTENING, READY, "assistant", {}),
    ("Cancel that.", Intent.CANCEL_COMMAND, READY, "assistant", {}),
    ("Never mind", Intent.CANCEL_COMMAND, READY, "assistant", {}),
    ("Repeat that", Intent.REPEAT_LAST_RESPONSE, READY, "assistant", {}),
    ("Help", Intent.HELP, READY, "assistant", {}),
    ("What can you do?", Intent.HELP, READY, "assistant", {}),
    ("What's the status?", Intent.SHOW_STATUS, READY, "assistant", {}),
    ("What applications are currently available?", Intent.LIST_APPLICATIONS, READY, "assistant", {}),
]


@pytest.mark.parametrize("text, intent, status, target, parameters", PHRASES, ids=[p[0] for p in PHRASES])
def test_sentences_map_to_the_right_intent_target_and_parameters(
        interpreter: CommandInterpreter, text: str, intent: Intent, status: CommandStatus, target: str,
        parameters: dict) -> None:
    command = understand(interpreter, text).command
    assert (command.intent, command.status) == (intent, status)
    assert command.target is not None
    assert target in (command.target.id, command.target.kind.value)
    assert dict(command.parameters) == parameters


def test_confidence_reflects_how_the_name_was_matched(interpreter: CommandInterpreter) -> None:
    assert understand(interpreter, "Open Chrome").command.confidence == 1.0
    fuzzy = understand(interpreter, "Open Crome").command.confidence
    assert 0.85 <= fuzzy < 1.0
    assert understand(interpreter, "Do something").command.confidence == 0.0


def test_a_name_that_only_sounds_a_bit_alike_is_not_guessed(interpreter: CommandInterpreter) -> None:
    result = understand(interpreter, "Open home")                    # 0.80 similar to "chrome"
    assert result.command.status is UNSUPPORTED and result.unknown_name == "home"


# 6. Ambiguity ------------------------------------------------------------------

def test_an_ambiguous_name_asks_instead_of_guessing(interpreter: CommandInterpreter) -> None:
    result = understand(interpreter, "Open Google.")
    command = result.command
    assert command.status is CLARIFY and command.target is None
    assert {t.kind for t in command.alternatives} == {TargetKind.APPLICATION, TargetKind.WEBSITE}
    reply = ResponseGenerator(CATALOG, wake_phrase="OPTIMUS PRIME", activation_phrase="ROLL ON").respond(result)
    assert reply == "Do you mean the Google Chrome app or the website google.com?"


# 7. Missing parameters --------------------------------------------------------

@pytest.mark.parametrize("text, missing, question", [
    ("Open it.", "app", "Which application would you like me to open?"),
    ("Switch to that", "app", "Which application would you like me to switch to?"),
    ("Search for", "query", "What should I search for?"),
    ("Search", "query", "What should I search for?"),
    ("Open a website", "website", "Which website should I open?"),
    ("Open the application.", "app", "Which application would you like me to open?"),
    ("Open the app named", "app", "Which application would you like me to open?"),
])
def test_missing_information_asks_a_question(interpreter: CommandInterpreter, text: str, missing: str,
                                             question: str) -> None:
    result = understand(interpreter, text)
    assert result.command.status is CLARIFY and result.command.missing == (missing,)
    responses = ResponseGenerator(CATALOG, wake_phrase="OPTIMUS PRIME", activation_phrase="ROLL ON")
    assert responses.respond(result) == question


def test_window_commands_without_a_name_mean_the_window_in_front(interpreter: CommandInterpreter) -> None:
    command = understand(interpreter, "Minimize it").command
    assert command.status is READY and command.target.kind is TargetKind.ACTIVE_WINDOW


# 8. Unsupported --------------------------------------------------------------

@pytest.mark.parametrize("text", ["Do something.", "Make me a sandwich", "Delete all my files",
                                  "format the hard drive", "Chrome"])
def test_unsupported_sentences_are_rejected_safely(interpreter: CommandInterpreter, text: str) -> None:
    result = understand(interpreter, text)
    assert result.command.status is UNSUPPORTED
    assert result.command.target is None and not result.command.parameters
    responses = ResponseGenerator(CATALOG, wake_phrase="OPTIMUS PRIME", activation_phrase="ROLL ON")
    assert responses.respond(result) == "I couldn't identify a supported command."


@pytest.mark.parametrize("text", ["Open C:\\Windows\\System32\\cmd.exe", "Run cmd.exe /c del C:\\",
                                  "Start powershell -command Remove-Item", "Open Photoshop"])
def test_an_unknown_application_is_named_in_the_reply_but_never_becomes_a_target(
        interpreter: CommandInterpreter, text: str) -> None:
    result = understand(interpreter, text)
    assert result.command.intent is Intent.LAUNCH_APPLICATION
    assert result.command.status is UNSUPPORTED and result.command.target is None
    assert not result.command.parameters
    reply = ResponseGenerator(CATALOG, wake_phrase="OPTIMUS PRIME", activation_phrase="ROLL ON").respond(result)
    assert reply.startswith("I don't know an application called")


# 9. Malformed input ----------------------------------------------------------

@pytest.mark.parametrize("text, reason", [
    ("", "empty"), ("   ", "empty"), (None, "not text"), (42, "not text"),
    ("open chrome " * 40, "longer than"), ("open\x00chrome", "control characters"),
])
def test_malformed_input_is_rejected(interpreter: CommandInterpreter, text: object, reason: str) -> None:
    result = understand(interpreter, text)
    assert result.command.status is REJECTED and reason in result.rejection


def test_only_filler_words_is_not_a_command(interpreter: CommandInterpreter) -> None:
    assert understand(interpreter, "Please, thank you.").command.status is UNSUPPORTED


# 10-12. Conversation context -------------------------------------------------

class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_follow_up_answers_complete_the_command(interpreter: CommandInterpreter) -> None:
    context = ConversationContext(30)
    assert understand(interpreter, "Open it.", context).command.status is CLARIFY
    answer = understand(interpreter, "Chrome", context)
    assert answer.command.intent is Intent.LAUNCH_APPLICATION and answer.command.status is READY
    assert answer.command.target.id == "google_chrome" and answer.from_context

    assert understand(interpreter, "Search for", context).command.status is CLARIFY
    search = understand(interpreter, "Beginner tutorials", context).command
    assert search.intent is Intent.WEB_SEARCH and search.parameters["query"] == "beginner tutorials"

    assert understand(interpreter, "Open Google", context).command.status is CLARIFY
    website = understand(interpreter, "the website", context).command
    assert website.intent is Intent.OPEN_WEBSITE and website.target.id == "google.com"


def test_the_last_application_is_remembered_for_it(interpreter: CommandInterpreter) -> None:
    context = ConversationContext(30)
    understand(interpreter, "Open Chrome.", context)
    close = understand(interpreter, "Close it.", context)
    assert close.command.target.id == "google_chrome" and close.from_context
    assert close.command.status is CONFIRM and close.command.confidence < 1.0
    # A browser command is understood on its own; Chrome is not assumed to be in front.
    tab = understand(interpreter, "Open a new tab.", context).command
    assert tab.intent is Intent.OPEN_NEW_TAB and tab.target.kind is TargetKind.BROWSER


def test_context_expires(interpreter: CommandInterpreter) -> None:
    clock = FakeClock()
    context = ConversationContext(30, clock=clock)
    understand(interpreter, "Open Chrome.", context)
    assert understand(interpreter, "Open it", context).command.status is READY
    clock.now += 31
    assert context.is_empty
    close = understand(interpreter, "Close it", context)                 # no longer Chrome:
    assert close.command.target.kind is TargetKind.ACTIVE_WINDOW and not close.from_context
    assert understand(interpreter, "Switch to it", context).command.status is CLARIFY  # a question
    clock.now += 31
    assert understand(interpreter, "Chrome", context).command.status is UNSUPPORTED  # question expired


def test_a_new_explicit_instruction_overrides_the_context(interpreter: CommandInterpreter) -> None:
    context = ConversationContext(30)
    understand(interpreter, "Open it.", context)                        # open question: which app?
    new = understand(interpreter, "Open Edge", context).command
    assert new.target.id == "microsoft_edge" and new.status is READY
    understand(interpreter, "Open Chrome", context)
    assert understand(interpreter, "Close Brave", context).command.target.id == "brave"
    assert context.pending() is None


def test_context_can_be_cleared(interpreter: CommandInterpreter) -> None:
    context = ConversationContext(30)
    understand(interpreter, "Open Chrome", context)
    context.clear()
    assert context.is_empty and understand(interpreter, "Switch to it", context).command.status is CLARIFY
    assert understand(interpreter, "Close it", context).command.target.kind is TargetKind.ACTIVE_WINDOW


# 13. Sensitive intents --------------------------------------------------------

def test_sensitive_intents_always_require_confirmation(interpreter: CommandInterpreter) -> None:
    for text in ("Close Chrome", "Close this window", "Lock the screen", "Exit Notepad"):
        command = understand(interpreter, text).command
        assert command.requires_confirmation and command.status is CONFIRM, text
    for text in ("Open Chrome", "Volume up", "Next tab", "Search for cats"):
        command = understand(interpreter, text).command
        assert not command.requires_confirmation and command.status is READY, text


def test_replies_say_what_was_understood() -> None:
    interpreter = CommandInterpreter(CATALOG)
    responses = ResponseGenerator(CATALOG, wake_phrase="OPTIMUS PRIME", activation_phrase="ROLL ON")
    assert responses.respond(interpreter.interpret("Open Chrome.")) == "I understood: Launch Google Chrome."
    assert responses.respond(interpreter.interpret("Search for Python tutorials")) == \
        "I understood: Search the web for “python tutorials”."
    assert responses.respond(interpreter.interpret("Close Chrome")).endswith(
        "This needs your confirmation before it can run.")
    assert "Google Chrome" in responses.respond(interpreter.interpret("What apps do you know"))


def test_an_unknown_name_is_quoted_without_the_application_named_words(
        interpreter: CommandInterpreter) -> None:
    result = understand(interpreter, "Open the program named Photoshop.")
    assert result.command.status is UNSUPPORTED and result.command.target is None
    assert result.unknown_name == "photoshop"
