# ERI Chat, Brain, Note and Task (desktop)

Four apps built from this ONE codebase (Tauri v2, Rust; SPEC §289), each a native shell around a web client that your ERI server already serves:

| | **ERI Chat** | **ERI Brain** | **ERI Note** | **ERI Task** |
|---|---|---|---|---|
| Identifier | `io.github.enricof64.eri.chat.desktop` | `io.github.enricof64.eri.brain.desktop` | `io.github.enricof64.eri.note.desktop` | `io.github.enricof64.eri.task.desktop` |
| Opens | `<server>/chat.html`: ERI Chat + ERI Code, no dashboard chrome (SPEC §202) | `<server>/`: the full dashboard, all tabs, Chat included (last tab restored, Oggi the first time) | `<server>/?tab=note`: the dashboard on the notes section (the other tabs stay reachable) | `<server>/?tab=task`: the dashboard on the tasks section (the other tabs stay reachable) |
| Extras | **Quick chat**: small always-on-top window, global shortcut (default `Cmd/Ctrl+Shift+Space`) | none (it never registers the shortcut) | none | none |
| Scheme | `eri-chat://open` | `eri-brain://open` | `eri-note://open` | `eri-task://open` |
| Installers | `ERI.Chat_<v>_aarch64.dmg`, `ERI.Chat_<v>_x64_en-US.msi` | `ERI.Brain_<v>_aarch64.dmg`, `ERI.Brain_<v>_x64_en-US.msi` | `ERI.Note_<v>_aarch64.dmg`, `ERI.Note_<v>_x64_en-US.msi` | `ERI.Task_<v>_aarch64.dmg`, `ERI.Task_<v>_x64_en-US.msi` |

All four have a **tray icon**; closing a window keeps the app in the tray. They install side by side: each has its own server address and its own
session (config and web-view data are keyed by the bundle identifier), so you sign in once per app: the first run offers the address of a sibling app (not stored until you press Connect), and because the system browser already holds your web login, signing in the second app is one click on the page that opens, no passkey prompt. (A shared Keychain/Credential Manager item was rejected: ad-hoc signed apps have no stable identity, SPEC §289.2.) The old **ERI Desktop** (`desktop-v0.1.x`,
identifier `io.github.enricof64.eri.desktop`) is superseded and gets no more releases: quit and uninstall it; its settings are not migrated.
The icons are the phone apps' icons (the orb tiles of `design/icons/options/png/`), set on the macOS app-icon grid (squircle, margins, soft shadow) by `design/icons/build_desktop_icons.py`; rerun it to regenerate `src-tauri/icons/<app>/` and `ui/brand/<app>.png`.

**How the products differ in code:** `src-tauri/src/product.rs` is the one table; `src-tauri/tauri.chat.conf.json`, `tauri.brain.conf.json`, `tauri.note.conf.json` and `tauri.task.conf.json`
overlay `tauri.conf.json` (name, identifier, binary name, icons, MSI upgrade code). Adding another product (as ERI Note and ERI Task were) = a table entry, an overlay, an
`icons/<key>/` folder and a workflow matrix line.

There is no code of the chat here: the app loads the pages the server serves, so a server update is an app update.
No server address is built in. The first run (`ui/index.html`) asks for it: the address is checked while typing with the same rules as `config.rs` (unencrypted `http` to a public host gets a warning), the quick-chat shortcut is recorded by pressing the keys, and the quick-chat and computer-use settings sit under a collapsed **Advanced**. It asks for it (stored in the app's config directory, `config.json`).

## Run it

Needs Rust >= 1.85 (CI pins 1.100.0) and the platform's Tauri prerequisites
(<https://v2.tauri.app/start/prerequisites/>). No Node project: the first-run page in `ui/` is plain HTML.

```bash
cd apps/eri-desktop/src-tauri
cargo test --locked             # product.rs (flavours), config.rs (address, config file), auth.rs (sign-in: callback, cookies, claim)
cargo check --locked
npx @tauri-apps/cli@2.12.4 dev --config tauri.chat.conf.json   # or brain; plain `cargo run` is the Brain
npx @tauri-apps/cli@2.12.4 build --config tauri.chat.conf.json --bundles dmg   # macOS (msi on Windows)
```

`Cargo.lock` is committed and CI builds with `--locked`. Installers come from
`.github/workflows/desktop-release.yml`: **only** `workflow_dispatch` or a tag `desktop-v*`, never on a PR or a push
(macOS runners cost about ten times a Linux minute). A tag builds the four products on both OSes (8 jobs, 4 of them macOS) (tag scheme `desktop-v0.2.0`, pre-release, `.sha256` next to each installer).

### Sibling apps

In ERI Chat the header's **apps** button (Brain, Note, Task) opens the sibling through its scheme (`eri-brain://open`, `eri-note://open`, `eri-task://open`) when the app is installed, otherwise the same page in the system browser. A link carries no data: it only brings the app forward, and `?tab=note|task`
opens one dashboard section of the app's own server (SPEC §289.5). Download check: `shasum -a 256 -c ERI.Chat_<v>_aarch64.dmg.sha256` next to the file.

### Installing

Releases built with the Apple Developer ID secrets are **signed and notarized** (SPEC §762); the public `desktop-v*` pre-releases have so far been built without them (the release page says which): open the `.dmg`, drag the app to Applications, open it. Nothing else.

Builds made without those secrets (the release page says so) are **ad-hoc signed, not notarized**, so macOS blocks the first launch:

1. Open the `.dmg`, drag the app to Applications, open it once (macOS refuses).
2. System Settings → Privacy & Security → scroll to the message about the app → **Open Anyway** → confirm (macOS 15+; on older versions right-click → Open).
3. Or in Terminal: `xattr -dr com.apple.quarantine "/Applications/ERI Chat.app"` (same for `ERI Brain.app`, `ERI Note.app`, `ERI Task.app`).

Windows: run the `.msi`; SmartScreen → More info → Run anyway. Check the download with the `.sha256` file if you like.

### Updates

The app checks for a newer release a minute after start and daily, and opens the app's own **update window** (`ui/update.html`): the new version and the one you have, the release notes when the feed has them, «Update and restart», «Later» and «Skip this version» (`skipped_update` in `config.json`; the background check stays quiet about it, the menu check does not), a progress bar while it downloads and «Try again» on an error. **ERI Chat/Brain → Check for Updates…** does it now and answers in the same window, also when there is nothing new. A debug build can show every state with invented data: `ERI_UPDATE_DEMO=offer|downloading|error|uptodate|checkfail`.
`"auto_update": false` in `config.json` stops the background checks. The feed and the maintainer's steps (keys, GitHub secrets, Apple account) are in SPEC §762.

## A model of this computer, or your own API key (SPEC §789)

With the server off, or simply not wanted: **menu View → «Chat with a Model on This Computer…»** (also in the tray, in the offline window and on the first-run page) opens a bundled window with a **plain chat**
with a model you choose: llama.cpp, MLX, Ollama, LM Studio or vLLM on this computer (found by looking at `127.0.0.1` ports 8080, 8181, 11434, 1234, 8000; nothing is started or downloaded), or your own OpenRouter / OpenAI-compatible API key.
It has **no Brain, no memories, no documents, no ERI tools or agents**: it only knows what you write. The header always says where the text goes («This computer» or «API · provider»). A server model is never replaced
by a paid one by itself. Keys live in the macOS Keychain / Windows Credential Manager (a private 0600 file on Linux, said in the window), never in a log or the web view. API turns show their cost; a cap per conversation ($2) and per month ($20) stops them; the caps are the same file QuERI uses (`eri budget show|set`, `~/.eri/agent/eri-budget.json`), editable in the window or from the terminal.
The Sources panel can also start and stop your own `llama-server` on request (you give it the path and a `.gguf`; it refuses below about 15 GB free memory, listens on 127.0.0.1:8181 only, stops when you quit) and check a model's tool calling. Suggested on a 24 GB Mac: Qwen3.6-35B-A3B UD-IQ3_XXS (about 15 GB free needed, start it when the Mac is idle). Code: `src-tauri/src/local_model/` (`probe.rs` detection and context as in QuERI §780, `sources.rs`, `keys.rs`, `chat.rs`), page `ui/local.*`.

## Server side

The server must serve `chat.html` (dashboard image of this repo or later). The windows use the server's existing login:
OIDC behind oauth2-proxy on the authenticated port, or the LAN port. See `docs/deploy/oidc.md`.

## Signing in (passkeys)

A passkey login does not work inside the app's web view (SPEC §208): **«Sign in…»** (macOS menu Account, ⌘L; tray item on every OS)
opens the system browser, where the normal web login runs, and the app receives the session cookies through a one-shot listener on
`127.0.0.1` and a ticket the server hands out for 90 s (PKCE style: the app proves possession of a secret `verifier`). It also starts
by itself the first time a server is saved and at launch when the server asks for a login and the web view has no session. «Sign out»
deletes the session cookies; «Reload» (⌘R) reloads the windows. A lost session (expired, revoked) is noticed: at launch the app asks the login page with the web view's cookies instead of trusting their presence, and while running a server window's redirect to the identity provider starts the sign-in once (at most every 10 minutes; the navigation itself is not blocked). Needs an `https` server and **one reverse-proxy rule**: the claim
route must go around oauth2-proxy, see `docs/deploy/desktop-login.md` (Caddy snippet, rate limit, threat model). Code: `src-tauri/src/auth.rs`.

## Notifications and the Dock badge (SPEC §761)

With the window closed the app still listens: it asks the server's notification archive (the «Notifiche» list of the phone apps) every 30 s with the
web session, posts a system notification with an **Open** action for each new unread row (macOS: `UNUserNotificationCenter`), sets the Dock badge to the
unread count and removes a notification when its row is read anywhere. Settings in `config.json`: `notifications` (default true), `notify_poll_seconds`.
The tray and Account menus have «Mark all notifications as read». Not run on a GUI yet: see SPEC §761.4.
## Session copy in the Keychain (SPEC §764)

After a sign-in and at every start the web session is copied to the macOS Keychain / Windows Credential Manager and put back if the web view loses it; «Sign out» deletes the copy.

## Native look (SPEC §763)

macOS: a transparent title bar with the system's header material (`"native_look": false` turns it off), a full menu bar (View with zoom, Help), the chat/dashboard windows remember
their place and size, and files dropped on the conversation reach the chat page.
## Offline copy (SPEC §765)

Every 20 minutes the app keeps a text copy of the latest 40 conversations and the notes (`offline.json`, 0600, deleted on sign out). If the server cannot be reached at launch, or from the
menu «Offline Copy (read-only)», a bundled window shows them under an «Offline, read only» banner. There is no send queue and nothing can be edited offline.
## Handoff and Spotlight (SPEC §766, macOS, off by default)

`"handoff": true` advertises the current page to nearby iPhone/iPad; `"spotlight": true` indexes conversation and note **titles** in Spotlight (never the text). Neither is run on a GUI yet. A Share
extension is not possible from Tauri; the plan is in the SPEC.

## Security model

- The server windows are plain remote webviews with **no Tauri capability**: a page from the server cannot call any command.
  Only the bundled `setup` page can (`get_config`, `save_config`, capability `capabilities/setup.json`). Never add
  `remote.urls` to a capability: an XSS on the server would get IPC.
- The address is validated in Rust (`src/config.rs`): http/https, no user name or password, reduced to the origin.
- Top-level navigation is not restricted, because the OIDC login redirects through the identity provider and the app cannot
  know its address. New windows are routed: a dashboard link focuses the dashboard window, other `http(s)`/`mailto` links open in
  the system browser, nothing else opens.
- All windows share one webview data store, so one login covers all of them.

## Microphone

macOS: `Info.plist` has `NSMicrophoneUsageDescription`, and `entitlements.plist` the `audio-input` entitlement (needed under
the hardened runtime; the CI build is ad-hoc signed (`signingIdentity: "-"`) so that the entitlement applies; not verified). Windows: WebView2 asks the standard
permission. **`getUserMedia` needs a secure context**: use an `https://` server address. A plain `http://<lan-ip>:8769`
(LAN) works for text chat but the webview will refuse the microphone there. `NSAllowsLocalNetworking` lets the app load `http` pages
from local-network hosts at all.

## Tested and not tested

Tested (2026-11-15): JSON/TOML syntax of the config files; Node tests of the web page (`eri-brain-dashboard/tests/chat-page.test.mjs`);
the real nginx.conf in a throwaway nginx container (`/chat` → `/chat.html` without a port, CSP and MIME types on the page and its
modules) and `chat.html` in headless Chromium against stubbed 502 backends (the chat renders, no script errors);
`cargo check` and `cargo test` on macOS arm64 (see the commit message for the exact result).

**Run on macOS 26.5 (2026-12-22, debug build with a throwaway identifier):** the first-run page (Chat and Brain flavours, light/dark, the Advanced section, English and Italian) and the update window in every state (offer with notes, downloading, error, up to date). **Not tested:** the real download from a signed feed, the Windows `.ico`, the macOS Tinted/Clear icon styles.

**Not tested earlier** (no GUI session was available): launching the app, the first-run page, the tray, the global shortcut,
the quick window's behaviour, microphone prompts on either OS, the Windows build and the CI workflow.

- **Sign in through the system browser (SPEC §208): the pure parts, the loopback sockets and the claim call are unit-tested on macOS arm64
  (`cargo test --locked`); the real thing is not** (a passkey login in a browser, the menu and tray items, `set_cookie` on WKWebView/WebView2, the reload).
- **OIDC inside the webview (the old way, still possible): not verified.** The flow is ordinary (cookie session + redirects; the app keeps cookies in
  the default data store, and the chat/dashboard pages use only same-origin fetch/WebSocket), so it should work with any
  identity provider that logs in through a normal web page. The main risk is a **passkey-only provider**: WebAuthn in a macOS
  `WKWebView` of a third-party app can require the app to be associated with the relying party's domain (Associated
  Domains), which you cannot set up on a provider you do not control. If login fails there: sign in with another method of the
  provider, or use the LAN address of the dashboard, which needs no login. Windows WebView2 supports Windows Hello/passkeys.
- `window.open` handling (`on_new_window`) and the `eri-dashboard` window name: implemented per the Tauri API, not run.
- The quick chat is a single frameless bar by default (SPEC §560; the old 440x640 window is the setting «Old look» in the setup page, `pill_style: "classic"` in `config.json`). Transparency, blur and dragging are written but not run on a Mac yet (checklist in §560.4).
- The quick chat (SPEC §518): hides on blur only when idle, remembers its place, optional launch at login and optional front-app/selection chips
  (all settings in the setup page, the risky ones off by default). The logic is unit-tested (`pill.rs`); focus, Spaces/full-screen, Accessibility and the
  LaunchAgent are **not run on a Mac yet**: checklist in SPEC §518.4. The selected text needs the app under System Settings > Privacy & Security >
  Accessibility (the setup page's «Grant…» shows the system dialog); an ad-hoc signed update may lose the grant.
- Windows deadlock avoided by design: windows are built off the event-loop thread (`spawn`, `async` command), per the Tauri docs.
