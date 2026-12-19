# Modules

Status: ✅ implemented · 🧪 simulated · 📐 interface only · ⏳ planned (no code yet)

## Implemented in Phase 1

### `app/domain`: ✅
| | |
|---|---|
| Responsibility | States, transition rules, event definitions |
| Input / Output | none (pure definitions) |
| Dependencies | Python standard library only |
| Talks to | used by every other layer |

### `app/core/event_bus.py`: ✅
| | |
|---|---|
| Responsibility | Deliver events from publishers to subscribers |
| Input | `Event` instances via `publish()`; handlers via `subscribe()` |
| Output | handler calls; number of failed handlers |
| Dependencies | domain |
| Talks to | every module that publishes or listens |

### `app/core/state_manager.py`: ✅
| | |
|---|---|
| Responsibility | Own the current `AppState`; enforce legal transitions |
| Input | `transition_to(target, reason=, source=)` |
| Output | `StateChanged` event, or `InvalidStateTransitionError` |
| Dependencies | domain, event bus |
| Talks to | application services (write); UI and future modules (read) |

### `app/core/interfaces`: ✅ / 📐
`AuditRepository` (implemented by SQLite) and `WakeWordProvider` (📐 contract for Phase 2).

### `app/application/services/activation_service.py`: ✅
| | |
|---|---|
| Responsibility | Activation sequence, retry limits, timeout, sleep, resume, emergency stop, shutdown |
| Input | `WakePhraseDetected`, `ActivationPhraseDetected`, `SpeakerVerificationCompleted`, `EmergencyStopRequested`; method calls from UI |
| Output | state transitions |
| Dependencies | core, domain, injected `Scheduler` |
| Talks to | StateManager, EventBus |

### `app/application/services/audit_service.py`: ✅
Listens to all events and records state, security and error events through `AuditRepository`.

### `app/infrastructure/configuration`: ✅
Loads defaults → `config/settings.toml` → `settings.local.toml` → `OPTIMUS_*` env vars,
validates them, and returns a frozen `Settings`.

### `app/infrastructure/logging`: ✅
Console + rotating JSON-lines file (`data/logs/optimus.log`).

### `app/infrastructure/database`: ✅
`Database` (connections, migrations) and `SqliteAuditRepository`.

### `app/integrations/simulated_voice.py`: 🧪
Publishes voice events with `source="simulation"`. **Not speech recognition.** Kept in Phase 2
as a developer tool (`OPTIMUS_SIMULATION_ENABLED=false` hides it).

### `app/voice/`: ✅ Phase 2 (custom phrase models still to be trained)
| File | Responsibility | Input → Output |
|---|---|---|
| `audio_config.py` | Audio format + provider compatibility check | settings → `AudioConfig` |
| `audio_devices.py` | Device model, backend Protocols, `select_input_device` | device list + preference → `InputDevice` |
| `sounddevice_backend.py` | The only file importing sounddevice | PortAudio → int16 mono chunks |
| `audio_capture.py` | Capture thread, validation, bounded queue, silence detection, reconnection | stream → `AudioChunk`s + status callbacks |
| `wake_word_engine.py` | Thresholds, patience, cooldown, phrase gating | chunk → `EngineResult` |
| `providers/openwakeword_provider.py` | openWakeWord ONNX inference | int16 chunk → scores per phrase |
| `voice_activation.py` | Listening mode per state (wake phrase / verification / dictation / enrollment / off), worker thread, events, mic on/off | `StateChanged` + audio → `WakePhraseDetected`, `ActivationPhraseDetected`, `MicrophoneStatusChanged`, `ListeningModeChanged`, `SpeechActivityChanged`, `WakeWordScoreUpdated`, `VoiceEngineStatusChanged`; sentences → `UtteranceSink` |
| `utterance_segmenter.py` (Phase 3) | Energy-based sentence detection with adaptive noise floor and quality measurements | 80 ms chunks → `Utterance` |
| `speaker_verification/ecapa_embedder.py` (Phase 3) | The only file importing SpeechBrain/torch; loads ECAPA offline | int16 sentence → 192-number voiceprint |
| `speaker_verification/profile_store.py` (Phase 3) | Encrypted voice profile file (atomic writes, tamper detection) | `SpeakerProfile` ⇄ `data/voice_profile.bin` |
| `speaker_verification/verifier.py` (Phase 3) | Enrollment (leave-one-out consistency) and cosine verification; fails safe | sentences → `EnrollmentOutcome` / `VerificationResult` |
| `speech_recognition/faster_whisper_transcriber.py` (Phase 3) | The only file importing faster-whisper; int8 CPU, offline, VAD | int16 sentence → `Transcript` |
| `speech_recognition/transcript_filter.py` (Phase 3) | Cleans text, rejects Whisper hallucinations ("Thank you.") | text → text / "" |

Dependencies: numpy, sounddevice; optional extras `voice` (openwakeword) and `speech`
(faster-whisper, speechbrain, torch). Talks to the event bus and reads `StateManager.state`.
**Never** changes state or runs commands.

### `app/application/services/speaker_verification_service.py`: ✅ Phase 3
On entering AUTHENTICATING:
* no profile or no model → `SpeakerVerificationCompleted(verified=False, message=…)` at once;
* otherwise it prompts for a sentence, waits (with a timeout), checks quality, verifies on
  the `voice-inference` thread and publishes the result.

Late results are discarded. `check()` is also used for every ACTIVE sentence. There is no bypass.

### `app/application/services/speaker_enrollment_service.py`: ✅ Phase 3
The user-started enrollment workflow:
* prompts, per-sample quality feedback, building the profile in the background;
* `SpeakerEnrollment*` and `SpeakerProfileStatusChanged` events.

The first enrollment is allowed when no profile exists. Re-enrollment and deletion require
ACTIVE after a real speaker check.

### `app/application/services/speech_recognition_service.py`: ✅ Phase 3
ACTIVE sentences: quality check → speaker check (owner only) → transcriber → `SpeechRecognized`,
or `SpeechRecognitionFailed` with a reason. Handles duplicates, timeouts and errors. It logs
only the transcript length, never the text, and **executes nothing**.

### `app/application/services/utterance_quality.py`, `utterance_router.py`: ✅ Phase 3
Per-purpose quality rules (enrollment strictest), and delivery of each sentence to the service for its mode.

### `app/core/background_worker.py`: ✅ Phase 3
The single `voice-inference` thread: one job at a time, drops the oldest pending job when
overloaded, and survives failing jobs.

### `app/infrastructure/security/dpapi.py`: ✅ Phase 3
`DpapiProtector` implements `DataProtector` with Windows `CryptProtectData` through ctypes.

### `app/infrastructure/configuration/local_overrides.py`: ✅ Phase 3
`save_local_settings()` lets Voice Settings write to `config/settings.local.toml`. The
committed defaults are never changed.

### `app/ui/windows/voice_settings_dialog.py`: ✅ Phase 3
Enroll / re-enroll / delete the profile with live prompts and feedback; choose the Whisper
model, language and speaker threshold.

### `app/ui/tray.py`: ✅
System-tray icon (colour = state) with menu: show window, microphone on/off, emergency stop, quit.

### `app/ui`: ✅
`MainWindow`, `AssistantVisualizer`, `StageTracker`, `StatusIndicator`, `QtEventBridge`.
Input: events (via bridge) and user clicks. Output: calls to `ActivationService`, the
enrollment service and the simulator.

Phase 3 added:
* Voice profile, Speaker check and Speech status rows;
* the "Recognized speech" transcript list (memory only, display only);
* the Voice Settings button.

---

## Planned modules

### `app/voice/` extensions: ⏳ next phases
| | |
|---|---|
| Responsibility | Turn `SpeechRecognized` text into `CommandRequested` (allowlist); TTS feedback (Piper); anti-spoofing |
| Input | `SpeechRecognized` (Phase 3) |
| Output | `CommandRequested(text)`, spoken feedback |
| Talks to | event bus only. **Never** controls Chrome or the OS directly |

### `app/security/`: ⏳ Phase 3–4
| | |
|---|---|
| Responsibility | Command allowlist policy, confirmation rules, pairing tokens, speaker enrollment storage |
| Input | command requests, pairing requests |
| Output | allow / deny / needs-confirmation decisions; short-lived tokens |
| Dependencies | `secrets`, `hmac` (stdlib), database |
| Talks to | command router, phone pairing server |

### `app/core/command_router.py` + command registry: ⏳ Phase 3
| | |
|---|---|
| Responsibility | Map `CommandRequested` → an **allowlisted** command object; enforce state + confirmation |
| Input | `CommandRequested` events (from voice, gestures, UI) |
| Output | calls to automation/browser adapters; `CommandCompleted` / `CommandFailed` |
| Dependencies | core, security |
| Talks to | automation, browser, state manager |

### `app/automation/`: ⏳ Phase 3
| | |
|---|---|
| Responsibility | Launch/focus/close allowlisted apps; mouse & keyboard actions |
| Input | typed command objects from the router (never raw text) |
| Output | result objects |
| Dependencies | PyAutoGUI, pywinauto (behind a `DesktopAutomation` interface for other OSes) |
| Talks to | called only by the command router |

### `app/integrations/phone_server` + `phone-camera/`: ⏳ Phase 4
| | |
|---|---|
| Responsibility | Local FastAPI server; QR pairing with expiring one-time token; WebRTC video from phone browser |
| Input | phone connection, video frames |
| Output | `CameraConnected`/`CameraDisconnected` events, frames to the vision pipeline |
| Dependencies | FastAPI, uvicorn, aiortc (WebRTC), qrcode |
| Talks to | security (tokens), camera module, event bus |

### `app/camera/`: ⏳ Phase 4
Frame source abstraction (`FrameSource` interface: phone stream, local webcam, video file
for tests). Output: frames to vision. **Never** triggers actions.

### `app/vision/`: ⏳ Phase 5
MediaPipe hand landmarks from frames. Output: `HandLandmarksDetected` (numbers only, no images stored).

### `app/gestures/`: ⏳ Phase 5
Pure Python: interpret landmark sequences as gestures (swipe, pinch, point). Output:
`GestureRecognized` → the command router decides what it means. Highly unit-testable with recorded landmark fixtures.

### `app/browser/` + `chrome-extension/`: ⏳ Phase 6
| | |
|---|---|
| Responsibility | Tab next/previous/close/open via a Chrome extension |
| Input | typed browser commands from the router |
| Output | WebSocket messages to the extension on `localhost`; results back |
| Dependencies | FastAPI WebSocket; Chrome Extension Manifest V3 (`chrome.tabs` API) |
| Talks to | command router; the extension authenticates with a paired token |

### `models/`: ⏳
Downloaded/trained model files (git-ignored). See `models/README.md`.
