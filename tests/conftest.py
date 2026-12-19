"""Shared pytest fixtures.

A *fixture* is a function pytest runs before a test to build what the test
needs. A test asks for one simply by naming it as a parameter.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

# Let Qt run without a visible window (also works on CI servers).
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from app.core.event_bus import EventBus  # noqa: E402
from app.core.interfaces.audit import AuditEntry  # noqa: E402
from app.core.state_manager import StateManager  # noqa: E402
from app.domain.events.base import Event  # noqa: E402


@dataclass
class FakeTimer:
    seconds: float
    callback: Callable[[], None]
    cancelled: bool = False

    def cancel(self) -> None:
        self.cancelled = True


@dataclass
class FakeScheduler:
    """Replaces threading.Timer: tests decide when time 'passes'."""

    timers: list[FakeTimer] = field(default_factory=list)

    def __call__(self, seconds: float, callback: Callable[[], None]) -> FakeTimer:
        timer = FakeTimer(seconds, callback)
        self.timers.append(timer)
        return timer

    def fire_latest(self) -> None:
        timer = self.timers[-1]
        if not timer.cancelled:
            timer.callback()


class InMemoryAuditRepository:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

    def recent(self, limit: int = 50) -> list[AuditEntry]:
        return list(reversed(self.entries))[:limit]


@pytest.fixture
def event_bus() -> EventBus:
    return EventBus()


@pytest.fixture
def state_manager(event_bus: EventBus) -> StateManager:
    return StateManager(event_bus)


@pytest.fixture
def recorded_events(event_bus: EventBus) -> list[Event]:
    """Every event published on ``event_bus`` during the test."""
    events: list[Event] = []
    event_bus.subscribe(Event, events.append)
    return events


@pytest.fixture
def fake_scheduler() -> FakeScheduler:
    return FakeScheduler()


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    """An empty, isolated project folder with a minimal config/settings.toml."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.toml").write_text(
        '[app]\nname = "TEST PRIME"\n[logging]\nlevel = "DEBUG"\n', encoding="utf-8"
    )
    copy_command_catalog(tmp_path)
    return tmp_path


REPO_ROOT = Path(__file__).resolve().parents[1]


def copy_command_catalog(project_root: Path) -> None:
    """Tests use the real, shipped config/commands.toml, so its phrases are tested too."""
    (project_root / "config").mkdir(parents=True, exist_ok=True)
    (project_root / "config" / "commands.toml").write_bytes((REPO_ROOT / "config" / "commands.toml").read_bytes())
