## 765. Desktop apps: an offline, READ-ONLY copy of conversations and notes (2026-11-29, branch `feat/desktop-offline`)

With the server unreachable the apps used to show an error page. Now they open the latest conversations and notes, clearly marked «Offline, read only». **No send queue, no editing.**

### 765.1 Why a Rust copy and not the service worker

`mem0-dashboard/sw.js` is a **kill-switch** on purpose (history: the shell-caching worker served stale tab code, showed false OFFLINE states, and, being cached, hid an expired login: the page
spun forever; and `/sw.js` itself sat behind the login 302 so it could not even be replaced). A cache of the server's pages is exactly what must not come back. So the copy is **data in the app**
(`src-tauri/src/offline.rs`), shown by a page **bundled in the app** (`ui/offline.html`), never by the server's pages.

### 765.2 What is copied, when, where

- Conversations: `GET /assist/v1/history/conversations?limit=40`, then the last 100 messages of only the ones that are new or whose `updated_at` moved. Only `user`/`assistant` text messages (no tool
  rows, cards, attachments, images, artifacts). Notes: `GET /assist/v1/notes` (up to 200, newest first, content cut at 50 000 characters). All of it is on the existing nginx allowlist.
- 20 s after start and every 20 min, with the web session (§208). If the list cannot be read nothing is changed (the previous copy stays); a failed conversation fetch keeps that conversation's old messages.
- `offline.json` next to `config.json`, 0600, one server only (a copy of another server is never shown), capped at 8 MB (oldest conversations, then notes, go first). **«Sign out» deletes it.**
  At rest it is as private as the app's data folder (FileVault/BitLocker apply); it is not separately encrypted.

### 765.3 What the person sees

- At launch, if the server's port does not answer within 2 s and a copy exists, the **offline window** opens instead of the chat/dashboard. The Account menu's «Offline Copy (read-only)» (View menu once
  the native-look branch is merged) opens it at any time. A banner says «Offline, read only», the time of the copy, and **Try again**, which goes back to the normal window as soon as the server answers.
- Lists on the left (Conversations, Notes), the text on the right, put on the page with `textContent` only (no markup from the data is interpreted). English and Italian.
- A window that was already open when the connection dropped is not replaced (WebKit shows its own error page): open the offline copy from the menu.

### 765.4 Security

The `offline` window has its own capability (`capabilities/offline.json`): four commands, `offline_overview`, `offline_conversation`, `offline_note`, `offline_retry`; no `remote` URLs; remote server pages still have
no IPC. `app.security.capabilities` in `tauri.conf.json` lists the enabled capabilities and names `offline` (a unit test checks the file is narrow AND enabled).

**Found while doing this (confirmed in the Tauri source, `tauri-utils` `get_capabilities`):** a non-empty `capabilities` list enables ONLY the listed files. The list held only `setup`, so `capabilities/approve.json`
(computer use, §680: `get_pending`, `answer_approval`) was **not active**: the approval window could not call its commands. The combined desktop PR adds `approve` to the list (same narrow file, window `approve` only); with
computer use off nothing changes, with it on the approval window can finally answer. Verify on a real computer-use run.

### 765.5 Tests and what is verified

Verified 2026-11-29 on the Mac M3: `cargo test` 99 green (parsers incl. odd ids, clipping on a character boundary and the message cap, the fetch plan, merge keeping old messages and never carrying another
server's notes, the size cap, the 0600 file per server and its removal, host/port, the capability), `node --check` of the page script. **Not verified:** the HTTP sync against a real server, the offline window itself
(layout, banner, IPC from the bundled page), the 2 s reachability decision at launch, «Try again», Windows build.
