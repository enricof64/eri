## 351. ERI Messaggi shows when the Google Messages link has expired (2026-11-18, branch `feat/gmessages-bridge-status`)

`mautrix-gmessages` (the SMS/RCS bridge) is paired with the owner's Google account and
Google unpairs it every few weeks (BAD_CREDENTIALS, `gm-not-logged-in-can-reauth`). In
November 2026 it stayed unpaired for days and nobody noticed: the messages just stopped
arriving. This section makes ERI Messaggi say so. The in-app re-link itself is a separate,
flagged section (the cookie relay); this one is only "tell the owner".

### 351.1 Contract

- `GET /v1/messaging/bridge-status` (owner-only, same gate as `/preferred-login`: a secondary
  profile gets 403 `scope.primary_only`). Answers `{status, reason, can_relink}`:
  `connected`, `disconnected` (BAD_CREDENTIALS / LOGGED_OUT / `user_action: RELOGIN` / no login at
  all: the worst login wins, the install may bridge several numbers) or `unknown`.
  `TRANSIENT_DISCONNECT`, `CONNECTING`, `BACKFILLING` count as connected (no flapping banner);
  not configured, unreachable bridge and `UNKNOWN_ERROR` are `unknown`, and the app shows nothing
  for `unknown`. `reason` is the bridge's own error code and carries no personal data; the
  bridge login id and name (the owner's Google address) never leave `gmessages_bridge.py`.
- brain-assist reads `GET /_matrix/provision/v3/whoami?user_id=<MATRIX_MONICA_OWNER_MXID>` on the bridge's
  provisioning API with `GMESSAGES_PROVISIONING_URL` and `GMESSAGES_PROVISIONING_SECRET_FILE`
  (the bridge's `provisioning.shared_secret`; never logged, never returned). Result cached 45 s.
  **Deploy prerequisite:** the bridge container must be on `eri-bus` and the secret file mounted
  into brain-assist, readable by its container user (a root-only 600 file silently gives
  `unknown`); see the `brain-assist` block of `docker-compose.matrix.yml`. Recommended: upgrade
  the bridge to v26.11.
- ERI Messaggi (Android) asks on start (with the ERI profile) and on every resume. Only a confirmed
  `disconnected` shows: a non-dismissable banner under the Lista header «Il collegamento a Google
  Messages è scaduto: gli SMS/RCS non arrivano» with a «Ricollega» button, and a «Collegamenti»
  card in Settings with the same status. Until the in-app flow ships «Ricollega» explains how to
  re-link from a computer.
- Not done on purpose: a push notification from brain-assist. The host script
  `gmessages-watch` already sends an ntfy alert (two bad checks, then once a day); a second
  notifier would double-alert. A bridge-state push can replace it later.

### 351.2 Tests and what is verified

- `brain-assist/tests/test_messaging.py`: auth, owner-only, not configured, connected, disconnected
  (no login id in the answer), transient reconnect, worst-login-wins, no login, bridge down.
  The bridge is a fake (`fake.routes`), invented ids.
- `BridgeBannerTest` (Android unit): only a confirmed `disconnected` shows; tolerant decoding.
- Verified against the live bridge: its `whoami` shape (read-only GET). NOT verified: the
  deployed network path (needs the `eri-bus` change), the banner on a device.
