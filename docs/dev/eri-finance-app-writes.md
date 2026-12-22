# ERI Finance app: writes (security and design)

Status: server side implemented behind two flags (off by default); the mobile forms are in a stacked PR on the ERI Finance app.
Scope: what the finance app may WRITE, how each write is guarded, and what a stolen phone token can and cannot do.

The finance screens used to be read-only (`GET /v1/finance/view/*`, SPEC 900) plus a few card-gated actions (SPEC 919: statement
upload, bank link, new account). The owner wants the app to edit too: if a purchase or a sale is wrong, fix it from the app, while
most edits will still happen by talking to ERI Finance in the chat.

## 1. Two kinds of write, two sets of guards

| | Chat (agent) | App (the person) |
|---|---|---|
| Who decides | the model proposes, the person approves a card | the person types and confirms on their own screen |
| Guard | phone approval card, frozen arguments, biometric unlock | own session, idempotency key, confirmation token, rate limits |
| Stamped in the ledger as | `agent:approved` | `person` |
| Route family | `finance_write` approvals (SPEC 919, 942.8.2) | `/v1/finance/view/portfolio/activities` (this document) |

The agent never gets the app routes (they are hidden from the finance service's OpenAPI document) and the app never gets to
skip a card the agent needs. Wrapper-mode people (the portfolio is read from a connected portfolio app) keep editing through the
chat card: there is deliberately NO app-to-wrapper write path in v1 (that store's own backup is not yet snapshot-consistent, and
its writes are not idempotent). The app learns whether it may show forms from `status.capabilities`:
`app_screen_writes` (brain-assist switch on) and `app_portfolio_writes` (finance service switch on AND this person's investment
source is the native ledger). Both absent means: no forms, no error.

IMPORTANT: the forms reach only people whose investment source is the native ledger (SPEC 942.11). Until a person is switched to
native, everything below is inert for them: the app shows no form and the routes answer 409 `not_native`.

## 2. The writes

| # | Write | Method and path (brain-assist) | Phase |
|---|---|---|---|
| W1 | record a buy, sell, dividend, fee, interest, tax, deposit or withdrawal on a holding's account | `POST /v1/finance/view/portfolio/activities` | v1, built |
| W2 | correct one of those (price, quantity, date, fee, note: the note IS the "attach a note" write) | `PUT .../activities/{activity_id}` | v1, built |
| W3 | delete one | `DELETE .../activities/{activity_id}` | v1, built |
| W4 | restore a deleted one | `POST .../activities/{activity_id}/restore` | v1, built |
| W5 | dry-run of any of W1 to W4 plus confirmation token | `POST .../activities/check` | v1, built |
| W6 | categorise a bank movement | existing `POST /v1/finance/view/plan/write` op `category_set` | exists; retrofit of the guards below is phase 2 |
| W7 | revalue or adjust a manual asset | existing `POST /v1/finance/view/assets/write` op `asset_set_value` | exists; same retrofit |
| W8 | add, edit, delete a bank transaction; split a transaction | NOT built | phase 2, after the raw-ledger migration lands: the native store has no edit or delete for bank movements and that area belongs to the raw-ledger work. Contract sketched in section 9 |

Not offered by the app, ever: transfers between accounts, conversions, splits, adjustments and credits (they need the pair and
cost-basis reasoning of the chat), bulk imports (statements stay on the card route), any write that links a bank.

## 3. Contract

Common to W1 to W4:

- `Authorization: Bearer <person token>` (the same token as the reads). `Content-Type: application/json` for bodies.
- `Idempotency-Key: <16 to 64 of A-Za-z0-9_->` REQUIRED (400 `finance.idempotency_key_required`). One key per confirmed intent,
  reused unchanged on every retry of that intent, new for the next intent.
- Body at most 4096 bytes, `extra=forbid`: the body names nobody, there is no person or owner field, and an extra field is a 422.
  Every number is a decimal STRING (`"125.5"`), never a JSON number. Values live in the body, never in the query string (the
  finance service's access log prints full query strings).
- Optional `X-Finance-Confirm: <token>` (section 5) and `X-Undo-Of: <original key>` (section 6).

Body of W1: `{account_id, day (YYYY-MM-DD, 1990 to today), type (BUY|SELL|DIVIDEND|FEE|INTEREST|TAX|DEPOSIT|WITHDRAWAL),
instrument?, quantity?, unit_price?, amount?, fee?, tax?, currency (3 capitals), note (300), rank (0..999)}`. `instrument` is
the holding as the screen shows it (its symbol): the finance service resolves it among THAT person's own instruments only (an id
wins, else exactly one ticker, ISIN or name match; none is 404, several is 422).

Body of W2 names only what changes: `{day?, quantity?, unit_price?, amount?, fee?, tax?, currency?, note?}` (at least one). The
account, the kind and the instrument of a row never change (delete it and record it again). The service merges the fields onto
the row named in the path; editing a trade's quantity or price drops its stored total unless a new one is sent. Rows of a kind
the app does not record (transfers, adjustments, splits...) are corrected in the chat (422).
Server-side validation is done twice: brain-assist checks shapes (regexes, enum, size, date range); the finance service checks the
domain (a buy needs an instrument and a quantity, a magnitude is never negative, the instrument and the account must be the
caller's, numbers below 1e13).

Answer (200): `{status:"done", operation, activity_id, replaces?, undo:{operation, activity_id, until}}`. `until` is epoch seconds.
Errors: `{error:{code,message}}`; the message never contains a value. Codes: `finance.invalid` 422 (field names only),
`finance.not_found` 404, `finance.stale` 409, `finance.already_recorded` 409, `finance.not_native` 409,
`finance.confirm_required` 403, `finance.idempotency_key_reused` 422, `finance.in_progress` 409, `finance.too_many` 429,
`finance.personal_only` 403, `finance.writes_disabled` 404, `finance.timeout` 504, `finance.provider_error` 502.

### 3.1 Idempotency: a stored answer, not a dedupe

The finance service alone cannot give "same request, same answer": a second identical create says "already recorded" and a second
correction of the same row fails. So brain-assist keeps, per (person, key), the first answer in a small sqlite file (WAL, 0600,
`secure_delete`, 24 h): a restart in the middle of a retry loop loses nothing.

- same key and same canonical body: the stored status and body again, no call to the finance service;
- same key, different body or different route: 422 `idempotency_key_reused`;
- same key while the first request is still running: 409 `in_progress` (a dead owner is taken over after 120 s);
- a deterministic refusal (404, 409, 422) is stored too, and replayed; a timeout or a 5xx stores NOTHING, so the retry may run;
- the key is stored hashed, the person hashed; the stored answer holds ids and an operation name, never an amount or a note.

An unknown outcome (the phone lost the answer) is safe to retry with the same key. A confirmation token spent by a request that then
got no answer (timeout, 5xx) is given back, so the retry of that very request can use it. If the first attempt did reach the ledger
but its answer was lost AND the key is no longer known (24 hours later), the domain still protects the ledger: a create answers
`already_recorded`, an edit answers `stale`, a delete is idempotent; the app shows "reload and check the list".

### 3.2 Optimistic concurrency without an etag

An activity's id is the fingerprint of its content (`act-` plus 24 hex), so the id IS the version. W2 names the row it read in the
path. If the row was corrected, voided or restored since the screen loaded, the service answers 409 `stale` and the app reloads;
nothing is merged silently. A correction creates a new row that replaces the old (the old one stays, for the audit trail).

### 3.3 Audit

The ledger itself is the audit: every row has `created_by` (`person` for these routes, `agent:approved` for cards), a void is a
flag with a time, a correction is a new row pointing at the old. brain-assist writes one log line per write:
`finance.screen_write op=<operation> who=<8 hex of sha256> key=<8 hex> status=<n> ms=<n> replay=<bool>` and nothing else: no
value, no note, no account, no activity id, no person name. The finance service logs the operation name only. A test pins both.

## 4. Who may write: authz

- Identity is the signed identity that brain-assist builds from the person's own token for every call to the finance service
  (`X-Brain-Identity`, verified by the service against brain-assist's key set). Nothing in a URL, a body or a header chosen by
  the client can change it.
- Only the owner of the ledger. Every account and activity is looked up under the caller; somebody else's is `unknown`, answered
  404, never 403 (no existence oracle). Cross-person tests run on both store backends.
- A work-space token or an unrestricted (service) token is refused (403 `personal_only`): these edits are made from the person's
  own session.
- Joint accounts. The native ledger is per person, so W1 to W4 act on the caller's own rows only, whoever else holds a share of
  the account. A joint account's rows are not editable by the other holder through these routes, and a shared view never grants a
  write. When the shared-ownership design lands (a row written on behalf of a household or an entity with a consent record), the
  rule is: the new design may ADD a second authorisation path in the finance service (explicit grant, consent, role), but the
  brain-assist side does not change: still the caller's signed identity, still no person in the body. Nothing here assumes a
  share.
- Consent: the household view only publishes per-person totals (SPEC 917). A write never touches consent and a consent change is
  never part of a ledger write.

## 5. Which writes need an explicit confirmation

The app shows a confirmation sheet (what will change: before and after for a correction) for EVERY write. On top, the server
requires proof that the sheet was shown, for the risky ones:

| Write | Needs the confirmation token when |
|---|---|
| create (W1) | the value is at or above `FINANCE_SCREEN_CONFIRM_ABOVE` (default 5000, compared as written, no currency conversion: the owner sets the number knowing that a currency worth more per unit asks less often) |
| correct (W2) | always (the app has just called `check` for the before and after, so it costs nothing) |
| delete (W3), restore (W4) | always |
| bulk | there is no bulk route: nothing to confirm |

Flow: the app calls `check` (nothing written; the finance service validates and returns the row as it is now), shows the sheet, and
on "Confirm" re-unlocks the app (biometric or device passcode through the app-lock hook; the high-risk ones always, the others
per the app's lock policy), then sends the write with `X-Finance-Confirm`. The token is an HMAC over (person, operation, canonical
body hash, expiry): 5 minutes, bound to the exact request, single use (spent in the store). A token for another body, another
person, an expired or a used one is 403 `confirm_required`.

Honest limit: the biometric re-prompt is a client-side gate. The server cannot tell that the prompt happened; what it enforces is
that a `check` of this exact request came first and that the token is fresh and single use. A thief with the unlocked app and the
token can still confirm a risky write, which is why section 8 bounds the token and the rate.

## 6. Undo

Every success carries its inverse and a window (`FINANCE_SCREEN_UNDO_WINDOW_S`, default 600 s):

| Done | Inverse |
|---|---|
| create | void the new row |
| correct | void the new row (the old row is effective again) |
| delete | restore |
| restore | void |

The inverse is a normal write with its own `Idempotency-Key` and `X-Undo-Of: <key of the write being undone>`. The server accepts
it without a confirmation token only if that earlier write is this person's, finished, inside the window, one inverse per write
and exactly this operation on exactly this activity. A failed undo gives the undo back. After the window the same action needs the
confirmation token as any delete does. Restore refuses when a live correction of the same row appeared meanwhile (two live
successors would be counted twice): 409 `stale`.

## 7. The allowlist in brain-assist

- The write surface is the table `ROUTES` in `assist/finance/screen_writes.py` (five method+path entries); a golden test pins it
  and asserts no other method or path under `/v1/finance/view/portfolio/` exists. No wildcard write, no `{path:path}`.
- Unknown methods and paths answer 404 or 405 and are never forwarded (parametrised test).
- The existing `PUT/POST/DELETE /household/*` family keeps its own table; the read catch-all still only answers GET.
- Limits: body 4 KB, `application/json` only (415), per person 10 writes a minute and 60 an hour (`FINANCE_SCREEN_WRITES_PER_MINUTE`,
  `..._PER_HOUR`), 240 checks an hour; replays count (a retry loop cannot hammer the service).
- Off unless `FINANCE_SCREEN_WRITES_ENABLED` and `FINANCE_VIEW_ENABLED`; the finance service has its own
  `FINANCE_PORTFOLIO_SCREEN_WRITES` and answers 404 without it, and 409 `not_native` to anybody whose source is not the native ledger.
- Retrofit (phase 2): `plan/write` and `assets/write` already forward a bounded `operation`, but accept any `args` and do not ask
  for an idempotency key yet. They should get the same guard function; the app does not use them in v1 for money edits.

## 8. Threat model

Assets: the person's ledger (what they own, what it cost), its integrity above all.

| Threat | Mitigation | Residual |
|---|---|---|
| Stolen or compromised phone token (app token, not unlocked app) | the token is a per-person app token (minted by pairing, at most 365 days, revocable at any time; there is no shorter write-only token in v1): it reaches only that person's own ledger; the write routes are per-person rate limited; every risky write needs a `check` token that the client must ask for in a separate call; deletes are soft (a void flag) and restorable; the ledger keeps every superseded row | a thief with the token can record or correct small rows (under the threshold, no token) up to 10 a minute and 60 an hour, and can void and restore. Blast radius: that person's native ledger only, no money moves, nothing leaves the system. Mitigation: revoke the token (it is a normal app token), the audit shows `created_by=person` rows by time |
| Replay of a captured request | single-use confirmation token, 5 minutes, bound to the body; idempotency key makes a replay return the stored answer, never a second write; TLS and the private-network-only edge the operator chooses (see the exposure decision of the finance audit) | an attacker on the path with the live token inside 5 minutes can spend it once, only for the exact body captured |
| Another person's data through the API | signed per-caller identity, no person field, everything looked up under the caller, 404 not 403, tests on both stores | none known |
| Body or log leaks | strings only, values never in query strings, errors name fields never values, logs carry operation and short hashes, idempotency store has no values | the finance service's generic access log still prints the path; ids are content hashes |
| Overflow and malformed numbers | strings with a regex, 13 digits, 8 decimals, finance service bound 1e13, floats refused | none known |
| Double submit from a flaky network | stored answer per key; the same trade twice is `already_recorded`, a second identical trade is explicit (`rank`) | an app bug that reuses a key for a different intent is refused (422), not applied |
| Confusing the agent path and the app path | different routes, different `created_by`, agent routes still need a card; app routes are not agent tools | none |
| Wrapper people editing something that does not exist | `not_native` 409; the app hides the forms | none |
| Token secret lost on restart | tokens are 5 minutes; with more than one worker set `FINANCE_SCREEN_SECRET` (24 or more characters) so they agree | brain-assist runs one worker (the Dockerfile says so) |

Not covered here: device theft with the app unlocked (the app lock, its own work), account takeover of the identity provider,
and a malicious operator (the operator can read the database; at-rest encryption is the raw-ledger work).

## 9. Phase 2 sketches (not built)

- Bank transactions: `POST/PUT/DELETE /v1/finance/view/accounts/{id}/transactions[...]` on manual accounts only (rows from a bank
  feed are never edited; a statement import is a card). Same guard set; needs a store that can edit and void rows, which belongs to
  the raw ledger. Edit = a new row pointing at the old, as the investment ledger does.
- Split a transaction into categories: a child-rows model in the same ledger; one write, validated so the parts sum to the whole.
- Categorise and revalue: put `plan/write` and `assets/write` behind the same guard function (key, size, content type, rate).
- A per-person "require a card for every edit" switch (the plan layer already has one) so that a person can turn the app writes off
  for themselves.
- A "recently deleted" list so a delete can be restored after the undo window without the id in hand.
- Offline queue: NOT planned. A write needs a connection; the app says so.

## 10. Tests

brain-assist `tests/test_finance_screen_writes.py`: the pinned write table, unknown methods and paths, flags and capability,
idempotency (key required and shaped, replay, key reuse, per person, stored refusal, timeout not stored, pending and dead owner),
shape (415, 413, extra and wrong fields name the field not the value), confirmation (token binding, person, single use, threshold),
undo (own inverse only, once, window, given back on failure), cross-person 404, rate limit, audit and store redaction.
finance-agent `tests/test_portfolio_screen_writes.py`: hidden and off, wrapper person 409, create, edit and undo, void, restore and
its guard, two people on both store backends, field names without values, check writes nothing, capability, log content.
Not verified: a real phone, a real person on the native ledger, the live finance service.
