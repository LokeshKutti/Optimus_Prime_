# Architecture Decision Records (ADR)

Each record: **context → decision → consequences**. Add new records at the end; never
rewrite old ones. If a decision changes, add a new ADR that supersedes it.

---

## ADR-001: Python 3.11 as the target runtime
**Context.** The machine has Python 3.14 (default) and 3.11. Later phases depend on ML
libraries (MediaPipe, faster-whisper/CTranslate2, SpeechBrain/PyTorch, openWakeWord/ONNX
Runtime) that publish Windows wheels for new Python versions late.
**Decision.** Develop on Python 3.11; `requires-python = ">=3.11,<3.13"`.
**Consequences.** We get stable wheels for the whole planned stack and `tomllib` in the stdlib.
Revisit when all of those libraries support a newer version.

## ADR-002: Layered (clean) architecture with a single composition root
**Context.** Many input channels (voice, gestures, phone, UI) must trigger the same
behaviour, and everything must be testable without hardware.
**Decision.** Domain → core → application → presentation layers; infrastructure implements
core interfaces; `app/bootstrap.py` is the only place that constructs concrete classes.
**Alternatives.** A flat scripts folder is quick but untestable at this scale. A DI framework
(e.g. `dependency-injector`) is unnecessary because manual wiring in one file is clearer
for a project this size.
**Consequences.** Slightly more files; much easier substitution and testing.

## ADR-003: In-process synchronous event bus
**Context.** Modules must communicate without importing each other.
**Decision.** A small thread-safe pub/sub (`app/core/event_bus.py`), keyed by event class,
with parent-class subscription.
**Alternatives.** Qt signals everywhere would tie the back end to Qt. `asyncio` would force
async code into every module. External brokers (Redis, ZeroMQ) are overkill for one process.
**Consequences.** Handlers run on the publisher's thread, so slow work must be moved to a
worker by the handler itself. The UI uses `QtEventBridge` to hop to the GUI thread.

## ADR-004: Transition rules as pure data in the domain
**Decision.** `ALLOWED_TRANSITIONS` is an immutable dict in `app/domain`; `StateManager` in
core enforces it under a lock and publishes `StateChanged`.
**Consequences.** Rules are reviewable at a glance and tested exhaustively; no module can
change state without passing validation.

## ADR-005: Emergency stop goes to SUSPENDED, and resume returns to STANDBY
**Decision.** `EmergencyStopRequested` is an *event* (so every module can stop itself), and
the ActivationService moves to SUSPENDED. Leaving SUSPENDED always goes to STANDBY.
**Consequences.** After a stop, the user must repeat wake phrase → "ROLL ON!" → verification.
This is safer than resuming straight into ACTIVE.

## ADR-006: Speaker verification runs on the "ROLL ON!" utterance
**Context.** The brief says: wake phrase → interface → verify speaker → second phrase.
Verification could run on the wake phrase, on the second phrase, or on both.
**Decision.** INTERFACE_READY → (phrase heard) → AUTHENTICATING → ACTIVE. The audio that
grants access is the audio that is verified. Failures return to INTERFACE_READY until
`max_authentication_attempts` is reached, then to STANDBY.
**Alternative.** Also verify the wake phrase, so the UI only opens for the enrolled user.
This can be added in Phase 3 without changing the states.

## ADR-007: Replaceable wake-word provider; custom models required
**Context.** Pretrained openWakeWord models cover phrases like "hey jarvis". They do **not**
recognise "OPTIMUS PRIME" or "ROLL ON".
**Decision.** Define `WakeWordProvider` (`app/core/interfaces/wake_word.py`). Phase 2 trains two
custom openWakeWord models (one per phrase) with its synthetic-speech training pipeline,
then tunes thresholds on the user's own voice.
**Model requirements to document in Phase 2.** ONNX/TFLite model per phrase, 16 kHz mono
input, measured false-accept rate (target < 1 per hour of normal speech) and false-reject
rate. A fallback is faster-whisper transcription of short windows plus fuzzy matching:
higher CPU, but no training.

## ADR-008: Speaker verification is probabilistic
**Decision.** Treat SpeechBrain similarity scores as *evidence*, not identity proof. Use a
tunable threshold, never use it alone to approve sensitive actions (those still need
confirmation), and store only embeddings, not raw enrollment audio.
**Consequences.** Recordings or voice clones can fool it. Sensitive commands rely on
confirmation and the allowlist as additional layers.

## ADR-009: Allowlisted command registry (planned, Phase 3)
**Decision.** Voice or gesture input never reaches a shell. Text is mapped to a registered
command object with typed parameters. Each command declares whether it needs confirmation
and in which states it may run. `subprocess` with `shell=True` is forbidden.

## ADR-010: Configuration = TOML + env vars, validated, immutable
**Decision.** Stdlib `tomllib` + frozen dataclasses, with `OPTIMUS_*` env-var overrides and
`python-dotenv` for `.env`. Unknown keys and wrong types are rejected at startup.
**Alternative.** `pydantic-settings` is excellent but adds a large dependency for a handful of settings.
**Consequences.** Typos fail loudly; secrets stay in `.env` (git-ignored).

## ADR-011: SQLite via stdlib, connection per unit of work, `user_version` migrations
**Decision.** No ORM. Each operation opens a short connection (thread-safe by design).
Migrations are an append-only list applied in order.
**Alternative.** SQLAlchemy + Alembic, which can be adopted later if the schema grows large.

## ADR-012: PySide6-Essentials instead of full PySide6
**Decision.** Install `PySide6-Essentials` (Core, Gui, Widgets, Network, Multimedia, …). The
import name is still `PySide6`. Full `PySide6` (Addons: WebEngine, 3D, …) can be added if needed.
**License.** PySide6 is LGPLv3. This is fine for a locally run, dynamically linked application.

## ADR-013: Simulated input is explicit and labelled
**Decision.** `SimulatedVoiceInput` publishes real domain events with `source="simulation"`,
and the UI shows a warning. It can be disabled with `OPTIMUS_SIMULATION_ENABLED=false`.
**Consequences.** The workflow is testable today, and the audit log never mistakes
simulation for real voice input.

---

## Licensing notes for planned dependencies
Check these again when each dependency is adopted. Model weights often have different
licenses from the code.

| Dependency | Code license | Model / data caveat |
|---|---|---|
| PySide6 | LGPLv3 | none |
| openWakeWord | Apache-2.0 | Bundled pretrained models are **CC BY-NC-SA 4.0** (non-commercial); custom-trained models avoid this |
| faster-whisper | MIT | Whisper weights: MIT |
| SpeechBrain | Apache-2.0 | Check each Hugging Face model card (ECAPA VoxCeleb models are Apache-2.0) |
| Piper TTS | Original repo MIT (archived); active fork `piper1-gpl` is **GPL-3.0** | Each voice has its own license; check the voice's model card |
| MediaPipe | Apache-2.0 | none |
| OpenCV | Apache-2.0 (4.5+) | none |
| PyAutoGUI / pywinauto | BSD-3-Clause | none |
| FastAPI / uvicorn | MIT / BSD | none |
| aiortc (WebRTC) | BSD-3-Clause | none |
| qrcode | BSD | none |
