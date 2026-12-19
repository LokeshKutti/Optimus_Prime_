"""Cleans Whisper output and rejects its well-known "hallucinations".

Whisper was trained on subtitles, so on noise or silence it sometimes
"hears" phrases such as "Thank you." or "Thanks for watching!". A transcript
that consists ONLY of such a phrase is treated as no speech.
"""

from __future__ import annotations

import re

_HALLUCINATIONS = frozenset({
    "you", "thank you", "thanks", "thank you very much", "thanks for watching",
    "thank you for watching", "bye", "bye bye", "okay", "so", "uh", "um", "hmm",
    "please subscribe", "subscribe", "music", "applause", "silence", "blank audio",
})
_SPACES = re.compile(r"\s+")
_NON_WORD = re.compile(r"[^\w\s']")


def clean_text(text: str) -> str:
    return _SPACES.sub(" ", text).strip()


def normalize(text: str) -> str:
    """Lower-case words only: used to compare transcripts and detect hallucinations."""
    return _SPACES.sub(" ", _NON_WORD.sub(" ", text.lower())).strip()


def is_hallucination(text: str) -> bool:
    words = normalize(text)
    stripped = text.strip()
    if not words:
        return True
    if stripped.startswith(("[", "(")) and stripped.endswith(("]", ")")):
        return True  # "[Music]", "(silence)"
    return words in _HALLUCINATIONS
