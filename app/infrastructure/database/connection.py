"""SQLite connection management and schema migrations.

Design
------
* One short-lived connection per unit of work (``with db.connect() as conn``).
  SQLite connections should not be shared across threads, and this pattern
  avoids that problem entirely.
* Migrations are an ordered list of SQL scripts. SQLite's built-in
  ``PRAGMA user_version`` stores how many have been applied. To change the
  schema, APPEND a new script; never edit an old one.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.core.errors import DatabaseError

logger = logging.getLogger(__name__)

# Index 0 -> schema version 1, index 1 -> version 2, ...
MIGRATIONS: list[str] = [
    # v1: audit trail of important actions (never raw audio or video).
    """
    CREATE TABLE audit_log (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        occurred_at TEXT    NOT NULL,
        category    TEXT    NOT NULL,
        action      TEXT    NOT NULL,
        source      TEXT    NOT NULL,
        details     TEXT    NOT NULL DEFAULT ''
    );
    CREATE INDEX idx_audit_log_occurred_at ON audit_log (occurred_at);
    """,
]


class Database:
    """Owns the database file location and applies migrations."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection that commits on success and rolls back on error."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._path, timeout=5.0)
        except (OSError, sqlite3.Error) as exc:
            raise DatabaseError(f"Cannot open database at {self._path}: {exc}") from exc
        conn.row_factory = sqlite3.Row  # rows behave like dicts: row["action"]
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def schema_version(self) -> int:
        with self.connect() as conn:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])

    def migrate(self) -> int:
        """Apply pending migrations. Returns the resulting schema version."""
        try:
            with self.connect() as conn:
                current = int(conn.execute("PRAGMA user_version").fetchone()[0])
                if current > len(MIGRATIONS):
                    raise DatabaseError(
                        f"Database schema v{current} is newer than this app supports (v{len(MIGRATIONS)})"
                    )
                for version in range(current, len(MIGRATIONS)):
                    logger.info("Applying database migration v%d", version + 1)
                    conn.executescript(MIGRATIONS[version])
                    # PRAGMA cannot use "?" parameters; the value is an int we control.
                    conn.execute(f"PRAGMA user_version = {version + 1}")
                return len(MIGRATIONS)
        except sqlite3.Error as exc:
            raise DatabaseError(f"Database migration failed: {exc}") from exc
