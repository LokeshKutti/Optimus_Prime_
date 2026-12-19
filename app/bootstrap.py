"""Composition root: creates and wires every component (dependency injection).

This is the ONLY module that knows which concrete classes are used. Other
modules receive their collaborators through ``__init__`` parameters. To swap
an implementation (e.g. a real voice provider instead of the simulator),
change it here and nowhere else.

This module does not import Qt, so tests can build the full back end headless.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.application.services.audit_service import AuditService
from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.infrastructure.configuration.settings import Settings, load_settings
from app.infrastructure.database.audit_repository import SqliteAuditRepository
from app.infrastructure.database.connection import Database
from app.infrastructure.logging.setup import configure_logging
from app.integrations.simulated_voice import SimulatedVoiceInput

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Container:
    """Holds the wired application components."""

    settings: Settings
    event_bus: EventBus
    state_manager: StateManager
    database: Database
    audit_repository: SqliteAuditRepository
    audit_service: AuditService
    activation_service: ActivationService
    simulator: SimulatedVoiceInput | None

    def start(self) -> None:
        """Start services. Audit starts first so it records the very first transition."""
        self.audit_service.start()
        self.activation_service.start()
        logger.info("%s started in state %s", self.settings.app.name, self.state_manager.state.value)

    def shutdown(self) -> None:
        """Stop services in reverse order. Safe to call more than once."""
        logger.info("Shutting down")
        self.activation_service.shutdown()
        self.audit_service.stop()


def build_container(
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    *,
    configure_logs: bool = True,
) -> Container:
    """Load settings, configure logging, migrate the database and wire services."""
    settings = load_settings(project_root, environ)

    if configure_logs:
        configure_logging(
            level=settings.logging.level,
            log_file=settings.log_file,
            max_bytes=settings.logging.max_bytes,
            backup_count=settings.logging.backup_count,
        )
    logger.info("Project root: %s | data dir: %s", project_root, settings.data_dir)

    database = Database(settings.database_file)
    version = database.migrate()
    logger.info("Database ready at %s (schema v%d)", database.path, version)

    event_bus = EventBus()
    state_manager = StateManager(event_bus)
    audit_repository = SqliteAuditRepository(database)
    policy = ActivationPolicy(
        interface_ready_timeout_seconds=settings.activation.interface_ready_timeout_seconds,
        max_authentication_attempts=settings.activation.max_authentication_attempts,
    )

    return Container(
        settings=settings,
        event_bus=event_bus,
        state_manager=state_manager,
        database=database,
        audit_repository=audit_repository,
        audit_service=AuditService(event_bus, audit_repository),
        activation_service=ActivationService(state_manager, event_bus, policy),
        simulator=SimulatedVoiceInput(event_bus) if settings.ui.simulation_enabled else None,
    )
