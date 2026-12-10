## 513. Android Chat: composer, message item and conversation pane move to the shared module (2026-11-25, branch `refactor/chat-ui-shared-3`)

Step 4 of the code-sharing audit (Chat, UI), third slice, after 508 and 510. No visible change on Android. The bottom of the cascade named in 510.5 is done: the files below were Android's own copy; they now live in `:core:chatui` `commonMain` (same packages, so `:app-chat` imports are unchanged) and `:app-chat` uses them from there. iOS does NOT draw them yet: its chat keeps `ChatScreens` / `ChatConversationExtras` / `chatui.composer`. Swapping iOS to the richer Android screens is a visible iOS change that cannot be checked from this server, so it is left for a session with a Mac.

### 513.1 What moved
- Cards and small views: `ReplyUi` (swipe-to-reply, quote block, chip), `AskCard`, `InlineApprovalCard`, `GroupedApproval`, `ChatContextRingUi` (+ `ChatContextRing`, the logic), `StepTimelineView`, `LiveTurnUi`, `SourcesUi`, `TimerCard`, `ArtifactCard`.
- The three big ones: `Composer`, `MessageItem`, `ConversationPane`.
- Voice widgets: `DictationButton`, `tentativeDictation` / `TentativeSuffix`, `LocalDictationPreview`, `dictationErrorText`, `VoiceChatBar`, `VoiceChatUiState`, `ComposerVoice` (the state machine).
- 4,025 lines leave `:app-chat/src/main/kotlin` (about 3,900 are moves; about 130 added for the Android adapters).
- NOT moved: `ChatHome`. It is one 1,250-line function that wires `SettingsUi`, `CodeScreens`, the ERI Code launchers, `ChatVoiceChat`, the container and the car/share entry points; it cannot leave `:app-chat` before `CodeScreens` and `SettingsUi` do (another slice) and it needs the activity-result wiring split first. Nothing in it was changed except imports.

### 513.2 Platform seams (expect/actual or interfaces)
- `ComposerPlatform` / `ComposerPlatformProvider` / `LocalComposerPlatform` (commonMain): photo, camera and file pickers, camera and microphone permissions, dictation state and toggle, thumbnails. Android's implementation is `AndroidComposerPlatformProvider` in `:app-chat` (the launchers and `rememberChatDictation` code that used to sit inside `Composer`); `MainActivity` and the debug gallery provide it. The default `NoComposerPlatform` offers nothing (iOS never reads it).
- `PlatformHooks.kt`: `rememberToast`, `rememberApprovalGateFactory` (+ `rememberUnlockThen` built on the shared `ApprovalGate`), `clockText`, `deviceLanguage`, `KeepScreenOn`, `PlatformBackHandler`. Android actuals are the code that was inline before (`Toast`, the biometric prompt of `AndroidApprovalGate` — moved to `androidMain` —, `SimpleDateFormat`, `Locale`, `LocalView.keepScreenOn`, `BackHandler`).
- `InlineCardSlot` (interface): the OpenUI cards inside an answer run in a hardened WebView, Android only. `InlineCardHost` implements it; `MessageActions.inlineCards` is now typed by it.
- `ChatContextRing.tokens(n, decimalComma)` instead of a `Locale` (same output for en/it; the shared `decimalComma()` decides); `oneDecimal` replaces `"%.1f".format`.
- `condenseErrorRes` stays in `:app-chat` for the toast in `MainActivity` (returns `R.string`); the screen reads `condenseErrorText` (a `StringResource`). Same trick as `codeErrorStringRes` in 510.

### 513.3 Strings
- About 50 more entries move to `composeResources` with `app-chat/tools/move_strings_to_chatui.py --ported=<file>`; the tool now also turns `%%` into `%` and bare `%d` into `%1$d` (Compose Resources collapses neither). `assistant_suggestions` is a shared `<string-array>`; `mic_denied`, `voice_chat_mute` and `voice_chat_unmute` are in both places (Android still reads them with `getString` / from `VoiceModeScreen`).
- Texts that changed on iOS because Android wins: the context ring keys now carry the `%` in the text (`chat_ctx_usage`, `chat_ctx_usage_estimated`, `chat_ctx_description`, `chat_ctx_auto`), so `ComposerControls` passes the bare number: iOS shows «39%» (en) / «39 %» (it) as Android does, instead of «39 %» in both languages.
- Fixed on Android on the way: the shared `chat_ctx_description` / `chat_ctx_auto` had lost the `%` Android showed before SPEC 506 (the screen already read the shared text).
- `CodeScreens.kt` got 7 mechanical `R.string.x` to `Res.string.x` line rewrites of the keys the script moved (`ctx_ring_*`, `code_unlock_*`, `code_deny`); nothing else in it.

### 513.4 Verified
- `:core:chatui:compileCommonMainKotlinMetadata` (common code checked against common APIs only), `:core:chatui:compileDebugKotlinAndroid`, `:app-chat:compileDebugKotlin`, `:app-chat:compileDebugUnitTestKotlin`, `:app-chat:compileDebugAndroidTestKotlin`, `:app-chat:lintDebug`: green, in the `android-dev` setup (temurin 17 + persistent SDK).
- `:app-chat:testDebugUnitTest`: 595 tests, 0 failures (`ChatContextRingTest` now passes the decimal comma as a boolean; `CodeTaskCardTest` and `InlineCardsTest` read the shared ids / classes).
- `:app-chat:recordParityShots` before and after: the 48 Android reference screenshots are byte-identical (`cmp`).
- `@Synchronized` on `InlineWebViewBudget.acquire/release` is gone with the duplicate `InlineCards.kt` (Android now reads the shared copy): both methods are called only from composition effects on the main thread.

### 513.5 Not verified, to compile on a Mac
- No Kotlin/Native compile of `iosMain`: `PlatformHooks.ios.kt` (LocalAuthentication unlock gate, `NSDateFormatter`, `NSLocale`, `idleTimerDisabled`; the toast and the back handler are no-ops) and `ComposerControls` (the changed context-ring arguments). Nothing seen on a simulator. Check: `ios-build.yml`, or open the iOS Chat app and the context popover of the composer.
- No screenshot covers the Composer's pickers, the camera, the dictation, `ReplyUi`, `InlineApprovalCard`, `GroupedApproval` or the voice bar; no emulator run.
- `:core:chatui:testDebugUnitTest` still does not compile on `main` (`CodeLiveTest`, `CodeNewProjectTest`), so it was not used.

### 513.6 Dictation while typing: the mic stays, the words land at the cursor (2026-12-10, branch `fix/dictation-while-typing`)
- Old: as soon as the field had text the mic disappeared (the send button replaced mic + orb), and dictated text was appended at the end of the field.
- Now: the mic is always next to the send button when the platform has dictation (`ComposerVoice.micVisible`); with text it sits left of send, with an empty field it is still left of the orb. Layout and sizes are unchanged.
- The dictated text is inserted at the cursor (`DictationInsertion.point` / `insert`): the end of the selection while the field has focus (a selected range is kept, never replaced), the end of the text when the field has no focus. One space is added only where the new words would touch a word; an empty transcript changes nothing; the cursor ends right after the dictated words. Same path for every engine (server live/final STT, on-device sherpa-onnx), because they all call the composer's `onText`.
- The muted live text (§91) is drawn at the same insertion point (`TentativeSuffix(at)`), so nothing moves when the final lands.
- The field now holds a `TextFieldValue` (selection) kept in step with the `input` string; ERI Code, ERI Notes' own editor and the Assist overlay are untouched.
- Verified: pure logic in `DictationInsertionTest` (commonTest). Not verified: no device or emulator run.
