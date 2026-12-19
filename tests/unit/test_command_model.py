"""Phase 4: the structured command model rejects anything malformed (test area 15)."""

from __future__ import annotations

import pytest

from app.domain.models.command import (
    CommandStatus,
    Intent,
    InvalidCommandError,
    StructuredCommand,
    Target,
    TargetKind,
)

CHROME = Target(TargetKind.APPLICATION, "google_chrome", "Google Chrome")


def test_a_valid_command_is_frozen_and_its_parameters_are_read_only() -> None:
    command = StructuredCommand(intent=Intent.WEB_SEARCH, status=CommandStatus.READY,
                                target=Target(TargetKind.SEARCH_QUERY, name="web search"),
                                parameters={"query": "python tutorials"}, confidence=1.0)
    assert command.parameters["query"] == "python tutorials"
    assert command.command_id and command.created_at.tzinfo is not None
    with pytest.raises(TypeError):
        command.parameters["query"] = "something else"  # type: ignore[index]
    with pytest.raises(AttributeError):
        command.intent = Intent.HELP  # type: ignore[misc]


@pytest.mark.parametrize("kwargs, problem", [
    ({"intent": "LAUNCH_APPLICATION"}, "intent must be an Intent"),
    ({"status": "READY"}, "status must be a CommandStatus"),
    ({"confidence": 1.5}, "confidence"),
    ({"confidence": -0.1}, "confidence"),
    ({"parameters": {"command": "rm -rf"}}, "unknown parameter"),
    ({"parameters": {"query": "x" * 201}}, "longer than"),
    ({"parameters": {"query": "bad\x00text"}}, "control characters"),
    ({"parameters": {"query": "   "}}, "empty"),
    ({"parameters": {"direction": "UP"}}, "direction"),
    ({"parameters": {"url": "file:///C:/Windows/system32"}}, "url"),
    ({"parameters": {"url": "javascript:alert(1)"}}, "url"),
    ({"target": None}, "needs a target"),
    ({"requires_confirmation": True}, "requires confirmation is not READY"),
    ({"missing": ("app",)}, "missing or ambiguous"),
    ({"missing": ("program_path",)}, "unknown missing slot"),
    ({"intent": Intent.UNKNOWN}, "UNKNOWN intent"),
    ({"command_id": ""}, "command_id"),
])
def test_malformed_commands_cannot_be_created(kwargs: dict, problem: str) -> None:
    values = {"intent": Intent.LAUNCH_APPLICATION, "status": CommandStatus.READY, "target": CHROME,
              "confidence": 1.0, **kwargs}
    with pytest.raises(InvalidCommandError, match=problem):
        StructuredCommand(**values)


@pytest.mark.parametrize("target_id", ["C:\\Windows\\notepad.exe", "../../evil", "Chrome", "rm -rf /", ""])
def test_application_targets_are_registry_ids_never_paths(target_id: str) -> None:
    with pytest.raises(InvalidCommandError):
        Target(TargetKind.APPLICATION, target_id, "x")


def test_status_rules() -> None:
    with pytest.raises(InvalidCommandError, match="REQUIRES_CONFIRMATION needs"):
        StructuredCommand(intent=Intent.CLOSE_APPLICATION, status=CommandStatus.REQUIRES_CONFIRMATION,
                          target=CHROME)
    with pytest.raises(InvalidCommandError, match="NEEDS_CLARIFICATION must say"):
        StructuredCommand(intent=Intent.LAUNCH_APPLICATION, status=CommandStatus.NEEDS_CLARIFICATION)
    ok = StructuredCommand(intent=Intent.CLOSE_APPLICATION, status=CommandStatus.REQUIRES_CONFIRMATION,
                           target=CHROME, requires_confirmation=True)
    assert ok.is_complete
    assert not StructuredCommand(intent=Intent.UNKNOWN, status=CommandStatus.UNSUPPORTED).is_complete
