## 1006. The assistant phones the person: `incoming_assistant_call` (2026-12-28, branch `assistant-contact-call-lowdata`)

The assistant (a job, or the person's own request: "call me in 10 minutes") starts an outbound VoIP call to the person's
phone app. Not the urgent call (`urgent_call.py`, ERI Chat, §urgent): that is untouched. Code: `assist/assistant_call.py`.

### 1006.1 Flow

1. A request (`POST /v1/app/assistant-call/request {reason?, in_minutes?}`, the model tool `call_me`, or a job:
   `assistant_call.request_call(uid, reason, Trigger.of_job("morning_brief"))`) passes the policy and creates a call session
   `ac_<24 hex>`: now, or stored with a due time and rung by the sweeper.
2. The server sends ONE high-priority encrypted push through the existing UnifiedPush path
   (`notify.send_assistant_call` -> `push.send_push(..., urgent_ttl=expires_s)`): `type: "incoming_assistant_call"` and
   `incoming_assistant_call: {call_id, expires_s, reason?}` (reason at most 80 characters). To the signed-in person's own
   registrations of the app `phone` (`ASSISTANT_CALL_PUSH_APPS`, default `phone`; `phone` is now a valid push `app`) that hold
   encryption keys, TTL = `expires_s`; no archive row, no digest, no WhatsApp or Second Brain fallback. A cancel is
   `{call_id, cancel: true}`.
3. The phone shows its incoming-call screen. **Answered**: the app opens the normal voice WebSocket with
   `hello.call_id = <call_id>`; the server checks it (this person's, still ringing, not past `expires_s` + 15 s grace; else
   an `assistant_call.not_found` / `.not_ringing` error and close), marks it answered and the opening line is the greeting
   plus the reason. **Declined / not answered**: `POST /v1/app/assistant-call/{id}/result {outcome: declined|missed}`, or the
   sweeper closes the session at expiry; either way the person gets one text notification instead ("I called you ...") and
   the reason is dropped from the store.
4. `POST /v1/app/assistant-call/cancel {call_id?}` cancels scheduled or ringing calls.

### 1006.2 Guardrails (one place: `request_call`)

kill switch `ASSISTANT_OUTBOUND_CALLS` (default **off**: every route 404 `assistant_call.off`, no tool, no sweeper) -> the
person's opt-in `assistant_calls_enabled` (default off) -> tainted turn (`urgent_call.turn_gate`: a turn that read mail, web,
a message or any external content can never call) -> trigger allowed (a person, or a job from the fixed list `morning_brief`,
`alarm`, `reminder_escalation`; never model-chosen) -> reason text (plain, no links, addresses, long numbers) -> delay
(0 to 24 h) -> quiet hours (jobs only; the person's own quiet hours, 23:00-07:00 by default; re-checked when a scheduled call is
due) -> one ringing call at a time -> daily cap (jobs: 3 per local day, `ASSISTANT_CALL_DAILY_LIMIT`; the person's own requests
do not use that budget but stop at `ASSISTANT_CALL_PERSON_CEILING`, 10). **Only the signed-in person's own devices**: there is
no target argument anywhere, and it never calls a third party or a number. The phone's own Do Not Disturb is the app's to
honour. Audit (`acall_audit`, `GET /v1/app/assistant-call/audit`): decision codes, ids and counts only, never a reason, a
name or a number.

### 1006.3 Env

`ASSISTANT_OUTBOUND_CALLS`, `ASSISTANT_CALL_DAILY_LIMIT` (3), `ASSISTANT_CALL_PERSON_CEILING` (10), `ASSISTANT_CALL_EXPIRES_S`
(45, clamped 15-120), `ASSISTANT_CALL_PUSH_APPS` (`phone`), `ASSISTANT_CALL_STORE` (`/data/assistant_call.sqlite`),
`ASSISTANT_CALL_TICK_S` (10), `ASSISTANT_CALL_WORKER` (`0` keeps the sweeper off; tests call `sweep`).

### 1006.4 For the Android agent

Register push with `app: "phone"` and encryption keys; handle `type == "incoming_assistant_call"` (and the `cancel` form) with a
self-managed call; on answer open the voice socket with `hello.call_id` (and `profile: "low"` on cellular, §1004); on decline
report `declined`. The setting is `assistant_calls_enabled`.

### 1006.5 Not done, on purpose

The existing jobs (morning brief, alarms, reminder escalation) are not wired to call yet: the entry point and the allowed job
names exist (`Trigger.of_job`), each job decides when to use it. No place yet for the person to set their own quiet hours for
this feature (it shares the urgent call's `PUT /v1/app/urgent-call/settings`).

### 1006.6 Tests and what is verified

`tests/test_assistant_call.py`: flag off, push encrypted / TTL / headers / payload names, optional reason, opt-in, bad reason /
tainted / unknown job / bad delay, quiet hours (job vs person), the daily cap vs the person's budget, one at a time, no
encrypted device counts for nothing, only the phone app, scheduled rings when due and re-checks the rules, answer by
`call_id` once and only by its owner, late answer refused, miss leaves one text, routes person-only, audit has no text, cancel,
the WebSocket refusing somebody else's call. **Not verified:** a real push to a real phone, the incoming-call screen, a real
answered call end to end (the app side is built separately).
