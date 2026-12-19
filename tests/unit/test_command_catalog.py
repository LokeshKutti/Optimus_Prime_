"""Phase 4: the intent catalog, its safety rules, the template compiler and the normalizer."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.application.command_understanding.catalog import CatalogError, compile_template
from app.application.command_understanding.catalog_builder import build_catalog
from app.application.command_understanding.interpreter import CommandInterpreter
from app.application.command_understanding.normalizer import TextNormalizer
from app.core.errors import ConfigurationError
from app.domain.models.command import CommandStatus, Intent
from app.infrastructure.configuration.command_catalog_loader import load_command_catalog

SHIPPED = Path(__file__).resolve().parents[2] / "config" / "commands.toml"


def minimal(**extra: object) -> dict:
    data: dict = {"intents": {"LAUNCH_APPLICATION": {"phrases": ["open {app}"]},
                              "MUTE_VOLUME": {"phrases": ["mute"]}},
                  "applications": [{"id": "google_chrome", "name": "Google Chrome", "aliases": ["chrome"]}]}
    data.update(extra)
    return data


# --------------------------------------------------------------- templates

def test_templates_match_whole_sentences_with_optional_words_and_choices() -> None:
    template = compile_template(Intent.OPEN_NEW_TAB, "(open|create) [a] new [browser] tab", 0, ())
    for text in ("open a new tab", "create new browser tab", "open new tab"):
        assert template.pattern.match(text + " "), text
    for text in ("open a new tab now", "please open a new tab", "open a tab"):
        assert not template.pattern.match(text + " "), text


def test_longer_choices_are_tried_first() -> None:
    template = compile_template(Intent.WEB_SEARCH, "(search|search for) {query}", 0, ("query",))
    assert template.pattern.match("search for cats ").group("query").strip() == "cats"


def test_template_literals_cannot_inject_regular_expressions() -> None:
    with pytest.raises(CatalogError, match="lower-case words"):
        compile_template(Intent.HELP, "help .* (?=x)", 0, ())
    template = compile_template(Intent.OPEN_WEBSITE, "open site.com", 0, ())
    assert not template.pattern.match("open siteXcom ")          # "." is a literal dot


@pytest.mark.parametrize("text, allowed, problem", [
    ("open {program}", ("app",), "unknown slot"),
    ("open {query}", ("app",), "does not take"),
    ("open {app} and {app}", ("app",), "appears twice"),
    ("{app}", ("app",), "at least one fixed word"),
    ("(open) {app}", ("app",), "two choices"),
    ("Open {app}", ("app",), "lower-case"),
])
def test_bad_templates_are_refused(text: str, allowed: tuple, problem: str) -> None:
    with pytest.raises(CatalogError, match=problem):
        compile_template(Intent.LAUNCH_APPLICATION, text, 0, allowed)


# ----------------------------------------------------------------- catalog

def test_the_shipped_catalog_loads() -> None:
    catalog = load_command_catalog(SHIPPED)
    assert len(catalog.templates) > 50
    assert {a.entry_id for a in catalog.applications} >= {"google_chrome", "microsoft_edge", "brave",
                                                         "visual_studio_code", "claude"}
    defined = {t.intent for t in catalog.templates}
    assert defined == set(Intent) - {Intent.UNKNOWN}             # every intent has phrases


def test_built_in_sensitive_intents_cannot_lose_their_confirmation() -> None:
    data = minimal(intents={"LOCK_SCREEN": {"phrases": ["lock"], "sensitive": False}})
    with pytest.raises(CatalogError, match="cannot be removed"):
        build_catalog(data)


def test_confirmation_can_be_added_to_more_intents() -> None:
    data = minimal()
    data["intents"]["MUTE_VOLUME"]["sensitive"] = True
    command = CommandInterpreter(build_catalog(data)).interpret("mute").command
    assert command.status is CommandStatus.REQUIRES_CONFIRMATION and command.requires_confirmation


def test_assistant_control_intents_cannot_be_made_sensitive() -> None:
    with pytest.raises(CatalogError, match="inside the assistant"):
        build_catalog(minimal(intents={"HELP": {"phrases": ["help"], "sensitive": True}}))


@pytest.mark.parametrize("data, problem", [
    (minimal(intents={"FORMAT_DISK": {"phrases": ["format disk"]}}), "unknown intent"),
    (minimal(intents={"UNKNOWN": {"phrases": ["x"]}}), "UNKNOWN cannot"),
    (minimal(intents={"HELP": {"phrases": ["help"], "run": "cmd.exe"}}), "may contain phrases"),
    (minimal(applications=[{"id": "C:\\Windows\\cmd.exe", "name": "x", "aliases": ["x"]}]), "id must be"),
    (minimal(applications=[{"id": "a", "name": "A", "aliases": ["a"], "path": "C:\\a.exe"}]), "only id"),
    (minimal(applications=[{"id": "a", "name": "A", "aliases": ["a"]}, {"id": "a", "name": "B",
                                                                        "aliases": ["b"]}]), "used twice"),
    (minimal(applications=[{"id": "a", "name": "A", "aliases": ["chrome; del *"]}]), "simple lower-case"),
    (minimal(shell={"x": 1}), "unknown sections"),
    ({"intents": {}}, "no phrases"),
])
def test_invalid_catalogs_are_refused(data: dict, problem: str) -> None:
    with pytest.raises(CatalogError, match=problem):
        build_catalog(data)


def test_an_alias_shared_by_two_applications_is_ambiguous() -> None:
    data = minimal(applications=[
        {"id": "visual_studio_code", "name": "Visual Studio Code", "aliases": ["code"]},
        {"id": "code_blocks", "name": "Code::Blocks", "aliases": ["code"]}])
    command = CommandInterpreter(build_catalog(data)).interpret("open code").command
    assert command.status is CommandStatus.NEEDS_CLARIFICATION and len(command.alternatives) == 2


def test_the_loader_names_the_file_and_the_problem(tmp_path: Path) -> None:
    broken = tmp_path / "commands.toml"
    broken.write_text("[intents.LAUNCH_APPLICATION\nphrases = [", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="commands.toml is not valid TOML"):
        load_command_catalog(broken)
    broken.write_text('[intents.FORMAT_DISK]\nphrases = ["format"]\n', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="commands.toml: unknown intent"):
        load_command_catalog(broken)
    with pytest.raises(ConfigurationError, match="not found"):
        load_command_catalog(tmp_path / "missing.toml")


# -------------------------------------------------------------- normalizer

@pytest.mark.parametrize("text, normalized", [
    ("Hey Optimus, can you please open Chrome?", "open chrome"),
    ("I want to use Google Chrome.", "use google chrome"),
    ("Open Chrome for me, thanks!", "open chrome"),
    ("What\u2019s the status?", "what is the status"),
    ("Go to YouTube dot com.", "go to youtube.com"),
    ("Search for C++ and C# tutorials.", "search for c++ and c# tutorials"),
    ("Polka dot dress", "polka dot dress"),
    ("OPEN   VS   CODE", "open vs code"),
    ("...", ""),
])
def test_normalization(text: str, normalized: str) -> None:
    assert TextNormalizer(load_command_catalog(SHIPPED).language).normalize(text) == normalized
