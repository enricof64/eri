# 18. The Messages desktop app is a new Tauri product of `eri-desktop`, not a second shell

Status: proposed (a decision record only; no code yet).

## Context

ERI Messages is now a web page of its own (`messages.html`, [dev guide](../dev/messages-web-app.md)) and the owner wants it as a desktop application later;
the video-call page being built in parallel will live in the same page. The repository already has two desktop shells:

| Shell | What it is | Fits Messages? |
|---|---|---|
| `apps/eri-desktop/` | Tauri 2 (Rust) wrapper that opens a page **of the server** in a web view. One codebase, a table of products (`src-tauri/src/product.rs`: Chat, Brain, Note, Task), one overlay `tauri.<key>.conf.json` per product, one bundle identifier each (keys the config dir, the web view's data store and the sign-in), a `desktop-v*` release tag and a CI matrix | Yes: Messages is exactly a page of the server |
| `apps/eri-desktop-files/` | Compose Desktop (JVM) app over the shared Kotlin screens, with a native sync engine | No: it exists because Files needs native folder sync; Messages is plain web code |

## Decision

Add **one product** to `eri-desktop`: key `messages`, name `ERI Messages`, identifier `io.github.enricof64.eri.messages.desktop`, scheme `eri-messages`, main window
`/messages.html` (a new `Main::Messages` next to `Main::Chat`, `main_path` returning `/messages.html`), a `tauri.messages.conf.json` overlay and one more row in the release
matrix. Sign-in is the existing desktop sign-in ([desktop-login](../deploy/desktop-login.md)): the host needs `_oauth2_messages` in `DESKTOP_COOKIE_PREFIXES` and the
`desktop_claim` import in its Caddy block ([operate guide](../operate/messages-web-client.md), step 6). Video calls open in the same window (`#/call/<id>`); camera and microphone
permissions are a Tauri capability of that product only, decided when the call page exists.

Why not the other shells: a second wrapper (Electron, or a Compose app) would duplicate the sign-in, the updater and the signing work for a page that already runs in a browser; the
Compose shell would mean rewriting the Matrix view in Kotlin when the web view reuses the same JavaScript as the tab, the page and the phone-sized layout.

## Consequences

- No Messages-specific Rust beyond the product row, one overlay file and the release matrix entry; everything else (updater, notifications, deep links `eri-messages://open/room/<id>`) is the shared shell.
- The product is installed side by side with the others, with its own cookie jar and Matrix `sessionStorage` (a desktop sign-in to the homeserver is separate, as on the web).
- Not decided here: the notification path (the web page cannot receive Matrix pushes while closed; the shell's `notifier.rs` or a Matrix pusher would), and whether `shipped` is true at the first release.
