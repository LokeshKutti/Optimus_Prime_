"""Finding "OPTIMUS PRIME" and "ROLL ON" in transcripts, with small mishearings."""

from __future__ import annotations

import pytest

from app.application.services.phrase_matcher import PhraseMatcher

WAKE, ACTIVATION = PhraseMatcher("OPTIMUS PRIME"), PhraseMatcher("ROLL ON")


@pytest.mark.parametrize("text", ["Optimus Prime", "optimus prime!", "Optimus prim", "optimist prime",
                                  "Optimus Prime, roll on."])
def test_wake_phrase_variants_are_found(text: str) -> None:
    assert WAKE.find(text) is not None


@pytest.mark.parametrize("text", ["Roll on.", "roll-on", "Rollon", "role on", "we roll on now"])
def test_activation_phrase_variants_are_found(text: str) -> None:
    assert ACTIVATION.find(text) is not None


@pytest.mark.parametrize("text", ["", "hold on", "rolling", "go on", "open chrome", "prime time",
                                  "the role of", "Optimus", "all on", "hello there"])
def test_other_speech_does_not_match(text: str) -> None:
    assert WAKE.find(text) is None and ACTIVATION.find(text) is None


def test_activation_must_come_after_the_wake_phrase_when_said_together() -> None:
    wake = WAKE.find("Optimus Prime, roll on")
    assert wake is not None and ACTIVATION.find("Optimus Prime, roll on", start=wake.end) is not None
    roll_first = "roll on, Optimus Prime"
    assert ACTIVATION.find(roll_first, start=WAKE.find(roll_first).end) is None  # type: ignore[union-attr]


def test_empty_phrase_is_rejected() -> None:
    with pytest.raises(ValueError):
        PhraseMatcher("  !! ")
