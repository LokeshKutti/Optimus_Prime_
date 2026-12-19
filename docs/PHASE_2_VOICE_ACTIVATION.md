# Phase 2: Voice Activation & Wake-Word Engine

> **Phase 3 update:** the speaker-verification bypass described below was replaced by real verification, and the microphone now stays open in AUTHENTICATING and ACTIVE. See [PHASE_3_SPEAKER_VERIFICATION_AND_STT.md](PHASE_3_SPEAKER_VERIFICATION_AND_STT.md).

> **Status (honest summary)**
> * ✅ Microphone capture, device selection, disconnection and recovery, and the two-stage
>   activation state machine are implemented and tested. The pipeline has been run on real hardware.
> * ✅ The openWakeWord engine runs on this machine (about 4 ms of CPU per 80 ms of audio).
> * ⛔ **"OPTIMUS PRIME" and "ROLL ON" are NOT recognised yet.** openWakeWord has no models for
>   these phrases. They must be **trained** (section 5). Until then the app reports
>   *"wake model not found"* and stays usable through the SIMULATION panel or stand-in models.
> * ⚠ Speaker verification is **BYPASSED**. It is an integration point for Phase 3, not authentication.

---

## 1. What happens when you speak

```
STANDBY            mic open, listening ONLY for the wake phrase ("ROLL ON" cannot trigger)
   │  "OPTIMUS PRIME!"   → WakePhraseDetected → window appears, "System awakened."
   ▼
INTERFACE_READY    listening ONLY for the activation phrase · 30 s timeout → STANDBY
   │  "ROLL ON!"         → ActivationPhraseDetected, "Roll on. Systems active."
   ▼
AUTHENTICATING     speaker verification integration point (Phase 2: BYPASSED)
   ▼
ACTIVE             "Assistant ready." · AssistantActivated published · mic closed
                   (Phase 3 will keep it open for speech commands)
```

Emergency stop (button, `Ctrl+Shift+X` or tray menu) → SUSPENDED: the mic closes at once.
Resume → STANDBY, and the full sequence is needed again.

Rules enforced in code (each one has a test):
* "OPTIMUS PRIME" can never activate the assistant. It can only open the interface.
* "ROLL ON" is not even scored in STANDBY. `LISTENING_PLAN` in `app/domain/models/voice.py` enables only the wake model there.
* There is no transition into ACTIVE except from AUTHENTICATING (`ALLOWED_TRANSITIONS`).
* One long utterance produces one detection (cooldown + buffer reset).

## 2. Audio capture architecture

```
sounddevice (PortAudio, Windows MME)
   │ blocking read, 1280 samples = 80 ms, int16 mono 16 kHz
   ▼
AudioCapture  [thread "audio-capture"]          app/voice/audio_capture.py
   • selects the device (default / index / name fragment)
   • validates every chunk (dtype, length, empty) and drops bad ones
   • bounded queue (50 chunks ≈ 4 s); drops the OLDEST chunk if inference falls behind
   • all-zero audio for 3 s → SILENT (usually Windows privacy settings or a mute switch)
   • read error → DISCONNECTED → closes stream → rescans devices → reconnects every 2 s
   • only ONE capture may own the microphone in the process (class-level lock)
   ▼
VoiceActivationController [thread "voice-worker"]   app/voice/voice_activation.py
   • applies the listening plan for the current state (opens/closes the mic)
   • WakeWordEngine.process(chunk) → detections → events on the EventBus
   • publishes level updates 4×/s for the UI meter
   • 3 inference failures in a row → ErrorOccurred(recoverable=False) → ERROR state
```

The UI thread never touches audio. It receives events through `QtEventBridge`, so
animations cannot delay audio, and audio processing cannot freeze the window.

**Privacy:** audio lives only in the in-memory queue for a few seconds. Nothing is written
to disk or sent anywhere. The audit log records *when* the microphone opened or closed, never what it heard.

## 3. Wake-word provider architecture

```
WakeWordProvider (Protocol, app/core/interfaces/wake_word.py)   "audio in, scores out"
   ├── OpenWakeWordProvider   app/voice/providers/openwakeword_provider.py
   └── FakeWakeWordProvider   tests/voice_fakes.py
WakeWordEngine (provider-agnostic)   app/voice/wake_word_engine.py
   thresholds · patience (consecutive frames) · cooldown · phrase gating · score sanitising
```

Any engine (openWakeWord, Porcupine, a Whisper keyword spotter…) can be plugged in by
implementing the Protocol and wiring it in `app/bootstrap.py::_build_voice`.

## 4. Model requirements (checked against openwakeword 0.6.0 source)

| Requirement | Value |
|---|---|
| Audio | 16 kHz, mono, **int16** PCM, no gain/normalisation (the model computes its own mel features) |
| Frame | multiples of 1280 samples (80 ms). `audio.chunk_ms` must be a multiple of 80 |
| Model format | one `.onnx` classifier per phrase (`tflite-runtime` is not available on Windows) |
| Shared feature models | `melspectrogram.onnx`, `embedding_model.onnx` in `models/openwakeword/` |
| Expected files | `models/wakeword/optimus_prime.onnx`, `models/wakeword/roll_on.onnx` (configurable) |
| Output | score 0–1 per model (model key = file name without extension) |

openWakeWord does **not** check the dtype: float audio is accepted and silently produces
wrong scores. Our provider rejects non-int16 input, and so does `validate_chunk`.

**Licensing:** openWakeWord code is Apache-2.0. Its *pretrained* models (hey_jarvis, alexa…)
are **CC BY-NC-SA 4.0** (non-commercial). Models you train yourself are not bound by that license.

## 5. Custom phrase training

### Why training is required
openWakeWord ships detectors only for a few fixed phrases. "Optimus Prime" and "Roll on" each
need their own small classifier, trained on top of openWakeWord's shared speech embeddings.
Nothing in this repository substitutes a different phrase without saying so.

### Data you need

| Set | What | How much (guideline) |
|---|---|---|
| **Positive (synthetic)** | The phrase spoken by many TTS voices, speeds and pitches. openWakeWord's pipeline generates these with Piper TTS | thousands of clips per phrase |
| **Positive (real, yours)** | You saying the phrase: normal, quiet, loud, tired, near and far from the laptop, different rooms | 50–200 clips per phrase, 1–2 s each, 16 kHz mono WAV |
| **Negative (generic)** | Speech, music and noise that do *not* contain the phrase. The official pipeline uses pre-computed features from large public datasets | many hours |
| **Negative (adversarial)** | Similar-sounding phrases: "optimal time", "optimus", "prime time", "roll over", "rolling", "hold on", "go on" | a few hundred clips |
| **Negative (your environment)** | Your room: typing, fan, TV, music, calls | 1+ hour |
| **Validation** | Real audio *without* the phrase, used to measure false accepts per hour | 1–10 hours |

Augmentation (room reverberation, background noise, volume changes) is part of the training
pipeline and matters a lot for real-world accuracy.

Keep your voice recordings in `recordings/` (git-ignored). They are personal data:
delete them after training if you no longer need them.

### Training workflow

1. **Choose a training tool.** The official notebook is
   `notebooks/automatic_model_training.ipynb` in the openWakeWord repository (Google Colab + GPU).
   ⚠ A community report says it has bit-rotted since 2023 and fails out of the box, and community
   alternatives for local training exist. Check the tool's current state before investing time.
2. **Generate** synthetic positives for each phrase (`optimus prime`, `roll on`) and adversarial negatives.
3. **Add** your own recordings to the positive set.
4. **Train** one model per phrase, then **export to ONNX**.
5. **Install**: copy the files to `models/wakeword/optimus_prime.onnx` and `models/wakeword/roll_on.onnx`.
6. **Tune**: run `python scripts/mic_check.py`, say each phrase 20 times, and note the peak scores.
   Set `wake_threshold` / `activation_threshold` a little below your typical score.
7. **Measure**: leave the app in STANDBY for an hour of normal activity and count false wakes.
   Raise the threshold or `patience_frames` if it wakes by itself. Target fewer than one false wake per hour.
8. **Record the results** (detection rate, false wakes per hour) in `ARCHITECTURE_DECISIONS.md`.
   Only then can this phase claim working custom phrases.

### Alternatives if training is not practical

| Option | Pros | Cons |
|---|---|---|
| faster-whisper keyword spotting (transcribe short windows and match text) | No training, recognises any phrase immediately | Much higher CPU use; ~0.5–1 s latency; adds about 100 MB of model |
| Picovoice Porcupine custom keyword | Very accurate, trained in minutes online | Account and access key required; free tier has limits; not open source |
| Vosk grammar-restricted recognition | Offline, no training | Larger model, more false positives than a dedicated detector |

Each one can be a new `WakeWordProvider`, with no other code changes.

## 6. Installation

```powershell
.\.venv\Scripts\Activate.ps1
pip install -e ".[voice,dev]"                       # numpy, sounddevice, openwakeword (+onnxruntime)
python scripts/download_wakeword_models.py           # shared feature models (required)
python scripts/download_wakeword_models.py --stand-in  # optional: hey_jarvis / hey_mycroft
```

## 7. Microphone setup

1. Windows **Settings → Privacy & security → Microphone**: turn on *Microphone access* and
   *Let desktop apps access your microphone*.
2. `python scripts/list_microphones.py` lists devices and checks the 16 kHz format.
3. To pick a non-default mic, set `[audio] device = "1"` (index) or `device = "USB"` (part of
   the name) in `config/settings.toml`, `settings.local.toml`, or `OPTIMUS_AUDIO_DEVICE` in `.env`.

## 8. How to run

```powershell
python -m app.main
```
* **With custom models:** the app starts **hidden in the system tray** (coloured dot) and
  listens. Say the wake phrase and the window appears.
* **Without models:** the window opens, shows *"Wake engine: unavailable: … not found"*, and
  the SIMULATION panel drives the same workflow.
* **Stand-in testing** (real audio, generic phrases): create `config/settings.local.toml`:
  ```toml
  [wake_word]
  wake_model = "models/openwakeword/hey_jarvis_v0.1.onnx"
  activation_model = "models/openwakeword/hey_mycroft_v0.1.onnx"
  ```
  The UI then shows **STAND-IN models** in amber: say "hey jarvis", then "hey mycroft".

Controls: **Mic OFF/ON** button (closes the microphone completely), tray menu (show window,
microphone, emergency stop, quit), **Quit** button. Closing the window hides it to the tray.

## 9. How to test

Automated (no microphone needed):
```powershell
pytest                                   # everything (~5 s)
pytest tests/unit/test_voice_activation.py -v
```

| Requirement | Tests |
|---|---|
| 1 Audio configuration | `test_audio_config_and_devices.py` (format, compatibility, invalid settings) |
| 2 Device selection | `test_audio_config_and_devices.py` (default, index, name, missing) |
| 3 Capture lifecycle | `test_audio_capture.py` (start/stop/restart, single stream, release) |
| 4 Provider interface | `test_wake_word_engine.py`, `test_openwakeword_provider.py` (real models if downloaded) |
| 5 First phrase | `test_voice_activation.py::test_first_phrase_opens_interface_but_does_not_activate` |
| 6 Second phrase | `test_voice_activation.py::test_full_two_stage_activation` |
| 7 ROLL ON ignored in STANDBY | `test_roll_on_is_ignored_in_standby`, `test_disabled_phrase_never_triggers` |
| 8 No ACTIVE before 2nd phrase | `test_active_is_not_reachable_before_the_second_phrase` |
| 9 Duplicate prevention | `test_one_long_wake_utterance_triggers_once`, `test_cooldown_prevents_duplicate_detections` |
| 10 Invalid transitions | `test_phase2_services.py::test_invalid_activation_shortcuts_raise`, `test_app_state.py` |
| 11 Mic disconnection | `test_disconnection_mid_stream_reconnects`, `test_microphone_disconnection_is_reported_and_recovered` |
| 12 Shutdown & cleanup | `test_shutdown_releases_microphone_and_threads`, integration test |

### Manual hardware test procedure

Each step lists its expected result.

| # | Step | Expected |
|---|---|---|
| 1 | `python scripts/list_microphones.py` | Your mic is listed with `16 kHz mono = yes` |
| 2 | `python scripts/mic_check.py`, then speak | The level bar moves. No `SILENT` status. 0 dropped chunks |
| 3 | Set up stand-in config (section 8), run `mic_check.py`, say "hey jarvis" 10× | Wake score peaks above 0.5 most times |
| 4 | `python -m app.main` (stand-in config) | Tray icon appears and the window stays hidden. Log: `Listening for: ['wake']` |
| 5 | Say "hey mycroft" (the activation stand-in) | Nothing happens (ignored in STANDBY) |
| 6 | Say "hey jarvis" | The window appears with "System awakened." and the state shows INTERFACE_READY |
| 7 | Wait 30 s | Returns to STANDBY |
| 8 | Say "hey jarvis", then "hey mycroft" | "Roll on. Systems active.", then ACTIVE, "Assistant ready.", Speaker check: BYPASSED |
| 9 | Unplug a USB mic (or disable it in Sound settings) during STANDBY | Microphone: disconnected/unavailable, with a message. State stays STANDBY |
| 10 | Plug it back in | Within a few seconds: connected. Wake still works |
| 11 | Turn Windows microphone privacy off | After 3 s: SILENT warning or unavailable |
| 12 | Press Mic OFF | Microphone: stopped. The Windows mic-in-use indicator disappears |
| 13 | Emergency stop, then Resume | Mic closes, then reopens in STANDBY |
| 14 | Tray → Quit | Process exits. The Windows mic indicator disappears |
| 15 | Steps 4–8 with your **trained** models and the real phrases | Same results. Record detection rate and false wakes per hour |

## 10. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| "wake model not found" | Expected until custom models are trained (section 5), or use stand-in mode |
| "Feature model not found" | `python scripts/download_wakeword_models.py` |
| "openwakeword is not installed" | `pip install -e ".[voice]"` |
| Microphone: unavailable, "No microphone found" | Check Windows microphone privacy settings and the cable. `list_microphones.py` |
| Microphone: silent | Hardware mute switch, or Windows privacy blocks desktop apps |
| "Cannot open … at 16000 Hz" | Choose the device through MME (the default). Try the "Sound Mapper" device (index 0) |
| Wakes by itself | Raise the threshold (e.g. 0.6–0.7) or set `patience_frames = 2` |
| Never wakes | `mic_check.py`: if your peak score is 0.3, set the threshold to about 0.25. Check that the right mic is selected |
| Window appears but stays behind other windows | Windows focus-stealing protection. Click the taskbar flash or the tray icon |
| App "disappeared" after closing the window | It is in the tray (hide-to-tray). Use tray → Quit |
| Voice ERROR state | Model inference failed 3×. See `data/logs/optimus.log`, then press Resume |

## 11. Known limitations

* Real phrases are untested until custom models are trained. Stand-in models only prove the pipeline.
* Speaker verification is bypassed. Anyone can activate the assistant by voice in Phase 2.
* The microphone is closed in ACTIVE, because no command recogniser exists yet. Sleep is by button only.
* Only the default Windows host API (MME) is listed. WASAPI exclusive mode is not used.
* Device re-scanning uses sounddevice's private `_terminate()/_initialize()` (the documented workaround).
* SILENT detection only catches exact digital silence, not a very quiet microphone.
* Verification runs synchronously; Phase 3 must move real verification to a worker thread.
* Windows may refuse to bring the window to the foreground. It appears, but focus can stay elsewhere.
