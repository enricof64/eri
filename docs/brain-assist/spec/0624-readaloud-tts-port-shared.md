## 624. Read aloud: the system speech behind one port, the toggle shared (2026-11-26, branch `refactor/readaloud-shared`)

The move of the read-aloud into `:core:chatui` had stopped half-way (SPEC §375 put the iOS player there, §566 moved only the spoken text and left Android's `TextToSpeech` wrapper in `:app-chat`, noting that the shared `ReadAloud` had toggle semantics Android's action lacks). This closes it: the platform part is only the speech engine, everything else is shared.

### 624.1 What is shared now
- `SpeechOut` (commonMain): `speak(text, onDone)` replaces what is being spoken, `stop()`. `expect rememberSpeechOut()`.
- Android actual: the `TextToSpeech` wrapper that was in `app-chat/…/ui/Platform.kt` (device language read at each call, `QUEUE_FLUSH`, shut down when the composable leaves), plus an `UtteranceProgressListener` that reports the end. iOS actual: the `AVSpeechSynthesizer` code of §375 unchanged (spoken-audio session, language by `NLLanguageRecognizer`), behind the port; a replaced or cancelled text reports to its own callback only.
- `ReadAloudController(out): ReadAloud` (commonMain): `playing` and `toggle` (tap on the playing answer stops it, another answer replaces it, the late callback of a replaced text is ignored through a generation counter). iOS's `rememberReadAloud()` is this controller over the iOS port. Tested in `ReadAloudControllerTest` with a fake port.
- The Android copy (`ReadAloud` class and `rememberReadAloud()` in `Platform.kt`) is deleted.

### 624.2 What Android does with it
ERI Chat's `ChatHomePlatform.rememberReadAloud` slot speaks `SpeechText.plain(text)` through the shared `SpeechOut`: tap = speak (and restart), no state, no stop icon, as before. ERI Brain's chat still has no read-aloud: Android's `rememberReadAloud()` actual stays `null`.

### 624.3 Differences, on purpose
None visible on Android. Not unified on purpose: Android's restart-on-tap against iOS's tap-to-stop with the stop icon. Giving Android the toggle would show a Stop icon and change what a second tap does; it is one line (`ReadAloudController` in the slot) if the owner wants it. Invisible: Android now also reports the end of an utterance (unused by the Android action).

### 624.4 Not verified
iOS: compiled to the klib on Linux, not run (silent switch, ducking, voice per language, §375.2 list still open). Android: compiled and the controller tested on the JVM; speech on a device not heard. No screenshot parity: no composable or resource changed.
