## 566. ERI Chat: focus switch and read-aloud text on the shared pieces (2026-11-26, branch `refactor/chat-focus-readaloud`)

### 566.1 ChatFocus
`ui/ChatFocus.kt` was a third copy of the focus switch. It is now the shared `ChatFocus(FocusStore)`: Android only supplies a `FocusStore` per orientation (`focus_portrait` / `focus_landscape`, mirrored with the server by `ChatUiPrefs`) and a `ChatFocusSwitch` over its `StateFlow`. The `ChatFocus.Store` / `Orientation` types are gone.

### 566.2 ReadAloud
The text the system voice reads (`plainForSpeech`, four regexes) is the shared `SpeechText.plain`; a test compares it with the old rule on eight samples. The Android `TextToSpeech` wrapper stays in `Platform.kt`: the shared `ReadAloud` interface has toggle / playing semantics (tap again = stop) that Android's action does not have, and the Android `actual` of `rememberReadAloud()` returns `null` on purpose so ERI Brain's chat does not gain a button.

### 566.3 Differences, on purpose
None visible.
