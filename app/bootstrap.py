"""Composition root: creates and wires every component (dependency injection).

This is the ONLY module that knows which concrete classes are used. Other
modules receive their collaborators through ``__init__`` parameters. To swap
an implementation (e.g. a real voice provider instead of the simulator),
change it here and nowhere else.

This module does not import Qt, so tests can build the full back end headless.

Phase 3 wiring
--------------
    microphone -> AudioCapture -> VoiceActivationController
        WAKE_PHRASE mode  -> WakeWordEngine -> wake / activation events
                             (no trained models: UtteranceSegmenter -> PhraseSpottingService,
                              which also hands the "ROLL ON" recording to verification)
        sentence modes    -> UtteranceSegmenter -> UtteranceRouter
                               -> SpeakerVerificationService  (AUTHENTICATING)
                               -> SpeakerEnrollmentService    (user-started)
                               -> SpeechRecognitionService    (ACTIVE)
    Both models run on ONE BackgroundWorker thread ("voice-inference").

Missing models or audio drivers are NOT fatal: the app starts, shows why a
feature is unavailable, and never treats "unavailable" as "verified".
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from app.application.command_understanding.context import ConversationContext
from app.application.command_understanding.interpreter import CommandInterpreter
from app.application.command_understanding.responses import ResponseGenerator
from app.application.services.activation_service import ActivationPolicy, ActivationService
from app.application.services.audit_service import AuditService
from app.application.services.command_router import CommandRouter
from app.application.services.phrase_spotting_service import PhraseSpottingService
from app.application.services.speaker_enrollment_service import EnrollmentPolicy, SpeakerEnrollmentService
from app.application.services.speaker_verification_service import (
    SpeakerVerificationService,
    VerificationPolicy,
)
from app.application.services.speech_recognition_service import SpeechPolicy, SpeechRecognitionService
from app.application.services.utterance_quality import QualityRequirements
from app.application.services.utterance_router import UtteranceRouter
from app.core.background_worker import BackgroundWorker
from app.core.errors import AudioDeviceError, OptimusError, WakeWordModelError
from app.core.event_bus import EventBus
from app.core.interfaces.data_protection import DataProtector
from app.core.interfaces.speaker_verification import SpeakerVerifierModel
from app.core.interfaces.speech_recognition import SpeechTranscriber
from app.core.interfaces.utterance import UtteranceSink
from app.core.interfaces.wake_word import WakeWordProvider
from app.core.state_manager import StateManager
from app.domain.events.voice_events import VoiceEngineStatusChanged
from app.domain.models.voice import PhraseId
from app.infrastructure.configuration.command_catalog_loader import load_command_catalog
from app.infrastructure.configuration.settings import Settings, load_settings
from app.infrastructure.database.audit_repository import SqliteAuditRepository
from app.infrastructure.database.connection import Database
from app.infrastructure.logging.setup import configure_logging
from app.integrations.simulated_voice import SimulatedVoiceInput
from app.voice.audio_capture import AudioCapture
from app.voice.audio_config import AudioConfig
from app.voice.audio_devices import AudioBackend
from app.voice.speaker_verification.verifier import Embedder, EmbeddingSpeakerVerifier
from app.voice.utterance_segmenter import SegmenterConfig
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
    inference_worker: BackgroundWorker
    speaker_verification: SpeakerVerificationService | None  # None in "simulated" mode
    speaker_enrollment: SpeakerEnrollmentService
    speech_recognition: SpeechRecognitionService
    phrase_spotting: PhraseSpottingService | None
    command_router: CommandRouter | None        # Phase 4: understands commands, executes nothing
    simulator: SimulatedVoiceInput | None
    voice: VoiceActivationController | None
    voice_unavailable_reason: str = ""
    _started: bool = False
    _stopped: bool = False

    @property
    def wake_word_available(self) -> bool:
        return self.voice is not None and self.voice.wake_word_available

    def start(self) -> None:
        """Start services. Audit starts first so it records the very first transition."""
        self.audit_service.start()
        if self.command_router is not None:
            self.command_router.start()         # before speech can arrive
        self.inference_worker.start()
        if self.speaker_verification is not None:
            self.speaker_verification.start()   # loads the speaker model in the background
        self.speaker_enrollment.start()
        self.speech_recognition.start()         # loads the speech model in the background
        self.activation_service.start()         # -> STANDBY
        if self.voice is not None:
            self.voice.start()                  # reads the current state, opens the mic for STANDBY
        else:
            self.event_bus.publish(VoiceEngineStatusChanged(
                source="bootstrap", available=False, provider=self.settings.wake_word.provider,
                message=self.voice_unavailable_reason))
        self._started = True
        logger.info("%s started in state %s", self.settings.app.name, self.state_manager.state.value)

    def shutdown(self) -> None:
        """Stop in reverse order: microphone first, then models. Safe to call more than once."""
        if self._stopped:
            return
        self._stopped = True
        logger.info("Shutting down")
        if self.voice is not None and self._started:
            self.voice.stop()
        self.inference_worker.stop()            # waits for a running model call to finish
        self.activation_service.shutdown()
        if self.command_router is not None:
            self.command_router.stop()          # forgets the conversation
        self.speaker_enrollment.stop()
        self.speech_recognition.stop()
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
    speaker_embedder: Embedder | None = None,
    transcriber: SpeechTranscriber | None = None,
    data_protector: DataProtector | None = None,
) -> Container:
    """Load settings, configure logging, migrate the database and wire services.

    The keyword arguments let tests inject fakes; by default the real
    sounddevice backend, openWakeWord, SpeechBrain, faster-whisper and DPAPI are used.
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
    simulated = settings.speaker_verification.mode == "simulated"
    if simulated:
        logger.warning('speaker_verification.mode = "simulated": DEVELOPMENT ONLY, no real speaker check')
    policy = ActivationPolicy(
        interface_ready_timeout_seconds=settings.activation.interface_ready_timeout_seconds,
        max_authentication_attempts=settings.activation.max_authentication_attempts,
        allow_simulated_verification=simulated,
    )

    worker = BackgroundWorker("voice-inference")
    verification, enrollment, speech, transcriber = _build_speech(
        settings, event_bus, state_manager, worker, speaker_embedder, transcriber, data_protector)
    phrases: PhraseSpottingService | None = None
    if settings.activation.phrase_detection != "wake_word" and transcriber is not None:
        phrases = PhraseSpottingService(
            event_bus, state_manager, transcriber, worker,
            wake_phrase=settings.activation.wake_phrase, activation_phrase=settings.activation.activation_phrase,
            verification=verification, is_ready=lambda: speech.ready)
    router = UtteranceRouter(verification, enrollment, speech, phrases)
    voice, reason = _build_voice(settings, event_bus, state_manager, audio_backend, wake_word_provider, router,
                                 speech_phrases=phrases is not None)
    activation = ActivationService(state_manager, event_bus, policy)

    return Container(
        settings=settings,
        event_bus=event_bus,
        state_manager=state_manager,
        database=database,
        audit_repository=audit_repository,
        audit_service=AuditService(event_bus, audit_repository),
        activation_service=activation,
        inference_worker=worker,
        speaker_verification=verification,
        speaker_enrollment=enrollment,
        speech_recognition=speech,
        phrase_spotting=phrases,
        command_router=_build_commands(settings, event_bus, state_manager, activation),
        simulator=SimulatedVoiceInput(event_bus) if settings.ui.simulation_enabled else None,
        voice=voice,
        voice_unavailable_reason=reason,
    )


def _build_commands(settings: Settings, event_bus: EventBus, state_manager: StateManager,
                    activation: ActivationService) -> CommandRouter | None:
    """Phase 4: the command understanding engine.

    A missing catalog file is not fatal (like missing models): commands are then not
    understood, and transcripts are only shown. A catalog with mistakes stops the app
    at startup with the reason, so a typo is never silently ignored.
    """
    commands = settings.command_understanding
    if not commands.enabled:
        logger.info("Command understanding disabled in settings")
        return None
    path = settings.resolve_path(commands.catalog_file)
    if not path.is_file():
        logger.warning("Command understanding unavailable: %s not found", path)
        return None
    catalog = load_command_catalog(path)
    logger.info("Command catalog: %d phrases, %d applications, %d websites",
                len(catalog.templates), len(catalog.applications), len(catalog.websites))
    return CommandRouter(
        event_bus, state_manager,
        CommandInterpreter(catalog, min_similarity=commands.min_name_similarity,
                           max_chars=commands.max_transcript_chars),
        ConversationContext(commands.context_seconds),
        ResponseGenerator(catalog, wake_phrase=settings.activation.wake_phrase,
                          activation_phrase=settings.activation.activation_phrase),
        speaker_threshold=settings.speaker_verification.threshold,
        allow_unverified=settings.speaker_verification.mode == "simulated",
        stop_listening=activation.sleep,
    )


def _build_speech(
    settings: Settings,
    event_bus: EventBus,
    state_manager: StateManager,
    worker: BackgroundWorker,
    embedder: Embedder | None,
    transcriber: SpeechTranscriber | None,
    protector: DataProtector | None,
) -> tuple[SpeakerVerificationService | None, SpeakerEnrollmentService, SpeechRecognitionService,
           SpeechTranscriber | None]:
    speaker = settings.speaker_verification
    verification: SpeakerVerificationService | None = None
    verifier: SpeakerVerifierModel | None = None
    speaker_reason = 'simulated mode (speaker_verification.mode = "simulated")'

    if speaker.mode == "speechbrain":
        try:
            if embedder is None:
                from app.voice.speaker_verification.ecapa_embedder import SpeechBrainEcapaEmbedder

                embedder = SpeechBrainEcapaEmbedder(settings.resolve_path(speaker.model_dir))
            if protector is None:
                from app.infrastructure.security.dpapi import DpapiProtector

                protector = DpapiProtector()
            from app.voice.speaker_verification.profile_store import SpeakerProfileStore

            verifier = EmbeddingSpeakerVerifier(
                embedder, SpeakerProfileStore(settings.voice_profile_file, protector),
                threshold=speaker.threshold, min_enrollment_consistency=speaker.min_enrollment_consistency,
                min_short_consistency=speaker.min_short_enrollment_consistency)
            speaker_reason = ""
        except OptimusError as exc:
            logger.warning("Speaker verification unavailable: %s", exc)
            speaker_reason = str(exc)
        verification = SpeakerVerificationService(
            event_bus, state_manager, verifier, worker,
            VerificationPolicy(
                sample_timeout_seconds=speaker.sample_timeout_seconds,
                quality=QualityRequirements(min_speech_seconds=speaker.min_sample_seconds),
            ),
            unavailable_reason=speaker_reason,
        )

    enrollment = SpeakerEnrollmentService(
        event_bus, state_manager, verifier, worker, EnrollmentPolicy(),
        is_ready=(lambda: verification.ready) if verification is not None else (lambda: False),
        unavailable_reason=(lambda: verification.unavailable_reason) if verification is not None
        else (lambda: speaker_reason),
    )

    stt = settings.speech_recognition
    stt_reason = ""
    if not stt.enabled:
        transcriber, stt_reason = None, "disabled in configuration (speech_recognition.enabled = false)"
    elif transcriber is None:
        try:
            from app.voice.speech_recognition.faster_whisper_transcriber import FasterWhisperTranscriber

            transcriber = FasterWhisperTranscriber(
                settings.whisper_model_dir, language=stt.language, compute_type=stt.compute_type,
                beam_size=stt.beam_size, cpu_threads=stt.cpu_threads)
        except OptimusError as exc:
            logger.warning("Speech recognition unavailable: %s", exc)
            stt_reason = str(exc)

    # Fail safe: with real verification, every sentence must pass the speaker
    # check (an unavailable verifier rejects them all). Only simulated mode skips it.
    verify_each = speaker.verify_each_utterance and verification is not None
    if verification is None and speaker.verify_each_utterance:
        logger.warning("Simulated mode: sentences are transcribed WITHOUT a speaker check")
    speech = SpeechRecognitionService(
        event_bus, state_manager, transcriber, worker,
        SpeechPolicy(verify_each_utterance=verify_each, timeout_seconds=stt.timeout_seconds,
                     duplicate_window_seconds=stt.duplicate_window_seconds, vocabulary=stt.vocabulary),
        speaker_check=verification.check if verify_each and verification is not None else None,
        unavailable_reason=stt_reason,
    )
    return verification, enrollment, speech, transcriber


def _build_voice(
    settings: Settings,
    event_bus: EventBus,
    state_manager: StateManager,
    audio_backend: AudioBackend | None,
    provider: WakeWordProvider | None,
    sink: UtteranceSink | None,
    *,
    speech_phrases: bool = False,
) -> tuple[VoiceActivationController | None, str]:
    """Wire the microphone pipeline, or explain why it is unavailable.

    Without wake-word models the phrases are heard by speech recognition (if
    enabled); otherwise they come from the SIMULATION panel. The microphone is
    still used for verification, enrollment and speech-to-text. Without an audio backend there is no voice at all.
    Inconsistent configuration IS fatal (ConfigurationError propagates).
    """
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
        if audio_backend is None:
            from app.voice.sounddevice_backend import SounddeviceBackend

            audio_backend = SounddeviceBackend()
    except AudioDeviceError as exc:
        logger.warning("Voice unavailable: %s", exc)
        return None, str(exc)

    wake = settings.wake_word
    engine: WakeWordEngine | None = None
    wake_reason = ""
    if settings.activation.phrase_detection == "speech":
        wake_reason = 'phrases are heard by speech recognition (activation.phrase_detection = "speech")'
    elif wake.provider == "none" and provider is None:
        wake_reason = 'Wake-word detection disabled in configuration (wake_word.provider = "none")'
    else:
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
        except WakeWordModelError as exc:
            logger.warning("Wake-word detection unavailable: %s", exc)
            wake_reason = str(exc)
        else:
            audio_config.check_compatible(
                provider_name=provider.name, sample_rate=provider.sample_rate,
                frame_samples=provider.frame_samples)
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
                 if engine is not None and provider is not None and provider.is_stand_in(phrase.value)
                 else spoken[phrase])
        for phrase in PhraseId
    }
    segmenter = SegmenterConfig(
        sample_rate=audio_config.sample_rate,
        frame_samples=audio_config.chunk_samples,
        min_speech_dbfs=audio.min_speech_dbfs,
        speech_above_noise_db=audio.speech_above_noise_db,
        end_silence_seconds=audio.end_silence_seconds,
        max_utterance_seconds=audio.max_utterance_seconds,
    )
    controller = VoiceActivationController(
        event_bus, state_manager, capture, engine, phrase_labels=labels,
        segmenter_config=segmenter, on_utterance=sink, wake_unavailable_reason=wake_reason,
        speech_phrase_detection=speech_phrases)
    return controller, ""
