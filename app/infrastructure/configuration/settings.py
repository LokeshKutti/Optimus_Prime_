"""Centralized, validated, immutable configuration.

Load order (later wins):
    1. dataclass defaults below
    2. config/settings.toml          (committed, no secrets)
    3. config/settings.local.toml    (optional, git-ignored)
    4. environment variables OPTIMUS_*  (a .env file is loaded into the environment first)

The result is a frozen ``Settings`` object that is passed to components via
dependency injection; nothing reads config files or ``os.environ`` on its own.
"""

from __future__ import annotations

import logging
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from app.core.errors import ConfigurationError

_VALID_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


@dataclass(frozen=True)
class AppSettings:
    name: str = "OPTIMUS PRIME"
    data_dir: str = "data"


@dataclass(frozen=True)
class LoggingSettings:
    level: str = "INFO"
    file_name: str = "optimus.log"
    max_bytes: int = 1_000_000
    backup_count: int = 3


@dataclass(frozen=True)
class DatabaseSettings:
    file_name: str = "optimus.db"


@dataclass(frozen=True)
class ActivationSettings:
    wake_phrase: str = "OPTIMUS PRIME"
    activation_phrase: str = "ROLL ON"
    interface_ready_timeout_seconds: int = 30
    max_authentication_attempts: int = 3


@dataclass(frozen=True)
class UiSettings:
    simulation_enabled: bool = True
    window_width: int = 1100
    window_height: int = 700
    # Start hidden (system tray only) and appear on the wake phrase.
    # Ignored, so the window is shown, when voice activation is unavailable.
    start_hidden: bool = True


@dataclass(frozen=True)
class AudioSettings:
    device: str = ""                 # "" = Windows default input; or an index "1"; or part of the name
    sample_rate: int = 16000
    chunk_ms: int = 80
    queue_max_chunks: int = 50       # ~4 s of audio buffered if inference falls behind
    reconnect_interval_seconds: float = 2.0
    silence_warning_seconds: float = 3.0


@dataclass(frozen=True)
class WakeWordSettings:
    provider: str = "openwakeword"   # "openwakeword" or "none"
    feature_models_dir: str = "models/openwakeword"
    wake_model: str = "models/wakeword/optimus_prime.onnx"
    activation_model: str = "models/wakeword/roll_on.onnx"
    wake_threshold: float = 0.5
    activation_threshold: float = 0.5
    patience_frames: int = 1         # consecutive 80 ms frames above threshold required
    cooldown_seconds: float = 2.0    # ignore repeats of the same phrase for this long


@dataclass(frozen=True)
class SpeakerVerificationSettings:
    # "bypass"    = no verification (Phase 2 default; shown as BYPASSED everywhere)
    # "simulated" = wait for the SIMULATION panel's accept/reject buttons
    mode: str = "bypass"


@dataclass(frozen=True)
class Settings:
    """Root settings object. ``project_root`` anchors relative paths."""

    project_root: Path
    app: AppSettings = field(default_factory=AppSettings)
    logging: LoggingSettings = field(default_factory=LoggingSettings)
    database: DatabaseSettings = field(default_factory=DatabaseSettings)
    activation: ActivationSettings = field(default_factory=ActivationSettings)
    ui: UiSettings = field(default_factory=UiSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    wake_word: WakeWordSettings = field(default_factory=WakeWordSettings)
    speaker_verification: SpeakerVerificationSettings = field(default_factory=SpeakerVerificationSettings)

    def resolve_path(self, value: str) -> Path:
        """Turn a configured path into an absolute one (relative = project root)."""
        path = Path(value)
        return path if path.is_absolute() else self.project_root / path

    @property
    def data_dir(self) -> Path:
        path = Path(self.app.data_dir)
        return path if path.is_absolute() else self.project_root / path

    @property
    def log_file(self) -> Path:
        return self.data_dir / "logs" / self.logging.file_name

    @property
    def database_file(self) -> Path:
        return self.data_dir / self.database.file_name


# ---------------------------------------------------------------- loading ---

_SECTIONS: dict[str, type] = {
    "app": AppSettings,
    "logging": LoggingSettings,
    "database": DatabaseSettings,
    "activation": ActivationSettings,
    "ui": UiSettings,
    "audio": AudioSettings,
    "wake_word": WakeWordSettings,
    "speaker_verification": SpeakerVerificationSettings,
}

# Environment variable -> (section, key). Only these are read from the environment.
_ENV_OVERRIDES: dict[str, tuple[str, str]] = {
    "OPTIMUS_LOG_LEVEL": ("logging", "level"),
    "OPTIMUS_DATA_DIR": ("app", "data_dir"),
    "OPTIMUS_SIMULATION_ENABLED": ("ui", "simulation_enabled"),
    "OPTIMUS_START_HIDDEN": ("ui", "start_hidden"),
    "OPTIMUS_AUDIO_DEVICE": ("audio", "device"),
    "OPTIMUS_WAKE_WORD_PROVIDER": ("wake_word", "provider"),
}


def _read_toml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"Invalid TOML in {path}: {exc}") from exc


def _coerce(value: Any, target_type: type, where: str) -> Any:
    """Convert strings from env vars (and check TOML values) to the dataclass field type."""
    if target_type is bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"}:
            return True
        if isinstance(value, str) and value.strip().lower() in {"0", "false", "no", "off"}:
            return False
    elif target_type is int:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value)
    elif target_type is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value)
            except ValueError:
                pass
    elif target_type is str:
        if isinstance(value, str):
            return value
    raise ConfigurationError(f"{where}: expected {target_type.__name__}, got {value!r}")


def _apply_section(current: Any, overrides: Mapping[str, Any], section: str) -> Any:
    # ``from __future__ import annotations`` turns type hints into strings, so map them back.
    type_map = {"str": str, "int": int, "bool": bool, "float": float}
    known = {f.name: type_map[str(f.type)] for f in fields(current)}
    changes: dict[str, Any] = {}
    for key, value in overrides.items():
        if key not in known:
            raise ConfigurationError(f"Unknown setting [{section}].{key}")
        changes[key] = _coerce(value, known[key], f"[{section}].{key}")
    return replace(current, **changes)


def _validate(settings: Settings) -> None:
    if settings.logging.level.upper() not in _VALID_LOG_LEVELS:
        raise ConfigurationError(
            f"logging.level must be one of {sorted(_VALID_LOG_LEVELS)}, got {settings.logging.level!r}"
        )
    if settings.activation.interface_ready_timeout_seconds <= 0:
        raise ConfigurationError("activation.interface_ready_timeout_seconds must be > 0")
    if settings.activation.max_authentication_attempts <= 0:
        raise ConfigurationError("activation.max_authentication_attempts must be > 0")
    if not settings.activation.wake_phrase.strip() or not settings.activation.activation_phrase.strip():
        raise ConfigurationError("Activation phrases must not be empty")

    audio = settings.audio
    if audio.sample_rate not in (8000, 16000, 22050, 32000, 44100, 48000):
        raise ConfigurationError(f"audio.sample_rate {audio.sample_rate} is not a standard rate")
    if not 10 <= audio.chunk_ms <= 1000 or audio.chunk_ms % 10:
        raise ConfigurationError("audio.chunk_ms must be a multiple of 10 between 10 and 1000")
    if audio.queue_max_chunks < 1:
        raise ConfigurationError("audio.queue_max_chunks must be >= 1")
    if audio.reconnect_interval_seconds <= 0 or audio.silence_warning_seconds <= 0:
        raise ConfigurationError("audio intervals must be > 0")

    wake = settings.wake_word
    if wake.provider not in ("openwakeword", "none"):
        raise ConfigurationError(f"wake_word.provider must be 'openwakeword' or 'none', got {wake.provider!r}")
    for name in ("wake_threshold", "activation_threshold"):
        if not 0.0 < getattr(wake, name) < 1.0:
            raise ConfigurationError(f"wake_word.{name} must be between 0 and 1 (exclusive)")
    if wake.patience_frames < 1 or wake.cooldown_seconds < 0:
        raise ConfigurationError("wake_word.patience_frames must be >= 1 and cooldown_seconds >= 0")

    if settings.speaker_verification.mode not in ("bypass", "simulated"):
        raise ConfigurationError("speaker_verification.mode must be 'bypass' or 'simulated'")


def load_settings(
    project_root: Path,
    environ: Mapping[str, str] | None = None,
    *,
    load_dotenv_file: bool = True,
) -> Settings:
    """Build the validated ``Settings`` object.

    ``environ`` is injectable so tests can pass a fake environment instead of
    touching the real one.
    """
    if environ is None:
        if load_dotenv_file:
            from dotenv import load_dotenv

            # override=False: real environment variables beat the .env file.
            load_dotenv(project_root / ".env", override=False)
        environ = os.environ

    settings = Settings(project_root=project_root)
    for toml_file in (project_root / "config" / "settings.toml",
                      project_root / "config" / "settings.local.toml"):
        data = _read_toml(toml_file)
        for section, values in data.items():
            if section not in _SECTIONS:
                raise ConfigurationError(f"Unknown section [{section}] in {toml_file}")
            if not isinstance(values, dict):
                raise ConfigurationError(f"[{section}] in {toml_file} must be a table")
            settings = replace(
                settings, **{section: _apply_section(getattr(settings, section), values, section)}
            )

    for env_name, (section, key) in _ENV_OVERRIDES.items():
        if env_name in environ:
            settings = replace(
                settings,
                **{section: _apply_section(getattr(settings, section), {key: environ[env_name]}, section)},
            )

    _validate(settings)
    logging.getLogger(__name__).debug("Settings loaded: %s", settings)
    return settings
