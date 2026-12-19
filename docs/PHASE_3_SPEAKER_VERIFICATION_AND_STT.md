# Phase 3: Speaker Verification & Speech-to-Text

Phase 3 adds two capabilities on top of the Phase 2 voice activation:

1. **Speaker verification.** After "ROLL ON!", the assistant checks that the person speaking
   is the enrolled owner before it becomes ACTIVE.
2. **Speech-to-text.** While ACTIVE, the owner's sentences are turned into text and shown in
   the window ("Recognized: Open Google Chrome.").

Everything runs **locally on the CPU**. Audio is never uploaded and never saved to disk.
**Nothing is executed:** a recognized sentence is only displayed. The command system is a
later phase.

---

## 1. Status

| Item | Status |
|---|---|
| Voice enrollment (5 prompted sentences, quality checks, consistency check) | ✅ implemented, tested with fakes and with real models on synthetic voices |
| Encrypted voice profile (Windows DPAPI), re-enrollment, deletion | ✅ implemented and tested |
| Speaker verification after "ROLL ON!" (SpeechBrain ECAPA) | ✅ implemented, tested with real models on synthetic voices |
| Every ACTIVE sentence checked against the owner before transcription | ✅ implemented and tested |
| Speech-to-text (faster-whisper `base.en`, int8, CPU) | ✅ implemented, tested with the real model on synthetic speech |
| Transcripts in the desktop UI (display only) | ✅ implemented and tested (UI offscreen) |
| Voice Settings dialog (enroll, model, language, threshold) | ✅ implemented |
| **Enrollment and verification with YOUR voice on a real microphone** | ⏳ **needs you**: section 13 |
| Wake phrases "OPTIMUS PRIME" / "ROLL ON" | ⛔ still need trained models (Phase 2 guide). Use the SIMULATION panel to trigger them. |
| Anti-spoofing (detecting recordings or cloned voices) | ❌ not implemented, see section 11 |
| Executing commands | ❌ deliberately not in Phase 3 |

**Speaker verification is real. There is no bypass.** The Phase 2 `bypass` mode was removed.
An unavailable model, a missing or corrupted profile, a timeout or any error all mean
**not verified**. A developer-only `simulated` mode still exists. It must be switched on in
the configuration, and the window shows it as "SIMULATED" everywhere.

## 2. How it works

```
STANDBY ──"OPTIMUS PRIME!"──▶ INTERFACE_READY ──"ROLL ON!"──▶ AUTHENTICATING
                                                                 │ "Say a short sentence to verify your voice"
                                                                 ▼
                        microphone ─▶ one sentence ─▶ speaker check (vs enrolled profile)
                                                                 │
                     score ≥ threshold ─▶ ACTIVE        score < threshold ─▶ INTERFACE_READY
                                                                              (say "ROLL ON!" again;
                                                                               3 failures ─▶ STANDBY)
ACTIVE:  sentence ─▶ speaker check ─▶ owner? ─▶ faster-whisper ─▶ "Recognized: …" (displayed only)
                                   └─ not owner ─▶ ignored ("speaker not verified")
```

**No new application states were added.** Enrollment, "verifying" and "processing speech"
are *statuses* shown in the window. They are not states of the state machine. The existing
transitions already expressed everything Phase 3 needs (AUTHENTICATING → ACTIVE, or back
to INTERFACE_READY / STANDBY).

## 3. Architecture

```
                       ┌──────────────────────── voice-worker thread ───────────────────────┐
microphone ─▶ AudioCapture ─▶ VoiceActivationController
              (Phase 2)        │ mode = mode_for_state(state)  (+ ENROLLMENT when requested)
                               ├─ WAKE_PHRASE  ─▶ WakeWordEngine ─▶ Wake/ActivationPhraseDetected
                               └─ VERIFICATION / DICTATION / ENROLLMENT
                                     ─▶ UtteranceSegmenter ─▶ Utterance (in memory)
                                     ─▶ UtteranceRouter  (application layer)
                       └───────────────────────────────────────────────────────────────────┘
UtteranceRouter ─▶ SpeakerVerificationService │ SpeakerEnrollmentService │ SpeechRecognitionService
                        └──────── jobs ─▶ BackgroundWorker "voice-inference" (one thread, both models)
                                             ├─ EmbeddingSpeakerVerifier ─▶ SpeechBrainEcapaEmbedder
                                             └─ FasterWhisperTranscriber
results ─▶ EventBus events ─▶ ActivationService (state) · AuditService · QtEventBridge ─▶ MainWindow
```

| Module | Layer | Role |
|---|---|---|
| `app/domain/models/voice.py` | domain | `ListeningMode` + `mode_for_state()`: what the mic is used for in each state |
| `app/domain/events/voice_events.py` | domain | the Phase 3 events (no event carries audio) |
| `app/core/interfaces/utterance.py` | core | `Utterance` (one sentence, in memory) and `UtteranceSink` |
| `app/core/interfaces/speaker_verification.py` | core | `SpeakerVerifier`, `SpeakerProfileManager`, `SpeechModel` |
| `app/core/interfaces/speech_recognition.py` | core | `SpeechTranscriber`, `Transcript` |
| `app/core/interfaces/data_protection.py` | core | `DataProtector` (encryption at rest) |
| `app/core/background_worker.py` | core | the single `voice-inference` thread |
| `app/voice/utterance_segmenter.py` | voice | cuts the stream into sentences, measures quality |
| `app/voice/voice_activation.py` | voice | **extended** Phase 2 controller: now routes sentence modes too |
| `app/voice/speaker_verification/` | voice | `ecapa_embedder.py`, `profile_store.py`, `verifier.py` |
| `app/voice/speech_recognition/` | voice | `faster_whisper_transcriber.py`, `transcript_filter.py` |
| `app/application/services/speaker_verification_service.py` | application | **rewritten** Phase 2 hook: real verification during AUTHENTICATING |
| `app/application/services/speaker_enrollment_service.py` | application | enrollment workflow and who may enroll |
| `app/application/services/speech_recognition_service.py` | application | ACTIVE sentences: speaker check → transcript |
| `app/application/services/utterance_quality.py` | application | when a sentence is good enough, per purpose |
| `app/application/services/utterance_router.py` | application | delivers each sentence to the right service |
| `app/infrastructure/security/dpapi.py` | infrastructure | Windows DPAPI encryption (ctypes, no new dependency) |
| `app/infrastructure/configuration/local_overrides.py` | infrastructure | Voice Settings → `config/settings.local.toml` |
| `app/ui/windows/voice_settings_dialog.py` | ui | enrollment and model/language settings |

The dependency rules are unchanged:
* The voice modules know nothing about application services. They hand sentences to an
  `UtteranceSink`.
* The services know nothing about SpeechBrain or Whisper. They use the core interfaces.
* The UI only calls services and displays events.

**Why one inference thread?** Your laptop has 4 CPU cores. Running both models at the same
time would slow both down. A single worker also guarantees that each model is used by
only one thread. If the CPU falls behind, the *oldest* waiting job is dropped, so the
assistant reacts to what you said most recently.

## 4. Listening modes

| State | Microphone mode | What happens to the audio |
|---|---|---|
| STANDBY | WAKE_PHRASE | scored for "OPTIMUS PRIME" (if the wake model exists, otherwise the mic is closed) |
| INTERFACE_READY | WAKE_PHRASE | scored for "ROLL ON" |
| AUTHENTICATING | VERIFICATION | one sentence → speaker check |
| ACTIVE | DICTATION | sentences → speaker check → transcript |
| user pressed *Enroll my voice* | ENROLLMENT | sentences → enrollment samples |
| every other state, or Mic OFF | OFF | microphone **closed** |

`ListeningModeChanged` reports the mode, and the window's **Listening** row shows it
("LISTENING…", "HEARING SPEECH…").

## 5. Sentence detection (`UtteranceSegmenter`)

Each 80 ms frame gets a loudness in dBFS (0 is the loudest possible signal, about -90 is
silence). The segmenter tracks the room's background level. A frame counts as speech when
it is both:
* `speech_above_noise_db` (10 dB) louder than the background, and
* louder than `min_speech_dbfs` (-45 dBFS).

A sentence:
* starts after 2 loud frames, and includes 240 ms of audio from just before, so the first
  syllable is kept;
* ends after `end_silence_seconds` (0.7 s) of quiet;
* is cut at `max_utterance_seconds` (15 s).

Blips shorter than 0.3 s (clicks, coughs) are discarded.

Every sentence carries measurements, and each purpose has its own minimum
(`utterance_quality.py`):

| | Speech needed | Level | Noise margin | Clipping |
|---|---|---|---|---|
| Enrollment (strictest) | 1.5 s | ≥ -45 dBFS | ≥ 10 dB | ≤ 1 % |
| Verification | 1.0 s | ≥ -45 dBFS | ≥ 8 dB | ≤ 1 % |
| Speech-to-text | 0.3 s | ≥ -45 dBFS | ≥ 6 dB | ≤ 1 % |

A verification sentence that is too short is **not** counted as a failed attempt. That can
happen, for example, when the tail end of "ROLL ON" is picked up. The window asks for a
full sentence instead.

## 6. Voice enrollment

1. Open **Voice Settings** (button in the window footer). On first start without a profile
   it opens automatically.
2. Press **Enroll my voice**. The microphone switches to ENROLLMENT mode.
3. Read each sentence shown, at your normal distance and volume. Each sample is checked.
   If it is too short, quiet, distorted or noisy, it is rejected with the reason, and you
   read the same sentence again.
4. After 5 good samples, the speaker model turns each sentence into a **voiceprint**
   (an *embedding*: 192 numbers that describe how a voice sounds).
5. **Consistency check:** each sample is compared with the average of the *other* samples.
   If any sample does not match (below `min_enrollment_consistency`, 0.5), enrollment fails
   and nothing is saved. This stops a mixed enrollment, such as someone else reading two
   of the sentences.
6. The average voiceprint is saved, **encrypted**, to `data/voice_profile.bin`. The
   recordings themselves are discarded.

**Who may enroll:**
* The **first** enrollment is allowed whenever no profile exists. You can do it from
  STANDBY.
* **Re-enrolling or deleting** an existing profile is allowed only while ACTIVE, after a
  **real** speaker check. So someone at your keyboard cannot replace your voice.
* The assistant never enrolls from ordinary conversation.

## 7. Speaker verification

The verification sentence's voiceprint is compared with the profile using **cosine
similarity**:
* 1.0 means the same direction;
* about 0 means unrelated voices.

A score of at least `speaker_verification.threshold` (default **0.45**) means
**IDENTITY VERIFIED**.

Measured on this machine with two Windows text-to-speech voices. Voice A was enrolled;
voice B was a different "person".

| Sentence | Score | Result |
|---|---|---|
| Voice A, new sentence (2.2 s) | 0.87 | verified |
| Voice A, short sentence (1.5 s) | 0.74 | verified |
| Voice B, three sentences | 0.20 – 0.22 | rejected |

Human voices vary more than synthetic ones: a cold, a different microphone, or shouting
all lower your score. **Calibrate with your own voice** (section 13, step 6).
* A **higher** threshold accepts fewer impostors but rejects you more often.
* A **lower** threshold accepts you more easily, and impostors too.

**Failure messages you may see:**
* "VOICE PROFILE NOT ENROLLED"
* "Voice does not match the enrolled owner"
* "No speech heard" (nothing said within 10 s of "ROLL ON")
* "Speaker verification unavailable: …"
* "VOICE PROFILE UNUSABLE … please re-enroll" (corrupted or tampered file, or a profile
  made with a different model)

While ACTIVE, **every sentence** is checked the same way before transcription
(`verify_each_utterance = true`). Other people's speech is ignored with "speaker not
verified".

## 8. How faster-whisper works here

Whisper is a speech-recognition model trained on 680,000 hours of audio. **faster-whisper**
runs it on the CTranslate2 engine, which is about 4 times faster than the original on a CPU.
In this application:

* **Model:**
  * `base.en` (English-only, 145 MB) by default;
  * `tiny.en`, `small.en`, `medium.en`, or the multilingual `tiny` / `base` / `small` /
    `medium`, selectable in Voice Settings.
* **int8 weights:** numbers are stored in 8 bits instead of 32, giving about 4 times less
  memory and faster CPU inference with almost the same accuracy.
* **Offline only:**
  * loaded from `models/whisper/<model>` with `local_files_only=True`;
  * Hugging Face offline mode is forced on at runtime.
* **One sentence at a time:**
  * the in-memory sentence is passed as a float32 array;
  * `condition_on_previous_text=False`, so a mistake cannot repeat into later sentences;
  * the built-in **Silero VAD** (`vad_filter=True`) removes non-speech inside a sentence.
* **Hallucination filter:** on noise, Whisper sometimes "hears" "Thank you." or "Thanks for
  watching!" (it was trained on subtitles). A transcript that consists only of such a
  phrase, or of "[Music]" and similar, is treated as no speech.
* **Duplicates:** identical text within 3 s is shown once.
* **Timeouts:** a CTranslate2 call cannot be interrupted safely. Results that take longer
  than `timeout_seconds` (20 s) are discarded, with advice to pick a smaller model.
  Sentences are capped at 15 s.
* **Language:**
  * `language = "en"` by default;
  * multilingual models accept another code (e.g. `"de"`), or `""` to auto-detect;
  * English-only `.en` models refuse other languages at startup with a clear error.

## 9. Installation and models

```powershell
.\.venv\Scripts\Activate.ps1
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu   # CPU build (smaller)
pip install -e ".[voice,speech,dev]"
python scripts/download_speech_models.py        # shows each file's size, asks before downloading
```

| Package | Why it is needed | License |
|---|---|---|
| `faster-whisper` 1.2 (+ ctranslate2, tokenizers, huggingface_hub, av) | speech-to-text engine | MIT |
| `speechbrain` 1.1 | ECAPA speaker-embedding model | Apache-2.0 |
| `torch` / `torchaudio` (CPU) | required by SpeechBrain | BSD-style |

| Model | Size | Source | License |
|---|---|---|---|
| ECAPA-TDNN speaker model | 89 MB | `speechbrain/spkrec-ecapa-voxceleb` | Apache-2.0 |
| Whisper `base.en` | 148 MB | `Systran/faster-whisper-base.en` | MIT |

Installed on this machine: torch 2.16.0+cpu, torchaudio 2.11.1+cpu, speechbrain 1.1.2,
faster-whisper 1.2.1, ctranslate2 4.9.4.
* torchaudio 2.11 is the newest torchaudio published for CPU. It works with torch 2.16 for
  everything used here: the real-model tests pass.
* The download script is the **only** network access in Phase 3.

To use another Whisper model:
1. Run `python scripts/download_speech_models.py --whisper small.en`.
2. Choose the model in Voice Settings (or set it in `settings.local.toml`).
3. Restart.

## 10. Configuration (`config/settings.toml`)

```toml
[audio]                         # sentence detection
min_speech_dbfs = -45.0
speech_above_noise_db = 10.0
end_silence_seconds = 0.7
max_utterance_seconds = 15.0

[speaker_verification]
mode = "speechbrain"            # or "simulated" (developer only)
model_dir = "models/speechbrain/spkrec-ecapa-voxceleb"
profile_file = "voice_profile.bin"   # in the data folder, DPAPI-encrypted
threshold = 0.45
min_enrollment_consistency = 0.5
enrollment_samples = 5
sample_timeout_seconds = 10.0
min_sample_seconds = 1.0
verify_each_utterance = true

[speech_recognition]
enabled = true
model = "base.en"
models_dir = "models/whisper"
language = "en"
compute_type = "int8"           # int8, int8_float32, float32
beam_size = 5
cpu_threads = 0                 # 0 = automatic
timeout_seconds = 20.0
duplicate_window_seconds = 3.0
```

Voice Settings writes the model, language and threshold to the git-ignored
`config/settings.local.toml`. The changes apply after a restart.

Environment overrides: `OPTIMUS_SPEAKER_VERIFICATION_MODE` and `OPTIMUS_WHISPER_MODEL`.

## 11. Privacy and security

**What is stored:**
* One averaged voiceprint (192 numbers) plus date and sample count, encrypted with
  **Windows DPAPI** in `data/voice_profile.bin`.
* The audit log records verification results, scores and enrollment events.
* **Transcripts are not audited and not logged.** The log records only their length.

**What is never stored:** audio (enrollment, verification or speech), transcripts on disk,
or anything outside this computer.

**DPAPI:**
* The encryption key comes from your Windows login, so there is no password in the project
  to leak.
* Another Windows account, or a copy of the file on another computer, cannot decrypt it.
* A modified file fails to decrypt, and verification then fails safely.
* It does **not** protect against malware running as *your* user.

**Limitations of speaker verification.** It is a probability, not proof of identity.

| Risk | What it means | Mitigation now | Possible later |
|---|---|---|---|
| **Replay attack** | someone plays a recording of your voice | none (an ECAPA model cannot tell a recording from a live voice) | anti-spoofing model (e.g. ASVspoof-trained), random challenge phrases |
| **Voice cloning** | AI-generated speech in your voice | none | anti-spoofing, liveness challenge |
| **Similar voices** (relatives, twins) | can score above the threshold | raise the threshold after calibration | more enrollment data |
| **False rejection** | cold, noise, new microphone, distance | re-try (3 attempts), re-enroll on the new microphone | adaptive profile updates |
| **First enrollment** | whoever enrolls first becomes the owner | enroll yourself right after installing | require a Windows login check before enrolling |

Because of these limits:
* the assistant will **not** perform sensitive actions on voice alone in later phases, as
  required in Phase 1;
* the emergency stop always works;
* the command phase must keep confirmations for sensitive operations.

## 12. Tests

```powershell
pytest                                              # everything (about 15 s)
pytest tests/integration/test_phase3_pipeline.py    # Phase 3 end to end (fake hardware and models)
pytest tests/integration/test_real_speech_models.py # REAL models on synthetic speech (skips if not downloaded)
```

Automated tests use a fake microphone, fake wake-word model, fake speaker embedder, fake
transcriber and fake encryption. They need no microphone and no models, except the
real-model file, which skips itself when models are missing.

| Required test | Test(s) |
|---|---|
| 1. Successful enrollment | `test_01_successful_voice_enrollment` |
| 2. Failed enrollment (poor audio) | `test_02_poor_audio_is_rejected_during_enrollment`, `test_02b_mixed_voices_do_not_create_a_profile`, `test_quality_rules` |
| 3. Successful verification | `test_03_owner_is_verified_and_activates`, `test_full_two_stage_activation_with_verified_speaker` |
| 4. Failed verification | `test_04_stranger_is_rejected_and_stays_inactive`, `test_three_failed_attempts_return_to_standby` |
| 5. Missing profile | `test_05_missing_profile_never_activates`, `test_missing_profile_is_not_verified` |
| 6. Successful transcription | `test_06_owner_speech_is_transcribed_and_displayed`, real: `test_real_whisper_transcribes_speech_and_ignores_noise` |
| 7. Empty audio | `test_07_empty_transcript_is_reported`, `test_silence_and_background_noise_produce_nothing` |
| 8. Noise / unusable audio | `test_08_noise_and_strangers_are_not_transcribed`, `test_whisper_hallucinations_are_rejected` |
| 9. Model unavailable | `test_09_missing_speaker_model_fails_safe`, `test_09b_speech_model_load_failure_is_reported` |
| 10. Microphone disconnection | `test_10_microphone_disconnection_while_active` |
| 11. UI responsive during inference | `test_11_ui_stays_responsive_during_slow_inference` |
| 12. Unverified cannot enter ACTIVE | `test_12_unverified_speakers_can_never_reach_active`, `test_simulated_verification_is_ignored_unless_simulated_mode` |
| 13. No desktop commands | `test_13_recognized_speech_never_executes_commands`, `test_13b_app_code_contains_no_command_execution` |
| 14. Clean shutdown | `test_14_shutdown_releases_microphone_models_and_threads` |

## 13. Manual microphone test (with your voice)

Automated tests cannot speak. Do this once, then after any change of microphone or threshold.
Wake phrases are not trained yet, so trigger them with the **SIMULATION** panel. The
verification and speech steps use the **real microphone**.

1. `python -m app.main`. The window opens and **Voice Settings** opens automatically
   ("VOICE PROFILE NOT ENROLLED").
   * Check: the Speech row shows "faster-whisper base.en ready", and the Speaker check row
     shows "ready" after a few seconds.
2. Press **Enroll my voice** and read the 5 sentences.
   * Check: a cough or a one-word answer is rejected with a reason.
   * Check: "ENROLLMENT COMPLETE" appears with 5 similarity numbers (note them).
3. Close the dialog. Press *Simulate "OPTIMUS PRIME!"*, then *Simulate "ROLL ON!"*.
   * Check: "VERIFYING SPEAKER…" appears.
   * Say "Optimus Prime, it is me." The result should be **IDENTITY VERIFIED (score …)**
     and the state ACTIVE.
4. Say "Open Google Chrome."
   * Check: "PROCESSING SPEECH…", then **Recognized: Open Google Chrome.**, and Chrome
     does **not** open.
5. Say a few other sentences.
   * Check: they appear within about 1 s. Coughs and clicks do not produce text.
6. **Calibration.** Run `python scripts/speech_check.py --seconds 60`. Speak 5 sentences,
   then let another person speak 5. Note both score ranges, and pick a threshold between
   them in Voice Settings.
7. **Impostor test.** Let another person do step 3.
   * Check: **IDENTITY VERIFICATION FAILED**, back to INTERFACE_READY. After 3 failures,
     back to STANDBY.
8. While ACTIVE, let another person speak.
   * Check: "Ignored: speaker not verified", and no transcript.
9. **Silence test.** Simulate both phrases, then say nothing for 10 s.
   * Check: "No speech heard", not verified.
10. **Unplug the microphone** while ACTIVE (USB microphone, or disable the device).
    * Check: Microphone "disconnected", the state stays ACTIVE.
    * Plug it back in. Check: it reconnects and speech works again.
11. **Mic OFF** while ACTIVE.
    * Check: the microphone is closed, and Windows' microphone indicator disappears.
12. **EMERGENCY STOP** while speaking.
    * Check: SUSPENDED, microphone closed, and no transcript appears afterwards.
13. **Re-enrollment.** Activate with your voice, then Voice Settings → Re-enroll works.
    * Try re-enrolling *without* activating. Check: it is refused.
14. **Quit.** Check: the process exits within a few seconds and the microphone indicator
    disappears.
15. **Privacy.** Look in `data/`. Check: there is no `.wav` file. `voice_profile.bin` is not
    readable text, and `optimus.log` contains no transcript text.

## 14. CPU performance (measured, i5-10300H, 4 cores, 24 GB RAM)

| Step | Time |
|---|---|
| Load speaker model (first time per start, in background) | ~3.8 s |
| Load Whisper `base.en` int8 | ~0.5 s |
| Verify one sentence | 0.15 – 0.4 s |
| Build the profile from 5 sentences | ~1.7 s |
| Transcribe a 1.5 – 5 s sentence (`base.en`, beam 5) | 0.7 – 0.85 s |

Models load in the background after start, and the window is usable immediately. On a
slower PC:
* choose `tiny.en`;
* or set `beam_size = 1` (faster, slightly less accurate).

`small.en` is more accurate but roughly three times slower. The real-model tests measure
nothing about *your* voice, so check speed with `scripts/speech_check.py`.

## 15. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| "Speaker model not installed" / "Speech model not installed" | run `python scripts/download_speech_models.py` |
| "Speaker verification unavailable" and you can never activate | that is the safe behaviour: fix the model, then restart |
| Your own voice is rejected | check the score with `speech_check.py`; quieter room; re-enroll on the microphone you use; lower the threshold slightly (e.g. 0.40) |
| Samples always "Too quiet" | raise the Windows microphone level (Settings → System → Sound → Input) |
| Samples always "Too much background noise" | fans or music: move away, or lower `speech_above_noise_db` slightly |
| Sentences are cut in the middle | speak without long pauses, or raise `end_silence_seconds` to 1.0 |
| "VOICE PROFILE UNUSABLE" | the file was moved from another Windows account or edited: re-enroll |
| Transcription is slow or "took too long" | smaller model (`tiny.en`) or `beam_size = 1` |
| Wrong words | try `small.en`; speak closer to the microphone |

## 16. Implemented vs. simulated

| Feature | Real | Simulated / missing |
|---|---|---|
| Wake phrases | engine real (Phase 2) | custom models untrained → SIMULATION buttons |
| Speaker verification | **real** (ECAPA, encrypted profile) | `mode = "simulated"` exists for development only, labelled everywhere |
| Speech-to-text | **real** (faster-whisper) | none |
| Commands | none | not implemented (later phase) |
| Anti-spoofing | none | not implemented |

### Changes to Phase 1 / 2 code (and why)

* **`speaker_verification.mode = "bypass"` removed.** Phase 3's rule is that an unverified
  speaker must never activate. An old config containing "bypass" now stops at startup
  with an explanation. `SpeakerVerificationCompleted.bypassed` was replaced by `message`.
* **`ActivationService` ignores SIMULATION verification results** unless `mode = "simulated"`,
  so a button can never authenticate anyone.
* **`VoiceActivationController` extended, not duplicated.** The single microphone owner now
  also serves the sentence modes. `ListeningPhrasesChanged` became `ListeningModeChanged`
  (mode plus phrases).
* **Voice works without wake-word models.** The microphone is still used for enrollment,
  verification and speech-to-text, so Phase 3 can be tested before the phrase models are
  trained.
* **The app starts hidden only if a profile is enrolled**, and Voice Settings opens on first
  run.
* **ADR-006 changed:** verification uses a sentence spoken after "ROLL ON" rather than the
  "ROLL ON" audio itself. See ADR-022.
