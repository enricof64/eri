## 294. ERI Chat iOS: dictation in the composer (2026-11-16, branch `feat/ios-chat3-attach-1`)

The composer of ERI Chat on iOS gets a dictation microphone: voice into the text field, distinct from the voice
CONVERSATION (which keeps its own button, now drawn as a waveform when both are present). Android's chat already has it.
Not done on purpose: live partial text (Android streams to `/v1/app/transcribe/ws`; iOS takes the final text only), and
sending by itself: the text always lands in the field for the person to read and send.

### 294.1 Contract

- Tap the mic: record (`AVAudioRecorder`, 16 kHz mono 16-bit PCM WAV, the recipe of ERI Note's dictation). Tap the red
  square: stop; the WAV goes to `POST /v1/app/transcribe` (multipart `audio`, optional `lang` = the phone's language), the
  same route and `TranscribeApi` Android's chat uses; the text is inserted after what is in the field.
- X (above the field) cancels: the recording or the transcription in flight is thrown away. Recording stops by itself at 3 minutes.
- Errors, plain it/en, one line above the field, gone after 5 s: microphone off (names the Settings path), nothing heard,
  server not reachable, failed.
- Shared code: `core/chatui` `composer/ComposerTools` (platform capabilities, defaults = absent), `ComposerDictation`
  (state machine), `ChatBackend.transcribe`. Android's composer and ERI Brain do not pass tools, so nothing changes there.
- iOS: `IosComposerTools` in `app-ios-chat` (iosMain). `NSMicrophoneUsageDescription` now also names dictation.
- Debug seams (debug builds only): `-eriDevCanned YES` (no microphone: recording "works", the fixture answers with a fixed
  sentence in the phone's language), `-eriDevDictate recording|done`.

### 294.2 Tests and what is verified

- `ComposerDictationTest` (common): record, transcribe, insert; denied; no speech; offline vs failed; cancel while recording and while
  transcribing; the 3-minute limit; spacing of the inserted text.
- Simulator (iPhone 17 Pro, iOS 26.5), canned mode: idle, recording, and the dictated text in the field, en light and it dark
  (the dictation screenshots (removed from the repository on 2026-12-15)).
- NOT verified: a real microphone, the system permission prompt, `AVAudioSession` sharing with the voice conversation, a real server.
