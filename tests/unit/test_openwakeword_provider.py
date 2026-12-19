"""openWakeWord provider: error handling always; real inference when models are present."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.core.errors import WakeWordModelError
from app.domain.models.voice import PhraseId

pytest.importorskip("openwakeword")
from app.voice.providers.openwakeword_provider import OpenWakeWordProvider  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
FEATURES = REPO / "models" / "openwakeword"
JARVIS = FEATURES / "hey_jarvis_v0.1.onnx"
MYCROFT = FEATURES / "hey_mycroft_v0.1.onnx"
have_stand_in_models = pytest.mark.skipif(
    not (JARVIS.exists() and MYCROFT.exists() and (FEATURES / "melspectrogram.onnx").exists()),
    reason="run scripts/download_wakeword_models.py --stand-in to enable",
)


def test_missing_custom_model_explains_training(tmp_path: Path) -> None:
    with pytest.raises(WakeWordModelError, match="must be trained"):
        OpenWakeWordProvider({PhraseId.WAKE: tmp_path / "optimus_prime.onnx"}, FEATURES)


def test_missing_feature_models_explains_download(tmp_path: Path) -> None:
    model = tmp_path / "optimus_prime.onnx"
    model.write_bytes(b"not really a model")
    with pytest.raises(WakeWordModelError, match="download_wakeword_models"):
        OpenWakeWordProvider({PhraseId.WAKE: model}, tmp_path / "nowhere")


def test_tflite_models_are_rejected_on_this_platform(tmp_path: Path) -> None:
    with pytest.raises(WakeWordModelError, match=".onnx"):
        OpenWakeWordProvider({PhraseId.WAKE: tmp_path / "m.tflite"}, FEATURES)


@pytest.fixture(scope="module")
def stand_in_provider() -> OpenWakeWordProvider:
    return OpenWakeWordProvider({PhraseId.WAKE: JARVIS, PhraseId.ACTIVATION: MYCROFT}, FEATURES)


@have_stand_in_models
def test_real_models_load_and_map_to_phrase_ids(stand_in_provider: OpenWakeWordProvider) -> None:
    assert stand_in_provider.phrase_ids == {"wake", "activation"}
    assert stand_in_provider.model_label("wake") == "hey_jarvis_v0.1"
    assert stand_in_provider.is_stand_in("wake")  # pretrained = NOT the real phrase


@have_stand_in_models
def test_real_inference_on_silence_and_noise_scores_low(stand_in_provider: OpenWakeWordProvider) -> None:
    rng = np.random.default_rng(0)
    scores = {}
    for _ in range(30):  # ~2.4 s of audio fills the model's feature buffers
        scores = stand_in_provider.predict(rng.normal(0, 500, 1280).astype(np.int16))
    assert set(scores) == {"wake", "activation"}
    assert all(score < 0.5 for score in scores.values())
    stand_in_provider.reset()


@have_stand_in_models
def test_float_audio_is_rejected_instead_of_silently_mis_scored(stand_in_provider: OpenWakeWordProvider) -> None:
    with pytest.raises(ValueError, match="int16"):
        stand_in_provider.predict(np.zeros(1280, dtype=np.float32))  # type: ignore[arg-type]
