"""Connects microphone + wake-word engine to the application through events.

Responsibilities
----------------
* Decide WHAT to listen for from the current state (``LISTENING_PLAN``):
  STANDBY -> only the wake phrase; INTERFACE_READY -> only the activation
  phrase; every other state -> microphone closed.
* Publish ``WakePhraseDetected`` / ``ActivationPhraseDetected``. The existing
  Phase 1 ``ActivationService`` decides what they mean for the state.
* Report microphone and engine status for the UI and the audit log.
* Let the user switch the microphone off completely.

Threading model
---------------
Event handlers (which may run on ANY thread, including the Qt GUI thread)
only record the desired listening plan and wake the worker. The single
``voice-worker`` thread owns AudioCapture and WakeWordEngine and applies the
plan. So nothing slow ever runs on the UI thread, and the engine is never
used by two threads at once.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

from app.core.event_bus import EventBus
from app.core.state_manager import StateManager
from app.domain.events.system_events import (
    ActivationPhraseDetected,
    ErrorOccurred,
    StateChanged,
    WakePhraseDetected,
)
from app.domain.events.voice_events import (
    ListeningPhrasesChanged,
    MicrophoneStatusChanged,
    VoiceEngineStatusChanged,
    WakeWordScoreUpdated,
)
from app.domain.models.app_state import AppState
from app.domain.models.voice import MicrophoneStatus, PhraseId, phrases_for_state
from app.voice.audio_capture import AudioCapture
from app.voice.wake_word_engine import Detection, WakeWordEngine

logger = logging.getLogger(__name__)

SOURCE = "voice"


class VoiceActivationController:
    """Implements ``MicrophoneControl`` for the UI."""

    def __init__(
        self,
        event_bus: EventBus,
        state_manager: StateManager,
        capture: AudioCapture,
        engine: WakeWordEngine,
        *,
        phrase_labels: dict[PhraseId, str],
        score_interval_seconds: float = 0.25,
        max_consecutive_failures: int = 3,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._bus = event_bus
        self._state = state_manager
        self._capture = capture
        self._engine = engine
        self._labels = phrase_labels
        self._score_interval = score_interval_seconds
        self._max_failures = max_consecutive_failures
        self._clock = clock

        self._lock = threading.Lock()
        self._wanted: frozenset[PhraseId] = frozenset()
        self._mic_enabled = True
        self._failed = False            # engine disabled after repeated inference failures
        self._wake = threading.Event()  # "plan changed, re-check"
        self._stop = threading.Event()
        self._worker: threading.Thread | None = None
        self._unsubscribe: Callable[[], None] | None = None

    # ------------------------------------------------------------ lifecycle

    def start(self) -> None:
        self._unsubscribe = self._bus.subscribe(StateChanged, self._on_state_changed)
        self._set_wanted(self._state.state)
        provider = self._engine.provider
        stand_in = any(provider.is_stand_in(p.value) for p in PhraseId)
        self._bus.publish(
            VoiceEngineStatusChanged(
                source=SOURCE,
                available=True,
                provider=provider.name,
                message="STAND-IN models: not the real phrases" if stand_in else "Custom phrase models loaded",
                wake_label=self._labels[PhraseId.WAKE],
                activation_label=self._labels[PhraseId.ACTIVATION],
                stand_in=stand_in,
            )
        )
        self._stop.clear()
        self._worker = threading.Thread(target=self._run, name="voice-worker", daemon=True)
        self._worker.start()
        logger.info("Voice activation started (provider=%s, stand_in=%s)", provider.name, stand_in)

    def stop(self, timeout: float = 5.0) -> None:
        """Stop listening, release the microphone and model. Safe to call twice."""
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self._stop.set()
        self._wake.set()
        worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout)
            if worker.is_alive():
                logger.error("voice-worker did not stop within %.1f s", timeout)
        self._worker = None
        self._capture.stop(reason="Microphone off (application stopping)")  # in case the worker could not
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
        if event.current in (AppState.STANDBY,):
            with self._lock:
                self._failed = False  # a fresh standby (e.g. after Resume) retries a failed engine
        self._set_wanted(event.current)

    def _set_wanted(self, state: AppState) -> None:
        with self._lock:
            self._wanted = phrases_for_state(state)
        self._wake.set()

    # ------------------------------------------------------- worker thread

    def _run(self) -> None:
        applied: frozenset[PhraseId] | None = None
        failures = 0
        peaks: dict[PhraseId, float] = {}
        last_score_publish = self._clock()
        try:
            while not self._stop.is_set():
                with self._lock:
                    wanted = self._wanted if (self._mic_enabled and not self._failed) else frozenset()

                if wanted != applied:
                    self._apply_plan(wanted)
                    applied = wanted
                    peaks.clear()

                if not wanted:
                    self._wake.wait(0.5)  # idle until the plan changes
                    self._wake.clear()
                    continue

                chunk = self._capture.get_chunk(timeout=0.2)
                if chunk is None:
                    continue
                if self._wake.is_set():  # plan may have changed while we waited
                    self._wake.clear()
                    with self._lock:
                        still_wanted = self._wanted if (self._mic_enabled and not self._failed) else frozenset()
                    if still_wanted != applied:
                        continue  # drop this chunk; it belongs to the old listening context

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
            self._capture.stop(reason="Microphone off (voice stopped)")
            logger.info("voice-worker stopped")

    def _apply_plan(self, wanted: frozenset[PhraseId]) -> None:
        self._engine.set_enabled_phrases(wanted)
        if wanted:
            self._capture.start()
        else:
            with self._lock:
                reason = "disabled by user" if not self._mic_enabled else (
                    "voice engine failed" if self._failed else "not needed in this state")
            self._capture.stop(reason=f"Microphone off ({reason})")
        self._bus.publish(ListeningPhrasesChanged(
            source=SOURCE, phrases=tuple(sorted(wanted, key=lambda p: p.value))))
        logger.info("Listening for: %s", [p.value for p in wanted] or "nothing (microphone closed)")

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
