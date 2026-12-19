"""faster-whisper speech-to-text adapter (implements ``SpeechTranscriber``).

faster-whisper is a fast re-implementation of OpenAI's Whisper model on the
CTranslate2 engine. Here it runs:

* on the CPU with ``int8`` weights (about 4x less memory, faster on laptops);
* from a LOCAL model folder (``models/whisper/<model>``) with
  ``local_files_only=True`` and Hugging Face offline mode, so it never downloads
  or uploads anything;
* on in-memory audio (float32 at 16 kHz); nothing is written to disk;
* with its built-in Silero VAD, which removes non-speech inside a sentence.

Each sentence is transcribed independently (``condition_on_previous_text=False``):
this prevents a mistake in one sentence from repeating in the next.

``hotwords`` tells the model which words to expect. Measured on short
commands: without it base.en wrote "Open crow", "Open it" and "open brief";
with example phrases "Open Chrome. Open Edge. Open Brave. ..." it wrote them correctly
(bare names were not enough at fast speech: "Open Crowe").
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.core.errors import SpeechModelError
from app.core.interfaces.speech_recognition import Transcript
from app.voice.speech_recognition.transcript_filter import clean_text, is_hallucination

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json")
# Segments this unlikely to be speech, or this uncertain, are dropped.
_MAX_NO_SPEECH_PROB = 0.6
_MIN_AVG_LOGPROB = -1.0


def check_model_dir(model_dir: Path) -> None:
    missing = [name for name in REQUIRED_FILES if not (model_dir / name).is_file()]
    if missing:
        raise SpeechModelError(
            f"Speech model not installed ({model_dir} is missing {', '.join(missing)}). "
            "Run: python scripts/download_speech_models.py"
        )


class FasterWhisperTranscriber:
    def __init__(self, model_dir: Path, *, language: str = "en", compute_type: str = "int8",
                 beam_size: int = 5, cpu_threads: int = 0) -> None:
        check_model_dir(model_dir)
        self._model_dir = model_dir
        self._language = language or None  # None = auto-detect (multilingual models only)
        self._compute_type = compute_type
        self._beam_size = beam_size
        self._cpu_threads = cpu_threads
        self._model: Any = None

    @property
    def name(self) -> str:
        return f"faster-whisper {self._model_dir.name}"

    def load(self) -> None:
        if self._model is not None:
            return
        os.environ["HF_HUB_OFFLINE"] = "1"
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise SpeechModelError(f"faster-whisper is not installed ({exc}). "
                                   "Run: pip install -e \".[speech]\"") from exc
        try:
            self._model = WhisperModel(str(self._model_dir), device="cpu", compute_type=self._compute_type,
                                       cpu_threads=self._cpu_threads, local_files_only=True)
        except MemoryError as exc:
            raise SpeechModelError("Not enough memory to load the speech model; "
                                   "choose a smaller model in Voice Settings") from exc
        except Exception as exc:  # noqa: BLE001
            raise SpeechModelError(f"Could not load the speech model from {self._model_dir}: {exc}") from exc
        logger.info("Speech model loaded: %s (%s)", self._model_dir.name, self._compute_type)

    def transcribe(self, samples: NDArray[np.int16], sample_rate: int, *, hotwords: str = "",
                   prompt: str = "") -> Transcript:
        if sample_rate != SAMPLE_RATE:
            raise SpeechModelError(f"Speech model needs {SAMPLE_RATE} Hz audio, got {sample_rate}")
        if self._model is None:
            raise SpeechModelError("Speech model is not loaded")
        if samples.size == 0:
            return Transcript("", self._language or "")
        audio = samples.astype(np.float32) / 32768.0
        segments, info = self._model.transcribe(
            audio,
            language=self._language,
            beam_size=self._beam_size,
            vad_filter=True,
            condition_on_previous_text=False,
            without_timestamps=True,
            hotwords=hotwords or None,
            initial_prompt=prompt or None,
        )
        parts = [
            segment.text for segment in segments  # the generator does the actual decoding
            if segment.no_speech_prob <= _MAX_NO_SPEECH_PROB and segment.avg_logprob >= _MIN_AVG_LOGPROB
        ]
        text = clean_text(" ".join(parts))
        if is_hallucination(text):
            text = ""
        return Transcript(text, info.language or (self._language or ""))

    def close(self) -> None:
        self._model = None
