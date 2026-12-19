"""openWakeWord implementation of ``WakeWordProvider``.

Model requirements (verified against openwakeword 0.6.0 source)
----------------------------------------------------------------
* Input: 16 kHz, mono, int16 PCM, ideally multiples of 1280 samples (80 ms).
  openWakeWord does NOT check the dtype: float audio is accepted silently and
  gives garbage scores, so this provider rejects anything that is not int16.
* Each phrase is a separate ONNX classifier (``*.onnx``). On Windows the ONNX
  runtime is used (tflite-runtime is not available).
* Two shared feature models are also required: ``melspectrogram.onnx`` and
  ``embedding_model.onnx`` (download: scripts/download_wakeword_models.py).
* openWakeWord names each model after its file stem; we map stems -> PhraseId.

Licensing: openWakeWord code is Apache-2.0. Its *pretrained* models (hey_jarvis,
alexa, ...) are CC BY-NC-SA 4.0 (non-commercial). Custom models you train are yours.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.core.errors import WakeWordModelError
from app.domain.models.voice import PhraseId

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_SAMPLES = 1280

# Generic pretrained models shipped by openWakeWord. Using one of these means
# the app is NOT listening for the real phrase, and the UI must say so.
PRETRAINED_PREFIXES = ("alexa", "hey_mycroft", "hey_jarvis", "hey_rhasspy", "timer", "weather")


class OpenWakeWordProvider:
    name = "openwakeword"

    def __init__(self, model_paths: Mapping[PhraseId, Path], feature_models_dir: Path) -> None:
        try:
            import openwakeword
        except ImportError as exc:
            raise WakeWordModelError(
                'openwakeword is not installed. Run: pip install -e ".[voice]"'
            ) from exc

        for phrase_id, path in model_paths.items():
            if path.suffix != ".onnx":
                raise WakeWordModelError(f"{phrase_id.value} model must be an .onnx file: {path}")
            if not path.is_file():
                raise WakeWordModelError(
                    f"{phrase_id.value} model not found: {path}. Custom models for the real phrases "
                    "must be trained first (see docs/PHASE_2_VOICE_ACTIVATION.md)."
                )
        melspec = feature_models_dir / "melspectrogram.onnx"
        embedding = feature_models_dir / "embedding_model.onnx"
        for path in (melspec, embedding):
            if not path.is_file():
                raise WakeWordModelError(
                    f"Feature model not found: {path}. Run: python scripts/download_wakeword_models.py"
                )

        stems = [path.stem for path in model_paths.values()]
        if len(set(stems)) != len(stems):
            raise WakeWordModelError("Each phrase needs a model file with a different name")
        self._stem_to_phrase = {path.stem: phrase_id for phrase_id, path in model_paths.items()}
        self._labels = {phrase_id: path.stem for phrase_id, path in model_paths.items()}

        try:
            self._model: Any = openwakeword.Model(
                wakeword_models=[str(path) for path in model_paths.values()],
                inference_framework="onnx",
                melspec_model_path=str(melspec),
                embedding_model_path=str(embedding),
            )
        except Exception as exc:  # noqa: BLE001 - any loader failure is a model error to the user
            raise WakeWordModelError(f"openWakeWord could not load the models: {exc}") from exc
        logger.info("openWakeWord loaded: %s", {p.value: str(path) for p, path in model_paths.items()})

    # ----- WakeWordProvider protocol -----

    @property
    def sample_rate(self) -> int:
        return SAMPLE_RATE

    @property
    def frame_samples(self) -> int:
        return FRAME_SAMPLES

    @property
    def phrase_ids(self) -> frozenset[str]:
        return frozenset(p.value for p in self._labels)

    def model_label(self, phrase_id: str) -> str:
        return self._labels[PhraseId(phrase_id)]

    def is_stand_in(self, phrase_id: str) -> bool:
        return self.model_label(phrase_id).startswith(PRETRAINED_PREFIXES)

    def predict(self, samples: NDArray[np.int16]) -> Mapping[str, float]:
        if samples.dtype != np.int16:
            raise ValueError(f"openWakeWord needs int16 audio, got {samples.dtype}")
        raw = self._model.predict(samples)
        return {self._stem_to_phrase[stem].value: float(score) for stem, score in raw.items()
                if stem in self._stem_to_phrase}

    def reset(self) -> None:
        self._model.reset()

    def close(self) -> None:
        self._model = None
