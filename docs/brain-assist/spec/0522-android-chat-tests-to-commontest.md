## 522. ERI Chat for Android: the tests of shared code move to `:core:chatui` `commonTest` (2026-11-25, branch `refactor/chat-clean-2`)

Final audit of chat / notes / tasks, step 2: since SPEC 506-515 most of what `:app-chat` tests lives in `:core:chatui` `commonMain`, but its tests still sat in `app-chat/src/test`. No production code changed; no test removed.

### 522.1 What moved
- 54 test files (`ConversationViewModelTest`, `CodeViewModelTest`, `HistoryViewModelTest`, `ConversationReducerTest`, the Code, Studio, artifact, outbox, offline, share and settings tests, and their `Fakes.kt`) went from `app-chat/src/test/.../chat` to `core/chatui/src/commonTest/.../chat` (same package, so nothing else changed). 553 test functions; with the 445 that were already there (they did not compile on `main`, see 522.2) the module now runs 998, on the JVM here and on iOS in the CI job that runs `:core:chatui:iosSimulatorArm64Test`.
- Five were made common: `CodeFoldTest` (`org.junit` to `kotlin.test`), `ArtifactCardChannelTest` (`URLEncoder` replaced by a few lines that encode the same way), `CodeTaskCardTest` (`KClass` instead of `Class`), `ConversationReducerTest` (`kotlin.io.encoding.Base64`), `OfflineChatTest` (a plain exception instead of `java.io.IOException`).
- Two were split: `ChatVoiceTest` (the transcriber half stays as `ChatTranscriberTest`, it tests `ChatTranscriber`, which is still in `:app-chat`) and `VoiceRecentsTest` (`ChatFocusTest` stays: it tests the Android per-orientation switch and uses `android.content.res.Configuration`).
- `FakeAgents.kt` was deleted: it declared the same class, line for line, as `AgentsTest.kt` in the same package.

### 522.2 Repaired: `:core:chatui` `commonTest` did not compile on `main`
`CodeLiveTest` had no import of `CodeApprovalUi` and `CodeNewProjectTest` delegated with `by Fake().apply { ... } {`, which the parser rejects; the first needed one import, the second a `val` for the delegate. Nothing else was wrong, so the 445 tests that were already in the module run again too (they could not be compiled together with the other two).

### 522.3 Left in `:app-chat` on purpose (they follow the code they test)
`ArtifactMapNetPolicyTest`, `ArtifactWebViewPolicyTest`, `AttachmentReadTest` (`InputStream`), `CarExtrasTest`, `ChatPushChannelTest`, `CodeSharedFileTest`, `WidgetDataTest` (`java.time`), `ChatTranscriberTest`, `ChatFocusTest`; and the three that read Android resources or the manifest as files: `ChatErrorStringsTest`, `FormatStringUsageTest`, `LocalBrainManifestTest`.

### 522.4 CI
The Android CI ran `:app-chat:testDebugUnitTest` and nothing of `:core:chatui` (only the iOS job on the Mac does). Moving 553 tests out of `:app-chat` would have taken them out of the Linux CI, so `.github/android-apps.json` now lists `:core:chatui:testDebugUnitTest` among the tests of ERI Chat. Until this lands, `:core:chatui` `commonTest` does not compile on `main` (522.2): the other chat-clean PRs (521, 523) do not run it either.

### 522.5 Checked
- `:core:chatui:testDebugUnitTest` 998 tests, `:app-chat:testDebugUnitTest` 42 tests (40 before the split of two files plus the two halves), 0 failures; 595 test functions in `main` before, 553 + 42 after.
- `scripts/spec-sections.py`.

### 522.6 Not checked: to run on the Mac
- The moved tests were compiled for the JVM only. They use common APIs only (grep for `java.*`, `System`, `Locale`, `format`, threads: none left), but `:core:chatui:iosSimulatorArm64Test` has not run: a test that passes here and fails there is possible (`runTest` timing, string formatting).
