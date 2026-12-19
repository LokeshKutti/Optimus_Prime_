"""Is a captured sentence good enough to use? (pure comparisons, no audio math)

The voice module measures each sentence (length, loudness, noise, clipping);
the application decides, per purpose, what is acceptable. Enrollment is the
strictest, because a bad enrollment sample weakens every later check.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.interfaces.utterance import Utterance


@dataclass(frozen=True)
class QualityRequirements:
    min_speech_seconds: float
    min_level_dbfs: float = -45.0
    min_snr_db: float = 8.0
    max_clipped_ratio: float = 0.01


def quality_problem(utterance: Utterance, required: QualityRequirements) -> str | None:
    """Return a user-facing reason why the sentence is unusable, or None if it is fine."""
    if utterance.speech_seconds < required.min_speech_seconds:
        return (f"Too short ({utterance.speech_seconds:.1f} s of speech, "
                f"need {required.min_speech_seconds:.1f} s).")
    if utterance.level_dbfs < required.min_level_dbfs:
        return "Too quiet: speak a little louder or move closer to the microphone."
    if utterance.clipped_ratio > required.max_clipped_ratio:
        return "Too loud (distorted): move a little further from the microphone."
    if utterance.snr_db < required.min_snr_db:
        return "Too much background noise: try a quieter room."
    return None
