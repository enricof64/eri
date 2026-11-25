## 523. ERI Chat for Android: the artifact policy reads the shared sandbox; two files move to `:core:chatui` (2026-11-25, branch `refactor/chat-clean-3`)

Final audit of chat / notes / tasks, step 3 («doubles»): the part of the audit's list of twins where one side could go away without touching what Android shows. No visible change on Android; no function removed; nothing of iOS changes.

### 523.1 What changed
- `ArtifactWebViewPolicy` (Android) said twice what `ArtifactSandbox` (`:core:chatui`, the iOS contract) already says: the opaque origin (`BASE_URL`), the encoding, the local schemes, which requests may pass (`isAllowedRequest`), that no navigation does, no JS dialogs, no file chooser. It now READS those from `ArtifactSandbox`; only what is the WebView's own stays written there (`Flag`, the 403 answer, permissions, geolocation). A change of the origin or of the request rule now changes both viewers, and both tests (`ArtifactWebViewPolicyTest`, `ArtifactSandboxTest`) check the same code.
- `isAllowedRequest` is now the sandbox's. The two differed only on a scheme followed by a space before the colon (`data :x`): Android trimmed the scheme and let it through, the sandbox does not. WebView never hands such a URL to `shouldInterceptRequest` (it is not a scheme; Chromium resolves it against the opaque origin and it is blocked either way), so nothing observable changes; the stricter rule is the one that stays.
- `ChatTranscriber` (online dictation to the server, fallback to the phone's STT) had no Android type in it: it moved to `:core:chatui` `commonMain` (same package), its test stays where it was and runs against it.
- `ArtifactViewHolder` (a `ViewModel` that keeps the shared artifact viewer alive across rotations) moved to `commonMain` for the same reason.

### 523.2 Looked at and NOT merged, and why
- `ChatErrorText` / `ChatErrorTexts`: the word for four causes differs between the two (`tls`: «phone» / «device»; `auth`, `not_found`, `read_only`: other sentences). Using the shared one would change what Android says or what iOS says; that is a decision on the wording, not a refactor.
- `FileChatCache` / `BlobChatCache`: `BlobChatCache` keeps an index of what it wrote. Installed copies hold pages written by `FileChatCache` that no index knows: they would never be pruned and `clear()` (logout) would leave them on disk. It needs a one-time migration, not a swap.
- `ui/ChatFocus`: the Android switch is per orientation and mirrored with the server; the shared `ChatFocus` is one choice. Same idea, not the same behaviour; delegating would only move lines.
- `ReadAloud`: the shared `expect` returns `null` on Android and nothing on Android reads it (the Android chat goes through `ChatHomePlatform`).
- `ArtifactMapNetPolicy`: `serverBase` validates the server URL with `java.net.URI`; a hand-written parser would have to match it case by case in a security check. Not simple, left.
- `WidgetData` (`java.time`) moves in its own step with a `java.time` oracle test (SPEC 524); the share sheet UI (`ShareActivity`) is not moved, see 524.3.

### 523.3 Checked
- `:core:chatui:compileDebugKotlinAndroid`, `:app-chat:testDebugUnitTest` (`ArtifactWebViewPolicyTest`, `ChatVoiceTest` with the transcriber tests, 0 failures), `:app-chat:lintDebug` (0 errors, same 285 warnings as `main`); `:app-chat:recordParityShots` on `origin/main` and on this branch: 48 states, byte-identical; `scripts/spec-sections.py`.

### 523.4 With SPEC 522 (the tests move) applied on top
- Checked on a throwaway branch (this one plus the commit of SPEC 522): `:core:chatui:testDebugUnitTest` (998 tests, `ArtifactSandboxTest` among them) and `:app-chat:testDebugUnitTest` (42), 0 failures. Once both are in, `ChatTranscriber` is in `:core:chatui` `commonMain` and `ChatTranscriberTest` (SPEC 522) is the only thing of it left in `:app-chat/src/test`: it can move to `commonTest` in any later step.
- Alone, this branch cannot run `:core:chatui` tests: `commonTest` of the module does not compile on `main` until SPEC 522 lands.

### 523.5 Not checked
- `:core:chatui` for iOS (`ChatTranscriber`, `ArtifactViewHolder` are only compiled for the JVM / Android target here; both use only common APIs, `viewModelScope` included): to compile on the Mac.
- Nothing was run on a device or emulator.
