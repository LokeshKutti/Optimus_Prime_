"""Manual microphone check for Phase 3 (nothing is recorded or saved).

    python scripts/speech_check.py            # 30 seconds
    python scripts/speech_check.py --seconds 60

For every sentence you say it prints:
* the quality measurements (speech length, loudness, noise) and whether the
  enrollment / verification rules would accept it,
* the speaker score against your enrolled profile (if you have enrolled),
* the faster-whisper transcript.

Use it to calibrate ``speaker_verification.threshold``: note your own scores,
then ask someone else to speak, and pick a threshold between the two ranges.
Uses the same classes and settings as the application.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.application.services.speaker_enrollment_service import EnrollmentPolicy  # noqa: E402
from app.application.services.utterance_quality import QualityRequirements, quality_problem  # noqa: E402
from app.core.errors import OptimusError  # noqa: E402
from app.infrastructure.configuration import load_settings  # noqa: E402
from app.voice.audio_capture import AudioCapture  # noqa: E402
from app.voice.audio_config import AudioConfig  # noqa: E402
from app.voice.utterance_segmenter import SegmenterConfig, UtteranceSegmenter  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=30.0)
    args = parser.parse_args()
    settings = load_settings(PROJECT_ROOT)
    audio = settings.audio

    print("Loading models (a few seconds)...")
    verifier = None
    try:
        from app.infrastructure.security.dpapi import DpapiProtector
        from app.voice.speaker_verification.ecapa_embedder import SpeechBrainEcapaEmbedder
        from app.voice.speaker_verification.profile_store import SpeakerProfileStore
        from app.voice.speaker_verification.verifier import EmbeddingSpeakerVerifier

        speaker = settings.speaker_verification
        verifier = EmbeddingSpeakerVerifier(
            SpeechBrainEcapaEmbedder(settings.resolve_path(speaker.model_dir)),
            SpeakerProfileStore(settings.voice_profile_file, DpapiProtector()),
            threshold=speaker.threshold, min_enrollment_consistency=speaker.min_enrollment_consistency,
            min_short_consistency=speaker.min_short_enrollment_consistency)
        verifier.load()
        print(f"Speaker model ready. Profile: {verifier.profile_info().message}")
    except OptimusError as exc:
        print(f"Speaker check unavailable: {exc}")
    transcriber = None
    try:
        from app.voice.speech_recognition.faster_whisper_transcriber import FasterWhisperTranscriber

        stt = settings.speech_recognition
        transcriber = FasterWhisperTranscriber(settings.whisper_model_dir, language=stt.language,
                                               compute_type=stt.compute_type, beam_size=stt.beam_size)
        transcriber.load()
        print(f"Speech model ready: {stt.model}")
    except OptimusError as exc:
        print(f"Speech-to-text unavailable: {exc}")

    from app.voice.sounddevice_backend import SounddeviceBackend

    config = AudioConfig(sample_rate=audio.sample_rate, chunk_ms=audio.chunk_ms, device=audio.device)
    capture = AudioCapture(SounddeviceBackend(), config,
                           lambda status, device, message: print(f"[microphone] {status.value} {device} {message}"))
    segmenter = UtteranceSegmenter(SegmenterConfig(
        sample_rate=config.sample_rate, frame_samples=config.chunk_samples,
        min_speech_dbfs=audio.min_speech_dbfs, speech_above_noise_db=audio.speech_above_noise_db,
        end_silence_seconds=audio.end_silence_seconds, max_utterance_seconds=audio.max_utterance_seconds))
    enrollment_rules = EnrollmentPolicy().short_quality
    verification_rules = QualityRequirements(min_speech_seconds=settings.speaker_verification.min_sample_seconds)

    print(f"\nSpeak sentences for {args.seconds:.0f} s (Ctrl+C to stop). Nothing is saved.\n")
    capture.start()
    deadline = time.monotonic() + args.seconds
    try:
        while time.monotonic() < deadline:
            chunk = capture.get_chunk(timeout=0.2)
            if chunk is None:
                continue
            utterance = segmenter.process(chunk.samples)
            if utterance is None:
                continue
            print(f"- {utterance.duration_seconds:.1f} s (speech {utterance.speech_seconds:.1f} s), "
                  f"level {utterance.level_dbfs:.0f} dBFS, noise margin {utterance.snr_db:.0f} dB, "
                  f"noise floor {segmenter.noise_dbfs:.0f} dBFS")
            print(f"    enrollment:   {quality_problem(utterance, enrollment_rules) or 'OK'}")
            print(f"    verification: {quality_problem(utterance, verification_rules) or 'OK'}")
            if verifier is not None:
                result = verifier.verify(utterance.samples, utterance.sample_rate)
                who = f" as {result.speaker_name}" if result.verified else ""
                print(f"    speaker:      best score {result.score:.3f} -> "
                      f"{'VERIFIED' + who if result.verified else 'rejected'} ({result.message})")
            if transcriber is not None:
                started = time.monotonic()
                text = transcriber.transcribe(utterance.samples, utterance.sample_rate,
                                              hotwords=settings.speech_recognition.vocabulary).text
                print(f"    transcript:   {text!r} ({time.monotonic() - started:.2f} s)")
    except KeyboardInterrupt:
        pass
    finally:
        capture.stop()
    print("\nDone. Microphone closed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
