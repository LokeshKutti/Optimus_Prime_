# Phase 3: Speaker Verification & Speech-to-Text

Phase 3 adds these capabilities on top of the Phase 2 voice activation:

1. **Hearing the phrases.** "OPTIMUS PRIME" and "ROLL ON" are recognized by the local speech
   model when no trained wake-word models are installed (the normal case today).
2. **Speaker verification.** The "ROLL ON" recording itself is checked against the enrolled
   voices before the assistant becomes ACTIVE. Nothing extra has to be said.
3. **Speech-to-text.** While ACTIVE, short instructions ("Open Chrome") are turned into text
   and shown in the window ("Recognized (Alex): Open Chrome.").
4. **Named voice profiles.** Several people can be enrolled on one computer. The first one is
   the **owner**; only the verified owner can add or remove people.

Everything runs **locally on the CPU**. Audio is never uploaded and never saved to disk.
**Nothing is executed:** a recognized instruction is only displayed. The command system is
a later phase.

---

## 1. Status

| Item | Status |
|---|---|
| Phrases heard by speech recognition (no wake-word models needed) | ✅ implemented, tested with fakes and with the real model on synthetic voices |
| Verification on the "ROLL ON" recording itself (no extra sentence) | ✅ implemented and tested |
| Enrollment script: activation phrase, short commands, 2 sentences (17 recordings since Phase 4) | ✅ implemented, tested with fakes and real models |
| Short commands verified reliably (synthetic voices) | ✅ measured, see section 7 |
| App names spelled correctly ("Open Chrome", "Open Brave", "Open Edge") | ✅ measured, see section 8 |
| Named profiles: owner / members, add, re-enroll, remove, permission rules | ✅ implemented and tested |
| Voice profiles window (count, names, who is verified), from the window and the tray | ✅ implemented and tested (UI offscreen) |
| Encrypted profiles (Windows DPAPI); old single-profile file still read | ✅ implemented and tested |
| Every ACTIVE instruction checked against the enrolled voices | ✅ implemented and tested |
| Speech-to-text (faster-whisper `base.en`, int8, CPU) | ✅ implemented and tested |
| Enrollment and verification with the owner's voice on a real microphone | ✅ tested by the owner after re-enrolling: phrase and short commands work as expected; long free-form sentences still contain word errors with `base.en` (accent, unknown names) |
| Anti-spoofing (detecting recordings or cloned voices) | ❌ not implemented, see section 11 |
| Executing commands | ❌ deliberately not in Phase 3 |

**Speaker verification is real. There is no bypass.** An unavailable model, a missing or
corrupted profile, a timeout or any error all mean **not verified**. A developer-only
`simulated` mode exists. It must be switched on in the configuration, and the window labels
it "SIMULATED" everywhere.

## 2. How it works

```
STANDBY ──"Optimus Prime, roll on"──▶ INTERFACE_READY ──▶ AUTHENTICATING
            (one breath, or two                              │ the SAME "roll on" recording
             separate phrases)                               ▼
                                         speaker check against every enrolled profile
                                                             │
                     best score ≥ threshold ─▶ ACTIVE ("Welcome, Alex.")
                     best score < threshold ─▶ INTERFACE_READY (say "Roll on" again;
                                                                 3 failures ─▶ STANDBY)
ACTIVE:  instruction ─▶ faster-whisper ─▶ words? ─▶ speaker check ─▶ enrolled? ─▶ "Recognized (Alex): …"
                                       └─ no words: "No words recognized"   └─ no: text discarded
```

* **No extra sentence.** The audio in which "ROLL ON" was heard is the verification sample.
* **Fallback.** If there is no recording of the phrase (the SIMULATION button, or a future
  wake-word engine that gives no audio), the window asks: *Say "Optimus Prime, roll on" once
  more to verify your voice.*
* **No new application states.** Enrollment, "verifying" and "processing speech" are
  *statuses* shown in the window, not states of the state machine.

## 3. Architecture

```
                       ┌──────────────────────── voice-worker thread ───────────────────────┐
microphone ─▶ AudioCapture ─▶ VoiceActivationController
              (Phase 2)        │ mode = mode_for_state(state)  (+ ENROLLMENT when requested)
                               ├─ WAKE_PHRASE with trained models ─▶ WakeWordEngine ─▶ phrase events
                               └─ every other mode (and WAKE_PHRASE without models)
                                     ─▶ UtteranceSegmenter ─▶ Utterance (in memory)
                                     ─▶ UtteranceRouter  (application layer)
                       └───────────────────────────────────────────────────────────────────┘
UtteranceRouter ─▶ PhraseSpottingService │ SpeakerVerificationService │ SpeakerEnrollmentService │ SpeechRecognitionService
                        └──────── jobs ─▶ BackgroundWorker "voice-inference" (one thread, both models)
                                             ├─ EmbeddingSpeakerVerifier ─▶ SpeechBrainEcapaEmbedder
                                             └─ FasterWhisperTranscriber
results ─▶ EventBus events ─▶ ActivationService (state) · AuditService · QtEventBridge ─▶ windows
```

| Module | Layer | Role |
|---|---|---|
| `app/domain/models/voice.py` | domain | `ListeningMode`, `mode_for_state()`, `SpeakerRole` (owner / member) |
| `app/domain/events/voice_events.py` | domain | the Phase 3 events (no event carries audio) |
| `app/core/interfaces/utterance.py` | core | `Utterance` (one recording, in memory) and `UtteranceSink` |
| `app/core/interfaces/speaker_verification.py` | core | `SpeakerVerifier`, `SpeakerProfileManager`, `ProfileSummary`, `EnrollmentSample` |
| `app/core/interfaces/speech_recognition.py` | core | `SpeechTranscriber` (with `hotwords` / `prompt`), `Transcript` |
| `app/core/interfaces/data_protection.py` | core | `DataProtector` (encryption at rest) |
| `app/core/background_worker.py` | core | the single `voice-inference` thread |
| `app/voice/utterance_segmenter.py` | voice | cuts the stream into recordings, measures quality |
| `app/voice/voice_activation.py` | voice | the Phase 2 controller, extended: routes recordings in every mode |
| `app/voice/speaker_verification/` | voice | `ecapa_embedder.py`, `profile_store.py` (list of profiles), `verifier.py` (best match) |
| `app/voice/speech_recognition/` | voice | `faster_whisper_transcriber.py`, `transcript_filter.py` |
| `app/application/services/phrase_spotting_service.py` | application | hears the phrases; hands the "ROLL ON" recording to verification |
| `app/application/services/phrase_matcher.py` | application | finds a phrase in a transcript, tolerating small mishearings |
| `app/application/services/speaker_verification_service.py` | application | verification during AUTHENTICATING |
| `app/application/services/speaker_enrollment_service.py` | application | enrollment script, names, who may add / re-enroll / remove |
| `app/application/services/speech_recognition_service.py` | application | ACTIVE instructions: transcript → speaker check |
| `app/application/services/utterance_quality.py` | application | when a recording is good enough, per purpose |
| `app/application/services/utterance_router.py` | application | delivers each recording to the right service |
| `app/infrastructure/security/dpapi.py` | infrastructure | Windows DPAPI encryption (ctypes, no new dependency) |
| `app/infrastructure/configuration/local_overrides.py` | infrastructure | Voice Settings → `config/settings.local.toml` |
| `app/ui/windows/profiles_dialog.py` | ui | the small **Voice profiles** window |
| `app/ui/windows/voice_settings_dialog.py` | ui | speech model, language and threshold |

The dependency rules are unchanged:
* The voice modules know nothing about application services. They hand recordings to an
  `UtteranceSink`.
* The services know nothing about SpeechBrain or Whisper. They use the core interfaces.
* The UI only calls services and displays events.

**Why one inference thread?** The laptop has 4 CPU cores. Running both models at the same
time would slow both down. A single worker also guarantees that each model is used by only
one thread. If the CPU falls behind, the *oldest* waiting job is dropped, so the assistant
reacts to what was said most recently.

## 4. Listening modes

| State | Microphone mode | What happens to the audio |
|---|---|---|
| STANDBY / INTERFACE_READY | WAKE_PHRASE | recordings → speech model → "Optimus Prime" / "Roll on"? (or the trained wake-word engine, if installed) |
| AUTHENTICATING | VERIFICATION | only used when "ROLL ON" left no recording: one recording → speaker check |
| ACTIVE | DICTATION | instructions → transcript → speaker check |
| user pressed *Enroll* / *Add person* | ENROLLMENT | recordings → enrollment samples |
| every other state, or "Turn mic off" | OFF | microphone **closed** |

`activation.phrase_detection` chooses how the phrases are heard:
* `"auto"` (default): trained wake-word models if installed, otherwise the speech model;
* `"wake_word"`: trained models only (the Phase 2 behaviour);
* `"speech"`: always the speech model.

In WAKE_PHRASE mode the transcripts are used **only** for matching the phrases. They are
never shown, logged or stored.

## 5. Recording detection (`UtteranceSegmenter`)

Each 80 ms frame gets a loudness in dBFS (0 is the loudest possible signal, about -90 is
silence). The segmenter tracks the room's background level. A frame counts as speech when
it is both:
* `speech_above_noise_db` (10 dB) louder than the background, and
* louder than `min_speech_dbfs` (-45 dBFS).

A recording:
* starts after 2 loud frames, and includes 240 ms of audio from just before, so the first
  syllable is kept;
* ends after `end_silence_seconds` (0.7 s) of quiet;
* is cut at `max_utterance_seconds` (15 s).

Blips shorter than 0.3 s are discarded. Each purpose has its own minimum
(`utterance_quality.py`):

| | Speech needed | Level | Noise margin | Clipping |
|---|---|---|---|---|
| Enrollment, long sentence | 1.5 s | ≥ -45 dBFS | ≥ 10 dB | ≤ 1 % |
| Enrollment, phrase or command | 0.4 s | ≥ -45 dBFS | ≥ 10 dB | ≤ 1 % |
| Verification | 0.4 s | ≥ -45 dBFS | ≥ 8 dB | ≤ 1 % |
| Phrase spotting, speech-to-text | 0.3 s | ≥ -45 dBFS | ≥ 6 dB | ≤ 1 % |

## 6. Voice enrollment

1. Open **Voice profiles** (button in the window footer, or the tray menu). On first start
   without a profile it opens automatically.
2. Press **Enroll my voice** (first person) or **Add person…**, and type the name.
3. Say each prompt shown, normally. There are 17:
   * "Optimus Prime, roll on." (twice), "Optimus Prime.", "Roll on.";
   * eleven short commands: "Open Chrome.", "Open Edge.", "Open Brave.", "Open Notepad.",
     "Close this window.", "Close Chrome.", "Close this application.", "Close it.",
     "Quit Chrome.", "Open another tab.", "Volume up." (the closing ones were added after the
     Phase 4 voice test: very short closing commands scored below the threshold);
   * two longer sentences.
   A recording that is too short, quiet, distorted or noisy is rejected with the reason, and
   the same prompt is shown again.
4. The speaker model turns each recording into a **voiceprint** (an *embedding*: 192 numbers
   that describe how a voice sounds), and averages them.
5. **Consistency check:** each recording is compared with the average of the *other*
   recordings. Long sentences must reach `min_enrollment_consistency` (0.5); short phrases and
   commands `min_short_enrollment_consistency` (0.35), because short recordings give noisier
   voiceprints. If any recording fails, nothing is saved. This stops a mixed enrollment, such
   as someone else reading some of the prompts.
6. The profile (name, role, average voiceprint) is saved, **encrypted**, to
   `data/voice_profile.bin`. The recordings are discarded.

**Why short commands in enrollment?** The assistant mostly hears short instructions. A
profile built only from long sentences matches one-second commands poorly: on a real
microphone, the first release scored 1.1–1.6 s instructions between 0.07 and 0.64 (threshold
0.45). Including the phrase and short commands raised the enrolled voice's lowest score on
unseen short commands from 0.55 to 0.64 on synthetic voices, while other voices stayed at or
below 0.42.

**Who may do what:**

| Action | Allowed when |
|---|---|
| First enrollment (becomes the **owner**) | no usable profile exists (STANDBY, INTERFACE_READY or ACTIVE) |
| Add a person (a **member**) | ACTIVE, verified by voice as the **owner** |
| Re-enroll | ACTIVE, verified as that person, or as the owner |
| Remove a person | ACTIVE, verified as the owner; the owner's own profile only when it is the last one |

* Names are unique (ignoring case), 1–30 ordinary characters.
* The assistant never enrolls from ordinary conversation.
* Closing the Voice profiles window cancels a running enrollment.

## 7. Speaker verification

The recording's voiceprint is compared with **every** enrolled profile using **cosine
similarity** (1.0 = same direction, about 0 = unrelated voices). The best match wins: a
score of at least `speaker_verification.threshold` (default **0.45**) means **IDENTITY
VERIFIED: name**.

**Every recording is judged on its own.** Audio from different moments is never combined:
the owner's "Optimus Prime" joined to a stranger's "Roll on" scored 0.76–0.81 and would have
let the stranger in. Checked alone, the stranger's "Roll on" scored 0.22–0.35.

Measured with the real model on Windows text-to-speech voices, with band-limited "cheap
microphone" filtering and room noise (David enrolled; Mark, Ravi, Zira and Heera as other
people):

| Recording | Scores | Result |
|---|---|---|
| David, short commands in new speaking styles (0.8–1.9 s) | 0.64 – 0.84 | verified |
| David, "Roll on" alone | 0.65 – 0.68 | verified |
| David, "Optimus Prime, roll on" | 0.84 – 0.89 | verified |
| Mark / Ravi / Zira / Heera, short commands | ≤ 0.42 | rejected |
| Mark / Ravi / Zira / Heera, the phrase | ≤ 0.37 | rejected |

Human voices vary more than synthetic ones: a cold, another microphone, or speaking from
across the room all lower the score. **Calibrate with your own voice** (section 13).
* A **higher** threshold accepts fewer impostors but rejects you more often.
* A **lower** threshold accepts you more easily, and impostors too.

**Failure messages you may see:**
* "VOICE PROFILE NOT ENROLLED"
* "Voice does not match any enrolled profile"
* "No speech heard" (only in the fallback, when nothing was said within 10 s)
* "Speaker verification unavailable: …"
* "VOICE PROFILE UNUSABLE … please re-enroll" (corrupted or tampered file, or a profile made
  with a different model)

While ACTIVE, **every instruction** is checked the same way (`verify_each_utterance = true`).
The speech model runs first: a cough, a door or the TV produces "No words recognized" instead
of a confusing "voice not verified". Words from an unverified voice are discarded in memory
and never shown.

## 8. How faster-whisper works here

Whisper is a speech-recognition model trained on 680,000 hours of audio. **faster-whisper**
runs it on the CTranslate2 engine, which is about 4 times faster than the original on a CPU.

* **Model:** `base.en` (English-only, 145 MB) by default; `tiny.en`, `small.en`, `medium.en`,
  or the multilingual `tiny` / `base` / `small` / `medium`, selectable in Voice Settings.
* **int8 weights:** numbers stored in 8 bits instead of 32: about 4 times less memory and
  faster CPU inference, with almost the same accuracy.
* **Offline only:** loaded from `models/whisper/<model>` with `local_files_only=True`;
  Hugging Face offline mode is forced on at runtime.
* **Expected words.** The model is told which phrases to expect:
  * for instructions, `speech_recognition.vocabulary` ("Open Chrome. Open Edge. Open Brave. …")
    as *hotwords*;
  * for the activation phrases, "Optimus Prime, roll on." as hotwords **and** as the initial
    prompt.

  Measured on synthetic voices at three speaking speeds:

  | Audio | Without | Bare names ("Chrome, Edge, …") | Example phrases |
  |---|---|---|---|
  | "Open Chrome" | "Open crow" | "Open Crowe" at fast speech | "Open Chrome." in every case |
  | "Open Edge" / "Open Brave" | "Open it" / "open brief" | correct | correct |
  | "Optimus Prime, roll on" (fast) | "Off team is Prime, roll on" | — | correct with hotwords + prompt |

  The phrase prompt produced 0 false phrase matches in 231 other recordings and noise clips.
  Add the apps you use to `vocabulary`, as phrases ("Open Photoshop.").
* **One recording at a time:** `condition_on_previous_text=False`, so a mistake cannot repeat
  into later instructions; the built-in **Silero VAD** removes non-speech inside a recording.
* **Hallucination filter:** on noise, Whisper sometimes "hears" "Thank you." or "Thanks for
  watching!" (it was trained on subtitles). Such transcripts are treated as no speech.
* **Duplicates:** identical text within 3 s is shown once.
* **Timeouts:** results that take longer than `timeout_seconds` (20 s) are discarded, with
  advice to pick a smaller model.
* **Language:** `language = "en"` by default; multilingual models accept another code, or
  `""` to auto-detect; `.en` models refuse other languages at startup with a clear error.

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
faster-whisper 1.2.1, ctranslate2 4.9.4. torchaudio 2.11 is the newest CPU build and works
with torch 2.16 for everything used here (the real-model tests pass). The download script is
the **only** network access in Phase 3.

To use another Whisper model: run `python scripts/download_speech_models.py --whisper small.en`,
choose it in Voice Settings (or `settings.local.toml`), and restart.

## 10. Configuration (`config/settings.toml`)

```toml
[activation]
phrase_detection = "auto"       # "auto", "wake_word" or "speech"

[audio]                         # recording detection
min_speech_dbfs = -45.0
speech_above_noise_db = 10.0
end_silence_seconds = 0.7
max_utterance_seconds = 15.0

[speaker_verification]
mode = "speechbrain"            # or "simulated" (developer only)
model_dir = "models/speechbrain/spkrec-ecapa-voxceleb"
profile_file = "voice_profile.bin"   # in the data folder, DPAPI-encrypted, all profiles
threshold = 0.45
min_enrollment_consistency = 0.5         # long sentences
min_short_enrollment_consistency = 0.35  # phrases and commands
sample_timeout_seconds = 10.0   # fallback only: time to say the phrase once more
min_sample_seconds = 0.4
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
vocabulary = "Open Chrome. Open Edge. Open Brave. ..."   # phrases to expect
```

`enrollment_samples` was removed: the enrollment script is fixed (17 recordings since Phase 4). Voice
Settings writes the model, language and threshold to the git-ignored
`config/settings.local.toml`; changes apply after a restart.

Environment overrides: `OPTIMUS_PHRASE_DETECTION`, `OPTIMUS_SPEAKER_VERIFICATION_MODE` and
`OPTIMUS_WHISPER_MODEL`.

## 11. Privacy and security

**What is stored:**
* Per person: name, role, one averaged voiceprint (192 numbers), date and recording count,
  encrypted with **Windows DPAPI** in `data/voice_profile.bin`.
* The audit log records verification results with the matched name, scores, enrollment
  events and the number of profiles.
* **Transcripts are not audited and not logged.** The log records only their length.

**What is never stored:** audio (enrollment, verification, phrases or instructions),
transcripts on disk, or anything outside this computer.

**Phrase spotting listens to the room.** In STANDBY, every recording is transcribed locally to
look for "Optimus Prime". Those transcripts are only compared with the phrases and then
discarded. The window's **Microphone** status and **Turn mic off** work as before.

**DPAPI:**
* The encryption key comes from your Windows login, so there is no password in the project.
* Another Windows account, or a copy of the file on another computer, cannot decrypt it.
* A modified file fails to decrypt, and verification then fails safely.
* It does **not** protect against malware running as *your* user. Such malware could also
  delete the file and enroll itself as the first owner.

**Limitations of speaker verification.** It is a probability, not proof of identity.

| Risk | What it means | Mitigation now | Possible later |
|---|---|---|---|
| **Replay attack** | someone plays a recording of an enrolled voice | none (ECAPA cannot tell a recording from a live voice) | anti-spoofing model, random challenge phrases |
| **Voice cloning** | AI-generated speech in an enrolled voice | none | anti-spoofing, liveness challenge |
| **Similar voices** (relatives, twins) | can score above the threshold | raise the threshold after calibration | more enrollment data |
| **Short instructions** | a one-second recording is less reliable than a sentence | short commands in enrollment; each recording judged alone | per-person thresholds, adaptive profiles |
| **False rejection** | cold, noise, new microphone, distance | retry; re-enroll on the microphone you use | adaptive profile updates |
| **First enrollment** | whoever enrolls first becomes the owner | enroll yourself right after installing | require a Windows login check before enrolling |

Because of these limits:
* the assistant will **not** perform sensitive actions on voice alone in later phases, as
  required in Phase 1;
* the emergency stop always works;
* the command phase must keep confirmations for sensitive operations.

## 12. Tests

```powershell
pytest                                                    # everything (about 35 s)
pytest tests/integration/test_phase3_pipeline.py          # Phase 3 end to end (wake-word engine path)
pytest tests/integration/test_phase3_profiles_and_phrases.py  # phrases by speech, named profiles
pytest tests/integration/test_real_speech_models.py       # REAL models on synthetic speech (skips if not downloaded)
```

Automated tests use a fake microphone, wake-word model, speaker embedder, transcriber and
encryption. They need no microphone and no models, except the real-model file, which skips
itself when models are missing.

| Required test | Test(s) |
|---|---|
| 1. Successful enrollment | `test_01_successful_voice_enrollment`, `test_the_owner_adds_a_person_who_can_then_activate` |
| 2. Failed enrollment (poor audio) | `test_02_poor_audio_is_rejected_during_enrollment`, `test_02b_mixed_voices_do_not_create_a_profile`, `test_short_recordings_use_their_own_consistency_bar` |
| 3. Successful verification | `test_03_owner_is_verified_and_activates`, `test_one_breath_phrase_activates_without_an_extra_sentence`, `test_each_enrolled_person_is_recognised_by_name`, real: `test_real_speaker_model_accepts_short_commands_of_the_enrolled_voice_only` |
| 4. Failed verification | `test_04_stranger_is_rejected_and_stays_inactive`, `test_a_stranger_saying_the_phrase_is_not_activated`, `test_three_failed_attempts_return_to_standby` |
| 5. Missing profile | `test_05_missing_profile_never_activates`, `test_missing_profile_is_not_verified` |
| 6. Successful transcription | `test_06_owner_speech_is_transcribed_and_displayed`, `test_short_commands_after_activation_are_transcribed`, real: `test_real_whisper_spells_app_names_and_hears_the_phrases` |
| 7. Empty audio | `test_07_empty_transcript_is_reported`, `test_noise_without_words_is_not_reported_as_an_unverified_voice` |
| 8. Noise / unusable audio | `test_08_noise_and_strangers_are_not_transcribed`, `test_whisper_hallucinations_are_rejected` |
| 9. Model unavailable | `test_09_missing_speaker_model_fails_safe`, `test_09b_speech_model_load_failure_is_reported` |
| 10. Microphone disconnection | `test_10_microphone_disconnection_while_active` |
| 11. UI responsive during inference | `test_11_ui_stays_responsive_during_slow_inference` |
| 12. Unverified cannot enter ACTIVE | `test_12_unverified_speakers_can_never_reach_active`, `test_simulated_verification_is_ignored_unless_simulated_mode` |
| 13. No desktop commands | `test_13_recognized_speech_never_executes_commands`, `test_13b_app_code_contains_no_command_execution` |
| 14. Clean shutdown | `test_14_shutdown_releases_microphone_models_and_threads` |
| Profiles and permissions | `test_a_member_cannot_manage_profiles`, `test_nobody_can_manage_profiles_without_voice_verification`, `test_the_owner_removes_a_person_who_is_then_rejected`, `test_profiles_window_shows_people_and_only_allows_what_the_rules_allow` |
| Phrases by speech | `test_phrases_said_separately_also_work`, `test_ordinary_speech_in_standby_is_never_shown_or_acted_on`, `test_activation_button_without_audio_asks_for_the_phrase_once_more`, `test_phrase_matcher.py` |
| Old profile file | `test_first_release_profile_file_is_still_read` |

## 13. Manual microphone test (with your voice)

Automated tests cannot speak. Do this once, then after any change of microphone or threshold.

1. **Start fresh.** A profile from the first Phase 3 release still works (it appears as
   "Owner"), but it has no short commands. Re-enroll: activate with your voice, then Voice
   profiles → select Owner → **Re-enroll**. If your voice is no longer accepted, quit the app,
   delete `data/voice_profile.bin` yourself, and start again.
2. `python -m app.main`. Without a profile, **Voice profiles** opens automatically ("Nobody
   enrolled yet").
   * Check (in the **Advanced** tab): the Speech row shows "faster-whisper base.en ready"; the
     Wake engine row shows "speech: phrases heard by speech recognition".
3. Press **Enroll my voice**, type your name, and say the 17 prompts.
   * Check: a cough is rejected with a reason; "Enrollment complete" appears; the window shows
     "1 person enrolled" and your name as owner.
4. Close the window. Say **"Optimus Prime, roll on"**, in one breath, at your normal volume.
   * Check: the window appears, then **IDENTITY VERIFIED: your name**, "Welcome, …", ACTIVE.
     Nothing extra is asked.
5. Say **"Open Chrome."**, **"Open Edge."**, **"Open Brave."**.
   * Check: **Recognized (your name): Open Chrome.** with the right spelling, and Chrome does
     **not** open. Note how many of 10 short instructions are accepted.
6. Say "Optimus Prime." and, after a pause, "Roll on." (separately). Check: it also activates.
7. **Calibration.** `python scripts/speech_check.py --seconds 60`. Say 10 short commands, then
   let another person say 10. Note both score ranges, and pick a threshold between them.
8. **Impostor test.** Let another person say "Optimus Prime, roll on".
   * Check: **IDENTITY VERIFICATION FAILED**, back to INTERFACE_READY; 3 failures → STANDBY.
9. While ACTIVE, let another person give an instruction. Check: "Ignored: speaker not
   verified", and no transcript.
10. **Add a person.** While verified as the owner: Voice profiles → **Add person…**. Then let
    them activate. Check: "Welcome, their name". Check that they cannot add or remove anyone.
11. **Remove that person** (owner verified). Check: their phrase is now rejected.
12. **Turn mic off**, **EMERGENCY STOP** and **Quit** (Advanced tab, or the tray): the microphone indicator disappears each time.
13. **Privacy.** Look in `data/`. Check: there is no `.wav` file; `voice_profile.bin` is not
    readable text; `optimus.log` contains no transcript text.

## 14. CPU performance (measured, i5-10300H, 4 cores, 24 GB RAM)

| Step | Time |
|---|---|
| Load speaker model (once per start, in background) | ~3.8 s |
| Load Whisper `base.en` int8 | ~0.5 s |
| Verify one recording | 0.15 – 0.4 s |
| Transcribe a 1–5 s recording (`base.en`, beam 5) | 0.7 – 0.9 s |

The phrase "Optimus Prime, roll on" therefore takes roughly 1 s to be recognized and about
0.3 s more to be verified. Models load in the background after start; the window is usable
immediately. On a slower PC choose `tiny.en`, or set `beam_size = 1`. `small.en` is more
accurate but roughly three times slower.

## 15. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| "Speaker model not installed" / "Speech model not installed" | run `python scripts/download_speech_models.py` |
| "Speaker verification unavailable" and you can never activate | the safe behaviour: fix the model, then restart |
| The window does not appear at start | with a profile enrolled the app starts in the tray: say the phrase, or click the icon next to the clock |
| The phrase is not noticed | watch the Listening row (Advanced tab): it should show "HEARING SPEECH…" while you talk. If not, raise the microphone level. Say it clearly in one breath. |
| Your own voice is rejected | re-enroll on the microphone you use; check scores with `speech_check.py`; lower the threshold slightly (e.g. 0.40) |
| An app name is misspelled | add it to `speech_recognition.vocabulary` as a phrase ("Open Photoshop.") |
| Recordings always "Too quiet" | raise the Windows microphone level (Settings → System → Sound → Input) |
| Recordings always "Too much background noise" | fans or music: move away, or lower `speech_above_noise_db` slightly |
| Instructions are cut in the middle | speak without long pauses, or raise `end_silence_seconds` to 1.0 |
| "VOICE PROFILE UNUSABLE" | the file was moved from another Windows account or edited: enroll again |
| Transcription is slow | smaller model (`tiny.en`) or `beam_size = 1` |

## 16. Implemented vs. simulated

| Feature | Real | Simulated / missing |
|---|---|---|
| Wake phrases | **real** by speech recognition; wake-word engine real (Phase 2) but custom models untrained | SIMULATION buttons remain for development |
| Speaker verification | **real** (ECAPA, encrypted profiles) | `mode = "simulated"` exists for development only, labelled everywhere |
| Speech-to-text | **real** (faster-whisper) | none |
| Commands | none | not implemented (later phase) |
| Anti-spoofing | none | not implemented |

### Changes to earlier code (and why)

* **The extra verification sentence is gone.** The first Phase 3 release asked for a sentence
  after "ROLL ON". Now the "ROLL ON" recording is the sample (ADR-029), which is what Phase 2's
  ADR-006 originally intended.
* **Phrases heard by speech recognition** when no trained wake-word models exist (ADR-030). The
  wake-word engine path is unchanged and is used when models are installed.
* **Named profiles** replace the single owner profile (ADR-031). The old file format is read.
* **Short commands in enrollment** (ADR-032); `enrollment_samples` removed.
* **Instructions are transcribed before the speaker check**, so noise is reported as noise.
* **`speaker_verification.mode = "bypass"` removed** in the first release: an unverified
  speaker must never activate. An old config containing "bypass" stops at startup with an
  explanation.
* **`ActivationService` ignores SIMULATION verification results** unless `mode = "simulated"`.
* **`VoiceActivationController` extended, not duplicated.** The single microphone owner serves
  every mode.
* **The app starts hidden only if a profile is enrolled**; Voice profiles opens on first run.
