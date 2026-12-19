"""Phase 4 end to end: speech -> verified speaker -> transcript -> structured command.

The real container (bootstrap) with a fake microphone and fake models. The fake
speech model "hears" the text given to ``rig.speak(text=...)``.
Test areas: 10 (multi-turn), 14 (unverified speakers), 16 (nothing executed),
17 (responsiveness), plus audit privacy, context clearing and the window.
"""

from __future__ import annotations

import ast
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.domain.events.command_events import (
    CommandCreated,
    CommandEvent,
    CommandNeedsClarification,
    CommandRejected,
    CommandUnsupported,
)
from app.domain.events.system_events import StateChanged
from app.domain.events.voice_events import SpeechRecognitionFailed, SpeechRecognized
from app.domain.models.app_state import AppState
from app.domain.models.command import CommandStatus, Intent
from tests.voice_fakes import OWNER_VOICE, STRANGER_VOICE, wait_until
from tests.voice_rig import Rig, make_rig

PHRASE = "Optimus Prime, roll on."


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    yield from make_rig(tmp_path, wake_engine=False)


def activate(rig: Rig) -> None:
    rig.wait_state(AppState.STANDBY)
    rig.speak(OWNER_VOICE, seconds=1.2, text=PHRASE)
    rig.wait_state(AppState.ACTIVE)


def say(rig: Rig, text: str, voice: int = OWNER_VOICE) -> CommandEvent:
    """Speak one instruction and wait for the router's answer to it."""
    before = len(rig.log.of(CommandEvent))
    rig.speak(voice, seconds=1.0, text=text)
    assert wait_until(lambda: len(rig.log.of(CommandEvent)) > before, timeout=5), f"no answer to {text!r}"
    return rig.log.of(CommandEvent)[-1]


def test_spoken_instructions_become_structured_commands_and_nothing_is_executed(rig: Rig) -> None:
    activate(rig)
    event = say(rig, "Open Google Chrome.")
    assert isinstance(event, CommandCreated)
    assert event.command.intent is Intent.LAUNCH_APPLICATION and event.command.status is CommandStatus.READY
    assert event.command.target.id == "google_chrome" and event.command.speaker == "Alex"
    assert event.action == "Launch Google Chrome" and event.response == "I understood: Launch Google Chrome."
    assert event.executed is False and event.handled_internally is False
    assert event.transcript == "Open Google Chrome."

    sensitive = say(rig, "Close Chrome.")
    assert isinstance(sensitive, CommandCreated)
    assert sensitive.command.status is CommandStatus.REQUIRES_CONFIRMATION and sensitive.executed is False

    assert isinstance(say(rig, "Make me a sandwich."), CommandUnsupported)
    # Phase 4 never enters EXECUTING: nothing ran.
    assert AppState.EXECUTING not in {e.current for e in rig.log.of(StateChanged)}
    assert rig.state is AppState.ACTIVE


def test_a_clarification_is_answered_in_the_next_sentence(rig: Rig) -> None:
    activate(rig)
    question = say(rig, "Open it.")
    assert isinstance(question, CommandNeedsClarification)
    assert question.response == "Which application would you like me to open?"
    misheard = say(rig, "Hmm.")
    assert misheard.response == "Sorry, I didn't get that. Which application would you like me to open?"
    answer = say(rig, "Brave.")
    assert isinstance(answer, CommandCreated) and answer.command.target.id == "brave"
    follow_up = say(rig, "Close it.")
    assert follow_up.command.target.id == "brave"
    assert follow_up.command.status is CommandStatus.REQUIRES_CONFIRMATION


def test_unverified_speakers_never_produce_commands(rig: Rig) -> None:
    activate(rig)
    failed_before = len(rig.log.of(SpeechRecognitionFailed))
    rig.speak(STRANGER_VOICE, seconds=1.0, text="Open Chrome.")
    assert wait_until(lambda: len(rig.log.of(SpeechRecognitionFailed)) > failed_before)
    time.sleep(0.1)
    assert rig.log.of(SpeechRecognized) == [] and rig.log.of(CommandEvent) == []

    # Defence in depth: even if a transcript reached the router without a passing score.
    router = rig.container.command_router
    assert router is not None
    for score in (None, 0.10, 0.449):
        rejected = router.handle_text("Open Chrome.", speaker="Mallory", speaker_score=score)
        assert isinstance(rejected, CommandRejected)
        assert rejected.response == "Commands are accepted only from a verified voice."
    assert isinstance(router.handle_text("Open Chrome.", speaker="Alex", speaker_score=0.9), CommandCreated)


def test_commands_are_rejected_unless_active(rig: Rig) -> None:
    router = rig.container.command_router
    assert router is not None
    rig.wait_state(AppState.STANDBY)
    rejected = router.handle_text("Open Chrome.", speaker="Alex", speaker_score=0.9)
    assert isinstance(rejected, CommandRejected) and "only while I'm active" in rejected.response


def test_stop_listening_puts_the_assistant_to_sleep_and_forgets_the_context(rig: Rig) -> None:
    activate(rig)
    say(rig, "Open Chrome.")
    assert rig.container.command_router._context.last_application() is not None  # noqa: SLF001
    event = say(rig, "Stop listening.")
    assert event.command.intent is Intent.STOP_LISTENING and event.handled_internally
    rig.wait_state(AppState.STANDBY)
    assert rig.container.command_router._context.is_empty  # noqa: SLF001


def test_emergency_stop_clears_the_context(rig: Rig) -> None:
    activate(rig)
    say(rig, "Search for")
    context = rig.container.command_router._context  # noqa: SLF001
    assert context.pending() is not None
    rig.container.activation_service.request_emergency_stop(source="test")
    assert wait_until(lambda: context.is_empty)


def test_assistant_control_replies(rig: Rig) -> None:
    activate(rig)
    status = say(rig, "What's the status?")
    assert "verified as Alex" in status.response and status.handled_internally
    assert say(rig, "Cancel that.").response == "There is nothing to cancel."
    say(rig, "Open a website.")
    assert say(rig, "Never mind.").response == "Cancelled."
    assert say(rig, "Repeat that.").response == "Cancelled."
    assert "Google Chrome" in say(rig, "Which apps do you know?").response


def test_the_audit_trail_records_commands_without_private_words(rig: Rig) -> None:
    activate(rig)
    say(rig, "Search for my secret birthday gift.")
    say(rig, "Go to example.org.")
    details = [entry.details for entry in rig.container.audit_repository.recent(200)]
    commands = [d for d in details if "WEB_SEARCH" in d or "OPEN_WEBSITE" in d]
    assert len(commands) == 2 and all("executed=False" in d for d in commands)
    assert not any("birthday" in d or "example.org" in d or "Search for" in d for d in details)


def test_understanding_is_fast_enough_for_the_ui_thread(rig: Rig) -> None:
    """Each sentence is understood in well under a millisecond-scale budget (UI never waits)."""
    activate(rig)
    router = rig.container.command_router
    assert router is not None
    sentences = ["Open Google Chrome.", "Search for Python tutorials.", "Move this tab to the left.",
                 "Open it.", "Chrome", "Do something.", "Open Google", "Close this window."] * 25
    started = time.perf_counter()
    for text in sentences:
        router.handle_text(text, speaker="Alex", speaker_score=0.9)
    per_sentence = (time.perf_counter() - started) / len(sentences)
    assert per_sentence < 0.02, f"{per_sentence * 1000:.1f} ms per sentence"


def test_the_window_shows_the_command_and_that_it_was_not_executed(rig: Rig) -> None:
    from PySide6.QtWidgets import QApplication

    from app.ui.qt_event_bridge import QtEventBridge
    from app.ui.windows.main_window import MainWindow

    qt_app = QApplication.instance() or QApplication([])
    bridge = QtEventBridge(rig.container.event_bus)
    window = MainWindow(rig.container.settings, rig.container.state_manager, rig.container.activation_service,
                        bridge, rig.container.simulator, microphone=rig.container.voice,
                        enrollment=rig.container.speaker_enrollment)

    def shows(predicate) -> bool:  # type: ignore[no-untyped-def]
        return wait_until(lambda: (qt_app.processEvents(), predicate())[1], timeout=5)

    try:
        assert window.command_card.isHidden()
        activate(rig)
        say(rig, "Open Google Chrome.")
        assert shows(lambda: window.command_response_label.text() == "I understood: Launch Google Chrome.")
        assert not window.command_card.isHidden()
        assert window.command_status_label.text() == "● UNDERSTOOD"
        assert "NOT EXECUTED" in window.command_execution_label.text()
        row = window.transcript_list.item(0).text()
        assert "Recognized (Alex): Open Google Chrome." in row and "Launch Google Chrome · READY" in row
        details = window.command_details_label.text()
        for line in ("INTENT:        LAUNCH_APPLICATION", "TARGET:        application google_chrome",
                     "STATUS:        READY", "EXECUTION:     NOT EXECUTED: PHASE 5 REQUIRED"):
            assert line in details

        say(rig, "Search for")                 # ("Open it" would now mean Chrome, from the context)
        assert shows(lambda: window.command_status_label.text() == "● WAITING FOR YOUR ANSWER")
        assert window.command_response_label.text() == "What should I search for?"
        assert window.command_execution_label.isHidden()
    finally:
        bridge.close()
        window.close()


def test_command_understanding_code_cannot_run_anything() -> None:
    """Static guard for the Phase 4 code: no process, OS, keyboard or dynamic-code access."""
    root = Path(__file__).resolve().parents[2] / "app"
    files = [*(root / "application" / "command_understanding").glob("*.py"),
             root / "application" / "services" / "command_router.py",
             root / "domain" / "models" / "command.py",
             root / "domain" / "events" / "command_events.py"]
    forbidden_modules = {"os", "subprocess", "ctypes", "webbrowser", "shutil", "pyautogui", "keyboard",
                         "pywinauto", "win32api", "win32gui", "winreg", "socket", "urllib", "http", "importlib"}
    forbidden_builtins = {"eval", "exec", "compile", "__import__", "open", "getattr", "setattr"}
    offenders: list[str] = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                offenders += [f"{path.name}: import {n}" for n in names if n.split(".")[0] in forbidden_modules]
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id in forbidden_builtins:
                offenders.append(f"{path.name}: {node.func.id}()")
    assert len(files) >= 10
    assert offenders == []
