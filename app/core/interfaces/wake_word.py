"""Wake-word provider contract (INTERFACE ONLY - not implemented in this phase).

Why an interface now?
---------------------
Pretrained wake-word models do NOT recognise "OPTIMUS PRIME" or "ROLL ON".
A custom model must be trained (e.g. openWakeWord's synthetic-speech training
pipeline). Defining the contract now means the rest of the app never depends on
*which* engine is used: openWakeWord, Porcupine, a Vosk keyword grammar, or a
test fake can all be plugged in by ``bootstrap.py``.

See docs/ARCHITECTURE_DECISIONS.md (ADR-007) for the model requirements.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class WakeWordDetection:
    phrase_id: str      # configured identifier, e.g. "wake" or "activation"
    confidence: float   # 0.0 - 1.0, provider-specific score


class WakeWordProvider(Protocol):
    """A component that listens to audio and reports configured phrases."""

    def start(self, on_detected: Callable[[WakeWordDetection], None]) -> None:
        """Begin listening; call ``on_detected`` from any thread on each detection."""
        ...

    def stop(self) -> None:
        """Stop listening and release the microphone."""
        ...

    @property
    def is_running(self) -> bool: ...
