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
  (language, condition). Embeddings only, never audio. Android: a JSON file in `noBackupFilesDir` (out of backups), one file per user, never
  synced, never in settings sync, logs or diagnostics. Nobody but the user can read or delete it (no API exists for it; there is no admin path).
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

Unlocking use from the lock screen and recognising people on shared home devices (designed in the design document, tier table user-configurable);
the gate in ERI Chat's voice and in dictation (`Dictation.kt` has its own turn logic); iOS (the common code compiles for it, no verifier exists
there); target-speaker extraction and denoise (phases 2-3); WER in the offline evaluation; a multilingual model (VoxBlink2-trained WeSpeaker models are
not in the sherpa-onnx release set).

### 850.4 Tests and what is verified

`SpeakerGateTest`, `SpeakerProfileTest`, `NearFieldGateTest` (warm-up), `VoiceSessionTest` (a neighbour keeps a turn open without the gate; with it
the turn closes while the neighbour still talks and is not discarded). Ran in the `android-dev` container: `:core:assist:testDebugUnitTest`,
`:androidApp:testDebugUnitTest` (includes the i18n guard), `:androidApp:lintDebug`, `:app-chat:compileDebugKotlin`. Not verified: iOS
compilation, any measurement on a phone (the app logs wall and CPU ms per window into the test log), accuracy on Italian/French speech.
