"""Tests 1-2: audio configuration and microphone selection logic."""

from pathlib import Path

import pytest

from app.core.errors import ConfigurationError, MicrophoneNotFoundError
from app.infrastructure.configuration.settings import load_settings
from app.voice.audio_config import AudioConfig
from app.voice.audio_devices import InputDevice, select_input_device

DEVICES = [
    InputDevice(0, "Microsoft Sound Mapper - Input", 2, 44100.0),
    InputDevice(1, "Microphone Array (Realtek)", 2, 44100.0, is_default=True),
    InputDevice(4, "USB Headset Microphone", 1, 48000.0),
]


# ---- AudioConfig ----

def test_default_chunk_is_80ms_at_16khz() -> None:
    assert AudioConfig().chunk_samples == 1280


def test_compatible_with_openwakeword_format() -> None:
    AudioConfig(chunk_ms=160).check_compatible(provider_name="oww", sample_rate=16000, frame_samples=1280)


@pytest.mark.parametrize(
    ("config", "message"),
    [
        (AudioConfig(sample_rate=48000), "needs 16000 Hz"),
        (AudioConfig(chunk_ms=100), "multiple of 1280"),
        (AudioConfig(channels=2), "mono"),
    ],
)
def test_incompatible_audio_format_is_rejected(config: AudioConfig, message: str) -> None:
    with pytest.raises(ConfigurationError, match=message):
        config.check_compatible(provider_name="oww", sample_rate=16000, frame_samples=1280)


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ("[audio]\nsample_rate = 12345\n", "standard rate"),
        ("[audio]\nchunk_ms = 85\n", "multiple of 10"),
        ("[wake_word]\nwake_threshold = 1.5\n", "between 0 and 1"),
        ('[wake_word]\nprovider = "alexa-cloud"\n', "provider"),
        ("[wake_word]\npatience_frames = 0\n", "patience_frames"),
        ('[speaker_verification]\nmode = "trust-me"\n', "mode"),
        ('[wake_word]\ncooldown_seconds = "soon"\n', "expected float"),
    ],
)
def test_invalid_voice_settings_are_rejected(project_root: Path, toml: str, message: str) -> None:
    (project_root / "config" / "settings.toml").write_text(toml, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=message):
        load_settings(project_root, environ={})


def test_float_settings_accept_ints_and_env_strings(project_root: Path) -> None:
    (project_root / "config" / "settings.toml").write_text("[wake_word]\ncooldown_seconds = 3\n", encoding="utf-8")
    settings = load_settings(project_root, environ={"OPTIMUS_AUDIO_DEVICE": "Realtek"})
    assert settings.wake_word.cooldown_seconds == 3.0
    assert settings.audio.device == "Realtek"


# ---- device selection ----

def test_empty_preference_selects_system_default() -> None:
    assert select_input_device(DEVICES, "").index == 1


def test_without_default_first_device_is_used() -> None:
    devices = [InputDevice(7, "Only mic", 1, 16000.0)]
    assert select_input_device(devices, "").index == 7


def test_select_by_index() -> None:
    assert select_input_device(DEVICES, "4").name == "USB Headset Microphone"


def test_select_by_case_insensitive_name_fragment() -> None:
    assert select_input_device(DEVICES, "usb headset").index == 4


def test_unknown_name_lists_available_devices() -> None:
    with pytest.raises(MicrophoneNotFoundError, match=r"\[1\] Microphone Array"):
        select_input_device(DEVICES, "Blue Yeti")


def test_unknown_index_is_rejected() -> None:
    with pytest.raises(MicrophoneNotFoundError, match="index 9"):
        select_input_device(DEVICES, "9")


def test_no_devices_explains_privacy_settings() -> None:
    with pytest.raises(MicrophoneNotFoundError, match="Privacy"):
        select_input_device([], "")
