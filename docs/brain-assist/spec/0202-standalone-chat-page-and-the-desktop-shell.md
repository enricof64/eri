## 202. Standalone chat page and the desktop shell (2026-11-15, branch `feat/desktop-chat`)

No brain-assist change: no endpoint, WS message, tool or env var is added. This section is the contract of two clients.

- **Chat page** `GET /chat.html` (dashboard image, `mem0-dashboard/chat.html`, entry `js/chat-page.js`): ERI Chat and ERI Code
  without the dashboard around them. It mounts the **same** module as the dashboard's Chat tab (`js/tabs/chat.js`); nothing of the chat
  is copied. Same origin as the dashboard, so the same session (oauth2-proxy cookie on 8770, `ASSIST_LAN_EMAIL` rules on 8769), the
  same `/api/` and `/assist/v1/` paths and the same CSP (the file sits under `location /`). `/chat` and `/chat/` redirect to it
  (`absolute_redirect off`, otherwise the internal :8770 leaks into `Location`).
  - It never loads `js/app.js` (that module boots the whole dashboard on import). The only dynamic road to it, the ticket drawer's
    «open the session» (`js/work/ticket-ui.js`), is guarded by `globalThis.ERI_CHAT_PAGE`. `tests/chat-page.test.mjs` enforces both.
  - A link into the dashboard shell (`/`, `/?settings=…`, `/?space=…`) opens the **named window** `eri-dashboard`, so the chat and the
    dashboard (sources, Brain) are on screen at once. The strip's button does the same. `desktop.css`/`mobile.css` are not loaded.
  - PWA: `chat-manifest.json` (`id` and `scope` `/chat.html`, fetched with `crossorigin="use-credentials"` because the manifest is
    behind the login). `sw.js` stays a kill-switch and is not registered. Every new top-level file needs a `COPY` in the Dockerfile.
- **Desktop shell** `apps/eri-desktop/` (Tauri v2, Rust, no npm): four windows. `setup` is the bundled first-run page, the only
  one with IPC (`get_config`, `save_config`; capability `setup`). `chat` = `<server>/chat.html`, `dashboard` = `<server>/`, `quick`
  = a small always-on-top `<server>/chat.html?quick=1` toggled by a global shortcut (default `CommandOrControl+Shift+Space`,
  editable; a failed registration is logged and the tray item does the same). Server windows have **no capability**: never add `remote.urls`.
  - The server address is typed once and stored in the app config directory; it is reduced to an origin (http/https only, no
    credentials, no path). Nothing about an installation is in the code.
  - All windows share one cookie jar: one OIDC login covers them. Navigation is open (the login goes through the identity provider);
    `window.open`/`target=_blank` is routed: dashboard link → dashboard window, other http(s)/mailto → system browser.
  - Closing a window hides it (tray keeps the app); the tray has Chat, Quick chat, Dashboard, Server and shortcut…, Quit.
  - macOS: `NSMicrophoneUsageDescription`, the `audio-input` entitlement for the hardened runtime, `NSAllowsLocalNetworking`.
- **CI**: `.github/workflows/desktop-release.yml` builds `.dmg` (macOS arm64) and `.msi` (Windows) only on `workflow_dispatch` or a tag
  `desktop-v*`, never on a PR or push (macOS minutes cost ~10x). Unsigned.
- Tests: `mem0-dashboard/tests/chat-page.test.mjs`; Rust unit tests in `apps/eri-desktop/src-tauri/src/config.rs`.

