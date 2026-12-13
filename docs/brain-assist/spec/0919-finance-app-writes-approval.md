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
