## 932. Finance: bank call budget, session adoption, cutover runbook (2026-12-14, branch `feat/finance-call-budget`)

Slice F of the native-finance migration. Server only, **no flag, nothing deployed, no live call**. It supersedes the SPEC 904 note «HTTP
endpoints not done» for the parts below and the design `2026-12-finance-raw-ledger` section 10 step 6 (a *new* consent in parallel with the live
workflow can expire the live session on banks that allow one session per user: adopt instead).

### 932.1 Why

PSD2 banks may refuse unattended («background») fetches after a few per day (often 4, sometimes 1), counted on the session, which an external
workflow may share with ERI during the pilot. ERI alone could cause the 429 that also blocks the other consumer. So ERI must provably stay inside a
per-connection allowance, and the proof must hold for `docker exec`, restarts and two runs the same day.

### 932.2 Contract

- `native/budget.py`: `CallLedger` (`MemoryLedger` for tests, `PgLedger` on `native/schema_budget.sql`), `CallGate`, `BudgetedProvider`, `assess`,
  `plan_calls`, `worst_case_calls`, `budget_status`. The ledger stores counts, days, endpoint names, status codes, the policy, the 429 block, a
  per-account reference hash: never a payload, URL, token, account number or description.
- **A call is reserved before it is made**, atomically (Postgres: advisory lock + conditional insert in one transaction). Every request counts, pagination
  and the pending pass included. The Enable Banking adapter asks the gate before each HTTP request (`paged_gate`); an adapter that does not is booked
  one call per method by the wrapper. No ledger = no bank call (fail closed; the host job refuses to start).
- `providers.ConnectionPolicy` (per connection, stored as JSON): `max_calls_per_day` (default 4), `endpoints` allow-list
  (`transactions`, `balances`, `details`, `pending`), `first_days`, `boundary_date` (reads never go before it: the history import owns what is older),
  `min_interval_minutes`, `runs_per_day` (default 1: a second run the same day is a no-op), `block_hours` (6), `external_consumer`,
  `external_reserved_per_day`, `one_fetch_per_day`, `n8n_reference` (documentation only). `allowance() = max_calls_per_day - external_reserved_per_day`,
  and **0 when `one_fetch_per_day` and `external_consumer`**.
- **External consumer**: `external_reserved_per_day` is subtracted from ERI's allowance per account and day. **One-fetch banks**
  (`ConnectionPolicy.restricted()`): 1 call per account and day, booked transactions only (no balance, details, pending); while an external consumer is configured on
  that connection ERI makes no bank call. Under a short budget the sync drops, in order: pending, balance, details (and the raw ledger with it, unless its
  `account_ref` is already persisted: it is saved after the first run, so the raw ledger keeps working on one call a day).
- **429**: `RateLimited(retry_after)`; the gate persists a block of the whole connection for `max(retry_after, block_hours)` (6 h by default); blocks only extend.
  The next runs, from any process, make no call until it ends. Sync reports it as `deferred`, not as a bank error.
- **Sync**: `python -m finance_agent.native.sync [--dry-run] [--connection ID] [--person P]`. `--dry-run` prints, per account, the calls it would make
  and the numbers used/allowed today, makes none and writes nothing to the ledger. `SyncReport` gains `calls`, `deferred`, `planned`. Never a PSU header
  (a scheduled run is background by definition; `EnableBankingProvider(psu_headers=...)` exists only for a future explicit «refresh now», and only `Psu-*` names pass).
- **Policy CLI** (`native/policy.py`): `list` shows each connection with account count, policy fields, ERI allowance and today's calls (no account data); `set` / `reset` change the stored policy through `CallLedger.save_policy` (validation `0 <= reserved <= max <= 8`, dry run unless `--apply`, one `finance.audit` row per applied change, idempotent, refuses other persons' connections).
- **Adoption** (`native/adopt.py`): `GET /sessions/{id}` with the SAME application id and key (host files), no new consent, never an authorisation. Maps accounts (uids as the
  other workflow stores them, `accounts_data` or the bare uid list), the end date from `access.valid_until`, the identification hash into the ledger.
  Errors carry a stable `AdoptionError.code`: `different_application` (401/403: the session belongs to another application; a new consent is the only way and it is the
  owner's decision), `session_not_found`, `session_not_authorized`, `adoption_unsupported`, `already_linked`, `rate_limited`, `daily_budget`, `unreachable`,
  `bad_response`, `ledger_unavailable`, `new_consent_blocked`; a session that is EXPIRED/REVOKED/CLOSED raises `ConsentExpired`. The GET is a counted call (3 per session and day).
  An adopted connection starts in **shadow** (`external_consumer`, ERI's allowance 0); the runbook flips it. `adopt.adopt_session(store, provider, person, session_id,
  institution_id)` is the seam of the link routes (returns `(Connection, [StoredAccount])`, persists, raises `ProviderError`); `adopt_with_ledger` takes the ledger explicitly.
  `ensure_new_consent_allowed(ledger, provider, institution)` must run before any `start_consent`: a bank flagged «one session per user» never gets a new authorisation.
- **One provider per account during the pilot**: two providers on one account duplicate movements until the reconcile mode exists.

### 932.3 Stable API for the agent surface

`budget.budget_status(ledger, policy, connection_id, account_uid)` returns `{used_today, allowed_today, state (ok | blocked | external_consumer | daily_budget |
already_synced_today | min_interval), blocked_until, ...}`; policies are read/written with `ledger.policy / save_policy`. Writes that change a policy belong behind an approval card.

### 932.4 Tests and what is verified

`tests/test_native_budget.py` (fake transport, memory ledger, invented data): static proof that the planned worst case never exceeds the allowance for every policy, raw on/off, with/without
persisted ref; counts with paging; second run = 0 calls; 429 block for 6 h and its resume; one-call policy; persisted ref; external reservation; dry run; no PSU header; boundary;
fail-closed ledger; serialised ledger privacy scan; adoption (mapping, 401/403/404/422/429, expired, other person, daily cap, no authorisation call, one-session flag, the seam); the
Postgres statements on a fake driver. **Not verified**: any live Enable Banking behaviour (whether another application can adopt the session, how a bank counts calls: per account, session or consent),
`PgLedger` on a real PostgreSQL, the 4 calls/day figure (it is the operator's measurement, `n8n_reference`).
