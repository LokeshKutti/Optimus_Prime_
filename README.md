# OPTIMUS PRIME: Personal Voice & Gesture Desktop Assistant

A **local-first** desktop assistant for Windows that will let you control your computer
with your voice, your enrolled speaker identity, and hand gestures captured by your
smartphone camera. No cloud LLMs, paid APIs, or subscriptions are required.

> **Current status: Phase 3 (Speaker verification & speech-to-text).**
> * **Voice enrollment:** implemented, with an encrypted local voice profile.
> * **Real speaker verification** after "ROLL ON!" (SpeechBrain): only the enrolled owner
>   reaches ACTIVE; there is no bypass.
> * **Speech-to-text** while ACTIVE (faster-whisper, CPU): recognized sentences are
>   **displayed only, never executed**.
> * **Tested** with real models on synthetic voices. **Testing with your own voice is still
>   needed** ([manual test](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md#13-manual-microphone-test-with-your-voice)).
> * **The wake phrases "OPTIMUS PRIME" / "ROLL ON" still need trained models**
>   ([how](docs/PHASE_2_VOICE_ACTIVATION.md#5-custom-phrase-training)). Until then, trigger
>   them with the labelled **SIMULATION** panel.
> * **Not implemented yet:** commands, camera, gestures and Chrome control.

---

## Main capabilities (planned)

| Capability | Status |
|---|---|
| Desktop interface with state display and emergency stop | ✅ Phase 1 |
| Multi-stage activation ("OPTIMUS PRIME!" → "ROLL ON!") state machine | ✅ Phase 1 |
| Audit trail of important actions (SQLite) | ✅ Phase 1 |
| Microphone capture, device selection, reconnection, mic on/off | ✅ Phase 2 |
| Wake-word engine with per-state phrase gating, thresholds, cooldown | ✅ Phase 2 |
| Start hidden in system tray, window appears on wake phrase | ✅ Phase 2 |
| Custom "OPTIMUS PRIME" / "ROLL ON" models | ⛔ need training (Phase 2 guide) |
| Voice enrollment, encrypted voice profile (DPAPI), re-enrollment | ✅ Phase 3 |
| Speaker verification (probabilistic, SpeechBrain ECAPA), every ACTIVE sentence checked | ✅ Phase 3 (calibrate with your voice) |
| Speech-to-text (faster-whisper, local CPU), transcripts shown in the UI | ✅ Phase 3 (display only) |
| Anti-spoofing (recordings / cloned voices) | ⏳ later |
| Allowlisted command registry, app launching, desktop automation | ⏳ Phase 4+ |
| Voice responses (TTS) | ⏳ later |
| Smartphone camera via QR pairing + WebRTC | ⏳ Phase 4 |
| Hand/finger gesture recognition | ⏳ Phase 5 |
| Chrome tab control via extension | ⏳ Phase 6 |

## Technology stack

| Area | Technology | Introduced in |
|---|---|---|
| Language | Python 3.11 | Phase 1 |
| Desktop UI | PySide6 (Qt) | Phase 1 |
| Config | TOML (`tomllib`) + `.env` (python-dotenv) | Phase 1 |
| Database | SQLite (`sqlite3`, stdlib) | Phase 1 |
| Logging | stdlib `logging`, JSON lines | Phase 1 |
| Tests | pytest | Phase 1 |
| Microphone | sounddevice (PortAudio), NumPy | Phase 2 |
| Wake word | openWakeWord 0.6 (ONNX Runtime) | Phase 2 |
| Speech-to-text | faster-whisper 1.2 (CTranslate2, int8 CPU) | Phase 3 |
| Speaker verification | SpeechBrain 1.1 ECAPA (PyTorch CPU) | Phase 3 |
| Profile encryption | Windows DPAPI (ctypes, no extra package) | Phase 3 |
| Text-to-speech | Piper | Phase 3 |
| Desktop automation | PyAutoGUI, pywinauto | Phase 3 |
| Local API / realtime | FastAPI, WebSocket | Phase 4 |
| Phone camera | WebRTC, `qrcode` | Phase 4 |
| Vision | OpenCV, MediaPipe | Phase 5 |
| Browser | Chrome Extension (JavaScript) | Phase 6 |

Dependencies are added **only when their phase starts**. See
[docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) for licensing notes.

## Architecture overview

```
 ui/ (PySide6) ──calls──▶ application/ (use cases) ──uses──▶ core/ (EventBus, StateManager)
                                                                │
 infrastructure/ (SQLite, logging, config) ── implements ──▶ core/interfaces
                                                                │
                                       domain/ (states, rules, events): depends on nothing
 bootstrap.py wires everything together (dependency injection)
```

All input channels (simulation today; voice, gestures and phone tomorrow) publish **events**.
Application services react to events and ask the **StateManager** for state changes.
The UI only displays state and forwards clicks. Full details:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Installation

Requirements: **Windows 10/11**, **Python 3.11** (3.12 is allowed; 3.11 is recommended
because later ML libraries support it best), Git.

```powershell
# 1. Get the code
cd E:\Prime_Activate

# 2. Create a virtual environment (an isolated folder of packages for THIS project)
py -3.11 -m venv .venv

# 3. Activate it (your prompt will start with "(.venv)")
.\.venv\Scripts\Activate.ps1
#    If PowerShell blocks scripts, run once:
#    Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# 4. Install the project, voice engine, speech models' runtimes and dev tools ("editable" mode)
python -m pip install --upgrade pip
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu   # CPU-only PyTorch
pip install -e ".[voice,speech,dev]"

# 4b. Download the models (into models/, git-ignored). Each script shows sizes first.
python scripts/download_wakeword_models.py   # openWakeWord feature models
python scripts/download_speech_models.py     # speaker model (89 MB) + Whisper base.en (148 MB)

# 5. (Optional) personal settings
copy .env.example .env
```

**Why a virtual environment?** Every project gets its own package versions, so installing
something for another project can never break this one.
**Why `-e` (editable)?** Python imports your source folder directly, so code changes take
effect without reinstalling.

## Launching the application

```powershell
.\.venv\Scripts\Activate.ps1
python -m app.main          # or simply: optimus-prime
```

On first start, **Voice Settings** opens: enroll your voice (5 short sentences).
With trained wake-word models and an enrolled profile, the app starts **hidden in the system
tray**: say "OPTIMUS PRIME!" to open it, then "ROLL ON!", then a short sentence to verify
your voice. See [docs/PHASE_2_VOICE_ACTIVATION.md](docs/PHASE_2_VOICE_ACTIVATION.md) for
microphone setup and [docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md)
for enrollment, verification and speech-to-text.

Without trained wake-word models, use the **SIMULATION** panel for the two phrases. The
speaker check is real and uses the microphone:
1. *Simulate "OPTIMUS PRIME!"* → INTERFACE_READY (returns to STANDBY after 30 s)
2. *Simulate "ROLL ON!"* → AUTHENTICATING. Say a short sentence → IDENTITY VERIFIED → ACTIVE
3. Speak an instruction. It appears as "Recognized: …" (nothing is executed)
4. **EMERGENCY STOP** (or `Ctrl+Shift+X`) → SUSPENDED. Press *Resume* to return to STANDBY.

Data is written to `data/` (git-ignored):
* `data/optimus.db`: audit log;
* `data/logs/optimus.log`: JSON logs (never transcript text);
* `data/voice_profile.bin`: your voiceprint, encrypted (never audio).

## Running the tests

```powershell
pytest              # all tests
pytest tests/unit   # fast unit tests only
pytest -k state     # tests whose name contains "state"
```

No microphone, camera or browser is needed. The UI tests run off-screen. Tests that use the
real speech models skip themselves if the models are not downloaded.

## Configuration

Edit `config/settings.toml`, or create the git-ignored `config/settings.local.toml` for
personal overrides. Environment variables in `.env` (`OPTIMUS_LOG_LEVEL`,
`OPTIMUS_DATA_DIR`, `OPTIMUS_SIMULATION_ENABLED`) win over both. Invalid values stop
the app at startup with a clear message. **Voice Settings** saves the speech model,
language and speaker threshold to `config/settings.local.toml`.

## Future development phases

| Phase | Goal |
|---|---|
| 2 ✅ | Microphone capture, wake-word engine, two-stage voice activation (custom models: train) |
| 3 ✅ | Speaker enrollment and verification (SpeechBrain), speech-to-text (faster-whisper), transcripts in the UI (no execution) |
| next | Allowlisted command registry with confirmations, app launching, TTS feedback, anti-spoofing |
| 4 | FastAPI + WebSocket local server, QR pairing with expiring tokens, WebRTC phone camera |
| 5 | MediaPipe hand tracking, gesture interpretation, mouse/keyboard mapping |
| 6 | Chrome extension and tab control |
| 7 | Settings editor, packaging (installer), cross-platform adapters |

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): layers, communication, state machine, data flow
- [docs/MODULES.md](docs/MODULES.md): every current and planned module
- [docs/DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md): adding modules, interfaces, tests, dependencies; debugging
- [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md): why things are the way they are
- [docs/PHASE_2_VOICE_ACTIVATION.md](docs/PHASE_2_VOICE_ACTIVATION.md): voice pipeline, model training, microphone setup, manual tests
- [docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md): enrollment, verification, faster-whisper, privacy limits, manual voice test
