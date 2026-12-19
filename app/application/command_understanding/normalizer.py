"""Text normalisation: make different ways of saying the same thing look alike.

"Hey Optimus, can you please open Chrome?"  ->  "open chrome"

Steps, in order:
1. Unicode clean-up and lower case ("Ｃｈｒｏｍｅ" and "CHROME" become "chrome").
2. Contractions: "what's" -> "what is", "that's" -> "that is".
3. Spoken domains: "youtube dot com" -> "youtube.com".
4. Punctuation is removed, except inside words such as "youtube.com", "c++" or "c#".
5. Filler words from the catalog are removed (at the start, at the end, anywhere).
"""

from __future__ import annotations

import re
import unicodedata

from app.application.command_understanding.catalog import LanguageRules

_CONTRACTIONS = {
    "what's": "what is", "that's": "that is", "it's": "it is", "there's": "there is",
    "i'd": "i would", "i'm": "i am", "i'll": "i will", "let's": "let us", "you're": "you are",
    "can't": "cannot", "don't": "do not", "doesn't": "does not", "won't": "will not",
    "wanna": "want to", "gonna": "going to",
}
_CONTRACTION = re.compile(r"\b(" + "|".join(re.escape(c) for c in _CONTRACTIONS) + r")\b")
_SPOKEN_DOT = re.compile(r"(?<=[a-z0-9])\s+dot\s+(?=(?:com|org|net|in|io|co|dev|edu|gov|ai|app)\b)")
# Keep letters, digits and spaces; keep . and - only between letters or digits
# ("youtube.com", "open-source"), and + and # only after them ("c++", "c#").
_PUNCTUATION = re.compile(r"[^\w\s.+#-]|_|(?<![a-z0-9])[.-]|[.-](?![a-z0-9])|(?<![a-z0-9+#])[+#]")


def _phrase_regex(phrases: tuple[str, ...]) -> str:
    return "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))


class TextNormalizer:
    def __init__(self, rules: LanguageRules) -> None:
        self._leading = (re.compile(rf"^(?:{_phrase_regex(rules.leading_fillers)})\s+")
                         if rules.leading_fillers else None)
        self._trailing = (re.compile(rf"\s+(?:{_phrase_regex(rules.trailing_fillers)})$")
                          if rules.trailing_fillers else None)
        self._anywhere = (re.compile(rf"\b(?:{_phrase_regex(rules.remove_anywhere)})\b")
                          if rules.remove_anywhere else None)

    def normalize(self, text: str) -> str:
        cleaned = unicodedata.normalize("NFKC", text).lower()
        cleaned = cleaned.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
        cleaned = _CONTRACTION.sub(lambda m: _CONTRACTIONS[m.group(1)], cleaned)
        cleaned = cleaned.replace("'", "")
        cleaned = _SPOKEN_DOT.sub(".", cleaned)
        cleaned = _PUNCTUATION.sub(" ", cleaned)
        cleaned = " ".join(cleaned.split())
        if self._anywhere is not None:
            cleaned = " ".join(self._anywhere.sub(" ", cleaned).split())
        # Fillers can be stacked ("hey optimus can you open chrome"), so repeat until stable.
        previous = None
        while previous != cleaned:
            previous = cleaned
            if self._leading is not None:
                cleaned = self._leading.sub("", cleaned + " ").strip()
            if self._trailing is not None:
                cleaned = self._trailing.sub("", " " + cleaned).strip()
        return cleaned
