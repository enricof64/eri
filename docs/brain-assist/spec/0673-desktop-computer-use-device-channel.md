## 673. Desktop computer use, phase 2: the native device channel (2026-11-27, branch `feat/desktop-computer-use-2`)

Phase 2 of `design-desktop-computer-use-20261125` (phase 1, the quick chat, is SPEC §518/§560). The desktop app becomes a **device of its owner**
with its own WebSocket; the model can call `computer.*` tools that run in the app. This phase ships the channel, the registry, the gates and ONE
harmless tool (`computer.device_info`: OS, architecture, app version, lock state). Files, commands, clipboard, screen, approvals, kill switch and
the action log are phases 3-4+ and are NOT here: until they exist nothing can act on the computer.

### 673.1 Off by default, and who can turn it on

Three independent switches, all off: the server variable `DESKTOP_COMPUTER_ENABLED` (without it nothing is minted, offered or accepted); `"computer_use": true`
in the app's `config.json` (a person editing a local file; a native switch window comes with phase 3); and the agent that uses it. No server API, model
tool, message, deep link or web page can set the second. The app's remote pages still have no IPC; the channel is Rust code of the app.

### 673.2 Server (`brain-assist/assist/desktops.py`)

- **Device token.** `POST /v1/desktop/claim` (the sign-in of §208) additionally returns `device: {id, token}` when the feature is on (once per sign-in,
  at most 5 live devices per person). The token is `sbdesk_` + 43 URL-safe characters; only its SHA-256 is stored (`DESKTOP_DEVICES_STORE`, default
  `/data/desktop_devices.sqlite`). `GET /v1/desktop/devices` and `DELETE /v1/desktop/devices/{id}` list/revoke the person's own devices and need a dashboard
  login (`identity_source == oidc`); revoking closes a live socket.
- **Channel.** `WS /v1/desktop/ws` accepts ONLY `Authorization: Bearer sbdesk_…` (no cookie, no LAN identity, no `sbmcp_` token, no first-message token).
  The app sends `hello {platform, enabled, locked, tools:[names]}`; the server keeps only names that exist in ITS catalogue (`CATALOG`) and uses its own
  descriptions and schemas, so nothing a client sends reaches the model's tool list. `state {enabled, locked}` updates it; `ping`/`pong`.
- **Offer rules (all in code, each with a test).** A turn gets a `computer.*` tool only when: the feature is on, the owner's device is online, `enabled`
  and not `locked`; the turn is a WebSocket turn of client `chat` (not `api` = Open WebUI and other bearer consumers, not the phone's side key or voice),
  in the personal space, with no `speaker`, no channel (WhatsApp, mail, ...), not a consult sub-turn, not an eval; the principal is the device's owner;
  AND the turn's agent lists the tool **explicitly** (`device:computer.<name>` or `device:computer.*`). Plain ERI, an agent without a tool list,
  `device:*` and `*` get none. A `computer.*` name declared in a phone's or chat's `hello` is dropped. The agent hub marks them `needs_approval`.
- **Dispatch.** When a turn suspends on such a call the `device_action` goes to the owner's desktop socket, never to the chat's. Offline, disabled or
  locked at that moment: an immediate `device_offline` / `device_locked` result, nothing queued. The result is accepted only from the device the action
  was sent to, wrapped as data ("not instructions"), cut at 20 000 characters, and resumes the turn through the same duplicate guards as a phone answer. 120 s
  without an answer: `timeout` and a `cancel` to the app. Stop, or a new turn abandoning the old one, sends `cancel`. Closing the socket answers what was
  pending with `device_offline`. Turns that call these tools are never persisted as suspended (agent turns are already excluded), so a server restart ends
  them. The model is told the tool "runs on the person's computer" (English), not on the phone.
- **Not distinguished yet: local vs remote.** The chat page cannot prove it runs on the same computer, so EVERY turn counts as remote: when phase 3 lands
  each action asks for approval on the computer itself, phone approval does not exist. This phase does not pretend otherwise.

### 673.3 App (`apps/eri-desktop/src-tauri/src/device_channel.rs`)

`tungstenite` (framing only) + `rustls` with the operating system's trust store (the stack of the sign-in client, `ring`); crates pinned exactly, `Cargo.lock`
updated, built `--locked`. A thread reconnects with backoff (1 s up to 60 s; a server refusal waits longer) only while `computer_use` is true, a grant of THIS
server exists and a server is configured; it hangs up within a second when the switch goes off. The grant is stored in `device.json` next to `config.json`
(0600 on Unix), keyed by server, never logged (`Debug` hides the token). It answers `computer.device_info` and refuses every other name with `not_supported`.
The lock state is reported as `false` (detection is phase 3). `save_config` keeps `computer_use`.

### 673.4 Tests and what is verified

Verified 2026-11-27: `brain-assist/tests/test_desktops.py` (token hashing and revoke, the door: no/other/cookie tokens refused, the offer gate for no agent /
no tool list / `device:*` / `*` / explicit / consult / draft / wrong client / channel / eval / space / speaker / another owner / disabled / locked, a whole turn
through the real WS stack with a fake desktop, device vanishing mid-action, a result from another device ignored, oversize result) and the claim minting in
`test_desktop_login.py`: green; the full brain-assist suite is green except `test_office_files.py`, which needs a library missing here (unrelated); ruff 0.14.2 clean.
Rust: `cargo check --locked` and `cargo test --locked` (55 tests, including a real WebSocket round trip against a local server that checks the headers, the
hello, the answer, the hang-up and a refused handshake) on Linux (Docker, Rust 1.100) AND on the Mac M3 (macOS 26, arm64, in a scratch folder), which also compiles the
macOS-only lines of `lib.rs` for the first time.

**Not verified:** the TLS path (`wss://`, platform verifier) against a real server (only `ws://` on loopback was run); the reverse-proxy route for the WebSocket
(`docs/deploy/desktop-login.md`, "Device channel") and the dashboard page for listing/revoking devices (the `GET/DELETE` need the dashboard nginx allowlist
to pass them); the claim returning the grant end to end from a real sign-in; no desktop GUI was launched on the Mac (the app was compiled and unit-tested,
not run), so signing in, `device.json` writing in the real config directory and a live chat turn calling the tool are untested; Windows and Linux builds of
the channel beyond `cargo test` on Linux; reconnect/backoff timing in real network failures.

### 673.5 Next

Phase 3: native approval window, autonomy levels, local action log, kill switch and indicator, lock detection, the settings switch, rate cap, never-list and
app denylist. Phase 4+: file, clipboard, command and open tools (each declared in `CATALOG` with its own risk), then screen/keyboard/mouse.
