## 289. ERI Chat and ERI Brain desktop apps (2026-11-16, branch `feat/desktop-chat-brain`)

**Decision.** The single «ERI Desktop» (§202) becomes a family built from ONE codebase (`apps/eri-desktop`), one product per app, like the mobile apps:
**ERI Chat** (the chat on its own) and **ERI Brain** (the whole dashboard, Chat tab included, for parity with the web). ERI Note and ERI Task are the
planned next entries; only Chat and Brain ship here.

### 289.1 Contract

- **One table.** `src-tauri/src/product.rs` lists every product (key, name, bundle identifier, main window, quick chat yes/no). A new app is a new entry
  plus `tauri.<key>.conf.json` plus `icons/<key>/`, and a line in the workflow matrix. The running product is derived from the bundle identifier Tauri read
  from the overlay the app was built with (an unknown identifier means Brain, so a bare `cargo run` works).
- **Overlays.** `tauri.conf.json` holds what the apps share (CSP, capability `setup`, ad-hoc macOS signing, version) plus the Brain's identity as the
  default; `tauri.chat.conf.json` / `tauri.brain.conf.json` give `productName`, `identifier`, `mainBinaryName`, icons and a distinct MSI `upgradeCode`
  (the same code would make one app uninstall the other). Build: `tauri build --config tauri.<key>.conf.json`.
- **Chat** (`io.github.enricof64.eri.chat.desktop`): main window `/chat.html` (§202, already without the dashboard chrome, so no server change), the quick
  window and the global shortcut (the only app that registers one), tray. A link into the dashboard opens in the system browser.
- **Brain** (`io.github.enricof64.eri.brain.desktop`): main window `/`, the full dashboard with all tabs (it restores the last tab, Oggi the first time).
  No quick chat, no shortcut.
- **Side by side.** The config file and the web view's data store are keyed by the identifier, so each app has its own server address and its own session
  (one sign-in per app; nothing migrates from ERI Desktop). The sign-in is §208 unchanged: system browser, loopback one-shot, no token in URLs or logs.
- **ERI Desktop** (`io.github.enricof64.eri.desktop`, `desktop-v0.1.x`) is removed, not kept as an alias: no updater reaches it, a third macOS build costs
  ten times a Linux one and it would fight ERI Chat for the shortcut. Its releases stay untouched.
- **Release.** Tag `desktop-vX.Y.Z` builds product x OS (4 installers + 4 `.sha256`), pre-release as before: `ERI.Chat_<v>_aarch64.dmg`,
  `ERI.Brain_<v>_aarch64.dmg`, `.msi` likewise. Not notarized (no Apple certificate): README has the «Open Anyway» steps.
- **Icons** are placeholders: the existing icon tinted (Chat blue, Brain violet) with a C / B badge; a real design asset is missing.

### 289.2 Sharing the sign-in between the apps (decision)

Asked: sign in once in ERI Brain, the other apps follow (like the mobile pairing). Options weighed for separately installed, **ad-hoc signed** apps:

- **(a) a shared OS credential item.** macOS: an ad-hoc signature's designated requirement is the cdhash, which changes on every build, so no shared access
  group and «Always Allow» does not survive an update; each read asks for the login password. Windows Credential Manager is readable by every process of the
  user: no isolation. Either way a 30-day session would also rest in a second place. **Rejected.**
- **(b) a hand-off between apps** (Brain does the browser's half of §208: `POST handoff` with its own cookies, then delivers the one-time ticket to the sibling's
  loopback listener via a custom URL scheme). It works without a server change but needs a deep-link plugin plus single-instance handling, and a URL scheme
  any app can register; Brain must be installed and signed in. **Not built; the zero-click upgrade path** if the extra click proves annoying.
- **(c) each app runs §208 itself (chosen).** No new privilege and no new copy of the session. Because the system browser already holds the web login (and
  the identity provider's session) from the first app, the person sees NO passkey prompt: the browser opens `desktop-login.html`, they press its one button
  (the guard of §208 against a page that sends a signed-in person there with an attacker's port and challenge), close the tab, and the app is signed in.
  Cost: one extra click per app, repeated only when the session expires.
- **Small helper that ships here:** on first run an app with no server address shows the address a sibling (or the legacy ERI Desktop) already has
  (`config::sibling_server_url`: reads `server_url` only, never stored, the person still presses Connect), so nothing is retyped.

### 289.3 Follow-up: ERI Note and ERI Task

Entries in `product.rs` plus overlays. The dashboard has the tabs `note` and `task` (`js/shell-model.js`) but selects a tab from the URL only for the wiki
hash (`app.js`; otherwise the last tab in `localStorage`), so each app needs from the server either a standalone page like `chat.html` or an additive
`?tab=note|task` parameter with the shell hidden. Nothing was built here.

### 289.4 Tests and what is verified

`cargo test --locked` (product table: identifier, urls per product, overlays vs table, distinct upgradeCodes and identifiers, icon files exist, security
model of the base config; the sibling address prefill; the §208 tests unchanged), run on Linux. **Not verified:** a real window on macOS or Windows (the build-only dispatch checks
that the overlays, icons and bundle names work on the runners), the tray, the shortcut, the MSI upgrade behaviour with both installed.

### 289.5 Sibling apps: the «apps» control and the `eri-<product>://` schemes (2026-11-16, desktop 0.2.1)

- **Web (additive).** `chat.html` gets one round «apps» button next to the dashboard one: a small menu (keyboard: Enter/Space opens, Esc closes) with ERI Brain, ERI Note,
  ERI Task, each a real link into the dashboard (`/`, `/?tab=note`, `/?tab=task`) with its own window name. The dashboard reads `?tab=` once (allow-list `note`, `task`,
  `shell-model.js` `URL_TABS`) and removes it from the address. Locales: en and it (the dashboard ships no fr).
- **Desktop.** Remote pages have no IPC, so the shell reads the NEW-WINDOW request: a same-origin link to `/`, `/?tab=note|task` or `/chat.html` names a sibling product
  (`product::sibling_for`; ERI Brain keeps its own sections, only the chat page goes to ERI Chat). Exact matches only (`/`, `/index.html`, `/chat.html` with no query or fragment, or one `?tab=note|task`): `?settings=`, `?space=&project=` and `#wiki/…` keep the old routing, because a sibling is launched with no data. The shell launches `eri-<product>://open` only if
  the app is installed (the opener crate spawns detached, so its `Ok` proves nothing: macOS asks `open` for its exit status, Windows looks the scheme up in the registry) and, otherwise or when the app is only prepared (`shipped: false`: Note, Task), the same page in the system browser.
- **Incoming link** (`product::parse_link`): scheme of THIS product, host `open`, no path/port/user/fragment, no query, or exactly one `tab` of the allow-list on an app
  with a dashboard. It only shows the main window (and navigates to `/?tab=` of the app's OWN configured server). Never a URL, path or command from the link.
  `tauri-plugin-single-instance` (feature `deep-link`) hands a link clicked while the app runs to the running instance; the deep-link plugin has no JS capability, so
  the §208 security model (IPC only for the setup page) is unchanged.
- **Schemes** are declared per overlay (`plugins.deep-link.desktop.schemes`): `eri-chat`, `eri-brain`; the table already holds `eri-note`, `eri-task`.
- **.sha256** files now hold just the downloaded file's name (`ERI.Chat_<v>_aarch64.dmg`), so `shasum -a 256 -c` works.
- **Not verified:** the macOS `open` exit status for an unregistered scheme and the Windows registry probe (the Windows branch is compiled only on the CI runner), the scheme registration by the DMG and
  MSI, a link clicked while the app runs. No real window was launched. A server configured as `chat.<host>` has its dashboard on another origin, so the shortcuts go to the browser (own-origin allow-list, on purpose).

### 289.6 ERI Note and ERI Task shipped (2026-11-29, desktop 0.2.2)

The `?tab=note|task` parameter of §289.5 exists on the server, so the two apps are entries only: `NOTE` and `TASK` are `shipped: true` in `product.rs`, with overlays
`tauri.note.conf.json` / `tauri.task.conf.json` (own identifier, binary name, scheme and MSI upgradeCode), `icons/note/` and `icons/task/` (placeholders: the Chat icon
tinted green / amber with an N / T badge) and four more lines in the `desktop-release` matrix (8 jobs: 4 products x macOS and Windows). Their main window is the
dashboard opened on their section (`Product::main_path`, now used by `build()`): `/?tab=note`, `/?tab=task`; the other tabs stay reachable. No quick chat, no global shortcut
(only ERI Chat owns it). The «apps» control of ERI Chat needed no change: its links are routed by `sibling_for` and now launch the installed app. **Not verified** when written: the Rust changes were not compiled (no cargo on the authoring machine; CI does not build Tauri, run `cargo test --locked` on a Mac before tagging), nor any macOS or Windows build or launch of the two new apps.
