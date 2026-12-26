## 900. ERI Finance: the neutral read contract and the Wealthfolio adapter (2026-12-13, branch `feat/finance-view-contract`)

The server half of the ERI Finance screens (design `docs/design/2026-12-finance-evolution.md` §17-§20, owner decisions of 2026-12-12). One UI,
one read contract, two backends: the screens call ONLY this contract; behind it an **adapter** supplies the numbers. Wealthfolio is the first
adapter (wrapper mode); Ghostfolio and the native ERI store implement the same interface later. This step is **server only and read only**:
no Kotlin, no screen, nothing written to Wealthfolio, nothing deployed. Off by default.

### 900.1 Contract

- **Versioned schema**: `integrations/portfolio-tracker/contract/finance-read-v1/schema.json` is generated from the pydantic models
  (`finance_agent/view/contract.py`; `python3 -m finance_agent.view.contract > …/schema.json`) and a test fails when it is stale. Breaking
  changes make a `v2` folder; additions inside v1 are optional fields only.
- **Every response** has `meta`: `contract_version`, `provider`, `as_of`, `currency`, `sources`, `warnings`, `assumptions` and
  `capabilities` (what the adapter can supply: `lots`, `envelopes`, `movers_period`, `consent`, … default false; a screen hides what is
  missing with a one-line hint, never a broken card).
- **Every total has a `basis`** (`includes`, `excludes`, `source`, `as_of`, `note`): two apps disagreeing on net worth is normal (manual property
  valuations, accounts not connected, how a mortgage is counted); the screen must say why.
- **Reads** (`GET /app/view/v1/…` on finance-agent, hidden from its OpenAPI, so not agent tools): `status`, `schema`, `overview`,
  `net-worth?period=` (three views total / net / financial, components, stale assets, history, change), `allocation?dimension=`
  (asset, type, class, currency, region, sector; with a coverage ratio), `accounts`, `accounts/{id}/investment?period=` (positions, returns,
  movements, dividends; lots when the adapter has them), `accounts/{id}/bank?q=&category=&direction=&dal=&al=` (searchable, grouped by day),
  `movers`, `goals`, `cashflow`, `categories` (against the previous period, 6-month trend), `sankey` (income → hub → expenses / invested /
  savings; a `deficit` node when the period spent more than it earned, so every node balances), `recurring`, `budget?month=`, `attention`
  (frozen feed, stale or missing prices, negative cash, anomalies), `overview` (the Today screen in one call). Periods: `1D 7D 1M 3M 6M YTD 1Y ALL`.
- **Returns** are two answers, never merged: `twr` (the strategy, flows removed) and `mwr_annualised` (the investor, timing counts), each labelled.
  They come from the provider when it has them, else the money-weighted rate is computed from the dated flows (`source: computed`).
- **The bank side** (cash flow, budget, recurring, attention) comes from ERI's own bank feed (the SELECT-only store behind `txsource`), the same in
  wrapper and native mode; envelopes stay empty (capability `envelopes`) until a provider or the native store supplies them (D2).
- **Wrapper adapter** (`view/adapters.py`): reads through `ReadOnlyWealthfolio`, an object that does not have a write method, so a bug cannot write.
  Lots, loans, per-period movers and sparklines are not available from Wealthfolio's API today: declared as capabilities, not faked.
- **Who sees what is unchanged**: the person's own Wealthfolio (their connector via the broker), the bank accounts of the operator's scope file.
- **brain-assist** forwards `GET /v1/finance/view/*` to it (`finance_view.py`) with the caller's signed `X-Brain-Identity`, their own Wealthfolio
  connector and the service key stored on the registered tool server at `FINANCE_VIEW_BASE`; only the contract's paths and query keys pass, GET
  only. Errors: `finance.view_disabled` 404, `finance.unavailable` 501, `finance.not_linked` 409, `finance.no_bank_accounts` 409,
  `finance.not_found` 404, `finance.invalid` 422, `finance.provider_error` 502, `finance.timeout` 504.
- **Switches** (both off): `FINANCE_VIEW_ENABLED` on finance-agent and on brain-assist; `FINANCE_VIEW_BASE` on brain-assist (for example
  `http://finance-agent:8000`).
- **Shared test vectors**: `integrations/portfolio-tracker/contract/finance-read-v1/golden_vectors.json` (invented numbers: time-weighted and
  money-weighted return, modified Dietz, allocation, period starts, goal on-track test, monthly flows, Sankey) feeds the Python tests today and
  the Kotlin `commonTest` and the web tests next, so the three implementations cannot drift.

### 900.2 Tests and what is verified

- `tests/test_view_engine.py` (35: every vector, the schema file is the models) and `tests/test_view_routes.py` (15 × 2 backends: flag off = 404
  on every route, not in OpenAPI, three net-worth views each with its basis, allocation dimensions, accounts and investment detail, computed
  fallback, movers/goals, searchable bank detail, cash flow / categories / Sankey balance / recurring / budget, attention and overview, one
  person never sees another's accounts, the bank side works without Wealthfolio, no write ever reaches the fake) and
  `brain-assist/tests/test_finance_view.py` (8: off by default, identity and own connector only, path and query allow-list, error mapping).
- **Not done, on purpose**: the screens (web next, then the Kotlin core and the apps), the native adapter, envelopes, the household layer,
  provider-neutral bank feeds, scenarios. **Not verified**: against the real Wealthfolio 3.13 (fields follow the shapes already used by the
  tools and the test double; the first real call is the flag turned on), and with a real signed identity end to end (the broker headers are
  tested, the deployment is the owner's step).
