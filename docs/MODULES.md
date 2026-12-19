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
| `voice_activation.py` | Listening plan per state, worker thread, events, mic on/off | `StateChanged` + audio → `WakePhraseDetected`, `ActivationPhraseDetected`, `MicrophoneStatusChanged`, `ListeningPhrasesChanged`, `WakeWordScoreUpdated`, `VoiceEngineStatusChanged` |

Dependencies: numpy, sounddevice, openwakeword (optional extra `voice`). Talks to the event bus
and reads `StateManager.state`. **Never** changes state or runs commands.

### `app/application/services/speaker_verification_service.py`: 📐 integration point
On entering AUTHENTICATING it calls a `SpeakerVerifier` (`app/core/interfaces/speaker_verification.py`)
and publishes `SpeakerVerificationCompleted`. Phase 2 uses `BypassSpeakerVerifier`, which marks every
result `bypassed=True`. That shows as "BYPASSED" in the UI and audit log, and is **not authentication**.

### `app/ui/tray.py`: ✅
System-tray icon (colour = state) with menu: show window, microphone on/off, emergency stop, quit.

### `app/ui`: ✅
`MainWindow`, `AssistantVisualizer`, `StageTracker`, `StatusIndicator`, `QtEventBridge`.
Input: events (via bridge) and user clicks. Output: calls to `ActivationService` and the simulator.

---

## Planned modules

### `app/voice/` extensions: ⏳ Phase 3
| | |
|---|---|
| Responsibility | Speech-to-text commands (faster-whisper), real speaker verification (SpeechBrain), TTS (Piper) |
| Input | the same `AudioCapture` stream; `StateChanged` (listen in ACTIVE) |
| Output | `CommandRequested(text)`, real `SpeakerVerificationCompleted`, spoken feedback |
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
