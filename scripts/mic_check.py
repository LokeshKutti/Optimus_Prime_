"""Manual hardware check: live microphone level and wake-word scores in the terminal.

Usage:
    python scripts/mic_check.py               # 20 seconds
    python scripts/mic_check.py --seconds 60

Uses the SAME AudioCapture and openWakeWord provider as the app, with your
config (including config/settings.local.toml). Nothing is recorded or saved;
audio is discarded right after scoring.

Use it to:
  1. confirm the microphone works (level moves when you speak),
  2. see the score each phrase reaches when you say it, so you can tune
     wake_threshold / activation_threshold.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import numpy as np

from app.core.errors import OptimusError
from app.domain.models.voice import MicrophoneStatus, PhraseId
from app.infrastructure.configuration.settings import load_settings
from app.voice.audio_capture import AudioCapture
from app.voice.audio_config import AudioConfig
from app.voice.sounddevice_backend import SounddeviceBackend

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=20.0)
    args = parser.parse_args()

    settings = load_settings(ROOT)
    audio = settings.audio
    config = AudioConfig(sample_rate=audio.sample_rate, chunk_ms=audio.chunk_ms, device=audio.device)

    provider = None
    try:
        from app.voice.providers.openwakeword_provider import OpenWakeWordProvider

        provider = OpenWakeWordProvider(
            {PhraseId.WAKE: settings.resolve_path(settings.wake_word.wake_model),
             PhraseId.ACTIVATION: settings.resolve_path(settings.wake_word.activation_model)},
            settings.resolve_path(settings.wake_word.feature_models_dir),
        )
        labels = {p: provider.model_label(p.value) + (" (STAND-IN)" if provider.is_stand_in(p.value) else "")
                  for p in PhraseId}
        print("Models:", ", ".join(f"{p.value}={label}" for p, label in labels.items()))
    except OptimusError as exc:
        print(f"Wake-word models not loaded ({exc}).\nShowing microphone level only.\n")

    def on_status(status: MicrophoneStatus, device: str, message: str) -> None:
        print(f"\n[microphone] {status.value}: {message}")

    try:
        capture = AudioCapture(SounddeviceBackend(), config, on_status)
    except OptimusError as exc:
        print(f"ERROR: {exc}")
        return 1

    capture.start()
    peaks = {p: 0.0 for p in PhraseId}
    end = time.monotonic() + args.seconds
    print(f"Listening for {args.seconds:.0f} s. Speak, then say the phrases. Ctrl+C to stop.\n")
    try:
        while time.monotonic() < end:
            chunk = capture.get_chunk(timeout=0.5)
            if chunk is None:
                continue
            rms = float(np.sqrt(np.mean(chunk.samples.astype(np.float32) ** 2)))
            level = min(int(rms / 300), 40)
            line = f"level {rms:7.0f} |{'#' * level:<40}|"
            if provider is not None:
                scores = provider.predict(chunk.samples)
                for p in PhraseId:
                    score = scores.get(p.value, 0.0)
                    peaks[p] = max(peaks[p], score)
                    line += f"  {p.value} {score:4.2f}"
            print("\r" + line, end="", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        capture.stop()
    print(f"\n\nDropped invalid chunks: {capture.dropped_chunks}, queue overflows: {capture.overflow_chunks}")
    if provider is not None:
        print("Peak scores:", ", ".join(f"{p.value}={peaks[p]:.2f}" for p in PhraseId))
        print(f"Current thresholds: wake={settings.wake_word.wake_threshold}, "
              f"activation={settings.wake_word.activation_threshold}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
