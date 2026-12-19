"""Finds the wake / activation phrases in a transcript, tolerating small mishearings.

Speech recognition may write "Optimus Prime" as "optimus prime", "Optimus
Prime!" or "Optimus prim", and "Roll on" as "roll-on", "rollon" or "role on".
The matcher compares the words of the phrase with every window of words in
the transcript (also with the spaces removed) and accepts a close match.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

_NON_WORD = re.compile(r"[^a-z0-9' ]+")


def _words(text: str) -> list[str]:
    return _NON_WORD.sub(" ", text.lower().replace("-", " ")).split()


@dataclass(frozen=True)
class PhraseMatch:
    score: float   # 0..1 similarity of the best window
    end: int       # index (in words) just after the match


class PhraseMatcher:
    def __init__(self, phrase: str, min_similarity: float = 0.8) -> None:
        self._target = _words(phrase)
        if not self._target:
            raise ValueError("phrase must contain words")
        self._joined = "".join(self._target)
        self._min = min_similarity

    def find(self, text: str, start: int = 0) -> PhraseMatch | None:
        """Best match at or after word ``start``; None if nothing is close enough."""
        words = _words(text)
        size = len(self._target)
        best: PhraseMatch | None = None
        for width in {max(1, size - 1), size, size + 1}:
            for i in range(start, len(words) - width + 1):
                window = words[i:i + width]
                score = max(
                    difflib.SequenceMatcher(None, " ".join(window), " ".join(self._target)).ratio(),
                    difflib.SequenceMatcher(None, "".join(window), self._joined).ratio(),
                )
                if score >= self._min and (best is None or score > best.score):
                    best = PhraseMatch(round(score, 3), i + width)
        return best
