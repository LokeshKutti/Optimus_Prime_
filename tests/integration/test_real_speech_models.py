"""The REAL models (SpeechBrain ECAPA + faster-whisper) on synthetic speech.

Skipped automatically when the models are not downloaded
(python scripts/download_speech_models.py) or Windows text-to-speech is missing.
Audio comes from two built-in Windows voices (David = the enrolled person,
Zira = someone else), with room noise, cut by the real segmenter. This proves
the models load offline and behave sensibly on SHORT commands; it does NOT
replace testing with a human voice and a real microphone
(see docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md).
"""

from __future__ import annotations

import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from app.application.services.phrase_matcher import PhraseMatcher
from app.application.services.speaker_enrollment_service import ENROLLMENT_SCRIPT
from app.core.interfaces.speaker_verification import EnrollmentSample
from app.domain.models.voice import SpeakerRole
from app.infrastructure.configuration.settings import SpeechRecognitionSettings
from app.voice.utterance_segmenter import SegmenterConfig, UtteranceSegmenter
from tests.voice_fakes import MemoryProtector

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ECAPA_DIR = ROOT / "models" / "speechbrain" / "spkrec-ecapa-voxceleb"
WHISPER_DIR = ROOT / "models" / "whisper" / "base.en"
OWNER, OTHER = "Microsoft David Desktop", "Microsoft Zira Desktop"
# Short commands NOT read during enrollment, or spoken faster than during enrollment.
COMMANDS = ("Open Chrome.", "Open Edge.", "Open Brave.", "Open Spotify.", "Take a screenshot.",
            "Roll on.", "Optimus Prime, roll on.")
VOCABULARY = SpeechRecognitionSettings().vocabulary

# (voice, rate, text)
JOBS = ([(OWNER, 0, p.text) for p in ENROLLMENT_SCRIPT]
        + [(OWNER, 2, t) for t in COMMANDS] + [(OTHER, 0, t) for t in COMMANDS])


def _synthesize(folder: Path) -> list[Path]:
    if sys.platform != "win32":
        pytest.skip("Windows text-to-speech is needed for this test")
    lines = ["Add-Type -AssemblyName System.Speech",
             "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer",
             "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
             "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono)"]
    paths = []
    for i, (voice, rate, text) in enumerate(JOBS):
        path = folder / f"{i}.wav"
        paths.append(path)
        lines += [f"$s.SelectVoice('{voice}')", f"$s.Rate = {rate}",
                  f"$s.SetOutputToWaveFile('{path}', $f)", f"$s.Speak('{text}')"]
    lines.append("$s.SetOutputToNull()")
    result = subprocess.run(["powershell", "-NoProfile", "-Command", "; ".join(lines)],
                            capture_output=True, text=True, timeout=180)
    if result.returncode != 0 or not all(p.is_file() for p in paths):
        pytest.skip(f"Windows text-to-speech unavailable: {result.stderr.strip()[:200]}")
    return paths


@pytest.fixture(scope="module")
def recordings(tmp_path_factory: pytest.TempPathFactory) -> list[np.ndarray]:
    """Each synthetic recording, quieter and with room noise around it, cut by the REAL segmenter."""
    rng = np.random.default_rng(0)
    out = []
    for path in _synthesize(tmp_path_factory.mktemp("tts")):
        with wave.open(str(path)) as w:
            speech = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) * 0.3
        pad = np.zeros(16000, dtype=np.float32)
        audio = np.concatenate([pad, speech, pad])
        audio = np.clip(audio + rng.normal(0, 40, len(audio)), -32768, 32767).astype(np.int16)
        segmenter = UtteranceSegmenter(SegmenterConfig())
        found = [u for u in (segmenter.process(audio[i:i + 1280]) for i in range(0, len(audio) - 1279, 1280)) if u]
        assert len(found) == 1, f"{path.name}: expected one recording, got {len(found)}"
        out.append(found[0].samples)
    return out


@pytest.mark.skipif(not (ECAPA_DIR / "embedding_model.ckpt").is_file(), reason="speaker model not downloaded")
def test_real_speaker_model_accepts_short_commands_of_the_enrolled_voice_only(
        recordings: list[np.ndarray], tmp_path: Path) -> None:
    from app.voice.speaker_verification.ecapa_embedder import SpeechBrainEcapaEmbedder
    from app.voice.speaker_verification.profile_store import SpeakerProfileStore
    from app.voice.speaker_verification.verifier import EmbeddingSpeakerVerifier

    verifier = EmbeddingSpeakerVerifier(
        SpeechBrainEcapaEmbedder(ECAPA_DIR), SpeakerProfileStore(tmp_path / "p.bin", MemoryProtector()),
        threshold=0.45, min_enrollment_consistency=0.5, min_short_consistency=0.35)
    verifier.load()
    enroll = [EnrollmentSample(recordings[i], p.short) for i, p in enumerate(ENROLLMENT_SCRIPT)]
    outcome = verifier.create_profile("David", SpeakerRole.OWNER, enroll, 16000)
    assert outcome.success, outcome.message
    n = len(ENROLLMENT_SCRIPT)
    owner = [verifier.verify(r, 16000) for r in recordings[n:n + len(COMMANDS)]]
    other = [verifier.verify(r, 16000) for r in recordings[n + len(COMMANDS):]]
    assert all(r.verified and r.speaker_name == "David" for r in owner), [round(r.score, 2) for r in owner]
    assert not any(r.verified for r in other), [round(r.score, 2) for r in other]
    verifier.close()


@pytest.mark.skipif(not (WHISPER_DIR / "model.bin").is_file(), reason="whisper model not downloaded")
def test_real_whisper_spells_app_names_and_hears_the_phrases(recordings: list[np.ndarray]) -> None:
    from app.voice.speech_recognition.faster_whisper_transcriber import FasterWhisperTranscriber

    transcriber = FasterWhisperTranscriber(WHISPER_DIR)
    transcriber.load()
    n = len(ENROLLMENT_SCRIPT)
    wake, activation = PhraseMatcher("OPTIMUS PRIME"), PhraseMatcher("ROLL ON")
    for start in (n, n + len(COMMANDS)):                     # both voices
        texts = [transcriber.transcribe(r, 16000, hotwords=VOCABULARY).text
                 for r in recordings[start:start + 3]]
        for name, text in zip(("Chrome", "Edge", "Brave"), texts):
            assert name.lower() in text.lower(), texts
        phrase = transcriber.transcribe(recordings[start + 6], 16000, hotwords="Optimus Prime, roll on.",
                                        prompt="Optimus Prime. Optimus Prime, roll on. Roll on.").text
        assert wake.find(phrase) and activation.find(phrase), phrase
    noise = np.random.default_rng(1).normal(0, 30, 32000).astype(np.int16)
    assert transcriber.transcribe(noise, 16000).text == ""
    assert transcriber.transcribe(np.zeros(0, dtype=np.int16), 16000).text == ""
    transcriber.close()
