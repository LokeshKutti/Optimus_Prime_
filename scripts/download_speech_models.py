"""Download the Phase 3 models ONCE into models/ (git-ignored).

    python scripts/download_speech_models.py                 # speaker model + configured Whisper model
    python scripts/download_speech_models.py --whisper small.en
    python scripts/download_speech_models.py --yes           # do not ask for confirmation

What is downloaded (from Hugging Face, over HTTPS):
* speechbrain/spkrec-ecapa-voxceleb  - speaker embeddings (Apache-2.0)
* Systran/faster-whisper-<model>     - Whisper converted for faster-whisper (MIT)

Shows each file's size and asks before downloading. This is the ONLY network
access of Phase 3: the application itself loads models offline and never
sends audio anywhere.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.infrastructure.configuration import WHISPER_MODELS, load_settings  # noqa: E402

SPEAKER_REPO = "speechbrain/spkrec-ecapa-voxceleb"
SPEAKER_FILES = ["hyperparams.yaml", "embedding_model.ckpt", "mean_var_norm_emb.ckpt",
                 "classifier.ckpt", "label_encoder.txt"]
WHISPER_FILES = ["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"]


def _sizes(api: object, repo: str, patterns: list[str]) -> list[tuple[str, int]]:
    from fnmatch import fnmatch

    info = api.model_info(repo, files_metadata=True)  # type: ignore[attr-defined]
    return [(s.rfilename, s.size or 0) for s in info.siblings
            if any(fnmatch(s.rfilename, p) for p in patterns)]


def main() -> int:
    settings = load_settings(PROJECT_ROOT)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--whisper", default=settings.speech_recognition.model, choices=WHISPER_MODELS)
    parser.add_argument("--skip-speaker", action="store_true")
    parser.add_argument("--skip-whisper", action="store_true")
    parser.add_argument("--yes", action="store_true", help="download without asking")
    args = parser.parse_args()

    try:
        from huggingface_hub import HfApi, snapshot_download
    except ImportError:
        print('huggingface_hub is missing. Install the speech extras: pip install -e ".[speech]"')
        return 1

    plan: list[tuple[str, list[str], Path]] = []
    if not args.skip_speaker:
        plan.append((SPEAKER_REPO, SPEAKER_FILES, settings.resolve_path(settings.speaker_verification.model_dir)))
    if not args.skip_whisper:
        plan.append((f"Systran/faster-whisper-{args.whisper}", WHISPER_FILES,
                     settings.resolve_path(settings.speech_recognition.models_dir) / args.whisper))

    api = HfApi()
    total = 0
    print("Will download:")
    for repo, patterns, target in plan:
        files = _sizes(api, repo, patterns)
        size = sum(s for _, s in files)
        total += size
        print(f"  {repo}  ->  {target}  ({size / 1e6:.0f} MB)")
        for name, file_size in files:
            print(f"      {name:28s} {file_size / 1e6:8.1f} MB")
    print(f"Total: {total / 1e6:.0f} MB")
    if not args.yes and input("Download now? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Cancelled.")
        return 1

    for repo, patterns, target in plan:
        print(f"Downloading {repo} ...")
        target.mkdir(parents=True, exist_ok=True)
        snapshot_download(repo_id=repo, local_dir=str(target), allow_patterns=patterns)
    print("Done. Models are in models/ (git-ignored). Start the app with: python -m app.main")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
