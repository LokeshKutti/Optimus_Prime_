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
from app.application.services.speaker_verification_service import (
    BypassSpeakerVerifier,
    SpeakerVerificationService,
)
from app.core.errors import AudioDeviceError, WakeWordModelError
from app.core.event_bus import EventBus
from app.core.interfaces.wake_word import WakeWordProvider
from app.core.state_manager import StateManager
from app.domain.events.voice_events import VoiceEngineStatusChanged
from app.domain.models.voice import PhraseId
from app.infrastructure.configuration.settings import Settings, load_settings
from app.infrastructure.database.audit_repository import SqliteAuditRepository
from app.infrastructure.database.connection import Database
from app.infrastructure.logging.setup import configure_logging
from app.integrations.simulated_voice import SimulatedVoiceInput
from app.voice.audio_capture import AudioCapture
from app.voice.audio_config import AudioConfig
from app.voice.audio_devices import AudioBackend
from app.voice.voice_activation import VoiceActivationController, microphone_status_publisher
from app.voice.wake_word_engine import WakeWordEngine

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
    speaker_verification: SpeakerVerificationService | None
    simulator: SimulatedVoiceInput | None
    voice: VoiceActivationController | None
    voice_unavailable_reason: str = ""
    _started: bool = False
    _stopped: bool = False

    def start(self) -> None:
        """Start services. Audit starts first so it records the very first transition."""
        self.audit_service.start()
        if self.speaker_verification is not None:
            self.speaker_verification.start()
        self.activation_service.start()  # -> STANDBY
        if self.voice is not None:
            self.voice.start()           # reads the current state, opens the mic for STANDBY
        else:
            self.event_bus.publish(VoiceEngineStatusChanged(
                source="bootstrap", available=False, provider=self.settings.wake_word.provider,
                message=self.voice_unavailable_reason))
        self._started = True
        logger.info("%s started in state %s", self.settings.app.name, self.state_manager.state.value)

    def shutdown(self) -> None:
        """Stop services in reverse order (microphone first). Safe to call more than once."""
        if self._stopped:
            return
        self._stopped = True
        logger.info("Shutting down")
        if self.voice is not None and self._started:
            self.voice.stop()
        self.activation_service.shutdown()
        if self.speaker_verification is not None:
            self.speaker_verification.stop()
        self.audit_service.stop()


def build_container(
    project_root: Path = PROJECT_ROOT,
    environ: Mapping[str, str] | None = None,
    *,
    configure_logs: bool = True,
    audio_backend: AudioBackend | None = None,
    wake_word_provider: WakeWordProvider | None = None,
) -> Container:
    """Load settings, configure logging, migrate the database and wire services.

    ``audio_backend`` and ``wake_word_provider`` let tests inject fakes; by
    default the real sounddevice backend and openWakeWord are used.
    """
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
    verification = (
        SpeakerVerificationService(event_bus, BypassSpeakerVerifier())
        if settings.speaker_verification.mode == "bypass"
        else None  # "simulated": the SIMULATION panel publishes the result
    )
    voice, reason = _build_voice(settings, event_bus, state_manager, audio_backend, wake_word_provider)

    return Container(
        settings=settings,
        event_bus=event_bus,
        state_manager=state_manager,
        database=database,
        audit_repository=audit_repository,
        audit_service=AuditService(event_bus, audit_repository),
        activation_service=ActivationService(state_manager, event_bus, policy),
        speaker_verification=verification,
        simulator=SimulatedVoiceInput(event_bus) if settings.ui.simulation_enabled else None,
        voice=voice,
        voice_unavailable_reason=reason,
    )


def _build_voice(
    settings: Settings,
    event_bus: EventBus,
    state_manager: StateManager,
    audio_backend: AudioBackend | None,
    provider: WakeWordProvider | None,
) -> tuple[VoiceActivationController | None, str]:
    """Wire the voice pipeline, or explain why it is unavailable.

    Missing models or audio drivers are NOT fatal: the app runs without voice
    (SIMULATION panel still works). Inconsistent configuration IS fatal
    (ConfigurationError propagates) because it needs fixing, not ignoring.
    """
    wake = settings.wake_word
    if wake.provider == "none" and provider is None:
        return None, 'Voice activation disabled in configuration (wake_word.provider = "none")'

    audio = settings.audio
    audio_config = AudioConfig(
        sample_rate=audio.sample_rate,
        chunk_ms=audio.chunk_ms,
        device=audio.device,
        queue_max_chunks=audio.queue_max_chunks,
        reconnect_interval_seconds=audio.reconnect_interval_seconds,
        silence_warning_seconds=audio.silence_warning_seconds,
    )
    try:
        if provider is None:
            from app.voice.providers.openwakeword_provider import OpenWakeWordProvider

            provider = OpenWakeWordProvider(
                {
                    PhraseId.WAKE: settings.resolve_path(wake.wake_model),
                    PhraseId.ACTIVATION: settings.resolve_path(wake.activation_model),
                },
                settings.resolve_path(wake.feature_models_dir),
            )
        if audio_backend is None:
            from app.voice.sounddevice_backend import SounddeviceBackend

            audio_backend = SounddeviceBackend()
    except (WakeWordModelError, AudioDeviceError) as exc:
        logger.warning("Voice activation unavailable: %s", exc)
        return None, str(exc)

    audio_config.check_compatible(
        provider_name=provider.name, sample_rate=provider.sample_rate, frame_samples=provider.frame_samples
    )
    engine = WakeWordEngine(
        provider,
        {PhraseId.WAKE: wake.wake_threshold, PhraseId.ACTIVATION: wake.activation_threshold},
        patience_frames=wake.patience_frames,
        cooldown_seconds=wake.cooldown_seconds,
    )
    capture = AudioCapture(audio_backend, audio_config, microphone_status_publisher(event_bus))
    spoken = {PhraseId.WAKE: settings.activation.wake_phrase,
              PhraseId.ACTIVATION: settings.activation.activation_phrase}
    labels = {
        phrase: (f"{provider.model_label(phrase.value)} (stand-in for {spoken[phrase]})"
                 if provider.is_stand_in(phrase.value) else spoken[phrase])
        for phrase in PhraseId
    }
    return VoiceActivationController(event_bus, state_manager, capture, engine, phrase_labels=labels), ""
