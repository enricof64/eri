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

- Models and client: `FinanceBudgetModels.kt` (split, assets and liabilities are in the contract schema and checked against it; the envelopes are not) and a repository extension, in new files of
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

- Build notes: `gradle/verification-metadata.xml` gains the checksums of three `.aar` files the Android debug classpath of
  `:core:financeui` and the `:core:finance` unit tests resolve (androidx core 1.2.0, lifecycle-runtime 2.10.0, versionedparcelable 1.1.0),
  checked against dl.google.com; verification stays strict. `FinanceContractFilesTest` now allows the read of `household/split` (and still
  refuses its writes).

## 4. Server slices to build next (ranked)

Hours are for one worker, tests included, flag off by default, contract regenerated. Every new route also needs the proxy
(`brain-assist/assist/finance/view.py`) to learn it: a `PATH_RX` entry and, where the route takes a new query key, an entry in `QUERY_KEYS`;
then the app's `FinanceApi.PATH_RX`. Per slice: S1 `household/envelopes`; S2 `categories/transactions` (keys `category`, `limit`, `offset` exist);
S3 `household/history` (key `period` exists); S4 `assets/history` (key `period`); F1 `forecast` (new keys `horizon`, `assumed_return`);
I1 `insights` (key `limit` exists); A1 `allocation` (new key `as_of`).

| Rank | Slice | Why | Hours |
|---|---|---|---|
| 1 | **S1 Shared envelopes** (§920 + §943): a monthly limit per split bucket, `GET household/envelopes?month`, `PUT household/envelopes/{bucket}`; spent comes from the posted shared expenses | the only budget ERI owns; screens and agent already have the buckets | 10 |
| 2 | **C8-a** derive `finance.transaction` from the ledger (`raw_id`, `normaliser_version`) | stable categories and edits that survive a rebuild; prerequisite of a category drill-down | 12 |
| 3 | **S2 Category drill-down**: `GET categories/transactions?category=&dal&al` across the person's accounts | the Spending screen can open a category | 4 |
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

`PUT /app/view/v1/household/envelopes/{bucket} {"limit": number|null, "rev": int}`. Like every other household-split write (§920) it moves no money and asks for no phone approval: a limit is a proposal that is in force only when every adult agreed, with the same `rev` check.
Authz: only members of the household; a limit is in force only when every adult agreed (same rule and `rev` check as the split rule,
§920); `bucket` must be in the household's bucket list; `limit: null` removes it. Privacy: spent is the sum of the posted shared expenses
only, never a person's transactions; no payer breakdown beyond what `household/split` already shows.

**S2 `GET /app/view/v1/categories/transactions?category=&dal&al&limit&offset`** (the category is a query value, not a path segment: names contain spaces and the proxy path pattern only allows plain tokens): answers `BankAccount`-like `{meta, days[], count}` over the
caller's own accounts only (a joint account the caller holds included, flagged `joint`). Authz: the caller's accounts only; the family scope
never reaches it (the household models have no category field). 404 when the category has no movement in the range.

**S3 `GET /app/view/v1/household/history?period=1M|3M|6M|1Y|ALL`**: `{meta, household_id, points[{date, total, members[{person, total}]}]}` where a
member appears **only on days they were sharing**; a person who stopped sharing leaves no past points for the others to read (their
history is dropped from the answer, not zeroed). Joint accounts count once and only when every holder shares (§917).

**S4 `GET /app/view/v1/assets/history?period`**: `{meta, series[{currency, points[{date, value, estimate_share}]}]}`, my share of co-owned assets only
(§922.3), declared values only unless the person accepted the estimate; one series per currency, never summed.

### 4.2 Contract proposals for the redesign (forecast, insights, finance chat)

The owner wants a premium redesign (overview with net-worth chart and allocation, cash flow and budget, goals and forecasts, insights,
a chat with the person's own finances, a family view). The data layer is what it needs; the screens in this PR are small and independent
(`FinanceTabsHost.kt` lists them, each takes only the `FinanceSession`) so a redesign restyles them one by one. Same common rules as 4.1.

**F1 `GET /app/view/v1/forecast?horizon=3M|6M|12M|5Y`** (new, proxy path `forecast`)

```json
{ "meta": {"currency": "EUR", "capabilities": {"forecast": true}},
  "horizon": "12M", "as_of": "2026-12-22",
  "inputs": {"months_of_history": 11, "avg_income": 2500.0, "avg_expenses": 1700.0, "recurring_yearly": 4200.0,
             "assumed_return": 0.03, "assumed_return_source": "default|person", "inflation": null,
             "goals_included": ["g1"], "excludes": ["bonuses not yet received"]},
  "series": [ {"date": "2027-01-31", "net_p10": 228000.0, "net_p50": 231000.0, "net_p90": 235000.0} ],
  "goals": [ {"goal_id": "g1", "target": 20000.0, "projected_date_p50": "2028-03-31", "on_track": true, "gap_per_month": 0.0} ],
  "warnings": ["Less than 12 months of history: the range is wide."], "basis": {"includes": [], "excludes": [], "source": "computed", "as_of": "2026-12-22"} }
```
Rules: computed on the server from the person's own cash flow and net worth only (never from another adult); with fewer than 3 months
of history the answer is `series: []` with a warning (never a flat line); the assumptions are echoed in `inputs` so the screen can show
and let the person change them (an `assumed_return` override travels as a query parameter, never stored without an approval card);
every figure is an estimate and labelled so; the family scope has no forecast of one person's spending (a household forecast, if wanted,
uses the shared totals only). Dependency: R5/C8-a for depth of history. About 14 hours.

**I1 `GET /app/view/v1/insights?limit=`** (new, proxy path `insights`): a short ranked list of facts the server computed, each with the
figures behind it, so an AI can phrase them but never invent them.

```json
{ "meta": {"capabilities": {"insights": true}}, "insights": [
  {"id": "ins-2026-12-groceries-up", "kind": "category_up|savings_rate_down|subscription_new|envelope_over|goal_slip|stale_asset|duplicate_charge",
   "severity": "info|warn|alert", "period": "2026-12", "title_key": "category_up", "params": {"category": "Groceries", "change_ratio": 0.24, "amount": 612.0},
   "refs": [{"route": "categories", "query": {"dal": "2026-12-01", "al": "2026-12-31"}}], "dismissible": true} ] }
```
Rules: `title_key` plus `params` (the app localises it; no free text from a model in the contract); `refs` point to existing routes so the
app can open the source; computed per person from their own data; a dismissal is a person-scoped write (card-free, like the sharing
switch). About 12 hours. The AI phrasing, if any, happens in the assistant, with these structured facts as the only input.

**H1 finance chat tools** (read only, for the assistant; the app's chat screen is the ordinary ERI Chat bound to the Finance agent preset).
Tools return counts, ranges and the same JSON as the routes above, never raw ledger payloads (§925.1, §936):
`finance_cashflow(months)`, `finance_spending(month, top)`, `finance_networth(period)`, `finance_split_balance()`, `finance_forecast(horizon)`,
`finance_insights(limit)`, `finance_what_if(category, monthly_change)` (calls F1 with the change applied, writes nothing). Rules: the tools run
with the caller's identity; a family question may use only `finance_split_balance` and the household totals; every answer ends with
the `basis` line; a write is still a phone approval card. The prompt size cap of the Finance agent preset applies: seven short tool
descriptions, text kept out of the prompt. About 10 hours.

**G1 goals**: `GET goals` exists (`name, target, current, progress, target_date, achieved, on_track`). Missing for the redesign:
create and edit (approval card, §919) and a per-goal contribution plan, which F1 supplies through `goals[].gap_per_month`. About 6 hours.

**A1 allocation over time**: `GET allocation` is a snapshot. For the overview donut with a trend add `allocation?dimension=&as_of=`
(a past day) so the app can show "then and now". About 4 hours.

Totals: S1 to S4 = 25 h, C8-a 12 h, R5 14 h, and the redesign slices F1 14 + I1 12 + H1 10 + G1 6 + A1 4 = 46 h.

## 5. Navigation and capability gating

`FinanceSection` stays the scope (personal, family). A separate tab list is computed by `visibleTabs(status, scope, demo)`:

- Personal: Overview always; Cashflow and Spending when `bank_feed` is true; Beni when `assets` is true.
- Family: Totals always; Split when `household` is true. Cashflow and Spending are never offered there.
- A tab the server cannot supply is not shown. A server that is off or has nothing linked still shows its reason full screen.

## 6. Tests

JVM: models against the real response shapes, the client against a mock server (path allowlist, `finance.asset_disabled`), view-model
tests (month change, tab gating, a failed read keeps the screen), golden demo fixtures, and the chart scale helpers. The iOS klibs
compile on Linux in CI (`ios-compile-linux.yml`).

## 7. The Budget tab: cash flow and cash forecast (slice R-app 2, 2026-12-24)

The phone slot «Flussi» becomes **Budget** («Budget e cassa», `docs/dev/eri-finance-cashflow.md` 0.1) when the server says the cash-flow layer is on
(`status.capabilities.cashflow`); with it off the tab is the Flows screen exactly as before (label and content). Inside the tab a segmented control holds
**Questo mese**, **Cassa e anno** and **Flussi** (the existing screen, unchanged). Accounts and roles, with the own-transfer review, open from Questo mese.
Android and iOS share all of it (`:core:finance` for the data, `:core:financeui` for the screens).

- **Gating.** `cashflow/status` is read first and only the routes of the parts that are on are asked (`plan`: spendable and allocation; `forecast`; `reserves`:
  reserves, detected costs and occurrences; `roles`: roles and pairing). A 404 on any cash-flow route, or a status that does not answer (an older server), hides the
  block, it is never an error; when nothing answers the person sees plain Flussi. Edit buttons need `status.capabilities.app_writes`.
- **Units are the server's.** `cashflow/spendable` and `cashflow/forecast` are whole cents; reserves, recurring, occurrences, roles and transfers are decimal
  currency units. The routes carry no currency: the screens use the overview's, EUR until it is known. A figure the server cannot give is null and the screen says
  «not available»: no balance gives no headline, no income gives no plan of the month, never a zero.
- **Questo mese.** The hero is «Disponibile fino alla paga» (cash, daily allowance, share of the period elapsed, usual pace); under it «Spendibile nel mese» (the
  income plan) with its locked lines (fixed, household, reserves, goals, debts); the allocation reads the envelopes' `spendable` block (the same pool, never
  recomputed) and is read only; regularity counts come from the recurring queue and the occurrence states.
- **Cassa e anno.** The projected cash of the personal pool for 30, 60 or 90 days. The chart is drawn without relying on colour: the median is a thick solid line,
  the 10 to 90 range a filled band with dashed edges, the lowest day a ring with a dotted drop line, zero a dashed line. With `bands: false` only the line is drawn
  and the screen says so. A button shows the same figures as a table (about a dozen days: first, lowest, last), the chart has a content description with the
  facts, and the warning is said in words from `warning.level` (the server's English sentence is not shown). The buffer is not in the answer, so no buffer line is drawn.
- **Edits.** Every edit is two steps and never optimistic: `plan/prepare` (the server validates and previews, nothing is written), a dialog with the server's
  preview, then `plan/write` carrying the revision of the prepare; then everything is read again. 409 prepares the same edit again and says the data changed; 403
  says this person approves plan changes from the chat; 404 says it is not available. Screens offer: mark paid, skip, confirm or refuse a suggested match, undo
  (occurrences); accept, ignore and set a reserve (detected costs); clear a reserve and earmark it on a savings account (reserves); confirm or change a role;
  confirm or undo an own-transfer pair; change or remove a goal's standing contribution and add or close a debt (from the goals and debts card of Questo mese,
  which lists `lines.G` and `lines.D` of the spendable). The goals read of the contract carries no id, so a goal that has no contribution yet cannot be picked from
  the app. The write sends the client's own arguments and the prepare's revision, never the server's cleaned-up arguments (a new debt comes back with `id: ""`, which
  its own validator refuses).
- **Proxy status codes.** `_raise` in `brain-assist/assist/finance/view.py` has no case for the service's 409 and 403 on a plan write: a stale write reaches the app as
  502 `finance.provider_error` with «the data changed since the request», and a person who approves plan changes from the chat as 409 `finance.no_bank_accounts`. The
  client reads both from the status and the detail (and also understands `finance.stale` and a plain 403). Mapping them to their own codes in the proxy is a follow-up.
- **Not built here.** The year view and the trend alert (CF7, no route yet), activity accounts, income model and tax (CF14 and later).
- **CF8 and CF9 on the phone.** The Month screen reads `cashflow/allocation` (only with the envelopes on) and `cashflow/report?months=` (6, 12 or 24). The **Allocation card** replaces the read-only one while its read answers (the old card stays as the fallback on 404): the live remainder, the banner only when the targets exceed the pool (its words are built from the numbers, never the server's sentence), the plan of the proportional reduction listed before the tap, a dialog with one field per flexible envelope and the suggested split (it only fills the fields). Both ways go through the usual two steps, `allocation_set {targets:[{id,target_cents}]}` and `allocation_reduce {}` (no month: only the current one has a pool), and the confirmation shows the server's preview. The **report card** lists the months newest first (in, bills, spending, kept, share of income to recurring bills), the best month, partial months labelled and never best, the set-aside as a line of its own for the current month, and where the money went; every row is text. No client flag: a 404 hides the card, and the layer's flags are off by default on the server.
