"""Download openWakeWord's shared feature models (and optionally stand-in models).

Usage:
    python scripts/download_wakeword_models.py              # feature models only (required)
    python scripts/download_wakeword_models.py --stand-in   # + hey_jarvis / hey_mycroft for pipeline tests

Files go to models/openwakeword/ (git-ignored).

The stand-in models are generic pretrained phrases, licensed CC BY-NC-SA 4.0
(non-commercial). They do NOT recognise "Optimus Prime" or "Roll on"; they only
let you test the microphone -> engine -> activation pipeline with real audio.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "models" / "openwakeword"
STAND_IN = ["hey_jarvis", "hey_mycroft"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stand-in", action="store_true", help="also download hey_jarvis and hey_mycroft")
    args = parser.parse_args()
    try:
        from openwakeword.utils import download_models
    except ImportError:
        print('openwakeword is not installed. Run: pip install -e ".[voice]"')
        return 1

    TARGET.mkdir(parents=True, exist_ok=True)
    # download_models always fetches the feature + VAD models; with an unknown
    # name it downloads no wake-word model, so "none" means "features only".
    download_models(model_names=STAND_IN if args.stand_in else ["none"], target_directory=str(TARGET))
    print(f"\nModels in {TARGET}:")
    for path in sorted(TARGET.glob("*.onnx")):
        print(f"  {path.name}")
    if args.stand_in:
        print("\nTo test with STAND-IN phrases, create config/settings.local.toml with:\n"
              "  [wake_word]\n"
              '  wake_model = "models/openwakeword/hey_jarvis_v0.1.onnx"\n'
              '  activation_model = "models/openwakeword/hey_mycroft_v0.1.onnx"')
    return 0


if __name__ == "__main__":
    sys.exit(main())
