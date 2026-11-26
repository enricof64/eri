## 375. ERI Chat iOS: read aloud (2026-11-18, branch `feat/ios-chat-readaloud`)

The «Read aloud» action under a finished answer, as in ERI Chat for Android (`ReadAloud` in `app-chat/…/ui/Platform.kt`). Android
reads with the **system text-to-speech on the device**, not the server voice (`giovanni` is the voice of the live voice chat, a
different path that needs the network), so iOS does the same with the system voice: nothing leaves the phone, it works offline. Not done on
purpose: the server TTS voice for answers (it would cost a round trip and tokens of audio per answer, and Android does not), reading
highlight, speed or voice settings.

### 375.1 Contract

- **Where the code is.** `:core:chatui`: the `ReadAloud` interface and `SpeechText.plain` (commonMain), `rememberReadAloud()` as an
  `expect`. iOS (`iosMain`) implements it with `AVSpeechSynthesizer` **in Kotlin/Native**: no Swift hook is needed (the Swift host
  `apps/brain-ios/ERIChat` is unchanged). The Android actual returns `null` (the action is hidden; the Android app keeps its own).
- **UI.** A speaker icon between Regenerate and Share under a finished answer. Tap plays, the icon becomes «Stop», tap again stops.
  Strings `chat_read_aloud` / `chat_read_aloud_stop` (en, it).
- **One at a time.** The synthesizer is a process-wide singleton: playing another answer replaces the current one; the stale
  utterance's cancel callback does not clear the new state.
- **Leaving the chat.** `ReadAloudStopOnLeave()` in `ConversationScreen` stops the reading when the conversation leaves the
  composition (back to the list, panel navigation). Scrolling an answer out of view does not stop it. `stop()` does nothing, and
  does not touch the audio session, when nothing of ours is playing.
- **Audio session (Apple's guidance for spoken content).** Category `playback`, mode `spokenAudio`, option
  `interruptSpokenAudioAndMixWithOthers`: heard **with the silent switch on**, pauses podcasts and audiobooks while reading and lets
  them resume (`notifyOthersOnDeactivation`) when it ends or is stopped. The deactivation is best effort.
- **Language follows the answer.** `NLLanguageRecognizer` on the spoken text picks the voice (`AVSpeechSynthesisVoice(language:)`);
  when it cannot tell, the device's default voice is used.
- **What is spoken.** Markdown marks, code blocks and link targets are dropped (same rule as Android).

### 375.2 Tests and what is verified

`SpeechTextTest` (common). The Kotlin/Native code is compiled on Linux; it was **not run** on a device or simulator. Silent-switch
behaviour, ducking of other audio, voice choice per language and the interplay with dictation/voice chat (which use their own
`playAndRecord` session; starting a reading during them may change their category) need a check on the Mac/iPhone
(`docs/dev/ios-mac-verification.md`, Chat).

### 375.3 Moved behind a port (SPEC §624)
The `AVSpeechSynthesizer` code now sits in `SpeechOut.ios.kt` behind the shared `SpeechOut` port; `ReadAloud` is the shared `ReadAloudController` over it. Behaviour is unchanged.
