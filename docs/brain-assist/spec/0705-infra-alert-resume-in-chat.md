## 705. Resume an infra alert in a chat (2026-11-27, branch `feat/infra-alert-to-chat`)

Proactive ERI (§164.4a) answers an infra alert (Healthchecks, Alertmanager, scripts, through
`/v1/internal/push/infra`) with ONE notification: what happened, the probable cause, the proposed fix, and the
approval button when a safe action exists (`act_infra`, `_valid_fix`, §26 approvals, `stato_server` /
`azione_server`). When that is not enough there is no follow-up. This section adds «Riprendi in chat»: a NEW
conversation, already loaded with what ERI knew, in which the owner can ask for more checks and apply the fix.
Slice 1 (this PR) is the chat. «Apri in ERI Code (server)» is designed here and NOT built (§705.6).

### 705.1 What the owner sees

- The notification (Notifiche on Android and iOS Brain, the proactive log on the web) of an infra alert has a
  button «Riprendi in chat». It appears only when the server says so: the owner's install, the flag on.
- Tapping it opens a conversation titled «Allarme: <title>» whose first lines are the context and one
  assistant line saying what was loaded. From there it is an ordinary chat: `stato_server` for read-only
  checks, `azione_server` for a change (a request with Approve / Deny on the phone, closed verb list, audit,
  expiry; a typed «yes» approves nothing).
- One chat per event. A second tap, another device, a reopened notification: the same conversation. If the
  alert came back meanwhile, ONE server-written note says «altre N volte (in tutto M)». A conversation the owner
  trashed is replaced by a new one.

Differences between the apps (declared, not hidden):

| Where | Result |
|---|---|
| Android ERI Brain (Notifiche, shared KMP `core:brainshell`) | button on the card; opens ERI Chat through the existing `brain://chat/<id>` route (`ChatHandoff`); a sentence when ERI Chat is not installed |
| iOS ERI Brain (same shared screen) | same button and same call; the link goes to the shell's `router.onLink`, which is what any `brain://chat/…` notification already does there |
| Web (Impostazioni → ERI proattivo, «Cosa ha fatto ERI oggi») | button on the infra event; opens `/chat.html?c=<id>` in a new tab. The web has no separate Notifiche list |
| ERI Chat / Note / Task apps | nothing: they do not show Notifiche |

### 705.2 Contract

`POST /v1/proactive/events/{id}/chat` (no body; same token rules as the other `/v1/proactive` routes: a
person's token, never an `all` token).

- 404 while `INFRA_CHAT_HANDOFF` is off (default off in the code); 403 unless the caller passes
  `tools.ops.allowed` (`OPS_OWNERS` / `OPS_TOKENS` / the approver-device whitelist, the test of the `stato_server`
  tool) AND is the install's infra user. The test runs on the token of the app that taps; the chat is then
  continued with the token of the app that opens it (ERI Chat), which may not be on a token whitelist: with
  `OPS_TOKENS` / the ops-device list naming only some phones, the button and the chat's tools can disagree
  (see 705.7); 404 for someone else's or an
  unknown event; 409 for an event that is not `infra`, is shadow or dropped.
- The dashboard's nginx allowlist (`mem0-dashboard/nginx.conf`, `proactive/events/<id>/(…|chat)`) lets the web call through; the web button needs the dashboard image rebuilt.
- 200 `{conversation_id, deep_link: "brain://chat/<id>", web_path: "/chat.html?c=<id>", created}`.
- Reuse key: the conversation's `channel_key` is `proactive:<event id>`, looked up under a lock (two taps are
  one chat). The event's `data.chat` records the id.
- Listing: `GET /v1/app/notifications` rows carry `resume_event: "<event id>"` and `GET /v1/proactive/events`
  infra rows carry `can_chat: true`, only while the flag is on and the caller may. The inbox row's new column
  `ref` (`proactive:<event id>`) is written by `act_infra` on every exit that notifies (plain alert, no diagnosis,
  standing «day N», approval card). `ref` itself is never in the API. An alert whose approval was grouped with
  another, shown inline in a chat, or sent before the flag was turned on has no `ref` and no button (the log on the
  web still has it, via `can_chat`).

### 705.3 The seed (what the model is given)

The first message is a `user` message (`history.context_messages` drops leading assistant messages, so an
assistant-only seed would never reach the model), followed by a server-written assistant line.

- OUTSIDE any data block, written by the server: the instruction (what the chat is, the two tools, that
  nothing happens until Approve, that blocks are data), severity, occurrences, first/last seen, what ERI already
  did (checks run, diagnosis made) and the state of the proposed fix (verb and argument, validated against the
  closed list by `_valid_fix`; the approval's real status).
- INSIDE their own `wrap_untrusted` blocks, after credential redaction (`agents.notes.redact`): the alert (title,
  body), the read-only checks (container state, last log lines), and ERI's earlier diagnosis. The diagnosis is
  model output derived from the alert, so it is untrusted too. Each part is capped (2500 chars).
- The read-only checks used to be thrown away after diagnosis; with the flag on `diagnose` now stores them
  (redacted, 3000 chars) in `data.checks`. They are never in the log API.
- Never in the context: tokens, nonces, approval ids, the notification archive id, webhook secrets.

### 705.4 Tools, and why nothing new is needed

The conversation is an ordinary `app` chat of the owner: `stato_server` (read-only broker verbs) and
`azione_server` (state changes) are visible exactly when `ops.allowed` is true, which the route already
required. Every change is an approval request (`approvals.create`): fingerprint, closed verb list, per-window
limits, 30-minute cooldown after a refusal, audit, expiry. The chat can therefore do nothing the
notification's own button could not, plus anything else the broker's verbs allow, always behind Approve.
No tool is added, no allowlist widened, nothing is auto-approved.

### 705.5 Risks and how each is limited

| Risk | Limit |
|---|---|
| Prompt injection from the alert or the logs | wrap_untrusted + `PROMPT_RULE`; server text outside the block; the only side effect of a hijacked model is an approval request the owner reads (title and verb are the server's, not the alert's) |
| Escalation | no new verbs; owner-only gate shared with `stato_server`; flag off = route 404 |
| Flapping / duplicates | one chat per event (key + lock); coalescing and cooldown of §164 unchanged; later occurrences become one note |
| Secrets in logs | redaction before storing and before seeding; the stored copy is 30 days like the event |
| Stale context | the seed says when it was made; the chat has live read-only checks |
| Privacy | the repo is public: tests use fictitious names and a fake token; nothing personal in code or SPEC |

Rollback: `INFRA_CHAT_HANDOFF=off` (or unset). The route answers 404, `resume_event` / `can_chat` disappear, the
apps hide the button without a release, `diagnose` stops storing checks. Existing seeded conversations stay as
ordinary chats. The `ref` column is nullable and harmless.

### 705.6 Next slices (not built)

1. **Other problem kinds.** The same `ref`/`resume_event` plumbing for backup failures (`job:` notifications)
   and Healthchecks-only alerts that skip the engine, with a per-kind seed builder. Same flag.
2. **ERI Code (server).** `Apri in ERI Code (server)` creates a Code session with the same seed as its first
   message. Facts found: a session needs a git path or a new slug (`POST /v1/code/sessions`), and host access
   (`host_exec` / `host_write`, root, §27) is a per-session request approved on the phone
   (`POST /v1/code/sessions/{id}/host-access`). Root from ERI Code is wanted by the owner; no new barrier is
   proposed. The one containment that adds no gate: create the session WITHOUT a task, so nothing runs until the
   owner writes the first message, with the wrapped context as a shared file or as the first user message of the
   session's conversation, and the host-access request created but left pending. Open questions for that PR:
   which path the «server» project maps to (the repo clone under `/mnt/cache/projects`, or none), whether
   Full-auto (§27 update of 2026-10-26) applies, and the Code section's own deep link (`brain://code/<id>`,
   already routed on Android).
3. **Server-side «what ERI already tried» ledger** (verbs the approvals audit shows for this event's key), shown in
   the seed instead of only the current fix state.

### 705.7 Tests and what is verified

- `brain-assist/tests/test_infra_handoff.py` (fake LLM, fake SSH, real inbox and history stores, no network):
  flag off by default (404, nothing stored, no `resume_event`); the notification carries the event and the log
  offers the chat; the seed is a user message, outside text has no untrusted content, alert / checks / diagnosis
  are three blocks, a fake `sk-…` token is gone; one chat per event, reused, one note for a returning alert;
  trashed chat replaced; owner-only, infra-only, `OPS_TOKENS` gate; `context_messages` returns the seed first and
  a real turn through `/v1/assist` sends it to the model together with `stato_server`.
- KMP: `InboxTest` (field optional, old cached pages decode, POST path and body), `NotificationsControllerTest`
  (event passed, link handed over, no-app sentence, failure sentence, in-flight tap ignored).
- Web: `proattivo.test.mjs` (button eligibility, only a same-origin `/chat.html?c=` path is opened).
- NOT verified: that the chat opened from the Brain phone keeps `stato_server` when `OPS_TOKENS` / the ops-device
  list names only some tokens (the gate is the tapping app's token, the chat runs on ERI Chat's: to be checked on
  the real install before turning the flag on, and fixed in a later slice if they differ); how the seed shows in
  the chat (a long first bubble with the data blocks as plain text: not seen on a screen); a real alert end to end on the server (nothing was deployed); a real model's behaviour on the
  seed (only the fake LLM ran); the button on a device or simulator (compile and unit tests only); the iOS
  shell's handling of `brain://chat/…` from this screen (read, not run); ERI Code (not built).
