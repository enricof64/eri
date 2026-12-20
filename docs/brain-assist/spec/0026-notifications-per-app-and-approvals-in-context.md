## 26. Notifications per app and approvals in context (2026-10-08, branch `feat/notifications-per-app`)

### 26.1 One push registration per app

ERI Brain, ERI Chat and ERI Note are separate apps on the same phone, each
with its own UnifiedPush endpoint. `POST /v1/app/push/register` takes
`app`: `brain` | `chat` | `notes` | `tasks` (ERI Task, 2026-10-13, §36.9; aliases `eri-task`,
`eri_task`, `task`) (`client` is a synonym; missing = `brain`,
which is what older app versions and stored registrations are). A
registration only replaces registrations of the same device **and app**.
`DELETE /v1/app/push/register`, `GET /v1/app/push/status?device_id=&app=` and
`POST /v1/app/push/test {app}` take the same field. `GET /v1/app/notify/prefs`
adds `push_apps: {app: devices}`. The push payload carries `app` (the app it was
sent to).

> **Partly superseded by §769 (2026-11-30):** the app is no longer guessed from the link but read
> from a table (`notify_owner.py`), and **every approval is ERI Chat's**. The text below is how it
> worked before; §769 says what holds now.

`notify(..., app=)` chooses the app; without it the origin decides
(`notify.target_app`): a conversation (`brain://chat/…`, source `chat_turn`) or
an ERI Code session (`brain://code/…`, source `eri-code`) → **ERI Chat**;
`brain://tasks…` → **ERI Task**; everything else (assistant/voice, system/infra alerts, briefings, reminders,
server-ops approvals) → **ERI Brain**. If the chosen app has no usable
registration (none, or all stale) the push goes to ERI Brain
(`app_fallback: true` in the channel outcome). ERI Note: `brain://notes…` or
`app: notes` (no server notification uses it yet).

### 26.2 Which app an approval goes to

> **Superseded by §769:** all approvals (server actions and MCP tools included) go to ERI Chat; the
> approver-token rule below still decides whether Chat or Second Brain gets it.

`approvals` stores the origin of each request (`app`, `conversation_id`,
`agent`, `params`, push `title`/`body`, `inline`, `pushed`, human `summary`).
- `ops` (server actions) → ERI Brain, always;
- ERI Code, and requests asked from a `chat` client → ERI Chat;
- anything else → ERI Brain.
A non-Second-Brain app is used only if one of its registrations was made with
an approver token (`ops_devices` role `approve`); otherwise ERI Brain gets it
(its «Approva» would get a 403).

Texts: title «<agent> vuole <action>» (the turn's custom agent, else the
assistant name), body = one `name: value` line per parameter (nothing when there
are none: never a raw `{}`) + expiry. MCP: «ERI media vuole usare «Sblocca
l'import» su Media Library».

### 26.3 Approvals in the conversation

The server knows which WebSocket clients are looking at what
(`turns.viewers`): the conversation of the connection (hello, `text` with
`conversation_id`, `attach`, or `view`), or — for a client without one, like the
Assist pill — the session that asked. A client that was away (`view {visible:false}`) and comes back — a `view {visible:true}`
or a `text` — gets the cards still pending in its conversation again (`replay: true`),
also when the conversation is the same: a request asked meanwhile went to the phone as a
push only, and its card would otherwise reach the chat after the next reload (2026-12-11).
When a request is created:

1. each viewing client gets
   `{"type":"approval_request","conversation_id","approval":{id, kind, verb, arg, text, title, body, agent, params, params_text, status, expires, expires_in, can_approve, nonce?, open_link?}}`.
   `nonce` (and `can_approve: true`) only for a client that can approve: an
   approver token (ERI Brain / ERI Chat), or the owner's own web chat after a
   REAL login (the trusted-proxy identity `web:<owner>`, source `oidc`, §39.6;
   `approvals.web_approver`). The LAN break-glass identity (source `lan`, no
   login at all), a `web:` name without an `oidc` source (fail-closed), owner
   tokens that are not registered approvers (Hermes, Open WebUI) and every
   other client get the card without it and show «Approva sul telefono»;
2. if at least one viewer can approve, **no push** is sent (`inline=1`);
   otherwise the push goes to the request's app as in 26.2;
3. when that viewer goes away while the request is pending — socket closed,
   `view {visible:false}` (app to background), another conversation — and no
   other approving viewer is left, the push is sent then (source
   `approval_deferred`), once;
4. the decision uses the usual `POST /v1/app/approvals/{id} {decision, nonce}`
   (biometric unlock on Android before «Approva»; in the web chat the button
   opens an explicit confirmation that repeats the action and its parameters
   from the server's structured fields and needs a real user gesture — a
   programmatic click decides nothing);
5. outcomes reach the viewers as `{"type":"approval_update","approval":{…, summary, outcome_title}}`;
   a request shown in the chat and never pushed gets no outcome push while the
   chat is still open.

ERI Code sessions (kind `code`) are followed on the SSE stream
`GET /v1/code/sessions/{id}/events`, not the WebSocket. A stream opened with
`view=1` means "this screen shows the session, and the app is in the
foreground". The client closes it when the app goes to the background. A
`view=1` stream from a token that can approve counts as an approving viewer
for that session's requests, so rules 2, 3 and 5 apply to it as well: the Code
screen shows the card itself (it reads it on `approval_pending`) and no push is
sent. When the last such stream closes, a short grace passes
(`TURN_NOTIFY_GRACE_S`, so a reconnect does not count as leaving). Then the
requests that were shown only there are pushed, once (source
`approval_deferred`). A stream without `view` (older apps) changes
nothing: those requests are pushed as before. **Since 2026-12-19 the web and desktop Code screens open
it with `view=1` while the page is visible** (closed when hidden, reopened when visible), read the cards
of the session's conversation (`GET /v1/history/conversations/{cid}/approvals`: the nonce only for an
approving login) and decide with Approve / Deny behind an explicit confirmation
(`POST /v1/app/approvals/{id}`). A request asked BY such a login (Full-auto at creation, host access, PR,
publish, merge, direct start: `create_custom(..., hold_for=p)`) is created `inline=1` and waits
`CODE_APPROVAL_HOLD_S` (default 30 s) for that screen, since the session's screen does not exist yet when
the request is made; nobody shows it by then → the sweeper pushes it once (`approval_deferred`). A request
shown ONLY on computer screens (web/desktop logins, no phone app viewing) is pushed anyway after
`CODE_APPROVAL_WEB_FALLBACK_S` (default 120 s, at most half the request's life: a tab left visible on an
unattended PC must not keep it from the phone until it expires). The phone keeps it in its list all along. Each request gets at most one
request push. If it was pushed and is then decided, its outcome push replaces
the request's notification on the phone (same id, it does not alert again).

Pending requests of a conversation are replayed (`"replay": true`) on hello
with `conversation_id`, `attach` and `view`.

New client message: `{"type":"view","conversation_id"?: "...","visible": bool}`.

### 26.4 Human outcomes

`GET /v1/app/approvals[/{id}]` and the cards add `summary`: the result's own
`summary`/`message` if it is JSON with one, else counts and a few names
(«Importati: 4 · Film: 4 (Natale a Rio, …)»), plain text as is, never raw JSON.
`result` keeps the raw text for a collapsible «Dettagli tecnici». Tool results
may return a `summary` field to control the sentence.

### 26.5 Resolved cards and continuation (2026-10-10)

A fixed in-chat approval card exists only while `status=pending`. On an
`approval_update` with a final status (`executed`, `failed`, `denied`,
`expired`, `cancelled`) every client removes it from the fixed area and keeps a
compact timeline event with the human result and collapsible «Dettagli
tecnici». Replays contain pending requests only, so a resolved card never
returns after reconnecting.

For an approval born in a conversation, its final outcome is recorded as that
timeline event and starts one automatic `chat` turn when that conversation has
no turn running. The turn is streamed to a viewer; otherwise it is persisted
and sends the normal ERI Chat completion push. A request is atomically settled
once, hence can start at most one continuation. An approval created by that
automatic turn never recursively starts another one. Since §45.2 the
continuation answers the outcome entry itself (no second user message) and
keeps the agent's own tool-server tools.

Since §26.7 (2026-10-25) an `expired` or `cancelled` outcome never starts a
turn, outcomes are coalesced per conversation and the continuations are
rate-limited.

### 26.6 Background work is verifiable (2026-10-10)

`delegate_task` returns the persistent task id and initial state, never a
success claim. `background_task_status(task_id)` exposes queued/running/done/
failed plus the result or error to the originating user. Completion or failure
is appended to the originating conversation and pushed; a worker failure is
reported as an error, not «fatto».

### 26.7 No approval loops, labels from the preview (2026-10-25, branch `fix/approvals-loop-turns`)

Field report 2026-10-24: in one evening a chat created 29 approvals (26 expired)
and 28 automatic turns for 3 user messages. Every expiry wrote an outcome entry
and started a turn; the turn proposed the same actions again, which expired
again. Several expiries in the same sweep started several turns, because a turn
entered the running registry only at its first event.

- **Expiry and cancellation are silent.** The card updates, the outcome is a
  silent assistant note in the conversation (`kind: approval_outcome`,
  `meta.silent`) and a note in the session context for the next turn. No turn.
- **One continuation per conversation.** `executed`/`failed`/`denied` outcomes
  wait `AUTORESUME_DEBOUNCE_S` (default 3 s) and are written as ONE user-side
  entry (one line per approval, `meta.approvals` lists them); one turn answers it.
- **Limits.** The continuation run is registered before its task starts; at most
  `AUTORESUME_MAX_CONCURRENT` (default 1) continuations run in the process; at
  most `AUTORESUME_MAX_CHAIN` (default 2) consecutive continuations without a
  user message (then only the silent note). Continuations use the default model
  and the background LLM lane (§26.9).
- **No chained re-requests.** A request asked by an automatic continuation is
  refused (`recently_refused`, nothing pushed) when the same action was denied or
  expired in the last 30 minutes. «Same action» compares the tool, its arguments
  without token keys and, for a confirm step, the preview it confirms.
- **Expiry.** Default `OPS_APPROVAL_TTL_S` 900 s (max 3600; was 120/600). A
  confirm step expires 30 s before its preview token. An ERI Code tool call keeps
  2 minutes (its runner waits 150 s for the answer).
- **Labels.** When a preview step succeeds the harness remembers, per owner and
  server, its token with the preview tool and arguments, `da_confermare`/
  `to_confirm`, `effetto`, `etichetta` and the token expiry. A confirm call
  carrying a token is labelled from that entry, with no model (three previews in
  parallel each get their own label); an unknown or expired token asks nothing
  and tells the model to run the preview again. Only tools without a preview
  get the model's sentence (`action_text`), with the template as fallback.
- **No tokens in texts.** Keys named token/gettone/codice/code/nonce/secret/
  password/api_key/otp (also `*_token`) never appear in a title, body, label,
  card parameter or in the prompt of the label model; their values are scrubbed
  from the label model's context and output. The frozen payload keeps them.

### 26.8 Approver phones (2026-10-25)

- A push registration supersedes the other registrations of the same person and
  app made with the same token name on another device
  (`superseded`, always `stale`): a reinstalled app no longer leaves its old
  install as the target of approvals.
- When an owner is left without an approver phone (a token pruned by
  `ops_devices`, the role removed or the device deleted) the owner is notified,
  at most once a day; `GET /v1/ops/devices` adds `no_approver`.
- The Android apps ask to enable notifications once per profile after login and
  show a banner while they are off.

### 26.9 LLM admission lanes (2026-10-25)

The model server serves two requests at a time; on 2026-10-24 seven were in
flight and interactive turns timed out behind background work. `llm.chat` and
`llm.chat_stream` go through an admission queue: `LLM_MAX_CONCURRENT` (default
2, 0 = off) calls in flight, interactive calls first; background calls
(continuations, Deep Research, approval labels, titles, scheduled jobs,
end-of-conversation memory) share `LLM_BACKGROUND_SLOTS` (default 1). Waiting
has its own limit (`LLM_QUEUE_TIMEOUT_S` 90, `LLM_BACKGROUND_MAX_WAIT_S` 300,
then `503 llm.busy`), separate from the generation timeout.

### 26.10 The web chat actually implements §26.5 (2026-11-11, branch `fix/web-steps-orb`)

§26.5 already said a resolved card leaves the fixed area for a compact
timeline event; the web client never did either half; every outcome
(`approval_update` with a final status) piled up forever in the fixed block
at the bottom of the log, under the answer — looking, on a batch, like a
stack of «Fatto: … / Done» cards instead of each sitting where it happened.
Fixed in the web client: `appr.pinned(card)` drops a card from `S.approvals`
once its status is final, and messages with `kind: "approval_outcome"` now
render as a compact `.chat-sys-chip` (one per outcome event) instead of their
raw `content` text. One small server change went with it: `public_message`
(`assist/history/service.py`) now also passes through `meta.approvals` as
`out["approvals"]` when §26.7's debounced
batch wrote several outcomes into one entry — before this, only the first
outcome's `event` reached any client. Unknown-key decoders (the Android apps'
`BrainJson`) ignore the new field; they do not render it specially yet.

