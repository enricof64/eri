# ERI Finance app: Budget and cash-flow screens (slice R-app 1)

Status: audit plus first implementation (2026-12-22). All figures in this page, in the demo and in the tests are invented.
This page extends `docs/dev/eri-finance-app.md` (roadmap row R-app 1) and uses the phase names of
`docs/dev/eri-finance-plan.md` (R4, R5, R7, C8-a, P1, ...) and of the specs (§900, §917, §920, §922, §943). It adds no second numbering.
Server code is cited as "the finance service" with its module name; external services are never named.

## 1. What the owner decided (do not re-ask)

- ERI keeps **only shared envelopes** and the **split between people** (50/50, then proportional to income, then by category; §920).
  Personal budgets stay with the provider in wrapper mode and with the native plan (§943) in native mode; one screen shows either.
- The family view works like a wealth aggregator: **totals and joint accounts only**. Another adult's accounts, movements, categories
  and merchants have no field in any model, so no screen can draw them (§917).
- Wrapper and native modes coexist, chosen per person; the raw ledger is the provider-neutral source underneath (§924, §925).

## 2. Audit: screen by screen

"Exists" means a route answers today behind the brain-assist proxy `/v1/finance/view/*` (its allowlist `PATH_RX`) and the app
can read it. "Flag" means the route is behind a server switch and a capability key in `status.capabilities`.

| Screen | Server route | Exists | Shape (v1, amounts in `meta.currency`, ratios not percentages) | Missing |
|---|---|---|---|---|
| Cashflow by month: income vs expenses, savings rate | `GET cashflow?dal&al` | yes, needs the bank feed (`bank_feed` capability) | `months[]` of `{month, income, expenses, net, invested, savings_ratio?, count}`, `average_income/expenses`, `basis` | history is only as deep as the bank feed returns (about 6 to 24 months); a longer chart needs R5/P1 history. No per-account split of a month |
| Spending by category: top categories and trend | `GET categories?dal&al` | yes, same capability | `categories[]` of `{category, amount, ratio, previous, change_ratio?, trend[6]}`, `total`, `previous_total` | the person's own categories, merchant drill-down across accounts (no cross-account transaction list by category); stable category ids and edits that survive a rebuild need C8-a |
| Budget of the month (money in/out, recurring, savings) | `GET budget?month` | yes | `{month, money_in, money_out, recurring, savings, savings_ratio?, categories[], envelopes[] (free-form)}` | `envelopes` is empty until a provider or the native plan fills it |
| Personal envelopes (limits, pace, projection) | `GET envelopes?month` (plan, §943) | yes, **flag**: `envelopes` capability, per-person switch | `{month, envelopes[{id,name,kind fixed/flexible/system,target,carried_in,spent,available,pace,projected,rollover,category_ids,remaining_ratio}], suggested[], basis[]}` | not in the contract schema file (additive, flag-gated), no demo example upstream |
| Shared envelopes (a monthly limit per shared bucket) | none | **no** | the nearest thing is the split's open `expenses[]` grouped by `bucket` | the shared limit itself: see slice S1 |
| Who owes whom (split) | `GET household/split` (§920) | yes, needs a household | `{rule{kind,cadence,buckets,shares,agreed,waiting_for,rev}, weights[{person,percent}], expenses[{id,paid_by,day,amount,bucket,note,mine}], balance{computed,reason,due,period_start,period_end,open,members[{person,is_me,income_declared,paid,owed?,net?}],transfers[{from_person,to_person,amount}]}, settlements[]}` | writes (post an expense, agree to a rule, settle up) exist in the proxy as approved writes, the app does not call them yet (R-app 7) |
| Net worth over time (chart) | `GET net-worth?period`, also inside `overview` | yes | `history[{date, net, assets, liabilities, portfolio?, net_contribution?}]`, `change_abs/ratio`, three totals with their basis | household history (the family view has only today's totals); a daily series for long periods |
| Holdings / Beni summary | `GET assets`, `GET liabilities`, `GET assets/household` (§922) | yes, **flag**: `assets` and `liabilities` capabilities | `assets[{id,name,category,currency,value?,value_as_of?,value_kind declared/estimate,stale,owners[],my_share_percent?,debt?,equity?,ltv?}]`, `totals[{currency,value,count}]` one per currency, never summed | an aggregated value-over-time series for Beni (S4); the app also reads `assets/household` later (R-app 6) |
| Holdings of an investment account | `GET accounts/{id}/investment` | yes (already in R-app 0) | positions, returns, movements | none for this slice |

## 3. What the app builds now (read-only)

Personal scope tabs: **Overview** (net worth, history chart, accounts), **Cashflow** (income vs expenses chart, savings rate, budget of
the month, personal envelopes when the capability is on), **Spending** (top categories with share, change and trend), **Beni** (only when
the server says `assets`). Family scope tabs: **Totals** and **Split** (only totals and the split; the Cashflow and Spending tabs do not
exist in the family scope).

- Models and client: `FinanceBudgetModels.kt` (split, assets, liabilities, envelopes) and a repository extension, in new files of
  `:core:finance`. The path list of `FinanceApi` gains `household/split`, `assets`, `liabilities`, `envelopes` and the proxy code
  `finance.asset_disabled` maps to "not active", not to an error.
- Cache: every read goes through `FinanceRepository.load`, so it is cached per owner and path in whatever `FinanceCache` the app injects.
  No table was added; whatever the encrypted cache of R-app 2 ships covers these keys. TODO(R-app 2): nothing to migrate here.
- Charts: drawn with Compose `Canvas` (bars, line, sparkline), no chart dependency, so the dependency verification and the third-party
  notices are unchanged. Every chart has a text summary for screen readers and a table-like list under it.
- Not available is not zero: a missing `savings_ratio`, a split member with no `owed`/`net` (an income is missing) and a capability that is
  off are written as "not available", or the block is hidden.
- Demo: invented data for every screen (cash flow, categories, split with a settled and an open balance, assets). The demo ignores the
  query, so moving to another month shows the same month; the demo banner says so.
- Duplication note: the older Finance section of ERI Brain has its own Canvas charts (`SankeyChart.kt`, `BudgetScreen.kt`). They are
  copied in spirit, not depended upon, and join follow-up 1 of `eri-finance-app.md` (share them from `:core:financeui`).

## 4. Server slices to build next (ranked)

Hours are for one worker, tests included, flag off by default, contract regenerated.

| Rank | Slice | Why | Hours |
|---|---|---|---|
| 1 | **S1 Shared envelopes** (§920 + §943): a monthly limit per split bucket, `GET household/envelopes?month`, `PUT household/envelopes/{bucket}`; spent comes from the posted shared expenses | the only budget ERI owns; screens and agent already have the buckets | 10 |
| 2 | **C8-a** derive `finance.transaction` from the ledger (`raw_id`, `normaliser_version`) | stable categories and edits that survive a rebuild; prerequisite of a category drill-down | 12 |
| 3 | **S2 Category drill-down**: `GET categories/{category}/transactions?dal&al` across the person's accounts | the Spending screen can open a category | 4 |
| 4 | **R5** ledger history from a legacy table and parity | cash flow and trend older than the bank feed's window | 14 |
| 5 | **S3 Household history**: `GET household/history?period` (totals per member who shares, per day) | a family net-worth chart | 6 |
| 6 | **S4 Beni history**: `GET assets/history?period` (sum of dated valuations, one series per currency) | Beni over time | 5 |
| 7 | **P1** second provider hardening | richer history, fewer gaps shown as health lines | per plan |
| 8 | **R7** owner export | not needed by these screens | per plan |

### 4.1 Contract proposals

Common rules: person-token only, the caller is the signed identity and never a parameter, another person's data answers 404 (not 403),
`extra=forbid` on bodies, amounts in `meta.currency`, ratios not percentages, `meta.capabilities` names the feature, every answer has `meta`
and `basis`, a missing figure is `null` with a warning, never 0, and mixed currencies are never summed.

**S1 `GET /app/view/v1/household/envelopes?month=YYYY-MM`** (proxy: `household/envelopes`, query key `month` already allowed)

```json
{ "meta": {"provider": "eri-household-envelopes", "currency": "EUR", "capabilities": {"household_envelopes": true}},
  "household_id": "h-demo", "month": "2026-12",
  "envelopes": [ {"bucket": "groceries", "limit": 600.0, "spent": 412.5, "available": 187.5, "pace": -0.08,
                   "projected": 590.0, "agreed": true, "waiting_for": [], "rev": 3} ],
  "unbudgeted": {"spent": 64.0, "buckets": ["leisure"]},
  "basis": {"includes": ["expenses a payer chose to share"], "excludes": ["anyone's own accounts, categories and merchants"], "source": "household split", "as_of": "2026-12-22"} }
```

`PUT /app/view/v1/household/envelopes/{bucket} {"limit": number|null, "rev": int}` (approval card like every finance write, §919).
Authz: only members of the household; a limit is in force only when every adult agreed (same rule and `rev` check as the split rule,
§920); `bucket` must be in the household's bucket list; `limit: null` removes it. Privacy: spent is the sum of the posted shared expenses
only, never a person's transactions; no payer breakdown beyond what `household/split` already shows.

**S2 `GET /app/view/v1/categories/{category}/transactions?dal&al&limit&offset`**: answers `BankAccount`-like `{meta, days[], count}` over the
caller's own accounts only (a joint account the caller holds included, flagged `joint`). Authz: the caller's accounts only; the family scope
never reaches it (the household models have no category field). 404 when the category has no movement in the range.

**S3 `GET /app/view/v1/household/history?period=1M|3M|6M|1Y|ALL`**: `{meta, household_id, points[{date, total, members[{person, total}]}]}` where a
member appears **only on days they were sharing**; a person who stopped sharing leaves no past points for the others to read (their
history is dropped from the answer, not zeroed). Joint accounts count once and only when every holder shares (§917).

**S4 `GET /app/view/v1/assets/history?period`**: `{meta, series[{currency, points[{date, value, estimate_share}]}]}`, my share of co-owned assets only
(§922.3), declared values only unless the person accepted the estimate; one series per currency, never summed.

## 5. Navigation and capability gating

`FinanceSection` stays the scope (personal, family). A separate tab list is computed by `visibleTabs(status, scope, demo)`:

- Personal: Overview always; Cashflow and Spending when `bank_feed` is true; Beni when `assets` is true.
- Family: Totals always; Split when `household` is true. Cashflow and Spending are never offered there.
- A tab the server cannot supply is not shown. A server that is off or has nothing linked still shows its reason full screen.

## 6. Tests

JVM: models against the real response shapes, the client against a mock server (path allowlist, `finance.asset_disabled`), view-model
tests (month change, tab gating, a failed read keeps the screen), golden demo fixtures, and the chart scale helpers. The iOS klibs
compile on Linux in CI (`ios-compile-linux.yml`).
