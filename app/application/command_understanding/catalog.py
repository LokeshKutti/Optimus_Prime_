"""The intent catalog: every command the assistant can understand, in one place.

Two parts:

* ``BUILT_IN_INTENTS`` (here, in code): the fixed rules of each intent, such as
  which information it needs (its *slots*), what it acts on by default, and
  whether it is sensitive. Code relies on these rules, so they are not editable
  from a config file.
* ``config/commands.toml`` (loaded by the infrastructure layer): the editable
  parts, such as the phrases people say for each intent, the known applications
  and websites, and the filler words that are ignored.

Phrase templates
----------------
A template is a sentence pattern, matched against the whole normalised text:

    open {app}               {app} is a slot: any words, checked later against the app list
    open [a] new tab         [a] is optional
    (launch|start) {app}     (x|y) means "one of these"

Templates are turned into regular expressions here. Every literal word is
escaped, so a template can only ever match text; it can never run anything.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.domain.models.command import (
    SLOT_APP,
    SLOT_QUERY,
    SLOT_WEBSITE,
    SLOTS,
    Direction,
    Intent,
    IntentCategory,
    TargetKind,
)


class CatalogError(ValueError):
    """The command catalog (``config/commands.toml``) contains something invalid."""


@dataclass(frozen=True)
class IntentSpec:
    """The fixed rules of one intent."""

    intent: Intent
    category: IntentCategory
    action: str                         # for responses: "Launch {target}", "Search the web for “{query}”"
    slots: tuple[str, ...] = ()         # slots its phrases may use
    required: tuple[str, ...] = ()      # slots that must be filled before the command is complete
    default_target: TargetKind | None = None  # target when no slot names one
    pronoun_target: TargetKind | None = None  # what "it" means when the context has no application
    direction: Direction | None = None
    sensitive: bool = False             # must be confirmed before it may ever run
    internal: bool = False              # handled inside the assistant (touches nothing outside it)


_A = IntentCategory.APPLICATION
_B = IntentCategory.BROWSER
_S = IntentCategory.SYSTEM
_C = IntentCategory.ASSISTANT


def _spec(intent: Intent, category: IntentCategory, action: str, **kwargs: object) -> IntentSpec:
    return IntentSpec(intent=intent, category=category, action=action, **kwargs)  # type: ignore[arg-type]


BUILT_IN_INTENTS: dict[Intent, IntentSpec] = {spec.intent: spec for spec in (
    # Application management
    _spec(Intent.LAUNCH_APPLICATION, _A, "Launch {target}", slots=(SLOT_APP,), required=(SLOT_APP,)),
    _spec(Intent.CLOSE_APPLICATION, _A, "Close {target}", slots=(SLOT_APP,),
          default_target=TargetKind.ACTIVE_WINDOW, pronoun_target=TargetKind.ACTIVE_WINDOW,
          sensitive=True),  # "close this application": the app just named, else the one in front
    _spec(Intent.MINIMIZE_WINDOW, _A, "Minimize {target}", slots=(SLOT_APP,),
          default_target=TargetKind.ACTIVE_WINDOW, pronoun_target=TargetKind.ACTIVE_WINDOW),
    _spec(Intent.MAXIMIZE_WINDOW, _A, "Maximize {target}", slots=(SLOT_APP,),
          default_target=TargetKind.ACTIVE_WINDOW, pronoun_target=TargetKind.ACTIVE_WINDOW),
    _spec(Intent.RESTORE_WINDOW, _A, "Restore {target}", slots=(SLOT_APP,),
          default_target=TargetKind.ACTIVE_WINDOW, pronoun_target=TargetKind.ACTIVE_WINDOW),
    _spec(Intent.SWITCH_APPLICATION, _A, "Switch to {target}", slots=(SLOT_APP,), required=(SLOT_APP,)),
    # Browser management (they act on the browser window in front)
    _spec(Intent.OPEN_NEW_TAB, _B, "Open a new browser tab", default_target=TargetKind.BROWSER),
    _spec(Intent.CLOSE_CURRENT_TAB, _B, "Close the current browser tab", default_target=TargetKind.BROWSER),
    _spec(Intent.SWITCH_NEXT_TAB, _B, "Switch to the next tab", default_target=TargetKind.BROWSER,
          direction=Direction.NEXT),
    _spec(Intent.SWITCH_PREVIOUS_TAB, _B, "Switch to the previous tab", default_target=TargetKind.BROWSER,
          direction=Direction.PREVIOUS),
    _spec(Intent.MOVE_TAB_LEFT, _B, "Move this tab to the left", default_target=TargetKind.BROWSER,
          direction=Direction.LEFT),
    _spec(Intent.MOVE_TAB_RIGHT, _B, "Move this tab to the right", default_target=TargetKind.BROWSER,
          direction=Direction.RIGHT),
    _spec(Intent.WEB_SEARCH, _B, "Search the web for “{query}”", slots=(SLOT_QUERY,), required=(SLOT_QUERY,),
          default_target=TargetKind.SEARCH_QUERY),
    _spec(Intent.OPEN_WEBSITE, _B, "Open the website {target}", slots=(SLOT_WEBSITE,), required=(SLOT_WEBSITE,)),
    # System interaction
    _spec(Intent.SHOW_DESKTOP, _S, "Show the desktop", default_target=TargetKind.SYSTEM),
    _spec(Intent.VOLUME_UP, _S, "Turn the volume up", default_target=TargetKind.SYSTEM),
    _spec(Intent.VOLUME_DOWN, _S, "Turn the volume down", default_target=TargetKind.SYSTEM),
    _spec(Intent.MUTE_VOLUME, _S, "Mute the volume", default_target=TargetKind.SYSTEM),
    _spec(Intent.LOCK_SCREEN, _S, "Lock the screen", default_target=TargetKind.SYSTEM, sensitive=True),
    # Assistant control (handled inside the assistant; nothing outside it is touched)
    _spec(Intent.STOP_LISTENING, _C, "Stop listening", default_target=TargetKind.ASSISTANT, internal=True),
    _spec(Intent.CANCEL_COMMAND, _C, "Cancel", default_target=TargetKind.ASSISTANT, internal=True),
    _spec(Intent.REPEAT_LAST_RESPONSE, _C, "Repeat the last response", default_target=TargetKind.ASSISTANT,
          internal=True),
    _spec(Intent.HELP, _C, "Show help", default_target=TargetKind.ASSISTANT, internal=True),
    _spec(Intent.SHOW_STATUS, _C, "Show the status", default_target=TargetKind.ASSISTANT, internal=True),
    _spec(Intent.LIST_APPLICATIONS, _C, "List the applications I know", default_target=TargetKind.ASSISTANT,
          internal=True),
)}


@dataclass(frozen=True)
class Template:
    """One compiled phrase template."""

    intent: Intent
    text: str
    pattern: re.Pattern[str]
    slots: tuple[str, ...]
    order: int  # position in the catalog: earlier wins a tie


@dataclass(frozen=True)
class CatalogEntry:
    """A known application or website. ``entry_id`` is a registry id, never a path."""

    entry_id: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class LanguageRules:
    leading_fillers: tuple[str, ...] = ()
    trailing_fillers: tuple[str, ...] = ()
    remove_anywhere: tuple[str, ...] = ()
    pronouns: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandCatalog:
    """Everything the interpreter needs: intent rules, templates, apps, websites, word lists."""

    templates: tuple[Template, ...]
    applications: tuple[CatalogEntry, ...]
    websites: tuple[CatalogEntry, ...]
    language: LanguageRules
    intents: dict[Intent, IntentSpec] = field(default_factory=lambda: dict(BUILT_IN_INTENTS))

    def spec(self, intent: Intent) -> IntentSpec:
        return self.intents[intent]

    def application(self, entry_id: str) -> CatalogEntry | None:
        return next((a for a in self.applications if a.entry_id == entry_id), None)

    def website(self, entry_id: str) -> CatalogEntry | None:
        return next((w for w in self.websites if w.entry_id == entry_id), None)


# ------------------------------------------------------------- templates ---

_TOKEN = re.compile(r"\{(\w+)\}|\[([^\]]+)\]|\(([^)]+)\)|(\S+)")
_WORD = re.compile(r"^[a-z0-9.'+#-]+$")


def _literal(text: str, where: str) -> str:
    words = text.split()
    if not words or not all(_WORD.match(w) for w in words):
        raise CatalogError(f"{where}: {text!r} must be lower-case words")
    return " ".join(re.escape(w) for w in words) + " "


def _choices(text: str, where: str) -> str:
    """``a|b c`` -> a regex group. Longest first, so "search for" wins over "search"."""
    options = sorted((o.strip() for o in text.split("|")), key=len, reverse=True)
    return "(?:" + "|".join(_literal(o, where) for o in options) + ")"


def compile_template(intent: Intent, text: str, order: int, allowed_slots: tuple[str, ...]) -> Template:
    """Turn ``open [a] new tab`` into a regular expression matching the whole sentence.

    The sentence is matched with one trailing space (``"open a new tab "``), and every
    piece of the pattern ends with a space, so optional pieces are simple to write.
    """
    where = f"{intent.value} phrase {text!r}"
    pieces: list[str] = []
    slots: list[str] = []
    fixed_words = 0
    for match in _TOKEN.finditer(text.strip()):
        slot, optional, choice, word = match.groups()
        if slot is not None:
            if slot not in SLOTS:
                raise CatalogError(f"{where}: unknown slot {{{slot}}} (use {{app}}, {{query}} or {{website}})")
            if slot not in allowed_slots:
                raise CatalogError(f"{where}: {intent.value} does not take {{{slot}}}")
            if slot in slots:
                raise CatalogError(f"{where}: {{{slot}}} appears twice")
            slots.append(slot)
            pieces.append(f"(?P<{slot}>.+?) ")
        elif optional is not None:
            pieces.append(_choices(optional, where) + "?")
        elif choice is not None:
            if "|" not in choice:
                raise CatalogError(f"{where}: (…) needs at least two choices separated by |")
            pieces.append(_choices(choice, where))
            fixed_words += 1
        else:
            pieces.append(_literal(word, where))
            fixed_words += 1
    if fixed_words == 0:
        raise CatalogError(f"{where}: a phrase needs at least one fixed word")
    return Template(intent=intent, text=text, pattern=re.compile("^" + "".join(pieces) + "$"),
                    slots=tuple(slots), order=order)


__all__ = [
    "BUILT_IN_INTENTS",
    "SLOT_APP",
    "SLOT_QUERY",
    "SLOT_WEBSITE",
    "CatalogEntry",
    "CatalogError",
    "CommandCatalog",
    "IntentSpec",
    "LanguageRules",
    "Template",
    "compile_template",
]
