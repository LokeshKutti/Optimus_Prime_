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

## ADR-006: Speaker verification runs on the "ROLL ON!" utterance (superseded by ADR-022, restored by ADR-029)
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

## ADR-009: Allowlisted command registry (planned in Phase 1; understanding built in Phase 4, ADR-033)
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

## ADR-014: Wake-word provider = "audio in, scores out" (supersedes part of ADR-007)
**Context.** ADR-007's interface let the provider own the microphone. Phase 3 needs the same
audio for speech recognition and speaker verification.
**Decision.** `AudioCapture` owns the one microphone stream. `WakeWordProvider.predict(chunk)`
only scores audio. `WakeWordEngine` adds thresholds, patience, cooldown and phrase gating, independent of the provider.
**Consequences.** Providers are testable with NumPy arrays; one stream can feed several consumers.

## ADR-015: sounddevice instead of PyAudio
**Decision.** `sounddevice` (MIT). Its Windows wheels bundle PortAudio, so no compiler is needed, and it
returns NumPy arrays directly. Only `sounddevice_backend.py` imports it, behind the `AudioBackend` Protocol.

## ADR-016: Listening plan per state; microphone closed when not needed
**Decision.** `LISTENING_PLAN` (domain): STANDBY → {wake}, INTERFACE_READY → {activation}, else
nothing, and the microphone is *closed*. Phrase gating happens in the engine, not just by
ignoring events, so "ROLL ON" in STANDBY is never even scored.
**Consequences.** Lower CPU use and fewer false triggers; privacy, because the microphone is off in ACTIVE until
Phase 3 needs it. Defence in depth: `ActivationService` still ignores out-of-state events.

## ADR-017: Two background threads, worker owns the engine
**Decision.** `audio-capture` (blocking reads into a bounded queue that drops the oldest chunk) and
`voice-worker` (inference). Event handlers only set the desired plan; the worker applies it.
**Alternatives.** sounddevice callback mode (runs on PortAudio's thread, where slow work is risky);
`asyncio` (would leak async through the codebase).

## ADR-018: Event bus delivers nested publishes in FIFO order
**Context.** Bypass verification publishes its result *inside* the `StateChanged(AUTHENTICATING)`
handler. Recursive delivery made later subscribers see `→ ACTIVE` before `→ AUTHENTICATING`.
**Decision.** Per-thread delivery queue: nested publishes are delivered after the current event finishes.
**Consequences.** Every subscriber sees one consistent order. A nested `publish()` returns 0 failures,
because its failures are counted by the outer call.

## ADR-019: Missing models are not fatal; stand-in models are opt-in and labelled
**Decision.** If custom models are missing, the app runs without voice and says exactly which file
is missing. Generic pretrained models can be configured explicitly for pipeline tests. The provider
detects them by name, and the UI shows "STAND-IN" in amber. Nothing silently replaces the real phrases.

## ADR-020: Speaker verification bypass is explicit (superseded by ADR-023)
**Decision.** `SpeakerVerificationService` + `SpeakerVerifier` Protocol now, so Phase 3 changes only
the verifier. Phase 2's `BypassSpeakerVerifier` sets `bypassed=True`, which the audit log records as
"BYPASSED: no speaker verification performed".

## ADR-021: Start hidden in the system tray only when voice can reopen the window
**Decision.** `ui.start_hidden = true` takes effect only if voice activation loaded and a system tray
exists; otherwise the window is shown. Closing the window hides it to the tray, and Quit is in the tray menu.

## ADR-022: Verify a sentence spoken after "ROLL ON!" (Phase 3, superseded by ADR-029)
**Context.** "ROLL ON" lasts under a second. Speaker embeddings from that little audio are unreliable.
**Decision.** In AUTHENTICATING, the assistant asks for a short sentence (at least 1 s of speech,
10 s timeout) and verifies that. A sentence that is too short is not counted as a failed attempt.
**Trade-off.** One extra step for the user, in exchange for much more reliable verification.
The owner chose this option before Phase 3 started.

## ADR-023: No bypass; every failure means "not verified" (Phase 3)
**Decision.**
* The `bypass` mode is removed; a config that still contains it stops at startup with an explanation.
* A missing model, a missing, corrupted or foreign profile, a timeout or an error all
  publish `verified=False` with a message.
* SIMULATION results are ignored by `ActivationService` unless `mode = "simulated"`
  (developer only).

## ADR-024: Microphone modes derived from the state; sentences never on the event bus
**Decision.**
* The Phase 2 controller stays the single microphone owner. `ListeningMode`
  (`mode_for_state` plus an explicit enrollment request) replaces the phrase-only plan.
  No new application states.
* Sentences go to the application through `UtteranceSink`, in memory only, so no subscriber
  can store audio by accident.

## ADR-025: One background thread for both models
**Decision.** `BackgroundWorker("voice-inference")` runs speaker checks, profile building and
transcription one at a time, and drops the oldest job when overloaded.
**Why.** A 4-core CPU gets slower, not faster, running two models at once. Each model is used
by one thread only, and the UI thread never waits.

## ADR-026: SpeechBrain ECAPA + cosine similarity; leave-one-out enrollment check
(Enrollment content changed by ADR-032; profiles per person by ADR-031.)
**Decision.**
* The profile is the normalised mean of the enrollment embeddings.
* Verification uses cosine similarity against a configurable threshold (default 0.45,
  calibrated per user).
* Enrollment fails if any sample's similarity to the mean of the *other* samples is below
  0.5. A mean that includes the sample itself let a 3-owner + 2-stranger enrollment pass
  in testing.

## ADR-027: faster-whisper base.en, int8, CPU, offline
**Decision.**
* Default `base.en`: 148 MB, about 0.8 s per sentence on the development laptop.
* Settings: int8, beam 5, built-in VAD, `condition_on_previous_text=False`, plus a
  hallucination filter.
* Models are loaded from `models/` with `local_files_only` and `HF_HUB_OFFLINE=1`.
  Downloading is a separate, explicit script that shows sizes first.

## ADR-028: Voice profile encrypted with Windows DPAPI
**Decision.**
* Encryption uses ctypes and `CryptProtectData`, with an application-specific entropy value.
* No key to store, no new dependency, and tamper detection.
* **Limit:** it does not protect against malware running as the same user.
  Raw audio is never stored, so the profile is the only biometric data at rest.

## ADR-029: Verify the "ROLL ON" recording itself; never combine recordings (Phase 3 update)
**Context.** The owner tested the first release on a real microphone and did not want an extra
sentence after "ROLL ON". Measured on synthetic voices with the improved enrollment (ADR-032),
"Roll on" alone scored 0.65–0.68 for the enrolled voice and 0.22–0.35 for others.
**Decision.**
* The recording in which "ROLL ON" was heard is handed to verification before
  `ActivationPhraseDetected` is published, and is the verification sample.
* Only when no recording exists (SIMULATION button, wake-word engine) is the user asked to say
  "Optimus Prime, roll on" once more.
* Audio from different moments is never combined: the owner's "Optimus Prime" joined to a
  stranger's "Roll on" scored 0.76–0.81. Every recording must pass on its own.

## ADR-030: Hear the phrases with the speech model when no wake-word models exist
**Context.** Custom wake-word models still need training (ADR-007); until then the phrases came
from SIMULATION buttons.
**Decision.**
* `activation.phrase_detection = "auto"`: trained models if installed, otherwise
  `PhraseSpottingService` transcribes STANDBY / INTERFACE_READY recordings with faster-whisper
  and finds the phrases with a tolerant matcher.
* The model is given the phrase as hotwords and as the initial prompt. On fast synthetic speech,
  hotwords alone gave "Off team is Prime, roll on"; both together recognised every case, with
  0 false matches in 231 other recordings.
* These transcripts are only matched, never published, shown, logged or stored.
* One unchanged listening plan covers STANDBY and INTERFACE_READY, so the switch between them
  does not reset the segmenter and cut off "roll on".
**Trade-off.** About 1 s from the end of the phrase to INTERFACE_READY, and some CPU use while
people talk near the computer. A trained wake-word model is lighter and remains supported.

## ADR-031: Named voice profiles with an owner
**Context.** The project will be shared; several people may use one computer.
**Decision.**
* `data/voice_profile.bin` (format 2) holds a list of profiles: id, name, role, voiceprint.
  Format 1 (one unnamed owner) is still read, as "Owner".
* Verification compares with every profile and reports the best match by name.
* The first person enrolled is the **owner**. Adding or removing people requires the owner,
  verified by voice in the current ACTIVE period. Anyone verified may re-enroll themselves.
  The owner's profile can only be removed last.
**Trade-off.** More enrolled people means more chances that one of them resembles an impostor;
the threshold applies to the best match.

## ADR-032: Enroll the phrase and short commands; vocabulary as example phrases
**Context.** On a real microphone, 1.1–1.6 s instructions scored 0.07–0.64 against a profile
built from 5 long sentences (threshold 0.45), so many were rejected.
**Decision.**
* The enrollment script has 12 recordings (17 since Phase 4, which added five closing/tab commands): the activation phrase (4), six short commands and
  two sentences. Short recordings have their own consistency bar (0.35; long 0.5).
  Measured: the enrolled voice's lowest score on unseen short commands rose from 0.55 to 0.64;
  other voices stayed ≤ 0.42.
* Instructions are transcribed first; recordings with no words are reported as noise, not as
  an unverified voice.
* `speech_recognition.vocabulary` is passed as hotwords. Example phrases ("Open Chrome.") work;
  bare names did not at fast speech ("Open Crowe").

## ADR-033: Rule-based command understanding; the catalog is the allowlist (Phase 4)
**Context.** Instructions are short and come from a fixed set of things the assistant may
ever do. The project avoids cloud services and heavy dependencies.
**Decision.**
* Phrase templates (`open [a] new tab`, `(launch|start) {app}`) are compiled to escaped regular
  expressions.
* Names are matched against a registry (`difflib`, at least 0.85 similarity).
* The best candidate is chosen by completeness, then the number of fixed words, then catalog
  order. Equal complete meanings make the sentence ambiguous, and the assistant asks.
* The intents' structure is in code (`BUILT_IN_INTENTS`). The words (phrases, aliases, fillers)
  are in `config/commands.toml`.
**Why.**
* It is predictable and explainable: every result can be traced to one phrase.
* It is fast (about 0.16 ms per sentence) and needs no new package.
* It can only produce intents from the list.
**Trade-off.** Wording that no template covers is UNSUPPORTED. A local model could be added
later as a fallback, behind the same validation.
**Rejected:**
* spaCy/Rasa: heavy, and needs training data the project doesn't have;
* a language model: not needed for the MVP, and less predictable.

## ADR-034: Frozen dataclasses for the command model, not Pydantic (Phase 4)
**Decision.** `StructuredCommand` and `Target` are frozen dataclasses with enums, validated in
`__post_init__`. Parameters are stored read-only (`MappingProxyType`).
**Why.**
* One style across the project (settings and events are dataclasses).
* No new dependency (Pydantic was not installed).
* The model stays in the domain layer, which imports nothing.

## ADR-035: Understanding is not permission; the router validates again (Phase 4)
**Decision.**
* The router rejects text outside ACTIVE, and text without a speaker score at or above the
  threshold. That covers `verify_each_utterance = false`; the only exception is `simulated`.
* It then checks every command again against the catalog before publishing.
* Phase 5 must validate once more before executing.
* Sensitive intents (close application, lock screen) are REQUIRES_CONFIRMATION. The catalog
  can add confirmation to other intents, but never remove it from these.

## ADR-036: Assistant-control intents act inside the assistant; ask only for missing information (Phase 4)
**Decision.**
* "Stop listening" puts the assistant to sleep (like the Sleep button).
* "Cancel", "Repeat", "Help", "Status" and "List applications" only reply.
* Nothing outside the assistant is touched in Phase 4.
* A clarification question is asked only when required information is missing or ambiguous;
  a complete search is not questioned further.
* The conversation context keeps the last application, the open question and the last reply
  for 30 s. It is cleared when leaving ACTIVE, and it never overrides a complete new instruction.

## ADR-037: Roadmap renumbered by the Phase 4 specification
**Decision.**
* Phase 4 = command understanding; Phase 5 = command execution.
* The camera, gestures and Chrome extension, earlier planned as Phases 4–6, move later. Their
  numbers are decided when they start.
* Documents written before this say "Phase 4/5/6" for those features. They are kept as history.

---

## Licensing notes for planned dependencies
Check these again when each dependency is adopted. Model weights often have different
licenses from the code.

| Dependency | Code license | Model / data caveat |
|---|---|---|
| PySide6 | LGPLv3 | none |
| openWakeWord 0.6.0 (adopted Phase 2) | Apache-2.0 | Pretrained models are **CC BY-NC-SA 4.0** (non-commercial; used here only as opt-in stand-ins); custom-trained models avoid this |
| onnxruntime (via openWakeWord) | MIT | none |
| sounddevice (adopted Phase 2) / PortAudio | MIT / MIT-style | none |
| numpy (adopted Phase 2) | BSD-3-Clause | none |
| faster-whisper 1.2.1 (adopted Phase 3) + ctranslate2 4.9 | MIT / MIT | Whisper weights (`Systran/faster-whisper-*`): MIT |
| SpeechBrain 1.1.2 (adopted Phase 3) | Apache-2.0 | `speechbrain/spkrec-ecapa-voxceleb`: Apache-2.0 |
| PyTorch 2.16 CPU / torchaudio 2.11 (adopted Phase 3, via SpeechBrain) | BSD-3-Clause / BSD-2-Clause | none |
| huggingface_hub (via faster-whisper) | Apache-2.0 | used only by the download script; runtime is offline |
| Piper TTS | Original repo MIT (archived); active fork `piper1-gpl` is **GPL-3.0** | Each voice has its own license; check the voice's model card |
| MediaPipe | Apache-2.0 | none |
| OpenCV | Apache-2.0 (4.5+) | none |
| PyAutoGUI / pywinauto | BSD-3-Clause | none |
| FastAPI / uvicorn | MIT / BSD | none |
| aiortc (WebRTC) | BSD-3-Clause | none |
| qrcode | BSD | none |
