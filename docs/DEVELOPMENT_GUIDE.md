# Development Guide

## Daily workflow

```powershell
cd E:\Prime_Activate
.\.venv\Scripts\Activate.ps1
pytest                 # make sure everything is green before you start
python -m app.main     # run the app
```

## 1. Adding a module

Example: the Phase 2 voice module.

1. **Decide the layer.** Hardware or library code goes in its own package (`app/voice/`).
   Business rules go in `app/application/`.
2. **Define events first** (`app/domain/events/voice_events.py`). Events are the module's
   public API. Use past-tense names and frozen dataclasses:
   ```python
   @dataclass(frozen=True, kw_only=True)
   class CommandHeard(Event):
       text: str
       confidence: float
   ```
3. **Depend on an interface, not a library.** If the module wraps an engine, write a
   `Protocol` in `app/core/interfaces/` (see `wake_word.py`).
4. **Receive dependencies in `__init__`.** Never create the event bus or settings inside a
   module, and never read `os.environ` or config files directly.
5. **Wire it in `app/bootstrap.py`.** This is the only place that names concrete classes.
6. **Respect the state machine.** Act only when `state_manager.is_operational` (or the state
   your module needs), and stop on `EmergencyStopRequested`.
7. **Document it** in `docs/MODULES.md`, and record any big choice in `ARCHITECTURE_DECISIONS.md`.

## 2. Creating an interface

```python
# app/core/interfaces/text_to_speech.py
from typing import Protocol

class TextToSpeech(Protocol):
    def speak(self, text: str) -> None: ...
```

* Any class with a matching `speak` method satisfies it. No inheritance is needed
  ("structural typing").
* The real implementation (`PiperTextToSpeech`) lives in `app/voice/`.
* Tests use a fake: `class FakeTts: def __init__(self): self.spoken = []; def speak(self, t): self.spoken.append(t)`.

## 3. Writing tests

* `tests/unit/`: one component at a time, with fakes, and fast (milliseconds).
* `tests/integration/`: several real components wired by `build_container`.
* `tests/fixtures/`: sample data files (e.g. recorded hand landmarks), never personal recordings.
* Shared fixtures are in `tests/conftest.py`: `event_bus`, `state_manager`,
  `recorded_events`, `fake_scheduler`, `project_root` (isolated temp folder).

Pattern: **Arrange → Act → Assert**.

```python
def test_wake_phrase_opens_interface(service, state_manager, event_bus):
    # Arrange: the fixtures put the service in STANDBY
    # Act
    event_bus.publish(WakePhraseDetected(source="test", confidence=0.9))
    # Assert
    assert state_manager.state is AppState.INTERFACE_READY
```

Rules:
* Never require a real microphone, camera, browser or network in unit tests.
* Never wait real time; inject a scheduler or clock (see `FakeScheduler`).
* Test the failure paths too: invalid transitions, bad config, DB errors.

Useful commands:
```powershell
pytest -q                       # quiet
pytest tests/unit/test_event_bus.py::test_unsubscribe_stops_delivery   # one test
pytest -x                       # stop at first failure
pytest --lf                     # re-run last failures
pytest -s                       # show print() output
```

## 4. Adding dependencies

1. Check the **license** (code *and* model weights) and record it in `ARCHITECTURE_DECISIONS.md`.
2. Check that it supports **Python 3.11 on Windows** (look for a `win_amd64` wheel on PyPI).
3. Add it to `pyproject.toml` under `dependencies` (runtime) or `[project.optional-dependencies].dev` (tools).
   For heavy optional features, create an extra, e.g. `voice = ["faster-whisper>=1.0"]`.
4. `pip install -e ".[dev]"`, then run `pytest`.
5. Import heavy libraries **inside the adapter module only**, so the rest of the app (and
   its tests) works without them.

## 5. Debugging

| Symptom | What to check |
|---|---|
| `ModuleNotFoundError: No module named 'PySide6'` (or `app`) | Is the venv active? Prompt should show `(.venv)`. Run `pip install -e ".[dev]"`. |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` |
| App exits immediately with "FATAL: …" | Read the message: usually a typo in `config/settings.toml` or `.env`. |
| `Invalid state transition: X -> Y` | Expected protection. Check the table in `ARCHITECTURE.md`. The log shows the `source` and `reason`. |
| UI does not update / random crash from a thread | Something touched a widget outside the GUI thread. Go through `QtEventBridge`. |
| `database is locked` | Another process (e.g. a DB browser) holds the file open; close it. |

Tools:
* **More logs:** set `OPTIMUS_LOG_LEVEL=DEBUG` in `.env` to see every published event.
* **Read the JSON log:** `Get-Content data\logs\optimus.log -Tail 20`
* **Inspect the audit trail:**
  `python -c "import sqlite3; [print(r) for r in sqlite3.connect('data/optimus.db').execute('select * from audit_log order by id desc limit 10')]"`
* **VS Code debugger:** Run → Add Configuration → Python "Module" → `app.main`. Set
  breakpoints in, e.g., `ActivationService._on_wake_phrase`, then click a simulation button.
* **Breakpoint in code:** put `breakpoint()` on a line and run with `pytest -s` or `python -m app.main`.
