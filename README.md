# OPTIMUS PRIME: Personal Voice & Gesture Desktop Assistant

A **local-first** desktop assistant for Windows that will let you control your computer
with your voice, your enrolled speaker identity, and hand gestures captured by your
smartphone camera. No cloud LLMs, paid APIs, or subscriptions are required.

> **Current status: Phase 4 (Command understanding).**
> * **Commands are understood, not executed:** "Open Chrome", "Search for Python tutorials",
>   "Move this tab to the left" become structured commands (intent, target, parameters,
>   status), shown in the window as *"NOT EXECUTED: Phase 5"*. Missing or ambiguous details get
>   a question ("Which application?"); "Close it" remembers the last app for 30 s; closing apps
>   and locking the screen are flagged as needing confirmation
>   ([Phase 4 guide](docs/PHASE_4_COMMAND_UNDERSTANDING.md)).
> * **Say "Optimus Prime, roll on":** the phrases are heard by the local speech model, and
>   the same recording verifies your voice (SpeechBrain). No extra sentence; no bypass.
> * **Named voice profiles:** the first person enrolled is the owner; only the verified owner
>   can add or remove people. A small **Voice profiles** window shows who is enrolled.
> * **Speech-to-text** while ACTIVE (faster-whisper, CPU): short instructions such as
>   "Open Chrome" are **displayed only, never executed**.
> * **Tested** with real models on synthetic voices. **Testing with your own voice is still
>   needed** ([manual test](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md#13-manual-microphone-test-with-your-voice)).
> * Trained wake-word models are optional ([how](docs/PHASE_2_VOICE_ACTIVATION.md#5-custom-phrase-training)):
>   lighter on the CPU than speech recognition.
> * **Not implemented yet:** executing commands, camera, gestures and Chrome control.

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
| Custom "OPTIMUS PRIME" / "ROLL ON" models | optional (Phase 2 guide); without them the speech model hears the phrases |
| Named voice profiles (owner / members), encrypted (DPAPI), Voice profiles window | ✅ Phase 3 |
| Speaker verification on the "ROLL ON" recording; every ACTIVE instruction checked | ✅ Phase 3 (calibrate with your voice) |
| Speech-to-text (faster-whisper, local CPU), transcripts shown in the UI | ✅ Phase 3 (display only) |
| Command understanding: intents, apps, search words, clarification questions, follow-ups | ✅ Phase 4 (understood, not executed) |
| Executing commands: app launching, window/tab/system actions, confirmations | ⏳ Phase 5 |
| Anti-spoofing (recordings / cloned voices) | ⏳ later |
| Voice responses (TTS) | ⏳ later |
| Smartphone camera via QR pairing + WebRTC | ⏳ later (Phase 6 planned) |
| Hand/finger gesture recognition | ⏳ later (Phase 7 planned) |
| Chrome tab control via extension | ⏳ later (Phase 8 planned) |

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
| Command understanding | rule-based: phrase templates (`re`), name matching (`difflib`), frozen dataclasses; no new package | Phase 4 |
| Desktop automation | to be chosen (e.g. pywinauto) | Phase 5 (planned) |
| Text-to-speech | Piper | later |
| Local API / realtime | FastAPI, WebSocket | later |
| Phone camera | WebRTC, `qrcode` | later |
| Vision | OpenCV, MediaPipe | later |
| Browser | Chrome Extension (JavaScript) | later |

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

On first start, **Voice profiles** opens: enroll your voice (12 short prompts, about a
minute). With a profile enrolled, the app starts **hidden in the system tray**: say
**"Optimus Prime, roll on"** to open it and verify your voice in one go. See [docs/PHASE_2_VOICE_ACTIVATION.md](docs/PHASE_2_VOICE_ACTIVATION.md) for
microphone setup and [docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md)
for enrollment, verification and speech-to-text.

1. Say "Optimus Prime, roll on" → IDENTITY VERIFIED: your name → ACTIVE
   (or say "Optimus Prime", then "Roll on", separately).
2. Say an instruction ("Open Chrome"). The window shows what was understood, *"I understood:
   Launch Google Chrome."*, marked **NOT EXECUTED** (running commands is Phase 5).
3. **EMERGENCY STOP** (or `Ctrl+Shift+X`) → SUSPENDED. Press *Resume* to return to STANDBY.

The window has two tabs:
* **Home** (everyday use) shows what the assistant is doing, how many people are enrolled, who
  is verified, and what you said.
* **Advanced** shows the technical details: status rows, event log, settings, Voice Settings and
  the labelled **SIMULATION** panel. That panel can still trigger the phrases for development;
  the speaker check stays real (you are then asked to say the phrase once more).

The microphone status, **Turn mic off**, **?** (a short how-to) and **EMERGENCY STOP** are
always visible.

Data is written to `data/` (git-ignored):
* `data/optimus.db`: audit log;
* `data/logs/optimus.log`: JSON logs (never transcript text);
* `data/voice_profile.bin`: the enrolled voiceprints and names, encrypted (never audio).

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
| 3 ✅ | Phrases by speech, named voice profiles, speaker verification (SpeechBrain), speech-to-text (faster-whisper), transcripts in the UI (no execution) |
| 4 ✅ | Command understanding: allowlisted intent catalog, entity extraction, clarification, conversation context, command router (no execution) |
| 5 | Executing commands: app launching, window/tab/system actions, confirmation dialog, second validation |
| later | Phone camera (local server, QR pairing, WebRTC), gestures (MediaPipe), Chrome extension, TTS, anti-spoofing, packaging. Numbering is decided when each phase starts. |

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): layers, communication, state machine, data flow
- [docs/MODULES.md](docs/MODULES.md): every current and planned module
- [docs/DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md): adding modules, interfaces, tests, dependencies; debugging
- [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md): why things are the way they are
- [docs/PHASE_2_VOICE_ACTIVATION.md](docs/PHASE_2_VOICE_ACTIVATION.md): voice pipeline, model training, microphone setup, manual tests
- [docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md](docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md): enrollment, verification, faster-whisper, privacy limits, manual voice test
- [docs/PHASE_4_COMMAND_UNDERSTANDING.md](docs/PHASE_4_COMMAND_UNDERSTANDING.md): intents, entities, context, security boundaries, adding apps and intents, manual test
