"""The command interpreter: transcript text in, ``StructuredCommand`` out.

How one sentence is understood
------------------------------
1. Check the input (text, not empty, not too long, no control characters).
2. Normalise it: "Can you open Chrome?" -> "open chrome".
3. Try every phrase template of the catalog. Each template that fits the WHOLE
   sentence gives a candidate meaning. "open chrome" fits "(open|launch) {app}"
   (LAUNCH_APPLICATION) and "(open|visit) {website}" (OPEN_WEBSITE).
4. Fill each candidate's slots with the entity resolver: "chrome" is an app, but
   not a website, so the LAUNCH_APPLICATION candidate is complete.
5. Pick the best candidate: complete beats "needs an answer", which beats "unknown
   name". Then more fixed words beat fewer, then the catalog order. Two different
   complete meanings that are equally good ("Open Google": the Chrome app or the
   google.com website) are AMBIGUOUS, and the assistant asks.
6. Follow-ups: when nothing fits and the previous command asked a question
   ("Which application?"), the sentence is taken as the answer ("Chrome").

The confidence is a rule score, not a probability: 1.0 for an exact phrase and name,
the name similarity for a misheard name (e.g. 0.91 for "crome"), and lower values
when the meaning came from the conversation context.

Nothing here executes anything. Unknown names are never turned into targets.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from app.application.command_understanding.catalog import CommandCatalog, IntentSpec, Template
from app.application.command_understanding.entity_resolver import EntityResolver, Outcome, spoken_name
from app.application.command_understanding.normalizer import TextNormalizer
from app.domain.models.command import (
    MAX_PARAMETER_CHARS,
    SLOT_APP,
    SLOT_QUERY,
    SLOT_WEBSITE,
    CommandStatus,
    Intent,
    StructuredCommand,
    Target,
    TargetKind,
)

if TYPE_CHECKING:
    from app.application.command_understanding.context import ConversationContext

MAX_TRANSCRIPT_CHARS = 300
CONTEXT_CONFIDENCE = 0.8   # "close it" -> the application from the conversation
ANSWER_CONFIDENCE = 0.9    # "Chrome" as the answer to "Which application?"
DEFAULT_CONFIDENCE = 0.9   # "minimize it" without context -> the active window

_DEFAULT_NAMES = {
    TargetKind.ACTIVE_WINDOW: "the active window",
    TargetKind.BROWSER: "the browser",
    TargetKind.SEARCH_QUERY: "web search",
    TargetKind.SYSTEM: "Windows",
    TargetKind.ASSISTANT: "the assistant",
}
_ORDINALS = {"first": 0, "the first": 0, "first one": 0, "the first one": 0, "one": 0, "1": 0,
             "second": 1, "the second": 1, "second one": 1, "the second one": 1, "two": 1, "2": 1}
_KIND_WORDS = {
    TargetKind.APPLICATION: ("application", "the application", "app", "the app", "program", "browser",
                             "the browser"),
    TargetKind.WEBSITE: ("website", "the website", "site", "the site", "web site", "page", "web page"),
}


def default_target(kind: TargetKind) -> Target:
    return Target(kind, name=_DEFAULT_NAMES.get(kind, kind.value))


@dataclass(frozen=True)
class Interpretation:
    """The result of understanding one sentence."""

    command: StructuredCommand
    unknown_name: str = ""                          # a name that is not in the catalog (for the reply only)
    candidates: tuple[StructuredCommand, ...] = ()  # possible meanings when ambiguous
    from_context: bool = False                      # the conversation context completed it
    rejection: str = ""                             # why the input was refused


def _quality(command: StructuredCommand) -> int:
    if command.is_complete:
        return 3
    if command.status is CommandStatus.NEEDS_CLARIFICATION:
        return 2
    return 1


class CommandInterpreter:
    def __init__(self, catalog: CommandCatalog, *, min_similarity: float = 0.85,
                 max_chars: int = MAX_TRANSCRIPT_CHARS) -> None:
        self._catalog = catalog
        self._normalizer = TextNormalizer(catalog.language)
        self._resolver = EntityResolver(catalog, min_similarity=min_similarity)
        self._max_chars = max_chars

    @property
    def catalog(self) -> CommandCatalog:
        return self._catalog

    # ------------------------------------------------------------ public

    def interpret(self, text: object, *, context: ConversationContext | None = None,
                  speaker: str = "", source: str = "voice") -> Interpretation:
        base = {"speaker": speaker[:40], "source": source}
        problem = self._check_input(text)
        if problem:
            return Interpretation(
                StructuredCommand(intent=Intent.UNKNOWN, status=CommandStatus.REJECTED, **base),
                rejection=problem)
        normalized = self._normalizer.normalize(str(text))

        candidates = [self._candidate(t, normalized, context, base) for t in self._matching(normalized)]
        if not candidates:
            nothing = Interpretation(StructuredCommand(intent=Intent.UNKNOWN, status=CommandStatus.UNSUPPORTED,
                                                       **base))
            answered = self._answer_pending(normalized, context) if context is not None else None
            return answered or nothing
        return self._choose(candidates, base)

    # ------------------------------------------------------- the pieces

    def _check_input(self, text: object) -> str:
        if not isinstance(text, str):
            return "not text"
        if not text.strip():
            return "empty"
        if len(text) > self._max_chars:
            return f"longer than {self._max_chars} characters"
        if any(not (ch.isprintable() or ch in "\n\t") for ch in text):
            return "contains control characters"
        return ""

    def _matching(self, normalized: str) -> list[tuple[Template, dict[str, str]]]:
        found = []
        for template in self._catalog.templates:
            match = template.pattern.match(normalized + " ")
            if match:
                found.append((template, {slot: match.group(slot).strip() for slot in template.slots}))
        return found

    def _candidate(self, matched: tuple[Template, dict[str, str]], normalized: str,
                   context: ConversationContext | None, base: dict[str, str]
                   ) -> tuple[tuple[int, int, int], Interpretation]:
        template, values = matched
        spec = self._catalog.spec(template.intent)
        fixed_letters = len(normalized.replace(" ", "")) - sum(len(v.replace(" ", "")) for v in values.values())

        target: Target | None = None
        params: dict[str, str] = {}
        missing: list[str] = []
        alternatives: tuple[Target, ...] = ()
        unknown = ""
        confidence = 1.0
        from_context = False
        if spec.direction is not None:
            params["direction"] = spec.direction.value

        for slot in spec.slots:
            value = values.get(slot)
            if value is None:
                if slot in spec.required:
                    missing.append(slot)
                continue
            if slot == SLOT_QUERY:
                if self._resolver.is_pointer(value) or not _has_content(value):
                    missing.append(slot)
                else:
                    params["query"] = value[:MAX_PARAMETER_CHARS]
                continue
            resolution = (self._resolver.application(value) if slot == SLOT_APP
                          else self._resolver.website(value))
            if resolution.outcome is Outcome.FOUND:
                target = resolution.targets[0]
                confidence *= resolution.score
            elif resolution.outcome is Outcome.AMBIGUOUS:
                alternatives = resolution.targets
            elif resolution.outcome is Outcome.UNKNOWN:
                unknown = spoken_name(value)[:40]
            elif slot == SLOT_APP and context is not None and context.last_application() is not None:
                target = context.last_application()       # "close it" after "open chrome"
                confidence *= CONTEXT_CONFIDENCE
                from_context = True
            elif slot == SLOT_APP and spec.pronoun_target is not None:
                target = default_target(spec.pronoun_target)  # "minimize it": the window in front
                confidence *= DEFAULT_CONFIDENCE
            else:
                missing.append(slot)

        if target is not None and target.kind is TargetKind.WEBSITE:
            params["url"] = f"https://{target.id}"
        if target is None and spec.default_target is not None and not (missing or alternatives or unknown):
            target = default_target(spec.default_target)

        command = self._command(spec, base, target=target, params=params, confidence=confidence,
                                missing=tuple(missing), alternatives=alternatives, unknown=bool(unknown))
        candidates = tuple(self._command(spec, base, target=t, params=_with_url(params, t),
                                         confidence=confidence) for t in alternatives)
        rank = (_quality(command), fixed_letters, -template.order)
        return rank, Interpretation(command, unknown_name=unknown, candidates=candidates,
                                    from_context=from_context)

    def _command(self, spec: IntentSpec, base: dict[str, str], *, target: Target | None,
                 params: dict[str, str], confidence: float, missing: tuple[str, ...] = (),
                 alternatives: tuple[Target, ...] = (), unknown: bool = False) -> StructuredCommand:
        if unknown:
            status, target, params = CommandStatus.UNSUPPORTED, None, {}
        elif missing or alternatives:
            status = CommandStatus.NEEDS_CLARIFICATION
        elif spec.sensitive:
            status = CommandStatus.REQUIRES_CONFIRMATION
        else:
            status = CommandStatus.READY
        return StructuredCommand(
            intent=spec.intent, status=status, target=target, parameters=params,
            confidence=round(confidence, 3), requires_confirmation=spec.sensitive and status not in (
                CommandStatus.UNSUPPORTED, CommandStatus.REJECTED),
            missing=missing, alternatives=alternatives, **base)

    def _choose(self, candidates: list[tuple[tuple[int, int, int], Interpretation]],
                base: dict[str, str]) -> Interpretation:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        best_rank, best = candidates[0]
        if best.command.is_complete:
            # Equally good, different complete meanings -> ask which one.
            rivals = [i for rank, i in candidates if rank[:2] == best_rank[:2] and i.command.is_complete]
            unique: dict[tuple[Intent, Target | None], StructuredCommand] = {}
            for interpretation in rivals:
                unique.setdefault((interpretation.command.intent, interpretation.command.target),
                                  interpretation.command)
            if len(unique) > 1:
                options = tuple(unique.values())
                question = StructuredCommand(
                    intent=best.command.intent, status=CommandStatus.NEEDS_CLARIFICATION,
                    target=None, confidence=round(min(o.confidence for o in options) * 0.5, 3),
                    alternatives=tuple(o.target for o in options if o.target is not None), **base)
                return Interpretation(question, candidates=options)
        return best

    # ------------------------------------------------- follow-up answers

    def _answer_pending(self, answer: str, context: ConversationContext) -> Interpretation | None:
        """Use a sentence that is not a command as the answer to the open question."""
        pending = context.pending()
        if pending is None or not answer:
            return None
        asked = pending.command
        spec = self._catalog.spec(asked.intent)
        if pending.candidates:
            chosen = self._choose_candidate(answer, pending.candidates)
            if chosen is None:
                return None
            return Interpretation(replace(chosen, confidence=round(chosen.confidence * ANSWER_CONFIDENCE, 3)),
                                  from_context=True)
        params = dict(asked.parameters)
        target = asked.target
        if SLOT_APP in asked.missing or SLOT_WEBSITE in asked.missing:
            resolution = (self._resolver.application(answer) if SLOT_APP in asked.missing
                          else self._resolver.website(answer))
            if resolution.outcome is not Outcome.FOUND:
                return None
            target = resolution.targets[0]
            if target.kind is TargetKind.WEBSITE:
                params["url"] = f"https://{target.id}"
        elif SLOT_QUERY in asked.missing:
            if self._resolver.is_pointer(answer):
                return None
            if not _has_content(answer):
                return None
            params["query"] = answer[:MAX_PARAMETER_CHARS]
        else:
            return None
        if target is None and spec.default_target is not None:
            target = default_target(spec.default_target)
        base = {"speaker": asked.speaker, "source": asked.source}
        command = self._command(spec, base, target=target, params=params, confidence=ANSWER_CONFIDENCE)
        return Interpretation(command, from_context=True)

    def _choose_candidate(self, answer: str, options: tuple[StructuredCommand, ...]) -> StructuredCommand | None:
        if answer in _ORDINALS and _ORDINALS[answer] < len(options):
            return options[_ORDINALS[answer]]
        matches = []
        for option in options:
            target = option.target
            if target is None:
                continue
            entry = (self._catalog.application(target.id) if target.kind is TargetKind.APPLICATION
                     else self._catalog.website(target.id))
            names = {target.name.lower(), target.id, *(entry.aliases if entry else ()),
                     *_KIND_WORDS.get(target.kind, ())}
            if answer in names:
                matches.append(option)
        if len(matches) == 1:
            return matches[0]
        # A name said again ("google chrome"): keep the option it points to, if only one.
        hits = {o.command_id: o for resolve in (self._resolver.application, self._resolver.website)
                for resolution in [resolve(answer)] if resolution.outcome is Outcome.FOUND
                for o in options if o.target == resolution.targets[0]}
        return next(iter(hits.values())) if len(hits) == 1 else None


_EMPTY_QUERY_WORDS = frozenset({"for", "about", "on", "of", "the", "a", "an", "to", "in", "up", "something",
                                "anything", "it", "that", "this"})


def _has_content(query: str) -> bool:
    """"search for" alone gives the query "for": that is not something to search for."""
    return any(word not in _EMPTY_QUERY_WORDS for word in query.split())


def _with_url(params: dict[str, str], target: Target) -> dict[str, str]:
    if target.kind is TargetKind.WEBSITE:
        return {**params, "url": f"https://{target.id}"}
    return dict(params)
