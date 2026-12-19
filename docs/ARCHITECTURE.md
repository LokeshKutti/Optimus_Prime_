# Architecture

## 1. Goals

1. **Modular.** Voice, camera, gestures and browser control are independent modules.
2. **Testable without hardware.** All logic can be exercised with fakes.
3. **Secure by construction.** Nothing executes unless the state machine allows it,
   and every action passes through one controlled path.
4. **Replaceable technology.** Engines (wake word, STT, TTS) sit behind interfaces.

## 2. Layers

```
┌──────────────────────────────────────────────────────────────┐
│ Presentation      app/ui/                                    │  PySide6 windows & widgets
├──────────────────────────────────────────────────────────────┤
│ Application       app/application/                           │  use cases: ActivationService,
│                                                              │  AuditService
├──────────────────────────────────────────────────────────────┤
│ Core              app/core/                                  │  EventBus, StateManager, errors,
│                                                              │  interfaces (Protocols)
├──────────────────────────────────────────────────────────────┤
│ Domain            app/domain/                                │  AppState + transition rules,
│                                                              │  event dataclasses (pure Python)
└──────────────────────────────────────────────────────────────┘
  Infrastructure   app/infrastructure/   SQLite, logging, configuration loading
  Voice            app/voice/            microphone capture, wake-word engine (Phase 2),
                                         sentence detection, speaker + speech models (Phase 3)
  Integrations     app/integrations/     input/output adapters (simulated voice)
  Composition root app/bootstrap.py      builds and wires everything
```

### Dependency direction (the most important rule)

```
ui ──▶ application ──▶ core ──▶ domain
infrastructure ──▶ core, domain        (implements core interfaces)
voice          ──▶ core, domain        (implements WakeWordProvider/MicrophoneControl/SpeakerVerifier/
                                         SpeechTranscriber, publishes events, hands sentences to UtteranceSink)
integrations   ──▶ core, domain        (publishes events)
bootstrap      ──▶ everything          (the only place that knows concrete classes)
```

* `domain` imports **nothing** from the app.
* `application` never imports `ui` or `infrastructure`. For example, it defines its own
  `ActivationPolicy` instead of importing `Settings`.
* `ui` never runs OS commands and never changes state directly; it calls services.

Why? Inner layers change least and are easiest to test. When dependencies point
inward, replacing the UI or database never forces changes to the business rules.

## 3. Component communication

There are two mechanisms, each used for a different purpose:

| Mechanism | Used for | Example |
|---|---|---|
| **Direct method call** (injected dependency) | *Commands*: "please do X" | UI calls `activation.resume()` |
| **Event bus** (publish/subscribe) | *Notifications*: "X happened" | voice publishes `WakePhraseDetected` |

### Event bus

`app/core/event_bus.py`: synchronous, thread-safe pub/sub.

* Subscribe by event *class*. Subscribing to a parent class (e.g. `Event`) receives all
  subclasses, which is how the audit service and UI log see everything.
* Handlers run on the publisher's thread. A failing handler is logged with a full
  traceback, and the other handlers still run.
* **Ordering guarantee (Phase 2):** an event published *from inside a handler* is queued
  and delivered after the current event has reached every subscriber. So every
  subscriber sees events in publish order. This matters because one detection triggers a
  chain: `ActivationPhraseDetected` → AUTHENTICATING → verification → ACTIVE.

### Threads and the UI

Background threads (Phase 2: `audio-capture` reads the microphone, `voice-worker` runs
inference; later: camera) never touch Qt widgets, which may only be touched from the GUI thread. `app/ui/qt_event_bridge.py` subscribes to the bus and
re-emits each event as a Qt **signal**. Qt queues signals that cross threads, so UI
slots always run on the GUI thread.

```
[mic thread] bus.publish(e) ─▶ QtEventBridge.emit(e) ══queued══▶ [GUI thread] MainWindow._on_event(e)
```

## 4. Application state management

`AppState` and `ALLOWED_TRANSITIONS` live in `app/domain/models/app_state.py`.
`StateManager` (`app/core/state_manager.py`) is the **only** object that changes state.
It validates each transition under a lock, rejects illegal ones with
`InvalidStateTransitionError`, and publishes `StateChanged`.

```
                ┌────────────── timeout / cancel ─────────────┐
                ▼                                             │
INITIALIZING ─▶ STANDBY ──"OPTIMUS PRIME!"──▶ INTERFACE_READY ┘
                  ▲  ▲                          │      ▲
                  │  │ max failures       "ROLL ON!"   │ rejected (attempts left)
                  │  └───────────────┐          ▼      │
                  │                  └──── AUTHENTICATING
                  │ sleep                       │ verified
                  │                             ▼
                  └──────────────────────── ACTIVE ◀──▶ EXECUTING

  any of STANDBY..EXECUTING, ERROR ──emergency stop──▶ SUSPENDED ──resume──▶ STANDBY
  any non-terminal state ──▶ ERROR (recover ▶ STANDBY)
  any non-terminal state ──▶ SHUTDOWN (terminal)
```

| From | Allowed targets |
|---|---|
| INITIALIZING | STANDBY, ERROR, SHUTDOWN |
| STANDBY | INTERFACE_READY, SUSPENDED, ERROR, SHUTDOWN |
| INTERFACE_READY | AUTHENTICATING, STANDBY, SUSPENDED, ERROR, SHUTDOWN |
| AUTHENTICATING | ACTIVE, INTERFACE_READY, STANDBY, SUSPENDED, ERROR, SHUTDOWN |
| ACTIVE | EXECUTING, STANDBY, SUSPENDED, ERROR, SHUTDOWN |
| EXECUTING | ACTIVE, SUSPENDED, ERROR, SHUTDOWN |
| SUSPENDED | STANDBY, ERROR, SHUTDOWN |
| ERROR | STANDBY, SUSPENDED, SHUTDOWN |
| SHUTDOWN | none (terminal) |

Security-relevant rules:
* There is no path to ACTIVE that skips AUTHENTICATING.
* SUSPENDED never returns directly to ACTIVE; the full activation sequence is required.
* Automation, gestures and camera streaming may run only in `OPERATIONAL_STATES`
  (ACTIVE, EXECUTING). Future modules must check `StateManager.is_operational` and stop
  when they receive a `StateChanged` that leaves those states, or an `EmergencyStopRequested`.

### Threads (Phases 2 to 4)

| Thread | Owns | Talks to others via |
|---|---|---|
| GUI (main) | all widgets, tray, Voice profiles, Voice Settings | `QtEventBridge` signals in; service method calls out |
| `audio-capture` | the microphone stream | bounded queue → voice-worker; status callback → bus |
| `voice-worker` | `WakeWordEngine`, `UtteranceSegmenter` | bus (detections, status); recordings → `UtteranceRouter` |
| `voice-inference` (Phase 3) | speaker model + Whisper model; also runs the Phase 4 command router (pure text, fast) | jobs submitted by the four speech services; results → bus |
| `threading.Timer` | INTERFACE_READY timeout, verification-sample timeout | the owning service |

Phase 3 adds **no new application states**. Microphone use is a `ListeningMode` derived
from the state (`mode_for_state`), plus an explicit enrollment request.

Handlers that run on the GUI thread (for example, the user presses "Turn mic off") only *set flags*.
The voice-worker applies them, so nothing slow ever runs on the GUI thread.

## 5. Data flow

### Activation by voice (Phase 2, completed by Phase 3)

```
mic ─▶ AudioCapture ─▶ queue ─▶ voice-worker: WakeWordEngine (only phrases in LISTENING_PLAN[state])
     ─▶ bus.publish(WakePhraseDetected(source="voice"))
          ─▶ ActivationService ─▶ StateManager: STANDBY → INTERFACE_READY ─▶ StateChanged
               ├─▶ VoiceActivationController: plan = {ACTIVATION}  (engine reset, mic stays open)
               ├─▶ MainWindow (via bridge): reveal(), "System awakened."
               └─▶ AuditService
mic ─▶ … ActivationPhraseDetected ─▶ AUTHENTICATING ─▶ (Phase 3: real speaker verification, below)
```

### Phrases, verification and speech-to-text (Phase 3)

Without trained wake-word models (`activation.phrase_detection = "auto"`), the phrases are heard
by the speech model, and the "ROLL ON" recording itself is the verification sample:

```
STANDBY / INTERFACE_READY ─▶ mode WAKE_PHRASE ─▶ segmenter ─▶ Utterance (memory only)
     ─▶ UtteranceRouter ─▶ PhraseSpottingService ─▶ [voice-inference] faster-whisper
          (hotwords + prompt "Optimus Prime, roll on"; transcript only matched, never published)
     ─▶ "optimus prime"? ─▶ WakePhraseDetected ─▶ INTERFACE_READY
     ─▶ "roll on"?       ─▶ SpeakerVerificationService.offer_phrase_sample(utterance)
                          ─▶ ActivationPhraseDetected ─▶ AUTHENTICATING
                               ─▶ SpeakerVerificationService takes the offered recording
                               ─▶ [voice-inference] embed + cosine vs EVERY profile (best match)
                               ─▶ SpeakerVerificationCompleted(verified, score, speaker_name)
                                    ─▶ ActivationService: ACTIVE │ INTERFACE_READY (retry) │ STANDBY (3 failures)
(no recording, e.g. SIMULATION button ─▶ VoicePrompt "say the phrase once more" ─▶ mode VERIFICATION)
ACTIVE ─▶ mode DICTATION ─▶ Utterance ─▶ SpeechRecognitionService
     ─▶ [voice-inference] faster-whisper (vocabulary hotwords) ─▶ words? ─▶ speaker check ─▶ enrolled?
          ─▶ SpeechRecognized(text, speaker_name) ─▶ transcript list ("Recognized (name): …")
             Nothing subscribes to execute it.
```

Every recording is checked on its own; audio from different moments is never combined
(ADR-029).

No event carries audio. Sentences reach the services only through the in-memory
`UtteranceSink`, so the audit log, the UI and future subscribers cannot store audio by accident.

### Activation (simulated)

```
[SIMULATION button] ─▶ SimulatedVoiceInput.wake_phrase()
     ─▶ bus.publish(WakePhraseDetected(source="simulation"))
          ├─▶ ActivationService._on_wake_phrase ─▶ StateManager.transition_to(INTERFACE_READY)
          │                                             └─▶ bus.publish(StateChanged)
          │                                                    ├─▶ AuditService ─▶ SQLite audit_log
          │                                                    └─▶ QtEventBridge ─▶ MainWindow updates
          └─▶ QtEventBridge ─▶ MainWindow event log
```

In Phase 2, the **voice module replaces `SimulatedVoiceInput`** and publishes the same
event. Nothing to its right in this diagram changes.

### Command understanding (Phase 4)

```
SpeechRecognized(text, speaker, score)        (Phase 3: verified voice, ACTIVE only)
  ─▶ CommandRouter.handle_text                (runs on the voice-inference thread, ~0.2 ms)
       ├─ not ACTIVE / speaker score < threshold ─▶ CommandRejected
       ├─ CommandInterpreter(text, ConversationContext)
       │     normalise ─▶ match phrase templates ─▶ resolve app/website names ─▶ StructuredCommand
       ├─ CommandRouter.validate: check again against the catalog ─▶ CommandRejected if invalid
       └─ ResponseGenerator ─▶ reply text
  ─▶ CommandCreated | CommandNeedsClarification | CommandUnsupported | CommandRejected
       ├─▶ MainWindow (Home card + history, Advanced details)
       └─▶ AuditService (intent, status, app id; never the words)
"Stop listening" ─▶ ActivationService.sleep()  (the only effect, inside the assistant)
```

The catalog (`config/commands.toml` + `BUILT_IN_INTENTS`) is the allowlist. Nothing in Phase 4
executes; the `EXECUTING` state is not used.

### Future execution flow (Phase 5 design)

```
CommandCreated(READY) ─▶ executor validates the command AGAIN ─▶ registry lookup (allowlist)
    ─▶ requires confirmation? ─▶ confirmation dialog / voice "yes"
    ─▶ StateManager: ACTIVE ─▶ EXECUTING ─▶ automation adapter ─▶ ACTIVE
    ─▶ CommandCompleted / CommandFailed ─▶ audit (+ spoken feedback later)
```

## 6. Persistence and privacy

* SQLite file `data/optimus.db`; schema versioned with `PRAGMA user_version`.
* Only short text records are stored, never raw audio or video by default.
* Phase 3: the voice profiles (name, role and one averaged voiceprint per person) are
  DPAPI-encrypted in `data/voice_profile.bin`. All audio stays in memory only. Instruction
  transcripts are shown in the UI but never written to the log or the database; phrase-spotting
  transcripts are not even shown.
* `data/`, `.env`, `*.wav` and `models/*` are git-ignored.

## 7. Error handling

| Layer | Strategy |
|---|---|
| Startup (config/DB) | `OptimusError` subclasses → message box + stderr, exit code 1 |
| UI actions | `OptimusError` → status-bar message + warning log |
| Event handlers | exception logged with traceback; other handlers still run |
| Anything unexpected | `sys.excepthook` logs at CRITICAL with traceback |
