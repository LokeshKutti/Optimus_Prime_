"""Tests for the SQLite database and audit repository."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.core.errors import DatabaseError
from app.core.interfaces.audit import AuditEntry
from app.infrastructure.database.audit_repository import SqliteAuditRepository
from app.infrastructure.database.connection import MIGRATIONS, Database


@pytest.fixture
def database(tmp_path: Path) -> Database:
    db = Database(tmp_path / "nested" / "test.db")
    db.migrate()
    return db


def test_migrate_creates_file_and_sets_version(database: Database) -> None:
    assert database.path.exists()
    assert database.schema_version() == len(MIGRATIONS)


def test_migrate_is_idempotent(database: Database) -> None:
    assert database.migrate() == len(MIGRATIONS)


def test_newer_schema_is_rejected(database: Database) -> None:
    with database.connect() as conn:
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 5}")
    with pytest.raises(DatabaseError, match="newer"):
        database.migrate()


def test_failed_unit_of_work_is_rolled_back(database: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        with database.connect() as conn:
            conn.execute("INSERT INTO audit_log (occurred_at, category, action, source) VALUES ('t','c','a','s')")
            conn.execute("INSERT INTO audit_log (occurred_at) VALUES (NULL)")  # violates NOT NULL
    with database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == 0


def test_audit_repository_round_trip(database: Database) -> None:
    repo = SqliteAuditRepository(database)
    first = AuditEntry(datetime(2026, 1, 1, tzinfo=timezone.utc), "state", "StateChanged", "test", "A -> B")
    second = AuditEntry(datetime(2026, 1, 2, tzinfo=timezone.utc), "security", "EmergencyStop", "ui", "stop")
    repo.record(first)
    repo.record(second)
    assert repo.recent() == [second, first]  # newest first
    assert repo.recent(limit=1) == [second]


def test_text_with_sql_characters_is_stored_safely(database: Database) -> None:
    repo = SqliteAuditRepository(database)
    nasty = "'); DROP TABLE audit_log; --"
    repo.record(AuditEntry(datetime.now(timezone.utc), "test", "x", "test", nasty))
    assert repo.recent()[0].details == nasty
