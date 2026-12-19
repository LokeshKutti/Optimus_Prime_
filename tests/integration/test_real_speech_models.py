"""The REAL models (SpeechBrain ECAPA + faster-whisper) on synthetic speech.

Skipped automatically when the models are not downloaded
(python scripts/download_speech_models.py) or Windows text-to-speech is missing.
Audio comes from two built-in Windows voices, so this proves the models load
offline and behave sensibly; it does NOT replace testing with a human voice
and a real microphone (see docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md).
"""

from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from app.voice.utterance_segmenter import SegmenterConfig, UtteranceSegmenter
from tests.voice_fakes import MemoryProtector

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ECAPA_DIR = ROOT / "models" / "speechbrain" / "spkrec-ecapa-voxceleb"
WHISPER_DIR = ROOT / "models" / "whisper" / "base.en"
VOICES = ("Microsoft David Desktop", "Microsoft Zira Desktop")
SENTENCES = (
    "Open Google Chrome.",
    "Optimus Prime, this is my voice and I am the owner of this computer.",
    "The quick brown fox jumps over the lazy dog near the river bank.",
    "Please open my documents and show me the schedule for today.",
    "Seven bright stars shine above the quiet mountain village tonight.",
    "Roll on, systems active, verify my voice and get ready to work.",
    "Optimus Prime, it is me.",
)


def _synthesize(folder: Path) -> dict[tuple[int, int], Path]:
    if sys.platform != "win32":
        pytest.skip("Windows text-to-speech is needed for this test")
    lines = ["Add-Type -AssemblyName System.Speech",
             "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
             "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
             "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)"]
    files: dict[tuple[int, int], Path] = {}
    for v, voice in enumerate(VOICES):
        lines.append(f"$s.SelectVoice('{voice}')")
        for i, text in enumerate(SENTENCES):
            path = folder / f"{v}_{i}.wav"
            files[(v, i)] = path
            lines += [f"$s.SetOutputToWaveFile('{path}', $f)", f"$s.Speak('{text}')"]
    lines.append("$s.SetOutputToNull()")
    result = subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(lines)],
                            capture_output=True, text=True, timeout=120)
    if result.returncode != 0 or not all(p.is_file() for p in files.values()):
        pytest.skip(f"Windows text-to-speech unavailable: {result.stderr.strip()[:200]}")
    return files


@pytest.fixture(scope="module")
def sentences(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[int, int], np.ndarray]:
    """Each synthetic sentence, with room noise around it, cut by the REAL segmenter."""
    files = _synthesize(tmp_path_factory.mktemp("tts"))
    noise = np.random.default_rng(0).normal(0, 30, 16000).astype(np.int16)
    out: dict[tuple[int, int], np.ndarray] = {}
    for key, path in files.items():
        with wave.open(str(path)) as w:
            audio = np.concatenate([noise, np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), noise])
        segmenter = UtteranceSegmenter(SegmenterConfig())
        found = [u for u in (segmenter.process(audio[i:i + 1280]) for i in range(0, len(audio) - 1279, 1280)) if u]
        assert len(found) == 1, f"{path.name}: expected one sentence, got {len(found)}"
        out[key] = found[0].samples
    return out


@pytest.mark.skipif(not (ECAPA_DIR / "embedding_model.ckpt").is_file(), reason="speaker model not downloaded")
def test_real_speaker_model_accepts_the_enrolled_voice_and_rejects_another(
        sentences: dict[tuple[int, int], np.ndarray], tmp_path: Path) -> None:
    from app.voice.speaker_verification.ecapa_embedder import SpeechBrainEcapaEmbedder
    from app.voice.speaker_verification.profile_store import SpeakerProfileStore
    from app.voice.speaker_verification.verifier import EmbeddingSpeakerVerifier

    verifier = EmbeddingSpeakerVerifier(
        SpeechBrainEcapaEmbedder(ECAPA_DIR), SpeakerProfileStore(tmp_path / "p.bin", MemoryProtector()),
        threshold=0.45, min_enrollment_consistency=0.5)
    verifier.load()
    outcome = verifier.create_profile([sentences[(0, i)] for i in range(1, 6)], 16000)
    assert outcome.success, outcome.message
    same = [verifier.verify(sentences[(0, i)], 16000) for i in (0, 6)]
    other = [verifier.verify(sentences[(1, i)], 16000) for i in (0, 1, 6)]
    assert all(r.verified for r in same), [r.score for r in same]
    assert not any(r.verified for r in other), [r.score for r in other]
    verifier.close()


@pytest.mark.skipif(not (WHISPER_DIR / "model.bin").is_file(), reason="whisper model not downloaded")
def test_real_whisper_transcribes_speech_and_ignores_noise(sentences: dict[tuple[int, int], np.ndarray]) -> None:
    from app.voice.speech_recognition.faster_whisper_transcriber import FasterWhisperTranscriber

    transcriber = FasterWhisperTranscriber(WHISPER_DIR)
    transcriber.load()
    for voice in (0, 1):
        text = transcriber.transcribe(sentences[(voice, 0)], 16000).text
        assert "google chrome" in text.lower(), text
    noise = np.random.default_rng(1).normal(0, 30, 32000).astype(np.int16)
    assert transcriber.transcribe(noise, 16000).text == ""
    assert transcriber.transcribe(np.zeros(0, dtype=np.int16), 16000).text == ""
    transcriber.close()
