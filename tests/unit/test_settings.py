"""Tests for configuration loading and validation."""

from pathlib import Path

import pytest

from app.core.errors import ConfigurationError
from app.infrastructure.configuration.settings import load_settings


def test_defaults_and_toml_are_merged(project_root: Path) -> None:
    settings = load_settings(project_root, environ={})
    assert settings.app.name == "TEST PRIME"          # from TOML
    assert settings.logging.level == "DEBUG"           # from TOML
    assert settings.activation.activation_phrase == "ROLL ON"  # default


def test_environment_overrides_toml(project_root: Path) -> None:
    settings = load_settings(
        project_root, environ={"OPTIMUS_LOG_LEVEL": "WARNING", "OPTIMUS_SIMULATION_ENABLED": "false"}
    )
    assert settings.logging.level == "WARNING"
    assert settings.ui.simulation_enabled is False


def test_local_override_file_wins_over_shared_file(project_root: Path) -> None:
    (project_root / "config" / "settings.local.toml").write_text('[app]\nname = "MINE"\n', encoding="utf-8")
    assert load_settings(project_root, environ={}).app.name == "MINE"


def test_relative_data_dir_is_resolved_against_project_root(project_root: Path) -> None:
    settings = load_settings(project_root, environ={"OPTIMUS_DATA_DIR": "custom"})
    assert settings.data_dir == project_root / "custom"
    assert settings.database_file.parent == project_root / "custom"


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ('[logging]\nlevel = "LOUD"\n', "logging.level"),
        ("[activation]\nmax_authentication_attempts = 0\n", "max_authentication_attempts"),
        ('[activation]\nmax_authentication_attempts = "three"\n', "expected int"),
        ("[nonsense]\nx = 1\n", "Unknown section"),
        ('[app]\ntypo_key = "x"\n', "Unknown setting"),
        ("[app\n", "Invalid TOML"),
    ],
)
def test_invalid_configuration_is_rejected(project_root: Path, toml: str, message: str) -> None:
    (project_root / "config" / "settings.toml").write_text(toml, encoding="utf-8")
    with pytest.raises(ConfigurationError, match=message):
        load_settings(project_root, environ={})


def test_bad_env_boolean_is_rejected(project_root: Path) -> None:
    with pytest.raises(ConfigurationError):
        load_settings(project_root, environ={"OPTIMUS_SIMULATION_ENABLED": "maybe"})


def test_real_repository_config_is_valid() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    settings = load_settings(repo_root, environ={})
    assert settings.activation.wake_phrase == "OPTIMUS PRIME"
