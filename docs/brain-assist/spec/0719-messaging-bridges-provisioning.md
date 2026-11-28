## 719. Messaging bridges provisioning (2026-11-28, branch `feat/msg-instagram`)

ERI Messaggi gains a second bridged network, Instagram (`mautrix-instagram`, bridgev2, same
provisioning API as `mautrix-gmessages`). brain-assist becomes a generic, owner-only proxy of
that API so the app can show every bridge's state and run a guided login without ever holding a
bridge secret. Instagram's login is not official and Meta may ask for a check: the app says so
(client sections follow this one). `gmessages_bridge.py` (SPEC 352/363) is untouched.

### 719.1 Contract

All endpoints are owner-only (`scope.primary_only` for anyone else, same gate as `/bridge-status`).
A bridge that is not configured does not exist: it is not listed and its endpoints answer 404
`bridge.not_configured`, so the app shows nothing for it.

- `GET /v1/messaging/bridges` -> `{bridges: [{id, name, status, reason, account, login_methods, can_logout}]}`.
  `status`: `connected`, `expired` (BAD_CREDENTIALS / LOGGED_OUT / RELOGIN: log in again),
  `not_linked` (no login), `unknown` (unreadable now: the app shows nothing). Transient reconnects count
  as connected. `reason` is the bridge's own error code (no personal data). `account` is the bridge's display
  name for the login (the Instagram handle). Google Messages is listed too when configured
  (`login_methods: ["relink"]`, `can_logout: false`): its login stays the SPEC 352 relay.
- `GET /v1/messaging/bridges/{id}` -> one entry, uncached.
- `POST .../login/start {method}`; `method` in the entry's `login_methods` (Instagram:
  `cookies` -> bridge flow `instagram`, `password` -> `instagram-password`, `android` -> `android`).
- Every step answer is `{flow, step, ...}`: `input` (`fields: [{id, kind, label, description, required}]`,
  `instructions`; covers username/password and the 2FA code), `cookies` (`login_url`, `user_agent`,
  `wait_url_pattern`, `fields: [{id, required}]`), `wait` (`display`: `emoji|code|nothing`, `data`,
  `instructions`: approve on the phone), `pending` (poll again), `done`.
- `POST .../login/step {flow, values: {field_id: value}}` (or `raw: "<pasted JSON | cURL | Cookie header>"` for a cookies
  step). Only the fields the bridge declared are forwarded; missing required ones -> 422 `login.fields_missing`.
- `POST .../login/wait {flow}` long poll (<= 80 s); `POST .../login/cancel {flow}`.
- `POST .../logout {confirm: true}` unlinks the owner's login(s) (the bridge stops syncing, the Instagram account is untouched). Idempotent.
- Error codes (all `{error: {code}}`): `bridge.not_configured` 404, `bridge.unreachable`/`bridge.auth_failed`/`bridge.error` 502,
  `login.unknown_method` 422, `login.unknown_flow` 404, `login.expired`/`login.timeout`/`login.cancelled` 410,
  `login.rejected` 400 (the bridge refused the input: wrong password or code), `login.wrong_step` 409,
  `login.unsupported_step` 502, `login.confirm_required` 422.
- Credentials (password, 2FA code, cookies) are forwarded once and never stored, logged, echoed or put in an error;
  bodies are parsed by hand. The bridge secret never leaves the process. One login at a time per bridge.

Configuration (all optional; empty = the bridge does not exist for the app):
`MAUTRIX_INSTAGRAM_URL` (e.g. `http://matrix-mautrix-instagram:29330`, bridge on `eri-bus`),
`MAUTRIX_INSTAGRAM_SECRET_FILE` (or `MAUTRIX_INSTAGRAM_SECRET`: the bridge's `provisioning.shared_secret`,
readable by the brain-assist container user), `MAUTRIX_INSTAGRAM_METHODS` (comma list, default
`cookies,password,android`), plus the existing `MATRIX_MONICA_OWNER_MXID`.

### 719.2 Tests and what is verified

- `brain-assist/tests/test_bridges.py`: auth, owner-only, not configured is invisible, status mapping, no secret/login id in
  answers, password + 2FA flow, cookies flow with sentinel values that must appear nowhere else, wait/pending,
  bridge refusal, logout (confirm required, idempotent), Google Messages listing. The bridge is a fake (`fake.routes`).
- NOT verified: a real bridge (field ids, instruction texts and error codes of `mautrix-instagram` are taken from the
  bridgev2 schema and the activation plan, not observed). The deployed network path needs the bridge on `eri-bus`.
