"""Entity resolution: turn the words in a slot into a known application or website.

"chrome"              -> Google Chrome           (exact alias)
"crome"               -> Google Chrome           (close enough: similarity 0.91)
"google"              -> ambiguous when two entries share the alias
"it" / "this"         -> a pointer word: the caller decides (context or a question)
"photoshop"           -> unknown: never guessed, never turned into a program name
"wikipedia.org"       -> a website, because it has the form of a domain name
"the application named chrome" / "the app called chrome" / "chrome app" -> Google Chrome
"the application"     -> no name at all: treated like a pointer word (context or a question)

Similarity uses ``difflib`` from the standard library: 1.0 means identical, 0.0 means
nothing in common. Names below ``min_similarity`` (default 0.85) are not accepted.
At 0.85, "home" (0.80 against "chrome") is NOT taken as Chrome.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from enum import Enum

from app.application.command_understanding.catalog import CatalogEntry, CommandCatalog
from app.domain.models.command import Target, TargetKind

_LEADING = ("the ", "a ", "an ", "my ", "our ")
_TRAILING = (" app", " application", " program", " website", " site", " web site", " page")
# Words that say WHAT KIND of thing the name is, before it: "the application named chrome".
_KIND_WORDS = ("application", "app", "program", "website", "web site", "site", "page")
_NAMING_WORDS = ("named", "called")
_KIND_PREFIX = re.compile(
    r"^(?:(?:the|a|an|my|our|this|that) )?(?:(?:current|active|other) )?(?:" + "|".join(_KIND_WORDS) + r")(?: (?:" + "|".join(_NAMING_WORDS) + r"))?(?: |$)")
_DOMAIN = re.compile(r"^(?=.{4,64}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


class Outcome(str, Enum):
    FOUND = "found"
    AMBIGUOUS = "ambiguous"
    POINTER = "pointer"   # "it", "this", "that": refers to something without naming it
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Resolution:
    outcome: Outcome
    targets: tuple[Target, ...] = ()
    score: float = 0.0


class EntityResolver:
    def __init__(self, catalog: CommandCatalog, *, min_similarity: float = 0.85,
                 ambiguity_margin: float = 0.05) -> None:
        self._catalog = catalog
        self._pronouns = frozenset(catalog.language.pronouns)
        self._min = min_similarity
        self._margin = ambiguity_margin

    def is_pointer(self, text: str) -> bool:
        value = " ".join(text.split())
        return value in self._pronouns or not value or not _KIND_PREFIX.sub("", value).strip()

    def application(self, text: str) -> Resolution:
        return self._resolve(text, self._catalog.applications, TargetKind.APPLICATION)

    def website(self, text: str) -> Resolution:
        resolution = self._resolve(text, self._catalog.websites, TargetKind.WEBSITE)
        if resolution.outcome is not Outcome.UNKNOWN:
            return resolution
        for variant in _variants(text):
            if _DOMAIN.match(variant):  # a domain name said directly: "wikipedia.org"
                return Resolution(Outcome.FOUND, (Target(TargetKind.WEBSITE, variant, variant),), 1.0)
        return resolution

    def _resolve(self, text: str, entries: tuple[CatalogEntry, ...], kind: TargetKind) -> Resolution:
        if self.is_pointer(text):
            return Resolution(Outcome.POINTER)
        variants = _variants(text)
        if any(v in self._pronouns for v in variants):
            return Resolution(Outcome.POINTER)

        # 1. Exact alias (several entries may share one: then it is ambiguous).
        for variant in variants:
            exact = [e for e in entries if variant in e.aliases]
            if exact:
                return _outcome(exact, 1.0, kind)

        # 2. Close enough (a misheard or misspelled name).
        scored = sorted(
            ((max(SequenceMatcher(None, v, alias).ratio() for v in variants for alias in e.aliases), e)
             for e in entries),
            key=lambda pair: pair[0], reverse=True)
        if not scored or scored[0][0] < self._min:
            return Resolution(Outcome.UNKNOWN)
        best = scored[0][0]
        close = [e for score, e in scored if score >= self._min and best - score < self._margin]
        return _outcome(close, best, kind)


def spoken_name(text: str) -> str:
    """The name alone, for replies: "the program named photoshop" -> "photoshop"."""
    value = " ".join(text.split())
    return _KIND_PREFIX.sub("", value, count=1) or value


def _variants(text: str) -> list[str]:
    """The slot text, and the same text without "the …" / "the app named …" / "… app" around it."""
    value = " ".join(text.split())
    variants = [value]
    named = _KIND_PREFIX.sub("", value, count=1)
    if named and named != value:
        variants.append(named)                    # "the application named chrome" -> "chrome"
    for prefix in _LEADING:
        if value.startswith(prefix):
            variants.append(value[len(prefix):])
    for variant in list(variants):
        for suffix in _TRAILING:
            if variant.endswith(suffix) and len(variant) > len(suffix):
                variants.append(variant[: -len(suffix)])
    return [v for v in variants if v]


def _outcome(entries: list[CatalogEntry], score: float, kind: TargetKind) -> Resolution:
    targets = tuple(Target(kind, e.entry_id, e.name) for e in entries)
    if len(targets) == 1:
        return Resolution(Outcome.FOUND, targets, score)
    return Resolution(Outcome.AMBIGUOUS, targets, score)
