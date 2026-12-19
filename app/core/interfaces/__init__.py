"""Contracts (``typing.Protocol``) that infrastructure and future modules implement."""

from app.core.interfaces.audit import AuditEntry, AuditRepository
from app.core.interfaces.wake_word import WakeWordDetection, WakeWordProvider

__all__ = ["AuditEntry", "AuditRepository", "WakeWordDetection", "WakeWordProvider"]
