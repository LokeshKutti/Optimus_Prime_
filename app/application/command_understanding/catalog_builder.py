"""Build a ``CommandCatalog`` from the plain data in ``config/commands.toml``.

The infrastructure layer reads the TOML file; this module checks every value and
builds the catalog. Keeping the checks here means they can be tested with plain
dictionaries, without any file.

Safety rules enforced here:
* Only intents that exist in ``BUILT_IN_INTENTS`` can be given phrases.
* A phrase may only use the slots its intent allows.
* ``sensitive = true`` can be ADDED to an intent, but the built-in sensitive intents
  (closing applications, locking the screen) can never lose their confirmation.
* Application and website ids are registry ids (lower-case letters, digits, ``_ . -``),
  never paths or program names.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from app.application.command_understanding.catalog import (
    BUILT_IN_INTENTS,
    CatalogEntry,
    CatalogError,
    CommandCatalog,
    LanguageRules,
    Template,
    compile_template,
)
from app.domain.models.command import Intent

_ID = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_ALIAS = re.compile(r"^[a-z0-9][a-z0-9 .+#-]{0,59}$")


def _words(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise CatalogError(f"{where} must be a list of non-empty strings")
    return tuple(" ".join(v.lower().split()) for v in value)


def _entries(value: Any, where: str) -> tuple[CatalogEntry, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise CatalogError(f"{where} must be a list of [[{where}]] blocks")
    entries: list[CatalogEntry] = []
    seen: set[str] = set()
    for index, item in enumerate(value, start=1):
        place = f"{where} #{index}"
        if not isinstance(item, dict) or set(item) - {"id", "name", "aliases"}:
            raise CatalogError(f"{place} must have only id, name and aliases")
        entry_id, name = item.get("id"), item.get("name")
        if not isinstance(entry_id, str) or not _ID.match(entry_id):
            raise CatalogError(f"{place}: id must be lower-case letters, digits, _ . - (got {entry_id!r})")
        if entry_id in seen:
            raise CatalogError(f"{place}: id {entry_id!r} is used twice")
        seen.add(entry_id)
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise CatalogError(f"{place}: name must be 1-60 characters")
        aliases = _words(item.get("aliases"), f"{place} aliases")
        bad = [a for a in aliases if not _ALIAS.match(a)]
        if bad:
            raise CatalogError(f"{place}: aliases must be simple lower-case words, not {bad}")
        entries.append(CatalogEntry(entry_id=entry_id, name=name.strip(), aliases=aliases))
    return tuple(entries)


def build_catalog(data: Mapping[str, Any]) -> CommandCatalog:
    unknown_sections = set(data) - {"language", "intents", "applications", "websites"}
    if unknown_sections:
        raise CatalogError(f"unknown sections: {sorted(unknown_sections)}")

    language = data.get("language", {})
    if not isinstance(language, dict) or set(language) - {"leading_fillers", "trailing_fillers",
                                                          "remove_anywhere", "pronouns"}:
        raise CatalogError("[language] may contain leading_fillers, trailing_fillers, remove_anywhere, pronouns")
    rules = LanguageRules(**{key: _words(value, f"language.{key}") for key, value in language.items()})

    intents_data = data.get("intents", {})
    if not isinstance(intents_data, dict):
        raise CatalogError("[intents] must be a table")
    specs = dict(BUILT_IN_INTENTS)
    templates: list[Template] = []
    for name, settings in intents_data.items():
        try:
            intent = Intent(name)
        except ValueError:
            raise CatalogError(f"unknown intent {name!r}") from None
        if intent is Intent.UNKNOWN:
            raise CatalogError("UNKNOWN cannot have phrases")
        if not isinstance(settings, dict) or set(settings) - {"phrases", "sensitive"}:
            raise CatalogError(f"intents.{name} may contain phrases and sensitive")
        spec = specs[intent]
        sensitive = settings.get("sensitive", spec.sensitive)
        if not isinstance(sensitive, bool):
            raise CatalogError(f"intents.{name}.sensitive must be true or false")
        if spec.sensitive and not sensitive:
            raise CatalogError(f"intents.{name} is sensitive: its confirmation cannot be removed")
        if spec.internal and sensitive:
            raise CatalogError(f"intents.{name} is handled inside the assistant and cannot be sensitive")
        specs[intent] = replace(spec, sensitive=sensitive)
        for phrase in _words(settings.get("phrases", []), f"intents.{name}.phrases"):
            templates.append(compile_template(intent, phrase, len(templates), spec.slots))

    applications = _entries(data.get("applications"), "applications")
    websites = _entries(data.get("websites"), "websites")
    if not templates:
        raise CatalogError("no phrases defined: the assistant would understand nothing")
    return CommandCatalog(templates=tuple(templates), applications=applications, websites=websites,
                          language=rules, intents=specs)
