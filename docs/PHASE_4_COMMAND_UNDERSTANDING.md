# Phase 4: Command Understanding (Natural Language Understanding & Intent Recognition)

Phase 4 teaches the assistant to **understand** instructions. A recognised sentence such as
"Can you open Chrome?" becomes a small, typed, checked object:

```
TRANSCRIPT:    "Can you open Chrome?"
INTENT:        LAUNCH_APPLICATION
TARGET:        application google_chrome (Google Chrome)
PARAMETERS:    {}
CONFIDENCE:    1.00 (rule score)
STATUS:        READY
CONFIRMATION:  not required
EXECUTION:     NOT EXECUTED: PHASE 5 REQUIRED
```

**Nothing is executed in Phase 4.** No application opens, no tab moves, the volume does not
change. The assistant says what it understood ("I understood: Launch Google Chrome."), shows it
in the window, and stops there. Running commands is Phase 5.

Everything runs locally, in plain Python: no cloud service, no language model, no new
dependency. One sentence is understood in about **0.16 ms** (measured on the development
laptop, average over 2,000 sentences).

---

## 1. Status

| Item | Status |
|---|---|
| Typed command model (intents, statuses, targets, parameters, validation) | ✅ implemented and tested |
| Intent catalog: 25 intents in 4 groups, 67 phrase patterns, 12 applications, 4 websites | ✅ implemented and tested |
| Different wordings ("Open the application named Chrome"), filler words, misheard names ("Crome") | ✅ tested with 50+ example sentences |
| Ambiguous names ("Open Google") and missing information ("Open it") ask a question | ✅ implemented and tested |
| Follow-up answers and "it" ("Close it"), with a 30 s memory | ✅ implemented and tested |
| Sensitive intents (close application, lock screen) need confirmation | ✅ flagged; the confirmation dialog itself comes with Phase 5 |
| Unverified speakers, wrong state, malformed input: rejected | ✅ implemented and tested |
| Window: last command card (Home), full details (Advanced), session history | ✅ implemented and tested |
| Audit trail: intent, status, app id, without the spoken or searched words | ✅ implemented and tested |
| **With your voice on a real microphone** | ⏳ **needs you**: section 12 |
| Executing anything | ❌ deliberately not in Phase 4 |
| Local language model as a fallback | ❌ not built; the design leaves room for it (section 10) |

## 2. How it fits in

```
microphone ─▶ Phase 2 audio ─▶ Phase 3 speaker check + faster-whisper
          ─▶ SpeechRecognized(text, speaker, score)         (only for a verified voice, only while ACTIVE)
          ─▶ CommandRouter.handle_text()                     (app/application/services/command_router.py)
               1. ACTIVE?  verified speaker (score ≥ threshold)?   ── no ─▶ CommandRejected
               2. CommandInterpreter: normalise → match phrases → resolve names → build the command
               3. validate the command again against the catalog  ── bad ─▶ CommandRejected
               4. ResponseGenerator: the reply in words
          ─▶ CommandCreated | CommandNeedsClarification | CommandUnsupported | CommandRejected
          ─▶ window (Home card, history, Advanced details) · audit trail
```

Phase 4 **adds** modules; nothing that worked before was replaced. It listens to the existing
Phase 3 event `SpeechRecognized` (there is no second "transcript" event). It builds the
command router that was planned since Phase 1 (ADR-009); there was no router before, so there
is no duplicate.

| Module | Layer | What it does |
|---|---|---|
| `app/domain/models/command.py` | domain | `Intent`, `CommandStatus`, `TargetKind`, `Direction`, `Target`, `StructuredCommand` (validated, frozen) |
| `app/domain/events/command_events.py` | domain | the four result events (`executed` is always False) |
| `app/application/command_understanding/catalog.py` | application | the fixed rules of each intent (`BUILT_IN_INTENTS`), the phrase-template compiler |
| `app/application/command_understanding/catalog_builder.py` | application | checks `config/commands.toml` and builds the catalog |
| `app/application/command_understanding/normalizer.py` | application | "Can you please open Chrome?" → "open chrome" |
| `app/application/command_understanding/entity_resolver.py` | application | words → a known application or website (exact, close, ambiguous, unknown) |
| `app/application/command_understanding/interpreter.py` | application | sentence → `Interpretation` (the command + extra facts for the reply) |
| `app/application/command_understanding/context.py` | application | short conversation memory (30 s) |
| `app/application/command_understanding/responses.py` | application | reply templates |
| `app/application/services/command_router.py` | application | the router: checks, interprets, validates again, publishes |
| `app/infrastructure/configuration/command_catalog_loader.py` | infrastructure | reads the TOML file |
| `config/commands.toml` | config | phrases, filler words, applications, websites (editable) |

**Why `app/application/` and not `app/voice/`?** The engine works on *text*, not audio. Later,
gestures or a typed command box can use it unchanged.

## 3. Concepts, in plain words

* **Intent:** *what* the user wants to do, from a fixed list (`LAUNCH_APPLICATION`, `WEB_SEARCH`,
  …). An `Enum` in Python: only the listed values exist, so no sentence can invent a new one.
* **Entity / target:** *what* the action is about: Google Chrome, the active window, a website.
* **Parameters:** extra details: the search words (`query`), the website address (`url`), the
  direction of a tab move (`direction`). Only these three names are allowed.
* **Slot:** a gap in a phrase pattern that holds an entity: in `open {app}`, the slot `{app}`
  receives "chrome".
* **Status:** whether the command is complete (READY), complete but sensitive
  (REQUIRES_CONFIRMATION), incomplete (NEEDS_CLARIFICATION), unknown (UNSUPPORTED) or refused
  (REJECTED).
* **Confidence:** a *rule score*, not a probability. It is 1.0 for an exact phrase and name, and
  the name similarity for a misheard name ("crome" = 0.91). It is ×0.8 when "it" was filled in
  from the conversation, ×0.9 for an answer to a question, and about 0.5 when ambiguous.

## 4. How one sentence is understood

1. **Check the input.** It must be text, not empty, at most 300 characters, and contain no
   control characters. Anything else is REJECTED.
2. **Normalise** (`normalizer.py`):
   * lower case, and "what's" → "what is";
   * "youtube dot com" → "youtube.com";
   * punctuation is removed, except inside words such as "youtube.com", "c++" and "c#";
   * filler words from `[language]` are removed: "hey optimus", "can you", "please", "i want to",
     "for me", "thanks".
   * Result: *"Hey Optimus, can you please open Chrome?"* → `open chrome`.
3. **Match phrase templates.** Every template that fits the **whole** sentence is a candidate.
   `open chrome` fits `(open|launch|start|run|load) {app}` (LAUNCH_APPLICATION) and
   `(open|visit|go to|browse to|navigate to) {website}` (OPEN_WEBSITE).
4. **Fill the slots** (`entity_resolver.py`):
   * *describing words are removed first:* "the application named chrome", "the app called
     chrome", "the program chrome" and "the chrome app" all become "chrome";
   * *exact alias:* "chrome" is an alias of Google Chrome;
   * *close enough:* "crome" scores 0.91 against "chrome". A name must score at least 0.85,
     so "home" (0.80) is **not** taken as Chrome;
   * *ambiguous:* "google" is both an application alias and a website, so it is not guessed;
   * *pointer word:* "it", "this", "the app": filled from the conversation if possible;
     otherwise the assistant asks;
   * *unknown:* "photoshop" is reported as unknown. It never becomes a target, a path or a
     program name.
   * *domain:* "wikipedia.org" is accepted as a website because it has the form of a domain name.
5. **Pick the best candidate.**
   * A complete command beats one that needs an answer, which beats an unknown name.
   * After that, more fixed words beat fewer, then the earlier phrase in the catalog wins.
   * Two *different* complete meanings that are equally good make the sentence **ambiguous**:
     "Open Google" becomes *"Do you mean the Google Chrome app or the website google.com?"*.
6. **Sensitive?** `CLOSE_APPLICATION` and `LOCK_SCREEN` become REQUIRES_CONFIRMATION.

Examples from the tests (`tests/unit/test_command_interpreter.py` has the full table):

| Said | Intent | Target / parameters | Status |
|---|---|---|---|
| Open Google Chrome. / Launch Chrome. / Can you open Chrome? / I want to use Google Chrome. | LAUNCH_APPLICATION | Google Chrome | READY |
| Open VS Code | LAUNCH_APPLICATION | Visual Studio Code | READY |
| Open Crome | LAUNCH_APPLICATION | Google Chrome (confidence 0.91) | READY |
| Close Chrome. | CLOSE_APPLICATION | Google Chrome | REQUIRES_CONFIRMATION |
| Minimize this window. | MINIMIZE_WINDOW | the active window | READY |
| Switch to the next tab. | SWITCH_NEXT_TAB | browser, direction NEXT | READY |
| Move this tab to the left. | MOVE_TAB_LEFT | browser, direction LEFT | READY |
| Search for Python tutorials. | WEB_SEARCH | query "python tutorials" | READY |
| Go to youtube dot com | OPEN_WEBSITE | url https://youtube.com | READY |
| Lock the screen. | LOCK_SCREEN | Windows | REQUIRES_CONFIRMATION |
| What applications are currently available? | LIST_APPLICATIONS | the assistant | READY |
| Open it. | LAUNCH_APPLICATION | missing: app | NEEDS_CLARIFICATION |
| Open Google | LAUNCH_APPLICATION | Chrome app *or* google.com website | NEEDS_CLARIFICATION |
| Open Photoshop | LAUNCH_APPLICATION | unknown name | UNSUPPORTED |
| Do something. | UNKNOWN | none | UNSUPPORTED |

## 5. Supported intents

| Group | Intents | Notes |
|---|---|---|
| Applications | LAUNCH_APPLICATION, CLOSE_APPLICATION 🔒, MINIMIZE_WINDOW, MAXIMIZE_WINDOW, RESTORE_WINDOW, SWITCH_APPLICATION | without a name, window intents mean the window in front |
| Browser | OPEN_NEW_TAB, CLOSE_CURRENT_TAB, SWITCH_NEXT_TAB, SWITCH_PREVIOUS_TAB, MOVE_TAB_LEFT, MOVE_TAB_RIGHT, WEB_SEARCH, OPEN_WEBSITE | act on the browser in front; Phase 4 does not assume which one is open |
| System | SHOW_DESKTOP, VOLUME_UP, VOLUME_DOWN, MUTE_VOLUME, LOCK_SCREEN 🔒 | |
| Assistant | STOP_LISTENING, CANCEL_COMMAND, REPEAT_LAST_RESPONSE, HELP, SHOW_STATUS, LIST_APPLICATIONS | handled **inside** the assistant (section 7) |

🔒 = sensitive: always REQUIRES_CONFIRMATION. The catalog file can make more intents sensitive,
but can never remove the confirmation from these two.

`LIST_APPLICATIONS` was added to the spec's list, for *"What applications are available?"*. It
lists the applications in the catalog, not the programs installed on the computer.

Every intent except the assistant group needs Phase 5 to be executed. All of them can be built
on Windows (for example, Ctrl+Tab for the next tab, and `LockWorkStation` for locking).

**Not supported (returns UNSUPPORTED):** anything outside this list, such as sending messages,
deleting files, running programs that are not in the catalog, typing text, or system settings.

## 6. Conversation context (multi-turn)

`ConversationContext` keeps three things, in memory only, for `context_seconds` (30 s) after the
last command:

1. **The last application named.** "Open Chrome" … "Close it" means Chrome. With nothing named
   in the last 30 s, "Close it", "Close this application", "Quit" and "Exit" mean **the window in
   front** (closing always needs your confirmation; the confirmation will name the window).
2. **The open question.** "Open it." → *"Which application would you like me to open?"* →
   "Chrome". Likewise "Search for" → *"What should I search for?"* → "Beginner tutorials".
3. **The last reply,** for "Repeat that".

Rules:
* **A complete new instruction always wins.** After "Open it." (question open), "Open Edge"
  is simply a new command.
* **An answer is only used when the sentence is not a command itself.** If it can't be used
  either, the question is asked again: *"Sorry, I didn't get that. Which application…?"*
* **It never assumes an application is open or in front.** "Open a new tab" after "Open Chrome"
  is OPEN_NEW_TAB for *the browser in front*, decided when it runs (Phase 5).
* **It is cleared** when the assistant leaves ACTIVE (sleep, emergency stop, shutdown), when
  30 s pass without a command, and by "Cancel that" (the open question only).
* No history is kept, and no transcript is stored in the context.

One deliberate difference from the spec's example: the spec has the assistant ask *"What type of
Python tutorials?"* after the complete request *"Search for Python tutorials."*. The assistant
asks only when required information is **missing**. Asking for more detail on a complete request
would slow every search down.

## 7. Assistant-control commands

These change nothing outside the assistant, so they take effect now (`handled_internally`):

| Say | Effect |
|---|---|
| "Stop listening" / "Go to sleep" | the assistant goes to sleep (ACTIVE → STANDBY), like the Sleep button |
| "Cancel that" / "Never mind" | drops the open question ("Cancelled." or "There is nothing to cancel.") |
| "Repeat that" | repeats the last reply; an open question stays open |
| "Help" / "What can you do?" | example commands |
| "What's the status?" | "I'm active and listening. Your voice is verified as …" |
| "What applications are available?" | the applications in the catalog |

## 8. Security boundaries

* **No execution path exists.** There is no `subprocess`, no `os`, no `eval`/`exec`, no keyboard
  or window automation in the Phase 4 code. A test parses the source files and fails if any
  appears (`test_command_understanding_code_cannot_run_anything`).
* **Allowlist only.**
  * Intents are an `Enum`.
  * Applications and websites come from `config/commands.toml`, identified by registry ids
    (`google_chrome`), never by paths.
  * Unknown names are only mentioned in the reply.
* **Strict validation, twice.**
  * `StructuredCommand` refuses unknown parameters, over-long or control-character text,
    non-`https` URLs and statuses that contradict the command.
  * The router then checks every command **again** against the catalog: known intent, matching
    confirmation flag, registered application id, allowed parameters.
  * Phase 5 must validate again before it runs anything. Understanding a command is not
    permission to execute it.
* **Phrase templates are escaped.** Words in `commands.toml` are turned into literal text in the
  regular expressions, so the file cannot inject pattern tricks. The builder also refuses unknown
  sections and keys (for example, a `path` or `run` key is an error).
* **Speaker verification is not bypassed.** Commands come only from `SpeechRecognized`, which
  Phase 3 publishes only for a verified voice. The router also requires a speaker score at or
  above `speaker_verification.threshold`. If `verify_each_utterance` is switched off, every
  command is rejected. The only exception is the developer `simulated` mode, labelled everywhere.
* **Only while ACTIVE.** In any other state the router rejects.
* **Privacy.**
  * The log and the audit trail record the intent, the status, the application id, the
    confidence and `executed=False`.
  * They never record the transcript, the search words or the website address.
  * The window keeps this session's history in memory only.

## 9. Configuration

`config/settings.toml`:

```toml
[command_understanding]
enabled = true
catalog_file = "config/commands.toml"
context_seconds = 30.0        # 1 to 600
min_name_similarity = 0.85    # how close a misheard name must be ("crome" = 0.91, "home" = 0.80)
max_transcript_chars = 300
```

`config/commands.toml`:
* `[language]`: filler words and pointer words;
* `[intents.<NAME>]`: `phrases` (and optionally `sensitive = true`);
* `[[applications]]` and `[[websites]]`: `id`, `name`, `aliases`.

A mistake in the file stops the app at startup with the file name and the reason. A *missing*
file is not fatal: commands are then not understood, and transcripts are only shown (like
missing models in Phase 3).

## 10. How to add things

**An application** (no code change), in `config/commands.toml`:

```toml
[[applications]]
id = "photoshop"
name = "Adobe Photoshop"
aliases = ["photoshop", "adobe photoshop"]
```

Restart the app. "Open Photoshop" is now LAUNCH_APPLICATION. Also add "Open Photoshop." to
`speech_recognition.vocabulary` in `settings.toml`, so the speech model spells it correctly.

**Another way of saying something:** add a phrase to the intent, for example
`"(get|give) me {app}"` under `[intents.LAUNCH_APPLICATION]`. The syntax:
* `{app}`, `{query}` and `{website}` are slots;
* `[word]` is optional;
* `(a|b)` means one of these words.

**A new intent** (code change, rare):
1. Add it to `Intent` in `app/domain/models/command.py`.
2. Add its rules to `BUILT_IN_INTENTS` in `catalog.py`: group, action text, slots, default
   target, sensitive.
3. Add phrases in `commands.toml`.
4. Add rows to the table in `tests/unit/test_command_interpreter.py`.
5. If it takes a new parameter, add the name to `PARAMETER_NAMES` and to `CommandRouter.validate`.

**A local language model later:** `CommandInterpreter` returns an `Interpretation` and is used
through one method. A second interpreter (for example, a small local model for sentences the
rules don't understand) could be tried only when the rules return UNSUPPORTED. Its output would
still have to pass the same `StructuredCommand` and router validation. Not built in Phase 4.

## 11. Tests

```powershell
pytest                                                   # everything: 429 tests, about 37 s
pytest tests/unit/test_command_interpreter.py            # the sentence table, context, ambiguity
pytest tests/unit/test_command_catalog.py tests/unit/test_command_model.py
pytest tests/integration/test_phase4_command_pipeline.py # speech -> command through the real app
```

The tests use typed-in transcripts and the fake microphone; no microphone or model is needed.

| Required test | Where |
|---|---|
| 1. Basic intent classification | `test_sentences_map_to_the_right_intent_target_and_parameters` (50+ rows) |
| 2. Different phrases, same intent | same table: Open / Launch / Start / Can you open / I want to use |
| 3. Application aliases | same table: Chrome, VS Code, Edge, Brave, "Crome"; `test_an_alias_shared_by_two_applications_is_ambiguous` |
| 4. Search query extraction | same table: Search for / Look up / Google / "… on Google" |
| 5. Direction extraction | same table: tab left, right, next, previous |
| 6. Ambiguous commands | `test_an_ambiguous_name_asks_instead_of_guessing` |
| 7. Missing parameters | `test_missing_information_asks_a_question` |
| 8. Unsupported commands | `test_unsupported_sentences_are_rejected_safely`, `test_an_unknown_application_is_named_in_the_reply_but_never_becomes_a_target` |
| 9. Malformed input | `test_malformed_input_is_rejected`, `test_malformed_commands_cannot_be_created` |
| 10. Multi-turn context | `test_follow_up_answers_complete_the_command`, `test_the_last_application_is_remembered_for_it`, `test_a_clarification_is_answered_in_the_next_sentence` |
| 11. Context expiration | `test_context_expires`, `test_stop_listening_puts_the_assistant_to_sleep_and_forgets_the_context`, `test_emergency_stop_clears_the_context` |
| 12. Explicit instructions override context | `test_a_new_explicit_instruction_overrides_the_context` |
| 13. Sensitive intents | `test_sensitive_intents_always_require_confirmation`, `test_built_in_sensitive_intents_cannot_lose_their_confirmation` |
| 14. Unverified speaker rejection | `test_unverified_speakers_never_produce_commands`, `test_commands_are_rejected_unless_active` |
| 15. Command model validation | `tests/unit/test_command_model.py` |
| 16. No desktop actions | `test_spoken_instructions_become_structured_commands_and_nothing_is_executed`, `test_command_understanding_code_cannot_run_anything`, `test_13b_app_code_contains_no_command_execution` |
| 17. UI responsiveness | `test_understanding_is_fast_enough_for_the_ui_thread`, `test_the_window_shows_the_command_and_that_it_was_not_executed`, Phase 3 `test_11_ui_stays_responsive_during_slow_inference` |
| 18. Phase 1–3 regression | the whole suite (252 earlier tests still pass) |

## 12. Manual test with your voice

1. `python -m app.main`, then say **"Optimus Prime, roll on"**.
2. Say **"Open Chrome."**
   * Check that the Home card shows *"I understood: Launch Google Chrome."*, **● UNDERSTOOD**
     and *"NOT EXECUTED: running commands comes in Phase 5"*.
   * Check that Chrome does **not** open.
3. Say **"Search for Python tutorials."** Check: *Search the web for "python tutorials"*.
4. Say **"Close it."** Check: *Close Google Chrome… needs your confirmation*.
5. Say **"Open it."** after waiting 30 s. Check: *"Which application would you like me to open?"*.
   Then say **"Brave."** Check: *Launch Brave*.
6. Say **"Open Google."** Check: *"Do you mean the Google Chrome app or the website
   google.com?"*. Then say **"the website."**
7. Say **"Make me a sandwich."** Check: *"I couldn't identify a supported command."*
8. Open the **Advanced** tab. Check: INTENT, TARGET, PARAMETERS, CONFIDENCE, STATUS and
   EXECUTION lines.
9. Say **"Stop listening."** Check: the assistant goes back to STANDBY.
10. Let another person give an instruction while you are verified. Check: nothing appears;
    their voice is not verified.

Note which sentences come out wrong. If the speech model mishears a word (Phase 3 limitation),
the command can't be understood either. Adding phrases or aliases usually fixes it.

## 13. Limitations

* **Rules, not language understanding.** A sentence is understood only if it fits a phrase
  pattern. Unusual wording such as *"could Chrome be opened"* is UNSUPPORTED until a phrase is
  added. The 67 patterns cover the common ways of saying each command.
* **Speech errors carry over.** A transcript like "Open Crowe" is still understood (0.91), but
  heavier mistakes are not.
* **One command per sentence.** "Open Chrome and search for cats" is not split into two.
* **English only**, matching the Phase 3 speech model.
* **"It" means the last application named**, not the window really in front. Phase 4 has no
  information about open windows.
* **Confirmation is only a flag.** The yes/no dialog belongs to the execution phase.
