## 455. ERI Task on iOS: the orb dictates with ERI's own STT (2026-11-24, branch `feat/ios-task-orb-stt`)

Gap 5 of the iOS/Android parity audit (2026-11-24). On Android the orb of the quick-add bar records and transcribes with the ERI
server (§441, §445); on iOS the orb only put the cursor in the field, where the keyboard's mic key dictates, which on iOS is Apple's
recogniser (audio to a third party). Same rule as §445: no app of the family hands audio to a recogniser it does not own.

### 455.1 Behaviour

- Tap the orb with an empty field (or while recording): the phone records the microphone (permission asked on the first tap), a second
  tap stops, the audio goes **only to the ERI server** (`POST /v1/app/transcribe`) and the text is put in the quick-add line, so the
  parse chips show what was heard. Nothing is sent by itself. Orb: listening while recording, thinking while transcribing, error on
  failure. Recording stops by itself after 60 s.
- Offline (the sync reports the server unreachable): no recording, a message says that dictation uses the server. Errors (en/it): no
  speech, microphone denied, failed, offline.
- No Apple Speech, no Google, no on-device recogniser. Without a `dictation` source (dev fixture) the orb keeps the old behaviour.
- Not done: the live socket with partials (Android has it, §91) and the long-press to ERI voice: iOS records a WAV and posts it, like ERI Note and ERI Chat.

### 455.2 Code

- `:core:tasks` commonMain `dictation/TaskDictation.kt`: `TaskDictationTools` (record 16 kHz mono WAV: the same contract as ERI Note's
  `NoteTools`), `TaskDictationSource` (tools + `transcribe` + `offline`), `TaskDictation` (the state machine) and `TaskDictationUi`. `TasksEnv.dictation`
  (default null). `TaskList.kt` `QuickAddBar` uses it. Strings `dictation_*`, `mic_denied` en/it.
- `:app-ios-task` iosMain `IosTaskTools.kt`: `AVAudioRecorder` into a temporary WAV, a **copy** of the recorder of `IosNoteTools` (the two apps
  do not depend on each other); `MainViewController` wires `repository.transcribe()`.
- `apps/brain-ios/generate-xcodeproj.rb`: ERITask had `mic: nil`; now `NSMicrophoneUsageDescription` (en) plus `ERITask/{en,it}.lproj/InfoPlist.strings`
  (microphone, camera, local network) as variant resources.
- Android is unchanged: `app-tasks` has its own `ServerDictation` path.

### 455.3 Tests and what is verified

`TaskDictationTest` (commonTest: record then transcribe into the field, denied mic, nothing recorded, blank text, offline, server failure keeps
the field untouched, time limit, cancel, insert). Not verified without a Mac/phone: that the recording works with a real microphone, the permission
prompt text, the orb states on a device. The `ios-build` workflow checks that it compiles and links.
