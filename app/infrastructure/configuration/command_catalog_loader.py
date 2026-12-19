"""Read ``config/commands.toml`` and build the command catalog (Phase 4)."""

from __future__ import annotations

import tomllib
from pathlib import Path

from app.application.command_understanding.catalog import CatalogError, CommandCatalog
from app.application.command_understanding.catalog_builder import build_catalog
from app.core.errors import ConfigurationError


def load_command_catalog(path: Path) -> CommandCatalog:
    """Load and check the catalog. Any mistake stops the app with the file name and the reason."""
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except FileNotFoundError:
        raise ConfigurationError(f"Command catalog not found: {path}") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(f"{path.name} is not valid TOML: {exc}") from None
    try:
        return build_catalog(data)
    except CatalogError as exc:
        raise ConfigurationError(f"{path.name}: {exc}") from None
