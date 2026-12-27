# ERI Mail send contract (M5), language independent

Status: contract for the Rust mail core. The Python card path in brain-assist (`mail_card`, `mail_outbox`, `mailclient/send/`) implements the same states, outcome codes and retry/settle times, and the Message-ID rule as written in §2 (the Rust crate derives its key with HKDF, so the two produce different ids for the same card; an id is only ever compared with the one the same implementation made), for the cards of SPEC 263 until the cut-over; its owner checklist is in `docs/operate/mail-client.md`. All addresses below are invented (`alice@example.com`, `bob@example.com`).

## 1. Switches (all must hold, otherwise nothing leaves)

1. Operator release (`MAIL_CLIENT_WRITES`, and for Gmail the token server's `GMAIL_WRITE_FEATURES` containing `gmail_send`).
2. The person's own per-mailbox flag `send_enabled` (the «organise» flag `write_enabled` never grants sending). Set only from the person's session.
3. Provider grant: Gmail token minted with `use=send` (narrowed to the send scope); refusal = `mail.scope_needed`.
4. A sealed proof of the person's click (`SendAuthority{person, mailbox, source in card|proposal}`), verified inside every Sender.
   Agents never hold one: an agent send is an approval card (frozen payload) and the person's approval mints the proof.
   Live agent policy (`auto`) stays OFF until its own threat review.

## 2. Sender interface

```
send(mailbox, rfc5322_bytes, authority, thread_id?) -> SendResult{provider_id, thread_id, note}
find_sent(mailbox, message_id) -> true | false | unknown
```
Errors carry `code`, `outcome` (`not_sent` | `unknown`), `retryable`, `retry_after_s`.

| Provider case | outcome | code | retry |
|---|---|---|---|
| 200 | sent | | |
| token fetch: reauth / scope / not enabled | not_sent | mail.needs_reauth / mail.scope_needed / mail.not_enabled | no |
| token fetch: rate limited / unreachable | not_sent | mail.rate_limited / mail.unreachable | yes (Retry-After, else 60 s / 30 s) |
| 401 first time | refresh token once, resend; second 401 = needs_reauth | | |
| 403 insufficient scope | not_sent | mail.scope_needed | no |
| 429, 403 rateLimitExceeded/userRateLimitExceeded | not_sent | mail.rate_limited | yes |
| 400 / other 4xx | not_sent | mail.rejected | no |
| connect error/timeout (nothing written) | not_sent | mail.unreachable | yes |
| read timeout, reset, 5xx after the body went out (SMTP: 4xx or a lost answer after the end-of-data line; a 5xx there is `not_sent`, `mail.rejected`) | unknown | mail.unknown | only after find_sent == false, and only after the settle time |
| raw > 25 MiB | not_sent | mail.too_large | no |

Gmail sender allow-list: `POST /messages/send` (`{"raw": base64url, "threadId"?}`) and `GET /messages?q=rfc822msgid:<id> in:sent&maxResults=1`
(read token). Nothing else. SMTP sender: submission with the mailbox's stored credentials; any SMTP failure after the DATA command is `unknown`;
a Sent-copy failure after delivery is success with `note`. XOAUTH2 (M7) is a credential provider of the SMTP sender, not a new sender.
`find_sent` for SMTP answers `unknown`: the card then stays `unknown`, never retried.

Message building (server side): headers From (mailbox address or one of the person's own aliases, never an unlisted one), To, Cc, Subject
(no CR/LF), Date, `Message-ID`, `In-Reply-To`, `References` (appended, last 900 chars); plain text body with the signature already in the text the
person saw (above the quote, `-- ` separator); attachments after the scan gate. Message-ID = `<eri.` + first 28 hex of
HMAC-SHA256(key "eri-mail-msgid", `"<card_id>:<attempt>"`) + `@` + sender domain: identical for the same card and attempt, new for a new attempt,
carries no address or subject. Reply keeps the thread: provider thread id plus the threading headers.
Not verified against a real Gmail: that Gmail keeps a supplied Message-ID (the `find_sent` check depends on it).

## 3. Card / outbox state machine

States: `draft`, `scheduled`, `sending` (undo window), `dispatching`, `sent`, `failed`, `unknown`, `undone`.
```
draft|undone|failed --send(now)--> sending --window ends (atomic claim)--> dispatching --> sent | failed | unknown
draft|undone|failed --send(at T)--> scheduled --due (lease claim)--> sending(window 0 by default) ...
sending --undo (atomic, only while send_at > now)--> undone
scheduled --cancel--> draft
```
- Moving out of `sending` is ONE conditional update (`WHERE state='sending'`): undo and dispatcher cannot both win.
- Idempotency key `card_id:attempt`, claimed durably right before `send`; claim already `done` = replay (sent), `running/unknown` = unknown. A double click = same attempt.
- A new send after undo/failed is `attempt+1` (new Message-ID).
- Restart: `sending` falls back to `draft` (nothing left); `dispatching` becomes `unknown` unless `find_sent` answers; `scheduled` is untouched.
- `unknown` resolves by `find_sent`, but not before a settle time (default 60 s) has passed since the card became `unknown`, restart and lease expiry included: the provider's sent index lags a fresh send, so an early «not found» proves nothing. true -> `sent`; false (after settle) -> ONE automatic retry of the SAME attempt id; cannot tell -> stays `unknown`, looked at again every 10 minutes, the person decides. A dispatch lease (default 10 minutes) must outlast the slowest send.
- Automatic retry only for `not_sent` + `retryable`, with backoff 1, 5, 15, 60 min (max 5 tries, honour Retry-After), then `failed`.
- Undo window per mailbox: integer seconds, clamped 5..30, default 10. Failure of an attachment fetch/scan aborts the whole send as `failed` before the claim.
- Send later: store `due_utc` (epoch seconds) plus an IANA `tz` for display and for «tomorrow 08:00» presets (resolved to UTC at creation, DST-correct, ambiguous local times take the first occurrence, non-existent ones shift forward). The scheduler polls with an injected clock, claims due rows with a lease (`lease_until`), so two workers cannot both send; a crashed worker's lease expires and the row is retried through the rules above. Max horizon 1 year; max 50 scheduled per person.

## 3b. Drafts state machine

A draft is a card in `draft` plus a provider copy. The card is the source of truth for the text; the provider copy exists so other clients see it.
```
(none) --create--> local(draft, rev 1) --first autosave--> synced(provider_id, rev n) --autosave--> synced(rev n+1)
synced --send/schedule--> (card leaves draft; provider draft deleted AFTER the provider confirms the send)
synced --discard--> deleted (provider delete, then local row)
```
- Autosave: client sends `{rev, fields}` at most every 5 s and on blur; the server accepts only `rev == current` (else 409 `mail.draft_conflict` with the current text), then writes the local row and enqueues a provider sync job. Provider sync is idempotent (create when no `provider_id`, else replace), serialised per draft, retried with backoff; a failed sync never loses the local text and shows «not saved to Drafts».
- Gmail: `drafts.create/update/delete` with a `compose` token; IMAP: append to the Drafts folder, then delete the old UID (replace = append + delete, in that order, so a crash leaves a duplicate, never a loss).
- Attachments: uploaded as references (name, size, content hash) with the limits of section 4; the scan gate runs at upload and again at send; a blocked file is marked `problem` and stops the send, not the draft. Inline images: referenced by `cid`, same gate, size cap 5 MiB each, at most 10.
- A draft older than 30 days with no edit is offered for deletion, never deleted silently. A provider copy changed elsewhere (newer `updated`) wins only when the person picks it (409 `mail.draft_conflict`).

## 3c. Snooze and follow-up state machine

Rows: `snooze{id, mailbox, message_or_thread, wake_at_utc, tz, kind: time|no_reply, status: pending|woken|cancelled, provider_mode: label|local}`.
```
pending --due (lease claim)--> woken     (message back to Inbox, unread, label removed, notification once)
pending --person cancels / message deleted--> cancelled
pending(kind=no_reply) --reply arrives in thread before due--> cancelled ; --due and no reply--> woken (shown as «no reply yet»)
```
- Gmail: snooze = add label `ERI/Snoozed` (created once; label creation scope to be confirmed before use, fall back to `local` mode if refused) and remove `INBOX`; wake = reverse. IMAP: move out of the inbox view in the ERI store only (local state), the provider folder is not touched.
- Presets resolve to UTC at creation in the person's tz (later today 18:00, tomorrow 08:00, this weekend Saturday 09:00, next week Monday 08:00; DST rules as in section 3). `no_reply` presets: 2, 3, 7 days.
- The same durable scheduler and lease as send-later; waking is idempotent (re-running on an already woken row changes nothing).
- Kill switch / write flags off: pending rows stay pending and wake only in the local view (no provider write).

## 4. Limits and safety

- Recipients: To+Cc at most 20; subject 200; body 8000 chars (card), attachments per the attachment limits and ClamAV gate (a file is never sent unscanned).
- Rate (all buckets of one send, the conditional state change and the recording are ONE transaction: the state change first, then every bucket counted, then recorded together; a refusal or a lost race rolls everything back and consumes no token): per person 5 sends/min and 100/day (configurable); per provider quota counter (Gmail daily); per-recipient limit (default 10 messages/day to one address); drafts 20/min.
- «Recipient not seen before» and «external domain» are warnings on the card, never blockers.
- Audit lines: opaque card ref, mailbox ref, attempt, state, outcome code, size class. Never addresses, subjects, bodies or token material. Privacy canary: planted address/subject strings must be absent from logs, audit rows and error texts.
- All mutating endpoints take `Idempotency-Key` persisted in the durable store (not memory); same key + same body = first answer, other body = 422 `mail.idempotency_mismatch`. The key is CLAIMED atomically (one transaction: rows older than 24 h are pruned, then the key is read and, when absent, written as pending): a concurrent request with the same key is `409 mail.in_progress`, a pending claim older than 120 s is taken over, a failed call releases the key.

## 5. HTTP endpoints (person session only; same auth as ERI Mail)

All routes live under `/v1/mail/outbox` (the Python card routes `/v1/mail/cards/*` of SPEC 263 stay where they are until cut-over). Each card has a **nonce**, returned only by the create call; send, undo and cancel take `{"nonce": ...}` in the body and compare it in constant time (`403 mail.nonce`), so the card id alone changes nothing.

| Method and path | Purpose |
|---|---|
| `POST /mailboxes/{m}/cards` | create a card from `{to, cc, subject, body, from?, in_reply_to?, references?, thread_id?, attachments?}` -> card view plus `nonce` |
| `GET /cards/{id}` | view incl. `warnings` (new recipient), `from`; no nonce |
| `POST /cards/{id}/send` | `{nonce, mode: now|later, at?|preset?, tz?, fields?}` -> card view (`state`, `undo_left_s`, `retry_at`, `due_utc`) |
| `POST /cards/{id}/undo` | `{nonce}` -> card view; `undo_refused` (`mail.too_late`) when past the window |
| `POST /cards/{id}/cancel` | `{nonce}`: scheduled -> draft |
| `GET /status` | `{mode: off|dry_run|live}` |
| not built yet | `POST /mailboxes/{m}/compose` (reply/forward prefill from the store), `PUT/DELETE /mailboxes/{m}/drafts/{id}`, `POST /mailboxes/{m}/snooze`; the person's settings (`send_enabled`, `signature`, `aliases`, `undo_s`) come from the connector registry |

Errors: `{error:{code,message}}`; stable codes: `mail.write_disabled`, `mail.write_off`, `mail.scope_needed`, `mail.needs_reauth`, `mail.rate`,
`mail.recipients`, `mail.from_alias`, `mail.attach_gate`, `mail.state`, `mail.nonce`, `mail.person_only`, `mail.idempotency_mismatch`, `mail.in_progress`.

## 6. Golden fixtures to port (invented data)

1. Gmail send happy path: raw contains `Message-ID: <eri.<28 hex>@example.com>`, `In-Reply-To`, `References`; body has `threadId`; token use `send`.
2. 401 then 200 after one token refresh; 401 twice = `mail.needs_reauth`, nothing else called.
3. 429 with `Retry-After: 120` -> `not_sent`, retry_after 120, card `failed` then auto-retry after the window.
4. 500 after body -> `unknown`; `find_sent` false -> same attempt retried once, same Message-ID; `find_sent` true -> `sent`, no second POST.
5. Token revoked mid-send (token fetch fails after card in `dispatching`) -> `failed`/not_sent, no provider POST.
6. Double submit: same Idempotency-Key twice and two clicks on Send -> exactly one POST.
7. Crash between claim and provider call (kill after `dispatching`) -> after restart `unknown`, resolved by `find_sent`.
8. Undo at t < window = `undone`, zero POSTs; undo at t >= window = `undo_refused`.
9. Scheduler with a fake clock: due row sent once with two workers; restart before due keeps it; DST forward/backward case yields the right UTC instant; cancel before due = zero POSTs.
10. Alias not in the person's list = 422 `mail.from_alias`; send flag off = 403, zero provider calls; `write_enabled` on and `send_enabled` off = zero calls.
11. Privacy canary: logs/audit/errors contain none of the planted address or subject.
