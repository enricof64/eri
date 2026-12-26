## 919. ERI Finance: writes from the apps (statement upload, bank link) behind a phone approval (2026-12-13, branch `fin-writes`)

Owner decision of 2026-12-13 (follow-up of §904, §910, §916): the four things a person does from the finance screens that WRITE (upload a bank
statement, start and finish the link of a bank, add an account that has no feed) go through brain-assist with a **phone approval**, reusing the
existing approval machinery (`approvals.create_custom`, as §854.14 does for a graph refresh and §879 for Wealthfolio writes): no new mechanism.
Server only; **off by default** (`FINANCE_WRITES_ENABLED`, plus the screens' `FINANCE_VIEW_ENABLED` and the native store); nothing deployed.

### 919.1 Contract

- **brain-assist, `POST /v1/finance/view/…`** (the person's own token; a work-space or unrestricted token is refused; 20 requests an hour per
  person, `FINANCE_WRITES_PER_HOUR`):
  `statement?account=&format=&filename=` (body = the file, 5 MB max), `link/start {institution_id, country}`, `link/complete {state, code}`,
  `accounts {name, kind, currency, balance?}`. Bodies name nobody (`extra=forbid`). Each answers **202 `{status: "approval_pending", approval_id}`** and
  executes nothing: it creates an approval of kind `finance_write` (frozen payload: operation, owner and the exact arguments, the same nonce, biometric
  unlock and 15-minute expiry as every sensitive action; never `auto`, never batched, never decided by «yes» in a chat).
  Only the card's «Approve» runs `finance_writes.execute_approved`, which re-checks that the payload belongs to the card's owner and calls the finance
  service **as that owner** with the frozen arguments.
- **A statement is read before it is asked for**: brain-assist sends the file to `POST /app/view/v1/native/statement/check` (writes nothing); the
  card says «Import 42 movements into «Main account»?» with the file name, size and date range. The file is staged on disk (0600,
  `FINANCE_STAGING_DIR`) and the payload keeps its **sha256**; the executor sends the staged file back with that sha256 and the service
  **refuses a different file** (409). The staged file is removed when the card is settled (executed, failed, denied, expired) and in any case after
  two hours. Importing is idempotent (§904): the same file twice counts nothing twice.
- **The bank's consent address never goes into the approval row, a push or a log.** After approval of `start_link` it is held in memory for 15 minutes
  and returned once by `GET /v1/finance/view/link/{approval_id}` to the same person (404 afterwards or for anybody else). The `code` of
  `complete_link` is replaced by `(used)` in the row once the card is settled.
- **finance-agent, `/app/view/v1/native/*`** (hidden from OpenAPI, so not agent tools; need the view flag and the native store; every route acts only for the
  caller and on the caller's own accounts, somebody else's account is «unknown»): `GET institutions?country=` (the operator's provider; logos are
  the URL the provider gives, never shipped; brain-assist forwards it as a read), `POST link/start`, `POST link/complete`, `POST accounts` (personal
  and manual only: a joint account is declared by the operator in the scope file, §917, never by self-service), `POST statement/check`, `POST statement`.
  The provider is the operator's: `FINANCE_BANK_PROVIDER` (a registered id) and `FINANCE_LINK_REDIRECT_URL` (the page the bank returns to) have no
  default, so nothing can be linked until the operator decides. This service does not ask for the approval itself: it is the second line, the card is
  the first (as for the Wealthfolio writes, §879).
- **Not done, on purpose:** the per-person Wrapper/Native switch (today `FINANCE_NATIVE_USERS`, operator configuration: a stored per-person choice needs
  the mode to be read from the store on every request and is its own change); the Kotlin apps (the contract is in place); a column-mapping editor for CSVs
  the header guess (§916) cannot read (the upload says so and writes nothing).

### 919.2 Tests and what is verified

`finance-agent tests/test_native_writes_app.py` (14): off without the flag or the store; provider and return page are the operator's; link start then
complete for the caller only (another person cannot finish it, a state is single use), provider failures are clean errors, bad inputs and extra body
fields refused; an account without a feed is personal and the caller's; the check writes nothing, the import needs the approved sha256, twice counts
nothing twice, somebody else's account, an empty, unreadable or oversized file. `brain-assist tests/test_finance_writes.py` (12): off by default;
the card comes first and nothing is imported before it (the only call before approval is the read-only check); the executor refuses a changed file, a
card of another owner, a tampered payload and a vanished file; the staged file is removed on settlement and pruned; the consent address is read once
and only by its owner and is not in the outcome text; the code leaves the row; hourly limit per person; kind never batched nor `auto`.
**Not verified**: a real phone card end to end (the approval store is stubbed in the tests, as for §854.14), a live bank provider, the web screens (next).

### 919.3 The web «Data» tab (2026-12-13, branch `fin-web-writes`)

The web client of the writes above. A fifth section, **«Data»**, next to Today, Portfolio, Budget and Household, shown only when `status.capabilities.app_writes` is true
(brain-assist: `FINANCE_WRITES_ENABLED` and the screens are on) and the finance service declares `statement_import` (the native store is on) or `bank_link` (also a
provider and `FINANCE_LINK_REDIRECT_URL`). `GET /status` of finance-agent gained those two capabilities; brain-assist adds `app_writes`.

- **Upload a statement**: an account of the person (bank, savings, cash) and a file (CSV, OFX, QIF; 5 MB checked before sending) are sent as the raw body to `POST statement`; the answer is
  `approval_pending`, the page says «Waiting for your approval» and polls `GET /v1/app/approvals/{id}` every two seconds (it stops after 16 minutes, when the card ends, or when the
  person leaves or presses «Stop waiting»; nothing is sent again). The outcome is the approval's own summary; a refusal, an expiry or a failure is said as such, never as done.
- **Add an account** with no feed (name, type): the same card flow. **Link a bank**: the country (two letters) → `GET native/institutions` → «Link» on a bank → card → once approved the page reads the
  consent address once (`GET link/{approval_id}`, https only) and goes to the bank's own page. The bank returns to `FINANCE_LINK_REDIRECT_URL`, which the operator sets to the page of the
  dashboard that shows ERI Finance: the page reads `code` and `state` from the query (or the query part of the hash), offers «Finish linking» and posts them to `link/complete` (second card), then clears
  them from the address. The code is never drawn.
- Nothing else is sent: the file, an account id, the typed name and type, the bank id and country. Names from the person's data are escaped. English and Italian strings (`finance.data.*`, `finance.nav.data`).
  The demo (`?finance-demo=1` on localhost) «approves» at once so the flow can be seen without a server.
- **Not done, on purpose**: the per-person Wrapper/Native switch (still «soon»: see §919.1), a column-mapping editor, the apps.

Tests: `finance-data` (the allowed paths and nothing else, the tab only when declared, escaping, the polling to the end, refusal/expiry/failure, size and name checks, the bank flow with the address read once and only https
opened, the return with code and state, stopping the wait, the demo), `finance-i18n`, the `/v1/` literal classification; `test_native_writes_app.py` (+1: the status capabilities), `test_finance_view.py` (+1: `app_writes`).
**Not verified**: a real browser, a real phone card, a real bank.

### 919.9 Finance cards are approved on the phone app only (2026-12-26)

Every approval kind that starts with `finance_` (`finance_write`: link, adopt, remove, import, writes; `finance_source_switch`; `finance_portfolio_switch`) is decided **only** by a phone app: the person's own token that is a registered approver (`OPS_APPROVER_TOKENS` or a phone enrolled as approver), with the unlock / biometric the app asks for before it sends the decision. The web login (even a real OIDC one), the break-glass LAN identity, a dashboard session and an unrestricted token are not approvers for these kinds.

- `approvals.phone_only_kind(kind)` / `approvals.phone_approver(p)`; `viewer_can_approve` uses them, so a web chat connection gets the card with `can_approve: false`, **no nonce** and `approve_on_phone: true` (the same shape the car connection gets, SPEC §170.3), and the request is pushed to the phone as if nobody who can approve were looking.
- `GET /v1/app/approvals` and `/{id}` drop `nonce` and `fingerprint` for a caller that is not a phone approver, and add `approve_on_phone: true` on a pending row.
- `decide` (single and batch) refuses `approve` from such a caller with 403 `approvals.phone_only`, whatever nonce it holds. A denial stays possible from anywhere that can see the card.
- The web chat already shows a pending card without `can_approve` as «approve on your phone»; nothing changes in the page.
- The finance routes (`/v1/finance/view/*` except the activity screen writes, which already answer `finance.personal_only`, `/source`, `/portfolio/*`) also refuse a token of scope `all` with 403 `finance.token_unrestricted`: the principal these routes receive carries no owner, and finance is one person's money. A token issued for the person and the apps are unaffected.

Tests: `brain-assist/tests/test_finance_phone_only_approval.py`. Not verified: a real phone card end to end.
