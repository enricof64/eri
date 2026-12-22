## 905. ERI Finance: the shared Kotlin core for Android and iOS (2026-12-13, branch `feat/finance-core-kotlin`)

**Step 3** of ERI Finance: the web client is done (§902, §903); this is the Kotlin half that the Android and iOS screens will stand on, over the same read
contract (§900). One module, `:core:finance`, no UI and no platform code: the Compose screens are step 4 (in `:core:brainshell`, where the older Finance
section lives) and only render the state held here. Read only; the server's `FINANCE_VIEW_ENABLED` switch stays off.

### 905.1 Contract

- **Models** (`FinanceModels.kt`): kotlinx-serialization classes equal to the contract's schema, field for field: `FinanceMeta` (provider, `as_of`,
  currency, sources, warnings, assumptions, **capabilities**), `TotalBasis` (includes, excludes, source, as of, note) on every total, net worth with its
  three views, allocation (with the coverage ratio), accounts, the investment account (positions, lots, movements, dividends and **two labelled
  returns**: TWR and MWR are never merged), movers, goals, the bank account grouped by day, cash flow, categories with trend, the Sankey, recurring
  payments, budget, attention cards and the Today `Overview`. Amounts are in `meta.currency`, fractions are ratios, dates are ISO days. Unknown fields
  are ignored (`BrainJson`), so an addition inside v1 never breaks an installed app.
- **«Not available» is its own state, never zero** (`FinanceAvailability.kt`): `Avail.NotAvailable(capability)` for what the provider cannot supply
  (lots, envelopes, per-period movers). A return the provider did not give is `null`, not 0 %; a category without history has no trend, not a flat
  line. A screen hides such a block with a one-line hint.
- **Client** (`FinanceApi`): GET only, on top of the existing network stack (`brainHttpClient`, bearer token). Only the contract's paths leave the
  phone (an account id of only dots is refused too). The server's error codes map to a `FinanceFailure`: `finance.view_disabled` (switch off) is
  **DISABLED** («not active», not an error), `finance.not_linked`, `finance.no_bank_accounts`, `finance.not_found`, `finance.invalid`, `finance.timeout`,
  `finance.unavailable` and `finance.provider_error` (SERVER), 401/403 (AUTH), no connection (UNREACHABLE). An error message never carries the body.
- **Repository** (`FinanceRepository`): one read per route (`status`, `overview`, `netWorth`, `allocation`, `accounts`, `investment`, `bank`,
  `movers`, `goals`, `cashflow`, `categories`, `sankey`, `recurring`, `budget`, `attention`) and the **last good payload per screen and per owner**
  behind a `FinanceCache` interface (memory by default; the platforms plug their own store). When the server is unreachable, times out or errors and a
  payload is cached, the screen gets it with `Offline(savedAtMs, daysOld)` («offline, updated 3 days ago»); when the feature is off, nothing is linked
  or the sign-in is refused, the screen shows that reason and the cached payload of it is dropped. A payload is never read for another owner. A
  non-contract answer is `DECODE` and is not cached. **This module has no logging at all** (a test fails if `println`, `Log.` or a logger appears), so an
  amount never reaches a log or a crash report.
- **State holders** (`FinanceControllers.kt`, the same shape as `AgendaController`: one immutable UI state, one `StateFlow`, events in):
  `TodayController` (period chips, the total view `total` / `net` / `financial`: switching view needs no read, the overview carries the three totals),
  `PortfolioController` (accounts, allocation by dimension, the account detail: investment with its period, bank with its search filter; only these two
  kinds open) and `BudgetController` (four tabs, each read only when it is opened; a month reads the whole month; the category drill-down is state).
- **What a client calculates itself** (`FinanceMath`): the start of a period chip, a yearly rate under a return, the donut's «top N and other» and the
  goal's on-track test. They follow `golden_vectors.json`, the file the Python engine and the web are tested against.
- **Demo source** (`FinanceDemoSource`): the contract's example responses, with INVENTED numbers, for tests and the design gallery; it answers the same
  routes. The examples live in `integrations/portfolio-tracker/contract/finance-read-v1/examples/` and are built by `finance_agent/view/examples.py` with the
  contract's own models (a test fails when the committed files are stale); `scripts/finance-contract-kt.py` copies them into the generated
  `FinanceDemoJson.kt` (`--check`, run by a Python test), because Kotlin common code cannot read files.
- **Wiring**: `:core:brainshell` depends on it, so ERI Brain on Android and iOS compile and test it; the catalog entry of ERI Brain lists its test and
  lint tasks and the contract folder as an input of the module.

### 905.2 Tests and what is verified

- `commonTest` (run in CI by `:core:finance:testDebugUnitTest`): every route through the repository over the demo source; the API with a mock engine
  (path, bearer, query, every error code, the refused paths, no network); the repository (offline with its age, the drop on DISABLED / NOT_LINKED /
  AUTH, owner isolation, DECODE not cached, the order-independent cache key, the query each typed read sends); the three controllers (one read,
  lazy tabs, ignored inputs); dates; the maths.
- JVM tests (`androidUnitTest`) read the repository's contract files directly, like `:core:kanban` reads its golden: every example parses with
  **unknown fields forbidden** (a field the contract has and the models lack fails), the embedded demo is the file, the schema has exactly the
  responses the client models, and the golden vectors of period start, annualisation, on-track and allocation give the same results as in Python.
- Python: `tests/test_view_examples.py` (examples are the models' output and current) and `tests/test_finance_kotlin_fixtures.py` (the Kotlin copy is current).
- **Not done, on purpose**: the screens (step 4), a persistent cache on each platform, the instruction of the agent ERI Finance from the screens, the
  native adapter, the household view. **Not verified**: anything on a device; against the real Wealthfolio (the first real call is the server switch on).
