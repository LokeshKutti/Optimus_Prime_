"""SQLite implementation of the ``AuditRepository`` contract."""

from __future__ import annotations

import sqlite3
from datetime import datetime

from app.core.errors import DatabaseError
from app.core.interfaces.audit import AuditEntry
from app.infrastructure.database.connection import Database


class SqliteAuditRepository:
    """Stores audit entries in the ``audit_log`` table.

    It satisfies ``AuditRepository`` structurally (same method names and
    signatures); Protocols do not require inheritance.
    """

    def __init__(self, database: Database) -> None:
        self._db = database

    def record(self, entry: AuditEntry) -> None:
        try:
            with self._db.connect() as conn:
                # "?" placeholders: values are never pasted into SQL text (prevents SQL injection).
                conn.execute(
                    "INSERT INTO audit_log (occurred_at, category, action, source, details) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (entry.occurred_at.isoformat(), entry.category, entry.action, entry.source, entry.details),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not write audit entry: {exc}") from exc

    def recent(self, limit: int = 50) -> list[AuditEntry]:
        try:
            with self._db.connect() as conn:
                rows = conn.execute(
                    "SELECT occurred_at, category, action, source, details "
                    "FROM audit_log ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Could not read audit log: {exc}") from exc
        return [
            AuditEntry(
                occurred_at=datetime.fromisoformat(row["occurred_at"]),
                category=row["category"],
                action=row["action"],
                source=row["source"],
                details=row["details"],
            )
            for row in rows
        ]
