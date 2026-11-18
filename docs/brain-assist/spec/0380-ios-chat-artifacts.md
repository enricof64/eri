## 380. ERI Chat iOS: artifacts (library, sandboxed viewer, inline cards) (2026-11-17, branch `feat/ios-chat4-artifacts-1`)

Row 11 of the iOS parity gap table: the «Artifacts» tile of the side panel, the viewer, and the cards under the answers, as in
ERI Chat for Android (`app-chat/…/chat/artifacts/`) and the web (`js/chat/artifacts*.js`), on the server API of §18. Not done on purpose:
«Send to ERI Code» (iOS has no Code area yet), `map` artifacts' tiles (§102, see 297.3), auto-opening the viewer on the `artifact`
event (Android does not on phones either), deleting an artifact (neither Android, the web nor §18.2 has a route for it).

### 380.1 Contract

- **Where the code is.** Common Kotlin in `:core:chatui`, package `io.github.enricof64.eri.chatui.artifacts` (a different package from
  Android's `io.github.enricof64.eri.chat.artifacts`, so nothing collides in the Android APK): `ArtifactViewerModel`,
  `ArtifactLibraryModel` (plain classes with their own scope, ports of Android's two view models), `ArtifactCardChannel` and
  `InlineCards` (ports without JVM APIs), `ArtifactSource`/`ApiArtifactSource` (same calls as Android, `HistoryApi` already had them all).
  The only edits to shared files are additive: `ChatBackend.artifacts` (null by default, so ERI Brain's Chat tab and Android keep no
  artifact UI) and one gated line in `AssistantMessage` (`LocalArtifactCards.current?.Cards(…)`, null unless the host provides it).
- **The web view is injected, not `expect/actual`.** `ArtifactPlatform` (a composable `Surface(spec)` and `shareFile`) is implemented only
  in `:app-ios-chat` (`ioschat.artifacts`): a Compose `UIKitView` around a WKWebView, **no Swift at all**.
- **Library.** The panel tile `artifacts` (replaces the placeholder): `GET /v1/artifacts` newest first, «Load more» with `next_before`,
  a search field that filters **what is loaded** (title, type, language, conversation title; every word) because the server has no
  search route for artifacts — the page says so while more pages exist. A tap opens the viewer over the chat.
- **Viewer** (full screen, over the chat): title with a switcher among the conversation's artifacts, version menu (`GET …/artifacts/{id}?version=`),
  Preview / Code, copy, share (the file through the system sheet: Save to Files, AirDrop, …; binary artifacts such as a PDF use `/download`),
  retry, the same error and renderer-crash handling as Android.
- **Cards under the answers.** A chip per artifact (icon by type, title, version, «Open»); a `ui` artifact (OpenUI) is drawn **inline**: the
  same page in the sandboxed web view, its height read by the app (an isolated `WKContentWorld`, never by the page), capped at 1200 and
  85% of the window, at most 3 live web views (the others show «Tap to show the card»), «Open full screen», and its follow-ups/actions
  through the same one-way channel as Android (§18.3.1): follow-up = the person's next message, action = approval request.

### 380.2 The sandbox (§18.3), matched and extended

Android's `ArtifactWebViewPolicy` has an iOS twin, `ArtifactSandbox` (pure Kotlin, no iOS types, unit-tested), and the WKWebView host maps
it one to one. Layers, each independent of the server's CSP:

| Threat | What the iOS preview does |
|---|---|
| App's cookies/tokens/storage | the document is fetched by the app's HTTP client with the Bearer header and handed over as a string; the web view gets a fresh **non-persistent** `WKWebsiteDataStore` per preview; the token is in no URL, cookie or script |
| Network from the page (fetch, XHR, image, WebSocket, iframe, beacon) | a content rule list (block `.*`, then `ignore-previous-rules` only for `^data:` and `^blob:`) compiled and attached **before** `loadHTMLString`; if it cannot be compiled the page is NOT loaded and the viewer says so (fail closed); plus the server's CSP `<meta>` |
| Navigation (links, `location=`, forms, redirects, meta refresh) | a navigation gate allows exactly one main-frame navigation (the document at `https://artifact.invalid/`) and cancels every later one; sub-frames only `data:`/`blob:`/`about:`; the delegates are kept strongly (WKWebView holds them weakly: a collected delegate would mean «allow») |
| Links to the outside | **none**: all navigation is refused, like Android; Markdown links are inert from the server and an «open in Safari» allow-list would be dead code for them and an exfiltration path for an `html` artifact |
| JS bridge / custom scheme | no `WKScriptMessageHandler`, no `WKURLSchemeHandler`, no `evaluateJavaScript` result read by the page; the app's own height query runs in `WKContentWorld.defaultClientWorld` |
| Popups, dialogs | `createWebView…` returns nil, `javaScriptCanOpenWindowsAutomatically` off, alert/confirm/prompt answered «cancel» with nothing shown |
| Camera, microphone, motion | media-capture and orientation permission requests are **denied** (the app itself holds camera and microphone permission for attachments and dictation: this denial is what keeps an artifact from using it) |
| File access | no `loadFileURL`, no file URLs, no file chooser |
| Other | link preview off (a long press would load the link), data detectors off, back/forward gestures off, AirPlay/PiP off, media only after a tap, not inspectable, authentication challenges cancelled; a content-process crash drops the preview (never reloads) |

Known limits, same as Android: WebRTC cannot be switched off in a web view (a hostile `html` artifact could try a STUN request with
what it contains); a script can still read `document.cookie` of its own session-only store (isolated from the app, gone with the view).
The card channel needs a tap on Android (`hasGesture`); `WKNavigationAction` has no such flag, so on iOS a touch on the card in the last
two seconds stands in for it, on top of every other check (frozen follow-ups, `ui` type only, main frame, rate limit).

### 380.3 Tests and what is verified

- Common tests (`:core:chatui:testDebugUnitTest`, green): `ArtifactSandboxTest` (the security test list: every flag, every forbidden request
  and navigation, the gate, the rule list structure, the probe page has no CSP and counts ten abilities, every other fixture has the CSP,
  the card channel and percent decoder, inline-card rules and budget), `ArtifactViewerModelTest` and `ArtifactCardChannelTest` (ported from
  Android's tests, same cases), `ArtifactLibraryModelTest` (paging, search, fixture). Android (`:app-chat:testDebugUnitTest`, CI) stays green;
  `compileKotlinIosSimulatorArm64` of `:core:chatui`, `:app-ios-chat` and `:app-ios-brain` passes on Linux.
- Fixture (`-eriDevFixture`): seven canned artifacts (page with a script, chart, SVG, Markdown, code, a `ui` card, and a **probe** page without CSP
  that tries fetch, XHR, image, WebSocket, iframe, `window.open`, camera, microphone, `location=` and a form, and prints BLOCKED/REACHED with the error
  name for each; cookies are printed as ISOLATED). Launch args: `-eriDevOpenChat fx-artifacts`, `-eriDevPanel artifacts`,
  `-eriDevArtifact fx-art-probe[:version]`, `-eriDevArtifactMode code`. Debug builds log the gate's verdicts as `ERIArtifact:` lines.
- Enforced by absence rather than by a setting: `INSPECTABLE`, `FILE_ACCESS`, `JS_BRIDGE` and `CUSTOM_URL_SCHEME` (nothing is added, nothing is called).
- Simulator: see the PR for the run (the shots are taken from the fixture: chat with chips and the inline card, the panel list, the viewer for each
  type, the probe, en/it, light/dark). Status of this section is updated with the result.
- NOT done: `map` artifacts show no tiles (they need a request interceptor; WKWebView only has one for custom schemes, which are forbidden here).
- Needs the owner's real iPhone: the camera and microphone denial (the simulator has no camera: `getUserMedia({video})` rejects there whatever the
  delegate says; the microphone line proves the delegate), a tap on a card follow-up and on an action (`WKNavigationAction` gives no gesture flag: the
  two-second touch window is device behaviour), a real server's render document (size, gzip, mermaid), Save to Files from the share sheet, memory with three
  live card web views, drag-to-scroll of the message list when the finger starts on an inline card.
