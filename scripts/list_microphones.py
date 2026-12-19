"""List the microphones OPTIMUS PRIME can use, and check the 16 kHz format.

Usage:  python scripts/list_microphones.py
Set the one you want in config/settings.toml ([audio] device = "<index or part of name>").
"""

from __future__ import annotations

import sys

from app.core.errors import AudioDeviceError
from app.voice.sounddevice_backend import SounddeviceBackend


def main() -> int:
    try:
        devices = SounddeviceBackend().list_input_devices()
    except AudioDeviceError as exc:
        print(f"ERROR: {exc}")
        return 1
    if not devices:
        print("No microphones found. Check Windows Settings > Privacy & security > Microphone.")
        return 1

    import sounddevice as sd

    print(f"{'index':>5}  {'default':7}  {'16 kHz mono':11}  name")
    for device in devices:
        try:
            sd.check_input_settings(device=device.index, samplerate=16000, channels=1, dtype="int16")
            ok = "yes"
        except Exception:  # noqa: BLE001 - report, do not crash
            ok = "NO"
        print(f"{device.index:>5}  {'*' if device.is_default else '':7}  {ok:11}  {device.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
