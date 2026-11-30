## 766. Desktop apps: Handoff, Spotlight and the Share extension (2026-11-29, branch `feat/desktop-continuity`)

What Tauri (a web view in a Rust shell) can reach of the Apple «continuity» features, what was built, and what needs a system extension that Tauri does not make.

| Feature | Verdict | State |
|---|---|---|
| **Handoff** (Mac → iPhone/iPad) | feasible with `NSUserActivity` through `objc2-foundation` | built, off by default (`"handoff": true`) |
| **Spotlight** (index, open from a result) | index feasible with `objc2-core-spotlight`; opening a result needs one delegate method added at run time | built, off by default (`"spotlight": true`) |
| **Share extension** (Share sheet → ERI) | NOT possible from Tauri: needs a separate Xcode target embedded in the bundle | plan below, not built |

### 766.1 Handoff

`continuity.rs` advertises the main window's page as a web activity (`NSUserActivityTypeBrowsingWeb`, `webpageURL`, `eligibleForHandoff`), updated every 3 s, cleared when the window is hidden.
Only own-origin URLs of `/`, `/index.html` and `/chat.html` are advertised, and only the query parameters `c`, `code` and `tab` with clean values (`handoff_url`; the setup page, the login pages and any
other page never are). An iPhone or iPad on the same iCloud account with Bluetooth and Wi-Fi shows it and opens the page in the browser.

Limits, honestly: (1) the chat page does not write the open conversation into its URL, so today the handoff is «the chat page», not «this conversation»; a one-line web change
(`history.replaceState(null, '', '?c=' + id)` when a conversation opens, which `boot.js` already reads) makes it conversation-level without touching this code; (2) opening it in the **ERI Chat iOS app**
instead of the browser needs Universal Links: an `apple-app-site-association` file on the server (`/.well-known/`, listing the iOS app id and `/chat.html`) and the `applinks:` Associated Domains entitlement in the
iOS app; (3) Handoff is delivered only for apps signed with a team: an ad-hoc build may be ignored by the system, so turn it on after §762's Developer ID builds.

### 766.2 Spotlight

`"spotlight": true`: 40 s after start and every 15 min the app reads the conversation list and the notes list **without content** (`?exclude=content`) and replaces its CoreSpotlight domain `eri.<product>` with
**titles** (and a conversation's one-line preview): bodies never enter the system index. «Sign out» deletes the domain. A chosen result reaches the app as `application:continueUserActivity:restorationHandler:`; the
windowing library's delegate does not implement it, so `mac_continuity::install_continue_handler` adds the method to the delegate's class with `class_addMethod` (nothing is replaced; if a future library version adds its
own, the add is refused, a line is logged and results stop opening the app). The result opens `/chat.html?c=<id>` or the notes section (`/?tab=note`), identifiers validated.

### 766.3 Share extension: technical plan (needs manual Xcode work)

1. **Target**: new Xcode project `share/ERIShare` with a macOS *Share Extension* (`NSExtensionPointIdentifier = com.apple.share-services`), bundle id `<app identifier>.share`, `NSExtensionActivationRule` accepting text, one URL and up to
   5 files/images. Principal class: a small `NSViewController`/SwiftUI composer or none (silent share).
2. **App Group**: the same `group.<TEAMID>.io.github.enricof64.eri` (macOS: team-prefixed) in the entitlements of the app AND the extension; the extension is sandboxed (`com.apple.security.app-sandbox`, `network.client` if it uploads).
   For Developer ID distribution the group may need a provisioning profile embedded in both: verify in the Apple Developer portal before relying on it.
3. **Hand-over**: the extension writes the shared item (JSON + copied files) into the group container `shared-inbox/<uuid>/`, then opens the app with `eri-chat://share?id=<uuid>` (`NSWorkspace`). The app's strict link parser
   (`product::parse_link`, links carry no data) gets one more action `share` accepting only a UUID; the app reads and deletes the folder.
4. **Delivery to the chat**: remote pages have no IPC by design (§289), so the app can only hand text/URLs to the page by `eval`-dispatching a `CustomEvent('eri-share', {detail})` that the chat page must listen for
   (a small web change: put the text in the composer, add files through the existing `addFiles`). Files: the page already takes HTML5 drops (§763); the app would have to synthesize a drop, which is fragile: prefer the page
   fetching `shared-inbox` through a narrow, new bundled command only for the `chat` window, which would be a security review of its own.
5. **Embedding in a Tauri bundle**: build the appex with `xcodebuild` before `tauri build`, then `bundle.macOS.files: {"PlugIns/ERIShare.appex": "../share/build/ERIShare.appex"}`; codesign the appex first (inside-out) with the same
   Developer ID and its own entitlements, then the app (Tauri signs the app; the appex must already be signed), notarize everything together (§762).
6. **Cheaper partial alternatives not built**: a *Services* menu entry (`NSServices` in `Info.plist` + a service provider object: same delegate-injection technique as 766.2) for selected text; `CFBundleDocumentTypes` + `RunEvent::Opened`
   so «Open With ERI Chat» and Dock drops deliver file paths to the app (still needs the page to take them).

### 766.4 Tests and what is verified

Verified 2026-11-29 on the Mac M3: `cargo test` 94 tests green incl. URL filtering for Handoff, identifier round trip/rejection, an index plan that provably carries titles and no body; the macOS code (NSUserActivity,
CoreSpotlight, `class_addMethod`) compiles. **Not verified:** any of the behaviour: an advertised activity on an iPhone, a Spotlight result appearing and opening the app, the run-time delegate method (its signature
encoding `c@:@@@` and `C-unwind` ABI are by reading the headers), what the system does with an ad-hoc signed app, the sign-out index deletion. The Share extension is a plan only.
