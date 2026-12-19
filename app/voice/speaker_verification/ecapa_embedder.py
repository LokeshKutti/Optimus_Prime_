"""SpeechBrain ECAPA-TDNN speaker embedder (the "voiceprint" model).

The model turns any sentence into 192 numbers (an *embedding*). Sentences by
the same person give embeddings that point in a similar direction; we compare
them with cosine similarity in ``verifier.py``.

Model: ``speechbrain/spkrec-ecapa-voxceleb`` (Apache-2.0, ~80 MB), downloaded
ONCE by ``scripts/download_speech_models.py``. At runtime the model is loaded
from the local folder with Hugging Face's offline mode forced on, so loading
can never trigger a download and audio never leaves the computer.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.core.errors import SpeechModelError

logger = logging.getLogger(__name__)

MODEL_ID = "speechbrain/spkrec-ecapa-voxceleb"
REQUIRED_FILES = ("hyperparams.yaml", "embedding_model.ckpt", "mean_var_norm_emb.ckpt")
SAMPLE_RATE = 16000


def check_model_dir(model_dir: Path) -> None:
    """Fast existence check (no import of torch), used at startup."""
    missing = [name for name in REQUIRED_FILES if not (model_dir / name).is_file()]
    if missing:
        raise SpeechModelError(
            f"Speaker model not installed ({model_dir} is missing {', '.join(missing)}). "
            "Run: python scripts/download_speech_models.py"
        )


class SpeechBrainEcapaEmbedder:
    name = "speechbrain-ecapa"
    model_id = MODEL_ID

    def __init__(self, model_dir: Path) -> None:
        check_model_dir(model_dir)
        self._model_dir = model_dir
        self._model: Any = None
        self._torch: Any = None

    def load(self) -> None:
        if self._model is not None:
            return
        os.environ["HF_HUB_OFFLINE"] = "1"  # never download at runtime
        try:
            import torch
            from speechbrain.inference.speaker import EncoderClassifier
            from speechbrain.utils.fetching import LocalStrategy
        except ImportError as exc:
            raise SpeechModelError(
                f"SpeechBrain is not installed ({exc}). Run: pip install -e \".[speech]\"") from exc
        try:
            model = EncoderClassifier.from_hparams(
                source=str(self._model_dir),
                savedir=str(self._model_dir),
                run_opts={"device": "cpu"},
                # The published hyperparams.yaml points at the Hugging Face repo;
                # point it at the local folder so nothing is fetched online.
                overrides={"pretrained_path": self._model_dir.as_posix()},
                # Windows: symlinks need admin/developer mode; files are already local.
                local_strategy=LocalStrategy.NO_LINK,
            )
        except MemoryError as exc:
            raise SpeechModelError("Not enough memory to load the speaker model") from exc
        except Exception as exc:  # noqa: BLE001 - library raises many types; report clearly
            raise SpeechModelError(f"Could not load the speaker model from {self._model_dir}: {exc}") from exc
        if model is None:
            raise SpeechModelError(f"Could not load the speaker model from {self._model_dir}")
        model.eval()
        self._torch = torch
        self._model = model
        logger.info("Speaker model loaded from %s", self._model_dir)

    def embed(self, samples: NDArray[np.int16], sample_rate: int) -> NDArray[np.float32]:
        if sample_rate != SAMPLE_RATE:
            raise SpeechModelError(f"Speaker model needs {SAMPLE_RATE} Hz audio, got {sample_rate}")
        if self._model is None:
            raise SpeechModelError("Speaker model is not loaded")
        torch = self._torch
        audio = torch.from_numpy(samples.astype(np.float32) / 32768.0).unsqueeze(0)
        with torch.inference_mode():
            embedding = self._model.encode_batch(audio).reshape(-1).cpu().numpy().astype(np.float32)
        norm = float(np.linalg.norm(embedding))
        if not np.isfinite(norm) or norm == 0.0:
            raise SpeechModelError("Speaker model produced an invalid embedding")
        return embedding / norm

    def close(self) -> None:
        self._model = None
