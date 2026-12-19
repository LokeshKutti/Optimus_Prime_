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

### Testing threaded code (Phase 2)

* Use the fakes in `tests/voice_fakes.py` (`FakeAudioBackend`, `FakeWakeWordProvider`). The fake
  model scores a chunk by its content: `chunk(WAKE_MARKER)` "is" the wake phrase.
* Never `time.sleep(1)` and hope. Use `wait_until(lambda: condition)`, which polls with a timeout.
* With Qt in the loop, call `qt_app.processEvents()` inside the predicate so queued signals are delivered.
* Always stop threads in a fixture's teardown (`yield`, then `voice.stop()`).
* Run the suite several times to catch flaky timing: `for ($i=0; $i -lt 5; $i++) { pytest -q }`.

### Testing the Phase 3 pipeline

* `tests/voice_rig.py::make_rig(tmp_path)` builds the **real** container with `build_container`,
  injecting `FakeAudioBackend`, `FakeWakeWordProvider`, `FakeEmbedder`, `FakeTranscriber`
  and `MemoryProtector`. Use `rig.say(WAKE_MARKER)` for wake phrases and
  `rig.speak(OWNER_VOICE)` / `rig.speak(STRANGER_VOICE)` for recordings;
  `rig.speak(voice, seconds, text="Optimus Prime, roll on")` makes the fake transcriber "hear" text.
* `make_rig(..., wake_engine=False)` tests phrases heard by speech recognition;
  `with_member=True` adds a second enrolled person (`MEMBER_VOICE`, "Sam").
* The fake embedder recognises the "speaker" from the chunk amplitude; `enrolled=False` gives
  a fresh install without a profile.
* The fake microphone delivers scripted audio instantly, so `rig.speak` waits until the
  audio is consumed, and the rig uses a larger audio buffer than production.
* Real models: `tests/integration/test_real_speech_models.py` synthesises speech with Windows
  text-to-speech and skips itself if the models are not downloaded.

### Testing command understanding (Phase 4)

* Most tests need no microphone: give the interpreter typed text.
  `CommandInterpreter(load_command_catalog(path)).interpret("Open Chrome")` returns an
  `Interpretation`; check `.command.intent`, `.status`, `.target`, `.parameters`.
* The main specification is the `PHRASES` table in `tests/unit/test_command_interpreter.py`.
  Add a row for every new wording or intent.
* For follow-ups, pass a `ConversationContext`, and call `context.remember(result, reply)`
  after each sentence. That is what the router does. For expiry, use a fake clock:
  `ConversationContext(30, clock=fake)`.
* End to end: `make_rig(tmp_path, wake_engine=False)`, then `rig.speak(text="Open Chrome.")`.
  The fake speech model "hears" the text. Wait for the `CommandEvent` before speaking the next
  sentence, because the text is read when the recording is transcribed (see `say()` in
  `tests/integration/test_phase4_command_pipeline.py`).
* Test fixtures copy the real `config/commands.toml` (`tests/conftest.py::copy_command_catalog`),
  so the shipped phrases are what is tested.

### Adding an application, phrase or intent

* **An application or a phrase:** edit `config/commands.toml` only (see
  `docs/PHASE_4_COMMAND_UNDERSTANDING.md`, section 10). Add a test row.
* **An intent:** add it to `Intent`, then `BUILT_IN_INTENTS`, then phrases in
  `commands.toml`, then test rows. A new parameter name also goes into `PARAMETER_NAMES` and
  `CommandRouter.validate`.
* **Never** put program paths, shell commands or code in the catalog. The builder refuses
  unknown keys, and Phase 5 maps registry ids to programs in code.

### Adding a speech or speaker model

1. Implement `SpeechTranscriber` (`app/core/interfaces/speech_recognition.py`) or an `Embedder`
   (`app/voice/speaker_verification/verifier.py`).
2. Import the heavy library **inside** `load()`, force offline mode, and raise `SpeechModelError`
   with a fix-it message for missing files or memory.
3. Wire it in `app/bootstrap.py::_build_speech`. If it is missing, the result must be
   "unavailable", never "verified".
4. Add an automatic real-model test that skips when the model is absent.

### Adding a wake-word provider

1. Implement every member of `WakeWordProvider` (`app/core/interfaces/wake_word.py`).
2. State the audio format it needs through `sample_rate` / `frame_samples`. Bootstrap checks it.
3. Return scores keyed by `PhraseId` values (`"wake"`, `"activation"`). Mark generic models with `is_stand_in`.
4. Wire it in `app/bootstrap.py::_build_voice` (for example, choose by `wake_word.provider`).
5. Add a test that runs it on silence/noise (see `tests/unit/test_openwakeword_provider.py`).

### Manual hardware tests

* Phase 2: `scripts/list_microphones.py`, `scripts/mic_check.py` (live level and scores,
  nothing saved) and the procedure in `docs/PHASE_2_VOICE_ACTIVATION.md` section 9.
* Phase 3: `scripts/speech_check.py` (per sentence: quality, speaker score and transcript;
  nothing saved) and the 15-step procedure in
  `docs/PHASE_3_SPEAKER_VERIFICATION_AND_STT.md` section 13.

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
| Voice/microphone problems | See the troubleshooting table in `PHASE_2_VOICE_ACTIVATION.md`. Start with `scripts/mic_check.py` |
| Verification / speech-to-text problems | See the troubleshooting table in `PHASE_3_SPEAKER_VERIFICATION_AND_STT.md`. Start with `scripts/speech_check.py` |
| A model tries to download at runtime (`LocalEntryNotFoundError`) | Model files missing or a config points online: run `scripts/download_speech_models.py`. Runtime is offline by design. |
| App seems gone after closing the window | It is in the system tray; use tray → Quit |

Tools:
* **More logs:** set `OPTIMUS_LOG_LEVEL=DEBUG` in `.env` to see every published event.
* **Read the JSON log:** `Get-Content data\logs\optimus.log -Tail 20`
* **Inspect the audit trail:**
  `python -c "import sqlite3; [print(r) for r in sqlite3.connect('data/optimus.db').execute('select * from audit_log order by id desc limit 10')]"`
* **VS Code debugger:** Run → Add Configuration → Python "Module" → `app.main`. Set
  breakpoints in, e.g., `ActivationService._on_wake_phrase`, then click a simulation button.
* **Breakpoint in code:** put `breakpoint()` on a line and run with `pytest -s` or `python -m app.main`.
