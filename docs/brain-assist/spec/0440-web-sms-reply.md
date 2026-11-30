## 440. Reply to an SMS from the web dashboard (2026-11-23, branch `feat/web-sms-reply`)

The «Messaggi» tab (SPEC §360.7) shows the server copy of the phone's SMS and was read-only. It now has a reply
box. The message is NOT sent by the server to an operator: it is written into the Matrix portal room of the
conversation and `mautrix-gmessages` makes the phone send it (so the phone must be on and linked to Google Messages).

### 440.1 Contract

- `GET /v1/messaging/send-status` -> `{available, bridge, reason}`; `POST /v1/messaging/send` with
  `{conv_key, text (<=1000), client_id (8-64 of [A-Za-z0-9_-]), confirm: true}` -> `{status: "sent", event_id, duplicate}`.
  Both are for the install's PRIMARY profile only, strictly (`p.user_id == primary`; an unrestricted token of someone
  else, a `reader` grant or Chiara get 403 `scope.primary_only`). nginx lets only these two `messaging/` paths through.
- Who can be answered: `conv_key` is a 9-digit number key. `s:<short code>` and `a:<sender name>` are NOT replyable
  (422 `sms.not_replyable`; the UI hides the box). The conversation must exist in the caller's own SMS copy (404
  `sms.no_conversation`), so the endpoint cannot be used to write to an arbitrary number.
- `confirm` must be true (422 `sms.confirm_required`); the dashboard asks with a dialog naming the recipient and the text.
- Room lookup (`assist/sms_reply.py`): joined rooms of the OWNER's Matrix account; a room counts when its `m.bridge`
  is `gmessages`, it has exactly two distinct people and `phone_key_for_room` equals the key. Cached 10 min, rescanned
  on a miss at most once a minute. None: 404 `sms.no_room`; two: 409 `sms.room_ambiguous` (nothing is sent).
- Identity: `mautrix-gmessages` forwards only what a logged-in bridge user writes, so the read-only bot token of
  brain-assist cannot send. Sending uses `MATRIX_OWNER_TOKEN` / `MATRIX_OWNER_TOKEN_FILE` (a dedicated device of the
  owner's account), checked once with `whoami` against `MATRIX_MONICA_OWNER_MXID` (503 `sms.token_mismatch`). Switch:
  `SMS_REPLY_ENABLED=1` (default off: 503 `sms.send_disabled`).
- Bridge state: a confirmed `disconnected` (SPEC §363) blocks the send (409 `sms.bridge_disconnected`, UI «link expired»);
  `unknown` lets it through.
- Idempotency: the Matrix txn id is `sha256(user, client_id)`, so the homeserver itself dedups; in addition an in-memory
  table (1 h) returns the same result with `duplicate: true` and a concurrent twin gets 409 `sms.in_progress`. The UI keeps
  one `client_id` per composed message, so a retry after an error is the same send. The table holds ids, never the text.
- Privacy: the text goes to Matrix and nowhere else; no log line, error body or stored row contains it (tests with a sentinel).
- `status: "sent"` means the homeserver accepted the event for the bridge, NOT that the SMS was delivered: a failure
  after that (phone off, no SIM) shows in the bridge room, not in this answer. The UI says so («phone must be on»).

### 440.2 SMS versus RCS

In `mautrix-gmessages` `HandleMatrixMessage`/`ConvertMatrixMessage` (read from upstream `main` on 2026-11-23) the
outgoing request always carries the SIM payload and sets `ForceRCS` only when the portal's conversation type is RCS.
So a message written in an SMS conversation's room goes out as SMS from the phone's SIM, and in an RCS conversation as
RCS: nothing to choose. Source-verified; NOT verified by a real send (see 440.4).

### 440.3 Tests (all synthetic)

`brain-assist/tests/test_messaging.py` (`send`): room selection and owner auth header, idempotency, 403 for Chiara,
confirmation, short code/sender/short number refused, not in copy, disabled, link expired, no room / two rooms / group,
token of someone else, Matrix refusal without the text in response or log, status. Dashboard
`tests/messaggi-reply.test.mjs` (replyable keys, client id, error keys); nginx allowlist test passes.

### 440.4 Not verified

No real send (it would text a third party). Not checked live: the owner token and its device, that the real portal
rooms satisfy `_is_gmessages_portal` (`m.bridge.protocol.id`) and the 1:1 count, delivery of the SMS itself, the
screen in a browser. By hand, once deployed: set the three env vars, open the tab, pick the conversation with the
owner's OWN second number or a number the owner controls, send, and check the phone's Google Messages shows it as SMS.

### 440.5 Deploy

Services: `brain-assist` and `mem0-dashboard` (image + nginx.conf). Prerequisites in brain-assist's env: a Matrix device
token of the owner (`MATRIX_OWNER_TOKEN_FILE`, 600), `MATRIX_HOMESERVER`, `MATRIX_MONICA_OWNER_MXID`, the bridge
provisioning settings of §363, and `SMS_REPLY_ENABLED=1`. Without them the box stays hidden.
