# OPTIMUS PRIME: Personal Voice & Gesture Desktop Assistant

A **local-first** desktop assistant for Windows that will let you control your computer
with your voice, your enrolled speaker identity, and hand gestures captured by your
smartphone camera. No cloud LLMs, paid APIs, or subscriptions are required.

> **Current status: Phase 1 (Foundation).** The architecture, UI, state machine, event
> system, configuration, logging, database and tests are implemented and working.
> **Voice recognition, speaker verification, camera streaming, gesture recognition and
> Chrome control are NOT implemented yet.** The UI contains a clearly labelled
> **SIMULATION** panel that publishes the same events those modules will publish later.

---

## Main capabilities (planned)

| Capability | Status |
|---|---|
| Desktop interface with state display and emergency stop | ✅ Phase 1 |
| Multi-stage activation ("OPTIMUS PRIME!" → "ROLL ON!") state machine | ✅ Phase 1 (driven by simulation) |
| Audit trail of important actions (SQLite) | ✅ Phase 1 |
| Wake-word detection (custom phrases) | ⏳ Phase 2 |
| Speech recognition and voice commands | ⏳ Phase 2 |
| Speaker verification (probabilistic) | ⏳ Phase 3 |
| Allowlisted command registry, app launching, desktop automation | ⏳ Phase 3 |
| Voice responses (TTS) | ⏳ Phase 3 |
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
| Wake word | openWakeWord (custom-trained model) | Phase 2 |
| Speech-to-text | faster-whisper | Phase 2 |
| Speaker verification | SpeechBrain | Phase 3 |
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

# 4. Install the project and dev tools in "editable" mode
python -m pip install --upgrade pip
pip install -e ".[dev]"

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

Try the activation sequence with the **SIMULATION** panel:
1. *Simulate "OPTIMUS PRIME!"* → INTERFACE_READY (returns to STANDBY after 30 s)
2. *Simulate "ROLL ON!"* → AUTHENTICATING
3. *Simulate speaker ACCEPTED* → ACTIVE
4. **EMERGENCY STOP** (or `Ctrl+Shift+X`) → SUSPENDED. Press *Resume* to return to STANDBY.

Data is written to `data/` (git-ignored): `data/optimus.db` (audit log) and
`data/logs/optimus.log` (JSON logs).

## Running the tests

```powershell
pytest              # all tests
pytest tests/unit   # fast unit tests only
pytest -k state     # tests whose name contains "state"
```

No microphone, camera or browser is needed. The UI test runs off-screen.

## Configuration

Edit `config/settings.toml`, or create the git-ignored `config/settings.local.toml` for
personal overrides. Environment variables in `.env` (`OPTIMUS_LOG_LEVEL`,
`OPTIMUS_DATA_DIR`, `OPTIMUS_SIMULATION_ENABLED`) win over both. Invalid values stop
the app at startup with a clear message.

## Future development phases

| Phase | Goal |
|---|---|
| 2 | Microphone capture, custom wake-word models, faster-whisper commands |
| 3 | Speaker enrollment/verification, allowlisted command registry with confirmations, Piper TTS, app launching |
| 4 | FastAPI + WebSocket local server, QR pairing with expiring tokens, WebRTC phone camera |
| 5 | MediaPipe hand tracking, gesture interpretation, mouse/keyboard mapping |
| 6 | Chrome extension and tab control |
| 7 | Settings editor, packaging (installer), cross-platform adapters |

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): layers, communication, state machine, data flow
- [docs/MODULES.md](docs/MODULES.md): every current and planned module
- [docs/DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md): adding modules, interfaces, tests, dependencies; debugging
- [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md): why things are the way they are
