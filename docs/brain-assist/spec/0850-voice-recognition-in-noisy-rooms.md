## 850. Voice recognition for noisy rooms (speaker gate, enrollment, test sessions) (2026-12-08, branch `feat/voice-in-noise`)

In a noisy room the phone's turn logic (one VAD yes/no per 32 ms frame, plus a loudness proxy for "who is near") cannot tell the owner from
other voices: turns stay open until the 20 s cap, ERI is interrupted by neighbours, turns of other people's speech are answered. This section
adds an **on-device speaker gate**: a text-independent speaker-embedding model scores the last ~1 s of microphone audio against the owner's
enrolled embeddings, **off the audio path**, and three decisions use the latest score. Design, research and rationale:
`docs/design/2026-12-08-voice-in-noise.md`. Everything new is **off by default** except the near-field fix (§850.2).

### 850.1 Contract

- **Gate** (`core/assist/.../voice/speaker/SpeakerGate.kt`, commonMain). `onFrame` only copies the frame into a ring buffer and, every 192 ms
  while someone speaks (and ≥ 384 ms of the window is voice), hands a snapshot of the last 1024 ms to a **conflated worker** (`ConflatedWorker`,
  `Dispatchers.Default`: a snapshot that arrives while another waits replaces it). The worker embeds, scores (best cosine over the profile's
  centroids and their mean), smooths (0.5 new / 0.5 previous) and publishes `(score, audio position)`. Decisions read the LAST score:
  `≥ acceptAt (0.45)` = owner, `≤ rejectAt (0.25)` = somebody else, between or older than 640 ms of audio = **unknown = today's behaviour**.
  No frame ever waits for the verifier; a verifier that is missing, slow or unsure never cuts the owner off.
- **Three uses** in `AssistVoiceSession` (one optional constructor parameter `speakerGate`, null = unchanged; Pillola and Chat share the class,
  only Pillola's `VoiceController` builds a gate today): (1) **end of turn**: a frame of voice counts as the user's only if the verdict is owner
  (even when quiet) or, if unknown, the level-based near-field check passes; "somebody else" counts as silence so the turn closes; (2) **discard**: a
  turn with ≥ 320 ms judged "somebody else" and nothing judged "owner" is dropped like a turn of noise (`Cancel`, back to listening);
  (3) **barge-in**: a voice judged "somebody else" never interrupts ERI. Turn opening is NOT delayed (the first window needs ~0.4 s of voice):
  a turn opens as before and the gate acts on it. Each use has its own switch in `SpeakerGateConfig`.
- **Profile** (`SpeakerProfile`): per user (`user_id`), `modelId`, `consentAt`, centroids `{lang, condition, vector}`; at most 4 per
  (language, condition). Embeddings only, never audio. Android: a local cache, a JSON file in `noBackupFilesDir` (out of backups), one file per user,
  never in settings sync, logs or diagnostics. The profile is the person's ONE profile on all their devices, kept on their own ERI server (§850.6).
  Nobody but the user can read or delete it (the API only ever serves the caller's own profile; there is no admin path).
- **Enrollment** (`EnrollmentPlan`): five guided conditions (normal, quiet, loud, far, noisy) for the first language, three for each added one;
  reading scripts for `it`, `en`, `fr` (three sentences each), free speech of ~20 s for any other language (the models are text-independent).
  A take needs ≥ 8 s of voice, < 2 % clipping and SNR ≥ 15 dB (not for the noisy step); its windows (1.5 s every 0.75 s, ≥ 60 % voiced) must be
  coherent (mean cosine to their centroid ≥ 0.5). A separate, explicit consent is given before the first recording.
- **Model**: `wespeaker_en_voxceleb_CAM++.onnx` (sherpa-onnx release `speaker-recongition-models`, 29 281 675 bytes, sha256 `00eddc01…a833` as GitHub
  states it; the release's own `checksum.txt` is out of date and is NOT used), CC BY 4.0 per WeSpeaker's pretrained-model notes. Downloaded on demand
  through the app's download centre (resumable, hash-checked, Wi-Fi-only setting), never inside the APK. The profile stores `modelId`: another
  model means re-enrolling.
- **Settings** (ERI Brain → profile sheet → «Riconoscimento della mia voce»): on/off (needs model + profile), model download, enroll / add a language /
  remove a language / delete the fingerprint, sensitivity (Standard 0.45/0.25, Strict 0.55/0.35). **Test session recorder**: while on, every
  Assist session writes the microphone as WAV and a timing log (turn ids, times, scores, verifier wall/CPU ms) to `Download/ERI-voce-test/`; nothing is uploaded.
- **Offline evaluation** `scripts/voice-eval/replay.py`: a Python mirror of the turn logic that replays the recorded WAVs and prints turns opened,
  answered, discarded, stuck at 20 s, estimated missed/false turns, with and without the gate. Barge-in comes from the phone's log. Mirror
  fixtures: `scripts/voice-eval/test_mirror.py`.

### 850.2 Phase 0 fix, on for everyone

`NearFieldGate` learned the user's level from the first 6 voice frames of a turn whoever they came from; faint chatter before the user poisoned the
estimate and the user who then spoke softly was dropped. Frames of voice that are not strong (not ≥ 10 dB over the learned noise floor) during
the warm-up still count as voice but no longer enter the estimate (`NearFieldGate.onFrame(strong)`).

### 850.3 Not done, on purpose

Recognising people on shared home devices (designed in the design document; a future project). The lock screen is §850.5. Not done either:
the gate in ERI Chat's voice and in dictation (`Dictation.kt` has its own turn logic); iOS (the common code compiles for it, no verifier exists
there); target-speaker extraction and denoise (phases 2-3); WER in the offline evaluation; a multilingual model (VoxBlink2-trained WeSpeaker models are
not in the sherpa-onnx release set).

### 850.4 Tests and what is verified

`SpeakerGateTest`, `SpeakerProfileTest`, `NearFieldGateTest` (warm-up), `VoiceSessionTest` (a neighbour keeps a turn open without the gate; with it
the turn closes while the neighbour still talks and is not discarded). Ran in the `android-dev` container: `:core:assist:testDebugUnitTest`,
`:androidApp:testDebugUnitTest` (includes the i18n guard), `:androidApp:lintDebug`, `:app-chat:compileDebugKotlin`. Not verified: iOS
compilation, any measurement on a phone (the app logs wall and CPU ms per window into the test log), accuracy on Italian/French speech.

### 850.5 Using ERI with the phone locked (2026-12-08, branch `feat/voice-locked`)

Today a locked phone answers only what says nothing about the owner (time, date, weather without the place, timers, alarms: `KeyguardAssist`) and
asks to unlock for everything else. With the owner's voice recognised, the lock-screen panel (`AssistLockActivity`) can also answer **open questions
and web searches**, Siri-style. Nothing changes for the unlocked dialogue, which does not run any of this.

- **Switches.** Voice recognition must be usable (on, model, profile), AND Settings → Voice card → «Da bloccato»: *Answer when locked, if it is my voice* (off by
  default), and *Also read my calendar, tasks and contacts* (off by default, only after the first). Stored on the phone (`SpeakerVoice.lockedUse/lockedPersonal`).
- **Tiers** (`LockedPolicy`, `LockedRouting`, commonMain). Only two categories can ever be "locked ok": `low_risk` (general questions, web search, weather)
  and `personal` (calendar, tasks, contacts, memories; read only). "Acts or sends" (mail, messages, payments, calls, deleting, purchases, home control) and
  "door/security" are **not representable**: no setting allows them from the lock screen, because a voice can be imitated. Phone actions (`azione:*`)
  ask to unlock, except the harmless ones answered on the phone (timer, alarm, flashlight, volume, media; small talk: `docs/dev/lock-screen-assist.md`). Unrecognised voice, typed text, a short clip, a missing model or any failure = the usual unlock prompt (**when in doubt, unlock**).
- **Voice check** (`LockedVoiceCheck`, `SpeakerVoice.verifyClipIsOwner`). The speech of the question (one clip) is scored in 1.5 s windows every 0.75 s against the
  profile; the clip score is the mean of the better half; accepted at `max(acceptAt, 0.50)` (stricter than the dialogue gate; "Strict" raises it to 0.55). Clips under
  0.8 s of voice are not verified. It runs **concurrently with the transcription** and only when «Da bloccato» is on, so the time to the answer is unchanged
  by construction; the gate and the dialogue path are not touched.
- **Server.** `POST /v1/app/locked-ask {question, categories}` → `{answer, needs_unlock}` (`brain-assist/assist/locked_ask.py`). The policy lives in the
  server's tool layer, as the design says: a closed tool set per category (`low_risk`: `web_search`, `read_url`, `weather`; `personal`: `ask_brain`, `calendar_list`,
  `calendar_free`, `task_list`, `contact_info`, `agenda_brief`), an eval (read-only) turn (`eval.policy.READ_ONLY` enforced at execution), no device tools, local
  model, throwaway session. The phone can only narrow the set (unknown categories are ignored; `acts`/`security` do not exist). A question the tools cannot answer
  gets the marker `[[NEEDS_UNLOCK]]`, which becomes `needs_unlock: true` and then the unlock prompt. Tests assert every offered tool is in `READ_ONLY` and no write tool is in any category.
- **Visible.** The panel shows «Answered from the lock screen · your voice was recognised» and logs `answered from the lock screen`. Android's own lock rules still
  apply (the panel is the existing `showWhenLocked` activity; nothing bypasses the keyguard). The unlock after an answered question does not ask it again.
- **Panel design (2026-12-12).** The panel shows the ERI orb v2 (`VoiceOrb`, the pill's orb) centred at the top: it follows the mic level while listening, thinks while
  a lookup runs, breathes while the answer is spoken. The recognised sentence is large under it; the answer is a card with large type; when idle, chips (time, date,
  weather, timer, alarm) ask a question that is answered on the lock screen. A question that needs the owner gets one filled button, «Unlock and ask ERI», and a quiet
  «Close»; the mic toggle, the text field and send share one row (`LockPanelModel`, `LockChip`: unit tested). **Hand-over to the pill:** when the phone unlocks (dismiss
  succeeded, or unlocked by the user), the orb scales and moves (~420 ms, emphasized easing) onto the place of the pill's orb while the content fades into a pill-shaped panel;
  then `BrainVoiceInteractionService.reopen(question)` starts the full Assist with the same question. Two windows cannot share an element, so both ends are drawn with the
  same geometry instead. With «remove animations» only the cross-fade runs. The hand-over is capped at 1.2 s. Behaviour (what is answered, unlock flow) is unchanged.
- **Not done / to measure.** Accuracy on a recorded imitation or a played-back recording (a replay attack is possible and is why sensitive rows never open); the
  real ms of `verifyClipIsOwner` on the phone (logged: `lock screen voice check: n windows, score=…`); the lock screen of ERI Chat; iOS; home devices.

### 850.6 One profile per person, on all their devices

Decision (owner, 2026-12-08): the voice profile is **per user, not per device**. A fingerprint recorded on the phone also works on the person's other
devices (and on a desktop client later); nobody records it twice.

- **Server** (`brain-assist/assist/voice_profile.py`). `GET` / `PUT` / `DELETE /v1/app/voice-profile`, no id in the URL: they act on the authenticated
  caller's own row and nothing else (a work-space or shared-folder principal gets 403; there is no listing and no admin route). The body is
  `{profile: {modelId, consentAt, dim, centroids: [{lang, condition, vector, addedAt}]}, replace?}`. Embeddings only. Encrypted at rest with
  AES-256-GCM through the same key ring as the other secrets (`MCP_SECRET_KEY[_FILE]`), AAD bound to the user id (a row copied under another user does not open);
  with no key nothing is stored (503). Store `VOICE_PROFILE_STORE` (default `$DATA_DIR/voice-profile.sqlite`, `secure_delete` on, `VACUUM` after a delete); it has a
  `user_id` column, so the user erasure sweep (`erase.py`) removes it. Never logged (one audit line per write/delete: user id and a count, no number of the
  vector), never indexed in the Brain, never sent to a model. Limits: 64 centroids, 1024 dims, one dimension per profile.
- **Merge** (the same rule on the server, `voice_profile.merge`, and in the apps, `SpeakerProfileMerge`): per language the side whose newest centroid is newer
  wins that whole language, the languages of both sides are kept; a different `modelId` cannot be merged (embeddings are not comparable) and the newer side
  replaces the other. `replace: true` skips the merge: it is how a device removes a language everywhere.
- **Client** (`core:assist` commonMain `VoiceProfileSync`, portable to desktop; Android `SpeakerProfileSync`). After each enrollment step the profile is uploaded and
  the merged result adopted; on app start, login / profile switch and when the card opens, the server's profile is pulled. A new device adopts it and downloads
  the model (28 MB, Wi-Fi-only setting respected) if missing; the feature itself stays OFF until the person turns it on there. A server profile made with another
  model than the app's is reported, not used («record your voice again here»). The local copy is the cache: everything works offline, and a failed sync only
  shows a status line.
- **Consent.** The enrollment consent text now says the fingerprint is stored encrypted on the person's own ERI server and shared with their devices. A profile
  recorded before this (consent given for «stays on this phone») is NOT uploaded until the person taps «Share with my devices»; a pull never mixes the server's
  profile into such a local one.
- **Delete everywhere.** «Delete my voice fingerprint everywhere» deletes the local copy and the server's row; if the server cannot be reached the deletion is
  remembered (`pending_delete`) and retried before any pull, so a deleted profile never comes back from the server. Deleting one language pushes the reduced profile with `replace`.
- **Not built.** The desktop/web engine itself (microphone, ONNX model, enrollment screen): only the portable logic exists; iOS; a per-device extra enrollment
  (a laptop microphone sounds different) is possible with the same API, as more centroids.
- **Tests.** `tests/test_voice_profile.py` (per-user isolation, encryption at rest, cross-user row refused, no key = 503, merge, replace, validation, erasure sweep) and
  `VoiceProfileSyncTest` (merge, wire mapping, pull/push, offline, delete).

### 850.7 Test sessions go to the server while the switch is on (2026-12-08, branch `feat/voice-test-upload`)

«Record a test session» (850.3) saves a WAV and a log on the phone. So the audio can be analysed on the server (`scripts/voice-eval/replay.py`, Whisper), **while that
switch is on each session is also sent to the person's ERI server when it ends**; while it is off nothing is sent. The voice already goes to the server for STT/TTS, so there
is no per-session prompt and no separate switch: the switch's own description says it («also sent to your ERI server, deleted after 30 days; it holds the voices of people around you»).

- **Phone.** The recorder keeps its own copy of each session in the app's no-backup folder (30 days) besides the one in Download/ERI-voce-test. When a session ends the app
  uploads it (log first, then audio); a failed upload (no network) stays «not sent yet» and is retried when the next session starts, when the voice card is opened, and after the next
  session ends, **only while the switch is on**. The card lists the last sessions with their state and two actions: **Delete from the server** (once sent) and **Delete from the phone**.
  The pure naming/bookkeeping is `TestSessions` (commonMain, `TestSessionsTest`).
- **Server** (`brain-assist/assist/voice_test.py`, `tests/test_voice_test.py`), with the person's own token:
  `POST /v1/app/voice-test/files` (raw body, name in `X-File-Name`), `GET /v1/app/voice-test/files`, `DELETE /v1/app/voice-test/files/{name}`, `DELETE /v1/app/voice-test/files`.
  - Names: only `voce-YYYYMMDD-HHMMSS.wav` and `voce-YYYYMMDD-HHMMSS.log.txt`; never a path. The body must be what the name says (RIFF/WAVE header; UTF-8 text without NUL).
  - Size: `VOICE_TEST_MAX_MB` (default 200) per file, enforced while streaming; a partial file is removed.
  - Storage: `VOICE_TEST_DIR` (default `<DATA_DIR>/voice-test`), `<dir>/<user_id>/`, files 0600, folders 0700. A person lists and deletes only their own; there is no admin read path.
  - Retention: `VOICE_TEST_RETENTION_DAYS` (default 30): older files are deleted at startup and whenever anyone uses the endpoint.
  - Never indexed: the module imports nothing of the Brain, memory, RAG or ingest (a test asserts it); the logs record the file name and size, never content or the user id.
  - Erasure: `erase()` (GDPR art. 17) removes the person's folder too.
- **Not done.** Streaming the upload from disk (the file is read into memory: a 30 minute session is about 57 MB); resuming an interrupted upload; a Wi-Fi-only rule; iOS and the other apps.
