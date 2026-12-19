"""Write user choices (from Voice Settings) to config/settings.local.toml.

That file is git-ignored and already part of the load order, so the
committed defaults in settings.toml are never modified. Only simple values
(str, int, float, bool) are supported, which is all the UI ever writes.
Changes take effect at the next start.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path

from app.core.errors import ConfigurationError

Value = str | int | float | bool

_HEADER = ("# Local overrides (git-ignored). Written by OPTIMUS PRIME Voice Settings;\n"
           "# you may also edit it by hand. Comments in this file are not preserved.\n")


def _format(value: Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def save_local_settings(project_root: Path, section: str, values: Mapping[str, Value]) -> Path:
    path = project_root / "config" / "settings.local.toml"
    data: dict[str, dict[str, Value]] = {}
    if path.is_file():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigurationError(f"Cannot update {path}: invalid TOML ({exc})") from exc
    data.setdefault(section, {}).update(values)
    lines = [_HEADER]
    for name, table in data.items():
        if not isinstance(table, dict):
            raise ConfigurationError(f"Cannot update {path}: [{name}] is not a table")
        lines.append(f"\n[{name}]\n")
        lines.extend(f"{key} = {_format(value)}\n" for key, value in table.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(lines), encoding="utf-8")
    return path
