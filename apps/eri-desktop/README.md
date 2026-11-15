# ERI Desktop

A native shell (Tauri v2, Rust) around two web clients that your ERI server already serves:

- **Chat**: `<server>/chat.html`, ERI Chat + ERI Code without the control panel (SPEC §202);
- **Dashboard**: `<server>/`, the full dashboard (sources, Brain, settings), in its own window;
- **Quick chat**: a small always-on-top chat window, opened from anywhere with a global shortcut
  (default `Cmd/Ctrl+Shift+Space`), hidden again when you click elsewhere;
- a **tray icon** (Chat, Quick chat, Dashboard, Server and shortcut…, Quit). Closing a window keeps the app in the tray.

There is no code of the chat here: the app loads the pages the server serves, so a server update is an app update.
No server address is built in. The first run asks for it (stored in the app's config directory, `config.json`).

## Run it

Needs Rust >= 1.85 (CI pins 1.100.0) and the platform's Tauri prerequisites
(<https://v2.tauri.app/start/prerequisites/>). No Node project: the first-run page in `ui/` is plain HTML.

```bash
cd apps/eri-desktop/src-tauri
cargo test --locked             # config.rs (address, config file), auth.rs (sign-in: callback, cookies, claim)
cargo check --locked
npx @tauri-apps/cli@2.12.4 dev  # or: cargo run
npx @tauri-apps/cli@2.12.4 build --bundles dmg   # macOS (msi on Windows)
```

`Cargo.lock` is committed and CI builds with `--locked`. Installers come from
`.github/workflows/desktop-release.yml`: **only** `workflow_dispatch` or a tag `desktop-v*`, never on a PR or a push
(macOS runners cost about ten times a Linux minute). The builds are **unsigned**: macOS (15+), System Settings → Privacy & Security →
Open Anyway the first time (or `xattr -dr com.apple.quarantine "ERI Desktop.app"`); Windows, SmartScreen → More info → Run anyway.

## Server side

The server must serve `chat.html` (dashboard image of this repo or later). Both windows use the server's existing login:
OIDC behind oauth2-proxy on the authenticated port, or the LAN port. See `docs/deploy/oidc.md`.

## Signing in (passkeys)

A passkey login does not work inside the app's web view (SPEC §208): **«Sign in…»** (macOS menu Account, ⌘L; tray item on every OS)
opens the system browser, where the normal web login runs, and the app receives the session cookies through a one-shot listener on
`127.0.0.1` and a ticket the server hands out for 90 s (PKCE style: the app proves possession of a secret `verifier`). It also starts
by itself the first time a server is saved and at launch when the server asks for a login and the web view has no session. «Sign out»
deletes the session cookies; «Reload» (⌘R) reloads the windows. A lost session (expired, revoked) is noticed: at launch the app asks the login page with the web view's cookies instead of trusting their presence, and while running a server window's redirect to the identity provider starts the sign-in once (at most every 10 minutes; the navigation itself is not blocked). Needs an `https` server and **one reverse-proxy rule**: the claim
route must go around oauth2-proxy, see `docs/deploy/desktop-login.md` (Caddy snippet, rate limit, threat model). Code: `src-tauri/src/auth.rs`.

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

Tested (2026-11-15): JSON/TOML syntax of the config files; Node tests of the web page (`mem0-dashboard/tests/chat-page.test.mjs`);
the real nginx.conf in a throwaway nginx container (`/chat` → `/chat.html` without a port, CSP and MIME types on the page and its
modules) and `chat.html` in headless Chromium against stubbed 502 backends (the chat renders, no script errors);
`cargo check` and `cargo test` on macOS arm64 (see the commit message for the exact result).

**Not tested** (no GUI session was available): launching the app, the first-run page, the tray, the global shortcut,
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
- The quick window hides when it loses focus: the macOS microphone prompt or a file picker may hide it mid-action (known, not fixed).
- Windows deadlock avoided by design: windows are built off the event-loop thread (`spawn`, `async` command), per the Tauri docs.
