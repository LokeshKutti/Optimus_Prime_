"""Wake-word provider contract: audio in, scores out.

Phase 2 change: in Phase 1 the provider also owned the microphone. Now it
ONLY scores audio. Microphone capture is a separate component (AudioCapture),
so one audio stream can feed the wake-word engine today and speech
recognition / speaker verification in later phases, and providers can be
tested with plain NumPy arrays.

Implementations:
* ``app/voice/providers/openwakeword_provider.py``: openWakeWord (ONNX)
* test fakes in ``tests/``

Pretrained openWakeWord models do NOT recognise "OPTIMUS PRIME" or "ROLL ON";
custom models must be trained. See docs/PHASE_2_VOICE_ACTIVATION.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:  # numpy is only needed for type checking here
    import numpy as np
    from numpy.typing import NDArray


class WakeWordProvider(Protocol):
    """Scores audio frames for a fixed set of phrases."""

    @property
    def name(self) -> str:
        """Short provider name for logs/UI, e.g. ``"openwakeword"``."""
        ...

    @property
    def sample_rate(self) -> int:
        """Required input sample rate in Hz (openWakeWord: 16000)."""
        ...

    @property
    def frame_samples(self) -> int:
        """Audio chunks must be a multiple of this many samples (openWakeWord: 1280 = 80 ms)."""
        ...

    @property
    def phrase_ids(self) -> frozenset[str]:
        """Phrase identifiers this provider can score (values of ``PhraseId``)."""
        ...

    def model_label(self, phrase_id: str) -> str:
        """Human-readable model name for a phrase, e.g. ``"optimus_prime"``."""
        ...

    def is_stand_in(self, phrase_id: str) -> bool:
        """True if the model is a generic stand-in, not trained for the real phrase."""
        ...

    def predict(self, samples: NDArray[np.int16]) -> Mapping[str, float]:
        """Return a 0..1 score per phrase id for this chunk of mono int16 audio."""
        ...

    def reset(self) -> None:
        """Clear internal audio/prediction buffers (call when listening context changes)."""
        ...

    def close(self) -> None:
        """Release model resources."""
        ...
