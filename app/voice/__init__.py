"""Voice module (Phase 2): microphone capture and wake-word activation.

Pipeline:
    AudioBackend (sounddevice) -> AudioCapture (own thread, reconnects)
        -> queue -> VoiceActivationController (voice-worker thread)
        -> WakeWordEngine (thresholds, cooldown, phrase gating)
        -> WakeWordProvider (openWakeWord)
        -> events on the EventBus (WakePhraseDetected / ActivationPhraseDetected)

This package never changes application state directly and never runs
commands; it only publishes events.
"""
