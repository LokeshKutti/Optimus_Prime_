"""Connects the microphone to the application through events (Phases 2 and 3).

Responsibilities
----------------
* Decide WHAT the microphone is used for, from the current state
  (``mode_for_state``) plus an explicit enrollment request:

      STANDBY / INTERFACE_READY -> WAKE_PHRASE  (wake-word engine, Phase 2; or, without
                                                 trained models, recordings for the
                                                 speech-based phrase spotter)
      AUTHENTICATING            -> VERIFICATION (one sentence -> speaker check)
      ACTIVE                    -> DICTATION    (sentences -> speech-to-text)
      user pressed "Enroll"     -> ENROLLMENT   (sentences -> voice profile)
      every other state         -> OFF          (microphone closed)

* WAKE_PHRASE: publish ``WakePhraseDetected`` / ``ActivationPhraseDetected``.
  The Phase 1 ``ActivationService`` decides what they mean for the state.
* Sentence modes: cut the stream into ``Utterance`` objects with the
  ``UtteranceSegmenter`` and hand them, in memory, to the ``UtteranceSink``
  (the application layer). This module never verifies or transcribes itself.
* Report microphone, engine and listening status for the UI and audit log.
* Let the user switch the microphone off completely.

Threading model
---------------
Event handlers (which may run on ANY thread, including the Qt GUI thread)
only record what is wanted and wake the worker. The single ``voice-worker``
thread owns AudioCapture, WakeWordEngine and the segmenter and applies the
plan. Heavy model work happens on a different thread (``voice-inference``,
see app/core/background_worker.py), so capture never stalls.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from app.core.event_bus import EventBus
from app.core.interfaces.utterance import UtteranceSink
from app.core.state_manager import StateManager
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    ErrorOccurred,
    StateChanged,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningModeChanged,
    MicrophoneStatusChanged,
    SpeakerEnrollmentCompleted,
    SpeakerEnrollmentStarted,
    SpeechActivityChanged,
    VoiceEngineStatusChanged,
    WakeWordScoreUpdated,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import (
    ListeningMode,
    MicrophoneStatus,
    PhraseId,
    mode_for_state,
    phrases_for_state,
)
from app.voice.audio_capture import AudioCapture
from app.voice.utterance_segmenter import SegmenterConfig, UtteranceSegmenter
from app.voice.wake_word_engine import Detection, WakeWordEngine

logger = logging.getLogger(__name__)

SOURCE = "voice"

_SENTENCE_MODES = frozenset({ListeningMode.VERIFICATION, ListeningMode.DICTATION, ListeningMode.ENROLLMENT})

# (mode, wake phrases scored in that mode)
Plan = tuple[ListeningMode, frozenset[PhraseId]]
_OFF: Plan = (ListeningMode.OFF, frozenset())


class VoiceActivationController:
    """Implements ``MicrophoneControl`` for the UI."""

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        capture: AudioCapture,
        engine: WakeWordEngine | None,
        *,
        phrase_labels: dict[PhraseId, str],
        segmenter_config: SegmenterConfig | None = None,
        on_utterance: UtteranceSink | None = None,
        wake_unavailable_reason: str = "",
        speech_phrase_detection: bool = False,
        score_interval_seconds: float = 0.25,
        max_consecutive_failures: int = 3,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._state = state_manager
        self._capture = capture
        self._engine = engine
        self._labels = phrase_labels
        self._on_utterance = on_utterance
        self._wake_unavailable_reason = wake_unavailable_reason
        # Without a wake-word engine, WAKE_PHRASE recordings go to the phrase spotter.
        self._speech_phrases = engine is None and speech_phrase_detection and on_utterance is not None
        self._score_interval = score_interval_seconds
        self._max_failures = max_consecutive_failures
        self._clock = clock
        self._segmenter = UtteranceSegmenter(segmenter_config or SegmenterConfig(),
                                             on_activity=self._on_speech_activity)

        self._lock = threading.Lock()
        self._current_state: AppState = state_manager.state
        self._mic_enabled = True
        self._enrolling = False
        self._failed = False            # wake engine disabled after repeated inference failures
        self._applied_mode = ListeningMode.OFF
        self._wake = threading.Event()  # "plan changed, re-check"
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._unsubscribers: list[Callable[[], None]] = []

    @property
    def wake_word_available(self) -> bool:
        """True when the wake / activation phrases can be HEARD (engine or speech recognition)."""
        return self._engine is not None or self._speech_phrases

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._unsubscribers = [
            self._bus.subscribe(StateChanged, self._on_state_changed),
            self._bus.subscribe(SpeakerEnrollmentStarted, self._on_enrollment_started),
            self._bus.subscribe(SpeakerEnrollmentCompleted, self._on_enrollment_completed),
        ]
        with self._lock:
            self._current_state = self._state.state
        self._publish_engine_status()
        self._stop.clear()
        self._wake.set()
        self._worker = threading.Thread(target=self._run, name="voice-worker", daemon=True)
        self._worker.start()
        logger.info("Voice started (phrases detected by %s)",
                    "the wake-word engine" if self._engine is not None
                    else "speech recognition" if self._speech_phrases else "nothing: use the SIMULATION panel")

    def stop(self, timeout: float = 5.0) -> None:
        """Stop listening, release the microphone and model. Safe to call twice."""
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        self._stop.set()
        self._wake.set()
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout)
            if worker.is_alive():
                logger.error("voice-worker did not stop within %.1f s", timeout)
        self._worker = None
        self._capture.stop(reason="Microphone off (application stopping)")  # in case the worker could not
        if self._engine is not None:
            self._engine.close()

    # ----------------------------------------------------- MicrophoneControl

    @property
    def microphone_enabled(self) -> bool:
        with self._lock:
            return self._mic_enabled

    def set_microphone_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._mic_enabled = enabled
        logger.info("Microphone %s by user", "enabled" if enabled else "disabled")
        self._wake.set()

    # ------------------------------------------------------- event handlers

    def _on_state_changed(self, event: StateChanged) -> None:
        with self._lock:
            self._current_state = event.current
            if event.current is AppState.STANDBY:
                self._failed = False  # a fresh standby (e.g. after Resume) retries a failed engine
        self._wake.set()

    def _on_enrollment_started(self, event: SpeakerEnrollmentStarted) -> None:
        with self._lock:
            self._enrolling = True
        self._wake.set()

    def _on_enrollment_completed(self, event: SpeakerEnrollmentCompleted) -> None:
        with self._lock:
            self._enrolling = False
        self._wake.set()

    def _on_speech_activity(self, speaking: bool) -> None:
        self._bus.publish(SpeechActivityChanged(source=SOURCE, mode=self._applied_mode, speaking=speaking))

    # ------------------------------------------------------- planning

    def _desired_plan(self) -> Plan:
        with self._lock:
            if not self._mic_enabled:
                return _OFF
            if self._enrolling:
                return (ListeningMode.ENROLLMENT, frozenset()) if self._on_utterance else _OFF
            state = self._current_state
            failed = self._failed
        mode = mode_for_state(state)
        if mode is ListeningMode.WAKE_PHRASE:
            if self._speech_phrases:
                # One unchanged plan for STANDBY and INTERFACE_READY: switching plans resets the
                # segmenter, which would cut off "ROLL ON" said right after "OPTIMUS PRIME".
                # (Which phrase counts in which state is decided by the ActivationService.)
                return mode, frozenset(PhraseId)
            if self._engine is None or failed:
                return _OFF
            return mode, phrases_for_state(state)
        if mode in _SENTENCE_MODES and self._on_utterance is None:
            return _OFF
        return mode, frozenset()

    def _off_reason(self) -> str:
        with self._lock:
            if not self._mic_enabled:
                return "disabled by user"
            if self._failed:
                return "voice engine failed"
            state = self._current_state
        if mode_for_state(state) is ListeningMode.WAKE_PHRASE and self._engine is None and not self._speech_phrases:
            return "wake-word models not installed"
        return "not needed in this state"

    # ------------------------------------------------------- worker thread

    def _run(self) -> None:
        applied: Plan | None = None
        failures = 0
        peaks: dict[PhraseId, float] = {}
        last_score_publish = self._clock()
        try:
            while not self._stop.is_set():
                wanted = self._desired_plan()
                if wanted != applied:
                    self._apply_plan(wanted)
                    applied = wanted
                    peaks.clear()
                mode, _ = applied

                if mode is ListeningMode.OFF:
                    self._wake.wait(0.5)  # idle until the plan changes
                    self._wake.clear()
                    continue

                chunk = self._capture.get_chunk(timeout=0.2)
                if chunk is None:
                    continue
                if self._wake.is_set():  # plan may have changed while we waited
                    self._wake.clear()
                    if self._desired_plan() != applied:
                        continue  # drop this chunk; it belongs to the old listening context

                if mode in _SENTENCE_MODES or self._engine is None:  # no engine: speech phrase spotting
                    self._process_sentence_chunk(mode, chunk.samples)
                    continue

                assert self._engine is not None
                try:
                    result = self._engine.process(chunk.samples)
                    failures = 0
                except Exception as exc:  # noqa: BLE001 - model errors must not kill the thread
                    failures += 1
                    logger.exception("Wake-word inference failed (%d in a row)", failures)
                    if failures >= self._max_failures:
                        self._disable_after_failures(exc)
                    continue

                for phrase_id, score in result.scores.items():
                    peaks[phrase_id] = max(peaks.get(phrase_id, 0.0), score)
                now = self._clock()
                if now - last_score_publish >= self._score_interval:
                    for phrase_id, peak in peaks.items():
                        self._bus.publish(WakeWordScoreUpdated(
                            source=SOURCE, phrase_id=phrase_id, score=peak,
                            threshold=self._engine.threshold(phrase_id)))
                    peaks.clear()
                    last_score_publish = now

                for detection in result.detections:
                    self._publish_detection(detection)
        except Exception as exc:  # noqa: BLE001
            logger.exception("voice-worker crashed")
            self._bus.publish(ErrorOccurred(source=SOURCE, message=f"Voice module crashed: {exc}",
                                            recoverable=False))
        finally:
            self._segmenter.reset()
            self._capture.stop(reason="Microphone off (voice stopped)")
            logger.info("voice-worker stopped")

    def _process_sentence_chunk(self, mode: ListeningMode, samples: object) -> None:
        utterance = self._segmenter.process(samples)  # type: ignore[arg-type]
        if utterance is None or self._on_utterance is None:
            return
        logger.debug("Captured %.1f s sentence in %s mode (level %.0f dBFS, SNR %.0f dB)",
                     utterance.duration_seconds, mode.value, utterance.level_dbfs, utterance.snr_db)
        try:
            self._on_utterance(mode, utterance)
        except Exception:  # noqa: BLE001 - a failing consumer must not stop the microphone
            logger.exception("Utterance consumer failed")

    def _apply_plan(self, plan: Plan) -> None:
        mode, phrases = plan
        self._segmenter.reset()
        self._applied_mode = mode
        if self._engine is not None:
            self._engine.set_enabled_phrases(phrases)
        if mode is ListeningMode.OFF:
            self._capture.stop(reason=f"Microphone off ({self._off_reason()})")
        else:
            self._capture.start()
        self._bus.publish(ListeningModeChanged(
            source=SOURCE, mode=mode, phrases=tuple(sorted(phrases, key=lambda p: p.value))))
        logger.info("Listening mode: %s%s", mode.value,
                    f" {[p.value for p in phrases]}" if phrases else "")

    def _publish_engine_status(self) -> None:
        if self._engine is None and self._speech_phrases:
            self._bus.publish(VoiceEngineStatusChanged(
                source=SOURCE, available=True, provider="speech",
                message="phrases heard by speech recognition",
                wake_label=self._labels[PhraseId.WAKE], activation_label=self._labels[PhraseId.ACTIVATION]))
            return
        if self._engine is None:
            self._bus.publish(VoiceEngineStatusChanged(
                source=SOURCE, available=False, provider="none",
                message=self._wake_unavailable_reason or "wake-word engine unavailable"))
            return
        provider = self._engine.provider
        stand_in = any(provider.is_stand_in(p.value) for p in PhraseId)
        self._bus.publish(VoiceEngineStatusChanged(
            source=SOURCE,
            available=True,
            provider=provider.name,
            message="STAND-IN models: not the real phrases" if stand_in else "Custom phrase models loaded",
            wake_label=self._labels[PhraseId.WAKE],
            activation_label=self._labels[PhraseId.ACTIVATION],
            stand_in=stand_in,
        ))

    def _publish_detection(self, detection: Detection) -> None:
        if detection.phrase_id is PhraseId.WAKE:
            self._bus.publish(WakePhraseDetected(source=SOURCE, confidence=detection.score))
        else:
            self._bus.publish(ActivationPhraseDetected(source=SOURCE, confidence=detection.score))

    def _disable_after_failures(self, exc: Exception) -> None:
        with self._lock:
            self._failed = True
        self._wake.set()
        self._bus.publish(ErrorOccurred(
            source=SOURCE,
            message=f"Wake-word engine failed {self._max_failures} times and was stopped: {exc}",
            details="Press Resume to retry.",
            recoverable=False,
        ))


def microphone_status_publisher(event_bus: EventBus) -> Callable[[MicrophoneStatus, str, str], None]:
    """Build the AudioCapture status callback: it turns status changes into events."""

    def publish(status: MicrophoneStatus, device_name: str, message: str) -> None:
        event_bus.publish(MicrophoneStatusChanged(
            source=SOURCE, status=status, device_name=device_name, message=message))

    return publish
