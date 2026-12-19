"""The message shown when a sentence is ignored because the voice was not verified."""

from __future__ import annotations

from app.application.services.speech_recognition_service import SHORT_COMMAND_SECONDS, _not_verified_reason


def test_a_very_short_command_gets_a_hint_to_say_it_longer() -> None:
    reason = _not_verified_reason(0.8, "score below threshold", 0.31)
    assert "speaker not verified" in reason           # still clearly a rejection
    assert "too short (0.8 s)" in reason and "Close Google Chrome" in reason


def test_a_normal_length_sentence_keeps_the_plain_reason() -> None:
    reason = _not_verified_reason(SHORT_COMMAND_SECONDS + 0.5, "score below threshold", 0.31)
    assert reason == "Ignored: speaker not verified (score below threshold, score 0.31)"
