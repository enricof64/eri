# ERI Finance: smart personal cash flow (design, 2026-12-23)

Status: **design only**. No code, no schema file, no contract file, no golden vector, no flag and no deployment is touched by this document. Slices are named `CF0` to `CF13` (the
other lettered series of the plan are taken). Every figure and name below is invented (`alice`, `bob`, round amounts). External services are described by role, never by name, and paths
are given as `integrations/*/server/finance_agent/` (the folder carries a provider name; see the open question in `eri-finance-plan.md`).

**Where it lives (owner direction of 2026-12-23).** The cash-flow layer is part of the **Budget / personal-spending zone** of ERI Finance (the «Flussi e budget» section on the web, the Budget tab on the phone), as sub-views of Budget, **not** a new top-level area (0.1). Priorities, in the owner's order: (a) *spendable*, (b) cash-flow preview, (c) reserves for annual and irregular costs, (d) regularity of recurring costs, (e) year view of big expenses, (f) trend alerts, (g) distributing the spendable across envelopes; goal and debt what-ifs are a small low-priority appendix. Quick add is **dropped**; wallets and envelope moves are only reviewed (13).

It extends, and does not redefine, SPEC §943 (budget, transfers, subscriptions, «can I afford it?»), §920 (household split), `eri-finance-engine.md` (`eri.finance.engine/1`),
`eri-finance-match.md` (`eri.finance.match/v1`), `eri-finance-shared-ownership.md` and the Beni/Passività records of §922. Where this document says «as §943.x», the rule is reused unchanged.

## 0. The goal in one paragraph

Answer, for one person, with the basis shown: **how much can I spend today without breaking anything that is coming**, **what is coming** (including the costs that come once a year or
irregularly), **what should I be setting aside for them**, **what will my money look like in 30, 60 and 90 days and where is the lowest day**, and **did what I expected to pay
actually get paid**. All of it is arithmetic over the person's own transactions; nothing leaves the household; every forecast is an estimate and says so.

### 0.1 Placement in the product: one zone, two tabs

The cash-flow layer is **part of the existing Budget zone** (web: the «Flussi e budget» section; phone: the Budget tab of the five-slot bar Today, Accounts, Budget, Plans, Analysis). It is **not** a new top-level area: a separate zone would cost a tab-bar slot, and budget and cash flow read the same recurring items, reserves and envelopes. The zone is called **Budget and cash** («Budget e cassa») and has two tabs plus the view that already exists:

| Tab / view | Question it answers | Sub-views | Priority |
|---|---|---|---|
| **This month** («Questo mese») | *How do I split this month?* | **Spendable this month** («Spendibile nel mese», with the *available until payday* beside it and why they differ); **Allocation** («Ripartizione»): the distribution across envelopes (12); **Regularity** («Regolarità»): what is regular, drifting, late, missing (5.8, 8) | a, g, d |
| **Cash and year** («Cassa e anno») | *Will I have the cash when the big expense arrives?* | **Projected cash** («Cassa prevista»): 30/60/90 days with bands, lowest day, coming-up list (9); **Reserves** («Riserve») (6); **Year** («Anno») with the trend alerts (9.4, 9.5) | b, c, e, f |
| **Flows** («Flussi», existing) | *Where did the money go?* (backward-looking) | the current flow, categories and Sankey views, unchanged | - |

Rules that keep it one coherent zone:

- **Two figures, two names, each computed once.** **«Spendibile nel mese»** (spendable this month, 3.8, income-based) is the pool the Allocation spends from; **«Disponibile fino alla paga»** (available until payday, 3.2, cash-based) carries the daily allowance. Both come from `cashflow_spendable` on the cash-flow side and are never recomputed elsewhere. This month **consumes** the first: the Allocation spends from it and shows reserves, goals and debts as **locked lines** (never as free money, never an envelope to take from). No two screens show different numbers under the same name; a test asserts the Allocation's pool equals `spendable_month`.
- **Naming.** The forward-looking part is called *Spendable*, *Projected cash* and *Year*; «Flows» keeps its backward-looking meaning, and «Previsione/Previsioni» stays reserved for the portfolio forecast under Plans. The sub-view «Ripartizione» is not called «Piano», which is the tab-bar item «Piani».
- **Finance home** (Today) shows only the **available until payday** figure and the next alert (one line each), linking into the zone.
- **One editor for the month's amounts.** The Allocation is the only place to set a month's envelope targets. The existing management screen «Budget e buste» keeps the envelope **definitions** (categories, rollover, protect, and wallets if they are ever built) and shows this month's amounts read-only with a link to the Allocation.
- **Phone.** Each tab is **one scroll of sections** (no nested tabs at 390 px): *This month* = available card, Allocation, Regularity summary; *Cash and year* = projected cash, reserves, year strip and alert. The web lays the same sections out as a grid. The zone's screen title is «Budget e cassa». In the mobile mockup's bar (Today, Accounts, orb, Flows, Plans) the slot «Flussi» is relabelled **«Budget»**, because «Flussi» now names the backward-looking view inside the zone; the slot and icon stay, so the zone **adds no tab-bar slot**. The web section «Flussi e budget» is renamed «Budget e cassa»; nothing is removed.
- **Decided by the owner (2026-12-23): budget and cash flow stay together in this one zone; the projected cash is not a separate entry point.**

The goal and debt what-ifs (Appendix A) stay where goals already live (Plans) and are reached from a card in the available-until-payday view. The monthly report with «best month» is a view of the existing monthly analysis (17).

## 1. What exists and what this adds

| Need | Already in the repository | This document adds |
|---|---|---|
| A «free to spend until the next income» number | `plan/afford.py`: `safe_to_spend = L + I − B − R − E − V − C`, `horizon()` = next expected income, else month end, minimum 7 days (§943.9) | goals `G`, debt minimums `D`, reserve set-aside `S`; the daily allowance; the pay-period model; the no-double-count rule (3.4) |
| Recurring and subscriptions | `plan/subscriptions.py` and the match crate's `subscriptions` op: weekly to annual, annual needs ≥2 hits at the **same** amount (§943.8.2) | an annual and irregular detector that tolerates a drifting amount and 24-36 months of history (5) |
| Sinking fund | `rollover='cap'` envelope (§943.7) is described as one, but nothing computes a set-aside | the reserve: an envelope of a new `kind`, its monthly set-aside, funding and nudges (6) |
| Upcoming bills | `recurring_item.next_due` | the occurrence calendar with amount ranges and uncertainty (7) |
| Paid versus expected | late/missed/price-change events (§943.8.3) on streams | per-occurrence reconciliation, mark-as-paid overlay, changed-amount alert (8) |
| Forecast | engine ops for portfolio (`forecast`, `projection`, `whatif`, `fire`) | a **cash** forecast with bands, lowest day and warning (9) |
| Goals and debts (Appendix A, low priority) | `finance.goal` (model only); `finance.liability_terms` (§922) holds terms | goal contributions and debt minimums feed `G` and `D`; what-ifs in the appendix |
| Budgets | envelopes and limits (§943.7) | distributing the spendable month (12), a review of wallets and moves (13), the monthly report (17) |
| Year ahead, early warning | nothing | year view and reserve-coverage trend alerts (9.4, 9.5) |
| Regularity | price-change and late events per stream (§943.8.3) | a regularity class per recurring item (5.8) |

## 2. Principles (additions to §943.2, which all still hold)

1. **Facts are never rewritten.** Everything here is derived or an overlay row pointing at transactions. Dropping the cash-flow tables restores today's numbers (tested, 19).
2. **One filter.** Every aggregate takes its transactions through `plan/filters.exclude_transfers`. The forecast, the calendar and the report never filter on their own.
3. **Person scope first.** All numbers are computed for one person from that person's visible accounts and attributed shares (15). Nothing is summed across people except through
   the posted common expenses of §920.
4. **Estimates are labelled.** Every engine answer about the future carries `"estimate": true`, the assumptions and an as-of date. A figure from a stale feed (older than
   `FINANCE_PLAN_STALE_DAYS`) is shown with that date before the number.
5. **Deterministic and seeded.** Same request, same bytes. Randomness only from the engine's per-path streams `(seed, path)` (`rng.rs`); the seed is stored with a cached result.
6. **Candidates never move money-facing numbers.** A detected stream in the «maybe» tier, an unconfirmed annual candidate and an unconfirmed income schedule are **listed but not
   subtracted**, exactly like «maybe» subscriptions in §943.9. The person confirms; then they count.
7. **ERI never moves money.** A reserve is an earmark in ERI's books. Funding it in a real account is the person's act (6.4).
8. **Writes.** On screen the person's own tap writes directly (budget and reserve settings, a mark-as-paid, the month plan). The agent only proposes a card (§943.11,
   §919). Auto-links of the engine under the person's opt-in stay derived and undoable.
9. **Off by default, per person** (14.1).

## 3. Definitions

All money is **integer cents** in the person's base currency (other currencies converted at the day rate and flagged, as §943.9). `today` is the server's day.

### 3.1 Pay period

A **pay period** is the span from the last primary income to the next expected primary income. The detection is in 4. Fields: `start`, `end` (the next expected payday, or the fallback of
4.4), `days_total`, `days_elapsed`, `days_left` (inclusive of today, at least 1), `confidence`, `basis` (`schedule` | `manual` | `fallback`).

### 3.2 Available until the next payday («Disponibile fino alla paga»)

`safe_to_spend = L − R − E − S − G − D − C − P`, with the §943.9 terms unchanged except that **the buffer is not in the headline**:

- `L` liquidity: balances of the accounts of the **personal pool** (roles `income` and `spending`, plus any `other` account the person marks spendable, 3.9) at their last booked day. The household account, the side-activity accounts and the savings accounts are **not** in `L`. `C` pending card lump (§943.5.5). `B` buffer (§943.9): **not subtracted** from the spendable (it would push most people to zero just before payday); it is **not shown in the headline card**; it is the reference line of the cash forecast, of the lowest-day warning (3.5) and of the trend alerts (9.5). §943.9's «can I afford X?» still subtracts it, as it does today.
- `R` recurring items **due inside the period that are paid from the personal pool** (the pool that actually pays them, 3.9), plus the person's **household contribution** due inside the period (a recurring own transfer to the household account, or the person's share of the open common expenses, 3.9) (confirmed and active, not yet matched to a booked transaction; amount = the **expected** amount; «maybe» listed, not subtracted).
- `E` protected or fixed envelopes' unspent part, excluding what an item in `R` already covers (§943.9).
- `S` **earmarked so far** (6.3): the cumulative amount that, by the end of the period, should already be set aside so every reserve is on its schedule, minus what is already funded. It is a **stock**, not a flow. The flow, **set-aside this payday**, is what the person has to put aside this period (the difference from the previous period's stock) and is shown beside it; the monthly view (3.8) uses the flow.
- `G` goal contributions due inside the period (per `goal.contribution_cents` and the contribution dates of the goal, Appendix A.1; the columns exist from CF5). `D` debt minimums due inside the period (from linked recurring items or the
  liability terms of §922, Appendix A.2; the source of the minimums exists from CF5), excluding any already in `R`.
- `P` manual-paid bills not yet booked (8.4).
- `V` (expected variable spend) is **not** subtracted: the number is the money that is free for the variable spend. §943.9's «can I afford X?» is this number minus `V` minus `X`; the
  two are consistent by construction, and a test asserts `afford(X=0, include_variable=false, buffer=0, G=D=S=0) == safe_to_spend`.

`safe_to_spend` can be negative; it is then shown as a shortfall with the terms that cause it, never clamped to zero in the figure (the daily allowance is clamped).

Shown with it: **`period_used_pct`** (`days_elapsed / days_total`) and **`spend_used_pct`** (variable spend since the period start divided by itself plus the safe amount at the start; it needs
the opening value stored in the cache row, 14.2), and a one-line **pace check**: the usual daily variable spend (the mean of the daily totals of the last three full months, with days above the 95th percentile of the non-zero days capped at it; definition in 9.1) times `days_left`, compared with the safe
amount («at your usual pace you would end the period with X left / Y short»).

### 3.3 Daily allowance

`daily_allowance = max(0, safe_to_spend) / days_left` (floor division to the cent; the remainder is shown on the last day). It is a **budget for variable spending**, so it must not
also subtract `V`. If `days_left` is 1 it equals the safe amount.

### 3.4 No double count (the rule)

Every committed amount is counted once. For an item `i` with expected amount `A_i` and funded earmark `F_i` (cents the person earmarked for it **in a reserve-role account**, 6.4):

- **due inside the period**: it counts in `R` as `max(0, A_i − F_i)`; the accrued earmark is released (reserve cash is outside `L`, so it is not added to `L` either);
- **not due inside the period** and a reserve exists: it counts in `S` as `max(0, accrued_target_i − F_i)`, where `accrued_target_i` is the amount the schedule of 6.2 says should be earmarked by the
  period end;
- an envelope backed by a recurring item counts once (§943.9);
- a goal contribution that is also a recurring item (a standing order to a savings account) counts once, in `G`, not in `R`;
- an item with an **accepted reserve** contributes to the **month** view only its monthly set-aside, never also its full amount in its due month (3.8); in the cash view it counts in `R` (full, minus funded) once it falls inside the period, and in `S` before that;
- a **manual-paid** bill counts in `P` until the booked transaction is matched, then it leaves `P` (8.4).

### 3.5 Lowest day

From the cash forecast (9): the **minimum projected balance** of the spendable accounts over `min(period end, 90 days)`, with its **date**, and the same over the full horizon.
Reported as `{date, p50_cents, p10_cents}`. Warnings (words and colour, never colour alone):

- `p10 < buffer` on any day: «your lowest day may dip below your buffer on <date>»; `p50 < buffer`: stronger wording; `p50 < 0`: «may go below zero on <date>».
- It is a statement about the forecast, with its assumptions listed. It does not say what to do.

### 3.6 Reserve (sinking fund)

An earmark, accrued month by month toward an expected costly date, so the cost never arrives as a shock. Defined in 6.

### 3.7 Occurrence

One expected instance of a recurring item on a date window with an amount range: `{item, due_date, window_from, window_to, low, expected, high, state}` (7).

### 3.8 Spendable this month («Spendibile nel mese»)

The planning view of the same idea, for a calendar month (or the pay-period-aligned month): 
`spendable_month = income_expected + activity_sweep − fixed_recurring − household_contribution − reserve_set_aside − goals − debt_minimums`, with `household_contribution` the person's share of 3.9 (a locked line) and `activity_sweep` the optional «from the activity» line of 23.5 (zero unless enabled), where `income_expected` is the confirmed income schedules' expected amounts landing in the month (the person's attributed share), `fixed_recurring` is every confirmed recurring item due in the month **that has no accepted reserve** (already paid or not: it is a plan), `reserve_set_aside` is the sum of the monthly equivalents of 6.2 for accepted reserves (an item with a reserve is therefore counted **only** through its set-aside, in every month including its due month), and goals and debts are as in 3.2. It is a **plan**, income-based, computed by the same function as 3.2 and consumed (not recomputed) by the Allocation, and does not look at today's balance. The screen shows both numbers and **why they differ** («until payday» is cash-based: it also reflects what you already spent this month and today's balance). The month figure is what the distribution of 12 spends from; the until-payday figure is what the daily allowance uses.
Per-month rows (the **monthly analysis of fixed and recurring costs**): income, each fixed group (subscriptions, utilities, insurance, loans), reserves, goals, debts, **spendable**, and the actual variable spend so far, with the last 6 months for trend.

### 3.9 Account roles and cash pools

A person often has several current accounts with **different jobs**. The maths must follow the job, not the account list. Roles are **generic and configurable** per person and per account (a joint account has its own roles per holder); country-specific tax logic is not part of the public core (23).

| Role | Typical job | Counts in personal `L`? | Notes |
|---|---|---|---|
| `income` | salary and credits arrive here | yes | defines the pay period (4); standing transfers out to the other accounts are known scheduled own transfers |
| `spending` | day-to-day spending, the card's settlement account | yes | its balance is the cash that matters for the daily allowance (3.3) |
| `shared_household` | joint account for shared household costs | **no** | only the person's **share** reaches the personal numbers (below) |
| `side_activity` | a side activity with its own books (a let property, for example) | **no**, never by default | own sub-ledger, own view, optional explicit sweep (23) |
| `savings` | savings and reserves | no | = `liquidity_role` `reserve` (§943.4); reserves may link to it (6.4) |
| `other` | anything else | per person's choice | default excluded |

`account_role` is an **overlay** (14.2): it never changes a transaction or `finance.account`. The existing `liquidity_role` is **resolved at read time**: when `FINANCE_PLAN_CASHFLOW_ROLES` is on and the person has an `account_role`, the role decides (`income`, `spending` → `spendable`; `shared_household` → only the person's share; `savings` → `reserve`; `side_activity`, `other` → `excluded`); otherwise the stored `liquidity_role` of §943.4 decides. **The derived value is never written back into `finance.account`**, so rolling the roles back restores today's numbers exactly.

**Cash pools.** Roles group accounts into **pools**: `personal` (income + spending), `household` (the shared account), one `activity` pool per activity, `savings`. A pool is the unit of cash on which a bill is **checked**; **the pools are the role groups, and the personal pool is merged (income + spending) by default**. A per-account split of the personal pool is an option (`split_personal`), meaningful only when standing transfers feed the spending account. Every recurring item and every reserve has a **paying pool**, taken from the account that paid its previous occurrences (the person can change it). Consequently:

- **Spendable (3.2, 3.8)** is computed on the personal pool: the income account's credits define the period; the spending account's balance is the cash of the daily allowance. **Transfers inside a pool** (income ↔ spending) are neither income nor spend (reuse `transfer_link`, §943.5). **A transfer that crosses a pool boundary is excluded from category spend and income but is a pool flow**, never dropped: personal → household is the **household contribution** (an outflow of the personal pool, a locked line of the month plan); activity → personal is the **«from the activity» inflow** (counted once landed); personal → savings is `G` or the funding of a reserve (`F`). A standing transfer is a learned `transfer_rule` sweep and a known scheduled flow in the forecast. `exclude_transfers` therefore classifies each link as *internal* or *pool flow*, and the aggregates read both.
- **Household.** The household account's own bills are paid from the household pool, funded by the holders' contributions. What hits **personal** spendable is the person's **share**: (a) the person's recurring contribution transfer to the household account, if one exists; else (b) the person's **attributed share of the household pool's own outflows** (`account_attribution`, DESIGN-NOTES 8b, a **dependency**: until it ships the equal split of §920 applies and the screen says «assumed 50%»). Never both (counted once). Costs of the household paid from a **personal** account are a different thing: they are posted common expenses (§920) and settle between the people; they are not the household pool's outflows. The other adult's categories are never visible (D4).
- **Side activity** is **not** mixed into personal spendable by default (23.4).
- **Reserves, forecast, lowest day and trend alerts are per pool.** A reserve for the car insurance is evaluated against the pool that will pay it («you will not have cash when the insurance arrives» is checked on the spending side with the scheduled top-ups from the income account, not on the household or rental account). With the default merged personal pool this is simply the personal pool; with `split_personal` on, an item paid from the spending account is evaluated on that account plus the scheduled inflows from the income account, and where the top-ups are manual the engine falls back to the merged pool with a note.
- **Reports** (17) are produced per role: personal (in, bills, spending, kept), household (contributions against costs, the person's share), activity (income, costs, net, tax reserve).

**Detection suggestions and setup.** A setup flow («Conti e ruoli») proposes a role per account with the reason and a confidence; **nothing is applied until the person confirms**. Signals, all local and generic: regular salary-like credits (recurring inflow stream of 4.1) → `income`; a card's settlement account or the account with most small debits → `spending`; more than one holder, or regular transfers in from several holders → `shared_household`; a recurring inflow of a stable amount from a counterpart that is not an employer together with annual property-type costs, **or the person's own flag** → `side_activity`; a savings account kind → `savings`. A role can be changed at any time; changing it recomputes derived values and never rewrites facts. An account may carry **several roles** (24.5, decided 2026-12-23); a transaction that belongs to an activity is still **assigned to the activity** by rule, so the activity books stay clean even on a shared-purpose account.



### 4.1 Income streams

Recurring **inflows** are detected by the same detector as outflows (`direction=in`, §943.8.2), after `exclude_transfers`. An inflow stream is an **income** candidate when it is not
a refund (opposite sign of a spend from the same payee within 30 days), not a transfer between the person's accounts, and recurs with a cadence. Attributed share applies for
a joint account (15).

### 4.2 Schedule rules

For each income stream the detector fits the first rule that explains ≥80% of the last up to 12 occurrences, within the stated tolerance:

| Rule | Example | Tolerance |
|---|---|---|
| `day_of_month` (with month-end clamping) | the 27th | ±1 business day |
| `last_business_day` | last working day | exact |
| `nth_weekday` | second Friday | exact |
| `every_n_weeks` (7, 14, 28) | every 14 days | ±1 day |
| `shifted` | the 25th, or the previous business day when weekend or listed holiday (`FINANCE_HOLIDAYS`) | exact after shift |
| `irregular` | self-employed, variable dates | the observed spread: window = [p10, p90] of the gaps |

The result has `confidence` (share explained, count factor, amount stability, as §943.8.2) and a **window** `±jitter_days`. A late payment is not a new rule: it is a late occurrence (8).

### 4.3 Multiple incomes

- One stream is the **primary**: the one with the largest typical amount times confidence, or the one the person picks (`plan_setting.payday_item_id`). It defines the period boundary.
- The others are **secondary**: they enter the forecast (9) and the report as scheduled inflows with their own window and probability, and **do not** move the period boundary and are
  **not** added to `safe_to_spend` (§943.9: expected income is not counted until it lands).
- A household with two incomes: each person's period is their own; a joint-account income is attributed by share (15).
- `plan_setting.period_mode`: `auto` (default), `manual_day` (the person states a day of month), `calendar_month`. A manual choice always wins.

### 4.4 Fallback

No stream above the confidence threshold (0.6), or the primary is `irregular`: the period ends at `min(next window end, today + 31 days)`, `basis = fallback`, and the screen says
«no regular payday found, using <date>». If the expected payday is **late** (today past the window end), the period is extended day by day up to 14 days with a «payday not seen yet» notice;
after that it falls back as above. The next income landing closes the period; the new one starts that day (the booking day).

## 5. Recurring costs: the annual and irregular detector

### 5.1 Why a new tier

§943.8.2 needs ≥2 occurrences with the **same** amount for semiannual and annual. A yearly premium drifts, and 24-36 months of history give only two or three hits. The detector
**extends** `plan/subscriptions.detect` and the match crate's `subscriptions` op (additive parameters, one detector, no fork). Monthly to quarterly behave exactly as today.

### 5.2 Input

The person's transactions of the last 36 months (24 minimum for a candidate), after `exclude_transfers`, with the merchant key of §943.8.1, grouped by `(key, account)`, amounts clustered
(8% band) as today, one charge per day. A history shorter than 13 months produces no annual candidate except one the person defines.

### 5.3 Annual and semiannual with drift and seasonality

A cluster is an **annual** candidate when at least two occurrences satisfy:

1. **Calendar anchor**: the same calendar month ±1 and day-of-month ±10, in consecutive years (a renewal that moves a few weeks counts); or the gap is 365±21 days.
2. **Amount band**: each amount within ±35% of the previous one (a trend is allowed; the detector fits `drift_bp` = the median year-on-year change, clipped to [−5%, +10%]).
3. **Not explained by another class**: not a monthly stream with a missing month, not a one-off (6.5 below).

`confidence = 0.30·anchor + 0.25·amount_band + 0.20·merchant_kind + 0.15·count + 0.10·descriptor_stability`, where `anchor` is 1 for the same month and ±3 days, falling to 0.4 at the edge
of the tolerance; `merchant_kind` is 1 for a known kind that is annual by nature (insurance, vehicle tax, a membership, a licence, a property or local tax; from the person's own
profile, §943.8.4, never a built-in merchant list), 0.5 for a known profile of another kind, 0 unknown; `count` is 0.5 for two occurrences, 0.85 for three, 1 for four or more.
Semiannual and quarterly with a calendar anchor (the same two months every year) use the same formula and the 182/91-day classes.

### 5.4 Expected amount and range

`expected = last_amount · (1 + drift_bp/10000)` rounded to the cent; `low = min(last two amounts) · 0.95`; `high = max(last two amounts, expected) · 1.10`. With one prior value there is no drift
(`drift_bp = 0`) and the band is ±15%. The range is what the calendar and the forecast use (7, 9). The reserve plans on `planned = max(expected, 0.5·(expected + high))` so a modest increase
does not leave a shortfall.

### 5.5 Irregular recurring costs (an annualised bucket)

Costs without a fixed date but a stable yearly weight (servicing, tyres, vet, small repairs). A merchant or merchant group (the person's `service_group`, §943.4) is an **irregular**
candidate when over the history there are ≥3 occurrences in 36 months with the gaps' coefficient of variation > 0.5, or 2 occurrences plus a merchant-kind signal. It has **no due date**:
`annualised_cents = sum of the occurrences in the last 36 months / 3` (24 months: /2), `reserve_mode = smoothed`. Its confidence is capped at 0.60; it is shown in the «maybe» tier until
accepted. A cap protects against runaway: the total of all irregular set-asides never exceeds `irregular_cap_ratio` (default 15%) of the person's average monthly discretionary spend; above
it the largest are shown with «not reserved: over your cap».

### 5.6 False-positive controls

- A candidate is never created from **one** occurrence, except by the person.
- **One-off or seasonal shopping**: a single large charge (≥5 times the person's median monthly spend of that category) is not recurring; retail, food and travel merchant kinds need the
  person's confirmation even when the anchor fits; variable-amount streams (coefficient of variation > 0.6) are at most irregular.
- **Person-to-person transfers** and anything without a merchant are never candidates (§943.8.1).
- **Refunds and reversals** are removed before clustering (same key, opposite sign, within 45 days).
- **Stopped streams**: last seen older than 1.5 cycles for the cadence: `state=ended` candidate «seems stopped»; no reserve is created from it (§943.8.3).
- **Instalments**: several equal charges per year at fixed gaps are classified by gap (quarterly/semiannual), not as one annual cost.
- A candidate is **never subtracted** (principle 6) and never creates a reserve until the person accepts it (token «accept», «ignore», «edit amount or month»). An ignored candidate is
  remembered per key and cluster, so it is not offered again unless the amount or month changes materially.
- Scoring against labelled invented fixtures decides the thresholds (19); the numbers above are defaults, installer-tunable.

### 5.7 Review surface

A queue «Detected recurring costs» with: merchant (display), cadence, month and day, last amounts with the drift, the expected range, the confidence in words, the reason (the occurrences,
dated), and three actions: **Accept** (creates or updates the `recurring_item`, state `active`), **Ignore**, **Edit** (amount, month, label, cadence). Accepting an annual item offers the
reserve (6.1) in the same step.

### 5.8 Regularity analysis of recurring costs

For every active recurring item the detector (match crate, `subscriptions` op, additive fields) also returns a **regularity profile** over the last 12 occurrences (fewer for annual): `date_spread_days` (standard deviation of the offset from the schedule), `amount_cv`, `drift_bp` (year-on-year), `late_n` and `missing_n` (from the occurrence states of 8), and a class:

| Class | Rule (defaults, tunable) |
|---|---|
| `regular` | date spread ≤ 2 days, amount cv ≤ 2%, no late or missing in the window |
| `drifting` | amount change ≥ 3% a year or three consecutive rises (shown with the trend and what it adds per year) |
| `irregular_timing` | date spread > 5 days or ≥ 3 late occurrences in 12 |
| `at_risk` | one missing in the window, or the last occurrence late beyond grace |
| `new` / `stopped` | fewer than 3 occurrences / not seen for 1.5 cycles |

The **Regolarità** view lists items grouped by class with the evidence (the dated occurrences), the yearly cost of the drift, and the actions (confirm, ignore, edit). It states facts; it never says to cancel.

## 6. Reserves (sinking funds)

### 6.1 Model

A reserve is an **envelope of `kind='reserve'`** (additive CHECK change on `finance.envelope`, §943.4) linked to one `recurring_item` (`envelope.recurring_item_id`) or to an irregular bucket.
It reuses the envelope machinery of §943.7: `rollover='cap'` with `cap_amount = planned`, `protect = true`, `position`. A reserve is created on acceptance of an annual, semiannual,
quarterly or irregular item, or by the person by hand («I want a fund for the roof, 1,200 by October»). A reserve is **off** until accepted: no reserve from a candidate.

### 6.2 The set-aside schedule

For a dated item with planned amount `A`, next due date `d`, `today`, funded earmark `F`: remaining periods `n` = the number of **paydays** (period boundaries of 4) from today up to
and including the one before `d`, at least 1. `need = max(0, A − F)`, `per_period = ceil(need / n)`, with the last period taking the exact remainder so the sum is `need` to the cent
(largest-remainder, deterministic). Monthly equivalent shown: `per_month = ceil(need / months_left)`.

- `accrued_target` at a period end = `A − remaining_need_after_that_period`.
- **Catch-up**: when a newly accepted item is due in less than `min_runway_periods` (default 3), the set-aside is spread over at least that many periods, **never** past the due date; the
  item is flagged `catch_up` («due soon: you are behind the plan») and the shortfall at the due date is shown, not hidden.
- **Confidence weighting**: an accepted item is planned in full (confidence is 1 once the person accepted). An irregular bucket sets aside `annualised/12` per month, scaled by its
  confidence only in the display («estimate»), never in the money.
- **After the due date**: the occurrence is matched (8); the earmark is spent; the reserve is rolled to the next due date with `A` updated to the paid amount and drift, and
  the schedule restarts. A paid amount much above `planned` raises a changed-amount alert (8.3) and the shortfall is absorbed by the reserve (it goes negative; negative carry is allowed as
  in §943.7).
- **Irregular bucket**: no `d`: `per_month = ceil(annualised/12)`; spending in the bucket draws the envelope down; the cap is the annualised amount.

### 6.3 Earmarked so far (`S`) and set-aside this payday

`S = Σ over reserves not due in the period of max(0, accrued_target_at_period_end − F)` is the **cumulative** target (the stock). The **set-aside this payday** is `schedule[this payday]` of 10.4 (the flow). The reserve section shows each reserve with: due date, planned amount, **earmarked so far**, funded, **set-aside this payday**, `on_track | behind | ahead`; the screens label the two numbers exactly so.

### 6.4 Funded versus earmarked

- **Virtual** (default): the cash stays in a spendable account; `F` is 0; `S` is subtracted from the safe amount so the money is not spent by accident. ERI only does arithmetic.
- **Earmarked in a reserve-role account**: the person declares `reserve_earmark {account, reserve, amount}` for a savings account (`liquidity_role='reserve'`). Funded cents are
  never counted in `L` (as §943.9), count as `F`, and make `S` smaller. ERI never moves the money; a standing order the person sets up is detected like any recurring transfer
  (§943.5.5 sweep) and the amounts reconcile: an earmark larger than the account's balance is shown as «not fully covered».

### 6.5 «Ricordati» nudges

The «remember this reserve» nudge is **one kind of the trend alerts of 9.5** (the status `behind` of a reserve when its due date is within `reserve_lead_days`, default 60): same `alert_state`, same daily cap, same quiet hours. There is no second notification pipeline. Example text: «Car insurance is due in October (about 640): you are 120 behind the plan».

## 7. Upcoming bills calendar and its uncertainty

A **derived** list for the next 90 days (configurable to 120), per person, built from active and confirmed recurring items plus accepted reserves, plus scheduled transfers (sweeps), goal
contributions and debt payments:

- each row: date window, display, expected amount with `low` and `high`, state (`expected | paid | late | due_today | manual_paid`), the source (`detected | person`), the confidence word,
  and whether it is in `R`, `S`, `G` or `D`;
- **date uncertainty**: day-of-month anchored items have a window of ±jitter days (observed); annual items ±10 days; irregular buckets have no row but a monthly «set-aside» row;
- **amount uncertainty**: the range of 5.4 or, for a monthly item, `[min, max]` of the last six amounts when they vary, else a point;
- **probability** `p` an occurrence happens (1.0 for confirmed; confirmed-but-quiet < 1; candidates not shown as bills but as a note);
- grouped by week with the running **balance after** (p50), used by the lowest-day line.

The calendar and the forecast read the same occurrence list, so they cannot disagree.

## 8. Reconciliation: paid versus expected

### 8.1 Expected occurrences

For each live recurring item the system materialises the occurrences inside `[today − 45 days, today + 120 days]` into `expected_occurrence`. The table is a **cache plus a state**: dropping
it and rebuilding yields the same expected rows; the states are the person's and the matcher's decisions and are kept.

### 8.2 Matching

For each booked, unlinked outflow (and inflow for income items) and each open occurrence of the person, a candidate if the merchant key (or the item's account for an anonymous
standing order) matches, the booking date is within `[window_from − 3, window_to + grace]` and the sign agrees. Score `0.40·key + 0.30·amount + 0.20·date + 0.10·account`:

- `amount`: 1 inside `[low, high]` (1.0 at `expected`, 0.85 elsewhere inside), decaying to 0 at ±50% outside;
- `date`: 1 inside the window, decaying over `grace` (`max(3 days, 10% of the cadence)`, §943.8.3);
- `account`: 1 when equal to the item's account.

One-to-one assignment as §943.5.4 (the crate's Hungarian solver), ties to review. `≥ 0.85` → **paid** (auto under the same opt-in as transfers, else a suggestion); `0.6 ≤ score < 0.85` → review;
below → no match.

### 8.3 States and alerts

| State | Condition | Alert (derived cards; notification only if the person turned it on) |
|---|---|---|
| `paid` | matched, amount inside the range | none (the row ticks off) |
| `changed` | matched, amount outside the range | «Premium paid 640, expected about 590 (+8%)»; updates `price_history` and `drift_bp` |
| `late` | today > window end + grace, no match | «expected on the 12th, not seen» |
| `missing` | today > due + 1.6 × cadence (annual: due + 45 days) | «seems stopped?»: asks, never assumes cancellation |
| `early` | matched before the window start | informational |
| `duplicate` | two matches inside one cycle | «charged twice in this cycle» |
| `skipped` | the person says «not this time» | row removed from `R` for that occurrence only |

### 8.4 Mark a bill as paid

`mark_paid(occurrence, paid_on?, amount?)`: a **person** write on screen (one tap, then optional amount), an agent card otherwise. It sets `state='manual_paid'` and:

- removes the occurrence from `R` immediately (the list says «paid by you, not yet in the bank»);
- adds the amount to `P` (pending) so the cash balance, which does not yet reflect it, is not overstated;
- **is superseded automatically** when the booked transaction is matched (8.2): state `paid`, `tx_id` set, `P` released, `manual_paid_at` kept. The amount is therefore counted once;
- expires after `grace + 7 days` without a match: it returns to `late` with a question, never silently to unpaid.

Undo is one tap while the state is `manual_paid` (and audited).

## 9. Short-term cash-flow forecast (30/60/90 days) with bands

### 9.1 What is forecast

The daily balance of the person's spendable accounts, from `today` to `today + horizon` (30, 60 or 90, up to 120), with three series: **p10, p50, p90**. Components:

- the starting balance `L` (as the safe-to-spend, stale flagged);
- **scheduled inflows**: income streams (primary and secondary) as occurrences with a window and probability; **not** counted in `safe_to_spend`, but counted in the forecast (it is the whole point
  of a forecast), each with its own date and amount range;
- **scheduled outflows**: the occurrences of 7 (with ranges), scheduled sweeps, goal contributions and debt payments;
- **reserve set-asides** are earmarks, **not** cash outflows: they do not reduce the balance; they appear as a separate line «earmarked» so the chart can show «balance» and «balance after earmarks»;
- **variable spending**: **outflows after `exclude_transfers` that are not matched to a recurring item or a reserve**, per day, over the last 12 months, **independent of envelopes** (a person with no envelopes still gets a realistic forecast); bootstrap weekday-aware (resample from the same weekday class), seeded. The same definition feeds the pace check (3.2) and `cf_coverage` (10.7).

### 9.2 Method (engine, `cf_forecast`, 10)

`paths` (default 2000) simulated with independent streams `(seed, path)`: for each occurrence draw presence (Bernoulli `p`), a date offset in the window (triangular centred on the expected day),
an amount (triangular `low, expected, high`); add a bootstrapped sample of variable spend for each day. The percentiles per day over the paths are p10, p50, p90. It is **not** the portfolio
Monte Carlo: no returns, no correlation. With `paths=0` or all ranges degenerate the result is the single deterministic line (p10 = p50 = p90), which is the golden-testable core.

### 9.3 Outputs

`series[{date, p10, p50, p90}]` in cents, `lowest_day` (3.5), `first_below_buffer {date, probability}` (share of paths below the buffer on that day), `end_balance`, the **assumptions** (`income
counted`, `variable history months`, `paths`, `seed`), `estimate: true`, `as_of`, and `data_gaps` (accounts without a feed, a card not connected).

### 9.4 Year view of the big expenses

A derived timeline of the next **12 months** (up to 18): every accepted reserve and every irregular bucket, plus any confirmed recurring item above `big_expense_ratio` (default 50% of the person's monthly spendable) or above a fixed amount the person sets. Per row: date window, expected amount with `low`/`high`, probability, the planned reserve, the **funded or projected cash at that date**, the status (`covered`, `watch`, `short`) and the monthly set-aside it needs. A month strip shows the total of big expenses per month, so the heavy months are visible months ahead. The list and the totals come from the same occurrences as the calendar (7). Engine: `cf_coverage` (10.7), monthly steps.

### 9.5 Trend alerts: «if you keep this trend, you will not have the cash»

The **only** notification pipeline of this layer (it also carries the reserve nudges of 6.5). A **forward check** per upcoming big expense, run nightly and after every sync:

1. `projected_cash_before(i)` = the p50 and p10 of the person's spendable cash (plus funded earmarks, minus the bills due earlier, minus buffer) on the day before expense `i`, projected with the **observed trend**: income schedules as they are; fixed items as they are; variable spend as the last three full months' median **with its linear trend** (slope per month, damped by 50% beyond three months so the line does not run away).
2. `margin(i) = projected_cash_before(i) − high_i`, computed for the p50 and the p10 series.
3. Status: `short` if p50 margin < 0; `watch` if p50 margin < 20% of `high_i` or p10 margin < 0; else `covered`.
4. **Explanation** (numbers from code, never invented by a model): why (the dominant driver: a rising variable-spend trend (the definition of 9.1) of +x per month; an earlier big expense; income lower than planned; a late payday), how much short (p50 and p10, in cents), what would change it, as **options with their arithmetic**: raise the set-aside to X per payday, hold the variable spend to Y per day, or note that moving the date by Z days would cover it. ERI does not recommend; it shows the three levers.
5. **Early warning thresholds** (defaults, per person): first notice when a `short` item is within **180 days**, a `watch` within **90 days**, a final notice at **30 days** for any not `covered`, and **3 days** for a `short` item. A notice repeats only when the status worsens, a threshold is crossed, or **14 days** pass with the item still not covered; a recovered item sends one «back on track» only if a notice was sent before.
6. **Delivery**: derived cards in Anno and Spendibile always; a notification (`notify()`) only if the person turned it on, carrying the item and the numbers (never the account). **Quiet hours**: `plan_setting.quiet_from`/`quiet_to`/`tz` (default 21:00-08:00 local); a notification due in quiet hours is deferred to the end of the window and merged with others into one digest; nothing is sent in quiet hours, **including** the 3-day notice (it is still shown on screen). A daily cap of 2 cash-flow notifications.

State: `finance.alert_state` (14.2) keeps the last status and send time per item so the rules above are idempotent. Alerts are read-only facts about a projection and carry the «estimate» label and the assumptions.

## 10. Engine operations

### 10.1 Placement rule

One principle: **facts are found in the match crate; the future is computed in the engine crate; orchestration, persistence and AI stay in Python.**

| Operation | Crate | Contract | Why |
|---|---|---|---|
| `recurring` extension (annual drift, irregular, seasonality, regularity profile), `pay_period`, `expected_match` | `eri-finance-match` | `eri.finance.match/v1`, integer cents already | Detection and matching are facts about the past, share the merchant key and the Hungarian solver, and must not have a second detector |
| `cf_forecast`, `cf_reserve_plan`, `cf_coverage`; Appendix A: `cf_goal_eta`, `cf_debt_payoff` | `eri-finance-engine` | `eri.finance.engine/1`, new ops, **additive** | The future; seeded; `estimate: true` |
| Safe-to-spend arithmetic | Python (`plan/afford.py` extended) | n/a | Simple sums already held to the spec; a parity golden may move it later (not now) |
| Monthly report aggregation, distribution of the spendable (12) | Python | n/a | Sums and one deterministic proportional reduction, held to a golden |

Adding ops does not change `eri.finance.engine/1`: an older engine answers `unknown_op` and the Python side degrades to «forecast not available» (it does not fall back to f64 maths).

### 10.2 Money unit

The existing engine ops use `f64` money. **The new `cf_*` ops take and return integer cents** (`*_cents` fields, `i64`), because a cash-flow answer must reconcile to the cent with the
ledger. Rates are basis points (`*_bp`, integers). Dates are ISO `YYYY-MM-DD`. Rounding is **half away from zero** on the cent, applied where this document says so and nowhere else.
The engine converts to `f64` internally only for percentiles of a sampled series and returns cents rounded.

### 10.3 `cf_forecast`

```json
{ "schema": "eri.finance.engine/1", "op": "cf_forecast", "params": {
  "today": "2027-01-10", "horizon_days": 90, "seed": 7, "paths": 2000,
  "start_balance_cents": 184000, "buffer_cents": 60000,
  "items": [
    {"id": "i1", "kind": "income", "window": ["2027-01-26", "2027-01-28"], "low_cents": 240000, "expected_cents": 240000, "high_cents": 240000, "p": 0.98, "repeat": {"every_months": 1}},
    {"id": "i2", "kind": "bill",   "window": ["2027-01-12", "2027-01-14"], "low_cents": 4200,   "expected_cents": 4200,   "high_cents": 4200,   "p": 1.0,  "repeat": {"every_months": 1}},
    {"id": "i3", "kind": "bill",   "window": ["2027-10-01", "2027-10-20"], "low_cents": 56000,  "expected_cents": 61000,  "high_cents": 66000,  "p": 0.97}
  ],
  "variable": { "daily_history_cents": [[1200, 0, 3400, "..."]], "weekday_aware": true, "dates_from": "2026-01-10" } } }
```
Result: `{ "series": [{"date","p10_cents","p50_cents","p90_cents"}], "lowest_day": {"date","p50_cents","p10_cents"}, "first_below_buffer": {"date","probability"}|null, "end": {...}, "assumptions": {...}, "estimate": true }`.
Errors: `invalid_input` with the field path (a window that ends before it starts, `low > expected`, negative `p`), `limit_exceeded` (items ≤ 2000, `horizon_days` ≤ 120, `paths × horizon` ≤ 2,000,000 cells).

### 10.4 `cf_reserve_plan`

Params: `today`, `paydays[]` (ISO list of upcoming period boundaries), `reserves[{id, planned_cents, due, funded_cents, min_runway_periods}]` and `buckets[{id, annualised_cents}]`. Result per reserve:
`schedule[{payday, set_aside_cents}]` summing to `max(0, planned − funded)` exactly, `per_month_cents`, `accrued_target_by_period[]`, `status`, `catch_up`. Deterministic. The response is marked `estimate: true` because `planned` and the paydays are projections supplied by the caller.

### 10.5-10.6 (moved)

The goal and debt operations moved to Appendix A (A.1 and A.2); the numbers are kept so references stay valid.

### 10.7 `cf_coverage`

Params: `today`, `months` (≤ 18), `seed`, `paths` (default 1000), `start_balance_cents`, `earmarks[{reserve, funded_cents}]`, `buffer_cents`, `incomes[{window, expected_cents, p, repeat}]`, `fixed[...]` (the occurrences of 7, monthly buckets), `big[{id, window, low_cents, expected_cents, high_cents, p}]`, `variable {monthly_history_cents[12+], trend: "linear_damped"|"flat"}`. Monthly steps (each month's cash is the sum of the days' flows; intra-month timing within a month uses the windows' mid-points, because the daily line is the job of `cf_forecast` over 120 days). Result per big expense: `cash_before_p50_cents`, `cash_before_p10_cents`, `margin_p50_cents`, `margin_p10_cents`, `status`, `first_short_month`, `drivers[{kind, cents_per_month}]`, `levers {extra_per_payday_cents, max_variable_per_day_cents, shift_days}`; plus the monthly series with bands and `estimate: true`. Deterministic for a seed; with degenerate ranges and `trend: flat` it is the plain arithmetic, hand-checkable.

### 10.9 Role-aware cash pools in the engine ops

`cf_forecast`, `cf_coverage` and `cf_reserve_plan` take, additively, `pools[{id, kind, start_balance_cents, buffer_cents}]` (kind: `personal`, `household`, `activity`, `savings`), every item carries `pool` (its paying pool), and `transfers[{from, to, window, expected_cents, p, repeat}]` carries the known flows between pools (standing orders and an explicit activity sweep). Results are **per pool**: `pools[{id, series, lowest_day, first_below_buffer}]` plus, for coverage, `margin` computed **on the item's paying pool** (`split_personal` off by default: the personal pool is one pool; with it on, `income` and `spending` are separate pools joined by `transfers[]`). Without `pools` the ops behave exactly as in 10.3 and 10.7 (one implicit pool). Money stays in cents; the same seed gives the same bytes.

### 10.8 Match-crate extensions (`eri.finance.match/v1`, additive; `v` stays 1)

- `subscriptions` gains params `annual_mode` (`strict` default = today, `drift`), `history_months`, `drift_band_bp` (3500), `anchor_days` (10), `irregular` (bool), and returns for each stream `season {month, day, anchor_confidence}`,
  `range {low_cents, expected_cents, high_cents}`, `drift_bp`, `annualised_cents` (irregular), `reasons[]`, `regularity {date_spread_days, amount_cv, drift_bp, late_n, missing_n, class}`. Unknown fields are ignored by an old crate; strict mode is byte-identical to today (golden).
  **As built (CF2):** the new facts ride in a separate block `annual {streams[], irregular[], regularity[]}` next to the unchanged `streams`, so strict cannot change; a candidate the strict detector also found has the same `sid` and `in_strict: true` (the review queue dedupes by `sid`); each integer (`confidence_bp`, `date_spread_cd`, `amount_cv_bp`, `anchor_bp`) has its spec-named float beside it; the exact fields and rules are in `docs/dev/eri-finance-match.md`.
- `pay_period`: in `txs[]`, `accounts[]`, `today`, `params{holidays[], mode, primary?}`; out `streams[{id, rule, anchor, jitter_days, confidence, primary}]`, `period {start,end,basis,confidence}`.
- `reimbursement_suggest`: in `credits[]`, `expenses[]`, `today`; out `suggestions[{credit, expense, amount_cents, score}]`; suggestions only.
- `account_roles`: in `accounts[]`, `txs[]`, `streams[]` (from `pay_period`/`subscriptions`), `today`; out `suggestions[{account, role, confidence, reasons[]}]`. Suggestions only; nothing is applied by the crate.
- `own_pairs` (CF1b, 24.1): in `txs[]`, `accounts[]`, `today`, `params{window_days, own_accounts[], linked[], rejected[], roles{}}`; out `pairs[]` (unambiguous: neutral), `queue[]` (every option, none chosen), `neutral[]`. Proposals only; built, see 24.5b and `docs/dev/eri-finance-match.md`.
- `expected_match`: in `occurrences[{id, item, window, low_cents, expected_cents, high_cents, key, account}]`, `txs[]`, `today`, `params{grace_days, auto}`; out `matches[{occ, tx, score, state}]`, `unmatched_occurrences[{occ, state}]`, `unmatched_txs[]`.

## 11. (moved)

The debt section moved to Appendix A.2; the number is kept so references stay valid.

## 12. Allocation («Ripartizione»): distributing the spendable month

Simple on purpose, and **inside the existing envelopes** of §943.7 (no new entity).

- The pool is `spendable_month` (3.8). Reserves, fixed items, goals and debts are **already deducted** from it, so they are not envelopes the person can take from.
- The person assigns an amount to each **flexible** envelope for the month (example: a spendable of 600, dining out 200, gifts 50, and so on). The assignment **is** `envelope_period.target` for that month: one source of truth, no second table.
- The screen shows the **remainder** `spendable_month − Σ targets of flexible envelopes` live, never forced to zero (a positive remainder is «unassigned»; the person may leave it).
- **Consistency with reserves.** When the pool changes (a reserve is accepted or its plan changes, a goal or debt payment is added, an income moves), the plan is recomputed and, if `Σ targets > spendable_month`, a banner says «your allocation is X above your spendable month» with two one-tap choices: **reduce proportionally** (largest-remainder, deterministic, never below what is already spent in the month) or **edit by hand**. Nothing changes silently. The set-aside of a reserve is never taken from an envelope to make the plan fit.
- Suggested starting split: the last three months' median spend per flexible envelope (§943.7 «suggested limits»), scaled to the pool; a suggestion, not applied.
- Rollover of unspent amounts is the envelope's own rule (§943.7).
- **Single editor.** This is the only screen that edits a month's targets; «Budget e buste» in management keeps the definitions and shows the amounts read-only (0.1).

## 13. Wallets and envelope moves: a review (not designed in depth)

The owner places **wallets** («portafogli») and **moving money between envelopes** in the budgeting planner and asked for a short proposal and the open questions, not a design.

**Proposal.**
- A *wallet* is a **named group of envelopes** (for example «Daily life», «Leisure», «Home») with an optional shared month total, not a new kind of money. It maps to one nullable column `envelope.group_label` plus a per-month group total that is the sum of its envelopes' targets. It adds a level to the Piano view (12) and to the monthly report, and nothing to the accounting.
- A *move* between envelopes is an **edit of two targets of the same month** done as one audited, undoable action (a small `envelope_move` row, `{person, month, from, to, amount_cents, undone_at}`); the effective target is `target + moves in − moves out`. Refused when the source would go below what is already spent; asks for confirmation for a reserve or a `protect` envelope; never touches a transaction. The agent only proposes it as a card.
- A move between **wallets** is the same operation over any two envelopes of the two wallets.
- Reserves, goals and debts are **not** wallets and cannot be a source of a move.

**Open questions for the owner.** (1) Is a wallet only a grouping, or should it be able to hold real money (an earmark on a savings account)? Recommendation: grouping only for now. (2) Should unspent money move **between** wallets at month end, or only inside the envelope's rollover rule? Recommendation: the rollover rule only. (3) Are wallets personal, or can a household wallet exist? Recommendation: personal; household sharing follows §920. (4) Should a move change future months or only the current one? Recommendation: only the current one, with «repeat next month» as an option. (5) Does the wallet total appear in the safe-to-spend? Recommendation: no, it is a plan, the cash number stays as in 3.2.

## 14. Data model (additive, behind flags, all `person`-scoped)

New files `native/schema_plan_cf1.sql` … with `_rollback` twins, idempotent (`CREATE … IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`), applied by `PgStore.ensure_schema()` like the B-slices, bound parameters only. Each slice
adds only what it needs.

### 14.1 Flags

`FINANCE_PLAN_CASHFLOW` (a new feature in `plan/flags.FEATURES`) with sub-flags `FINANCE_PLAN_CASHFLOW_{ROLES,RESERVES,FORECAST,YEAR,ALERTS,PLAN,ACTIVITY,INCOME,TAX,APPENDIX}`; all **off**. The master is `FINANCE_PLAN_ENABLED` and the per-person
switch is `plan_setting.cashflow_enabled`. A flag off means: no route, no tool, no table written, no change to any existing number.

### 14.2 Tables and columns

- `finance.plan_setting` gains `cashflow_enabled boolean DEFAULT false`, `period_mode text DEFAULT 'auto' CHECK in ('auto','manual_day','calendar_month')`, `period_day smallint NULL`, `payday_item_id bigint NULL`,
  `forecast_horizon_days smallint DEFAULT 90`, `reserve_lead_days smallint DEFAULT 60`, `min_runway_periods smallint DEFAULT 3`, `irregular_cap_bp smallint DEFAULT 1500`, `notify_reserve boolean DEFAULT false`, `notify_trend boolean DEFAULT false`, `quiet_from time DEFAULT '21:00'`, `quiet_to time DEFAULT '08:00'`, `tz text`, `big_expense_ratio_bp smallint DEFAULT 5000`.
- `finance.recurring_item` gains `cadence` values `annual_drift`, `irregular` (CHECK extended), `amount_low`, `amount_high` (cents-scale numeric), `season_month smallint`, `season_day smallint`, `drift_bp integer`, `annualised numeric`, `reserve_mode text` (`none|sinking|smoothed`), `kind_signal text`.
- `finance.income_schedule {id, person, recurring_item_id, rule_kind, anchor jsonb, jitter_days, confidence, is_primary, origin (detected|person), created_at}`.
- `finance.envelope` CHECK `kind IN ('fixed','flexible','reserve')`; columns `recurring_item_id NULL`, `due_on date NULL`, `planned_cents bigint NULL`.
- `finance.reserve_earmark {id, person, envelope_id, account_id, amount_cents, updated_at}`.
- `finance.expected_occurrence {id, person, item_id, due_date, window_from, window_to, low_cents, expected_cents, high_cents, state (expected|paid|changed|late|missing|early|duplicate|skipped|manual_paid), tx_id NULL, score numeric(4,3), delta_cents, manual_paid_at NULL, decided_by (engine|person|agent_card), created_at, decided_at}` with a unique `(person, item_id, due_date)` and a partial unique index on `tx_id` where state in a live set.
- `finance.envelope.group_label text NULL` and `finance.envelope_move`: **proposed only** (13), not part of the first slices.
- `finance.alert_state {person, item_ref, last_status, last_sent_at, last_margin_cents}`: idempotence of the trend alerts (9.5).
- `finance.goal` gains `contribution_cents bigint`, `contribution_kind (per_payday|per_month)`, `linked_envelope_id NULL`.
- `finance.debt_terms {id, person, label, kind, apr_bp, min_payment_cents, due_day, balance_cents, liability_id NULL, state}` and `finance.debt_plan {person PK, strategy, extra_cents}`.
- `finance.account_role {id, person, account_id, role (income|spending|shared_household|side_activity|savings|other), pool text NULL, activity_id NULL, origin (detected|person), confidence numeric(4,3) NULL, created_at, updated_at}`, `UNIQUE (person, account_id)`; an overlay, rollback drops it.
- `finance.activity {id, person, label, kind (rental|self_employed|other), state}`, `finance.activity_category {activity_id, key, kind (income|cost|tax_reserve|capital)}`, `finance.activity_assign {activity_id, tx_ref, category_key}` (a transaction assigned to an activity by rule or by the person), `finance.activity_tax_rule {activity_id, method (none|percent_of_net|fixed_per_period|computed), rate_bp, note}`, `finance.activity_sweep {activity_id, cadence (monthly), amount_rule (net_of_month|fixed|percent), amount_cents NULL, rate_bp NULL, after_reserves boolean DEFAULT true, enabled boolean DEFAULT false}`. Per person; none carries a description or an account number.
- `liquidity_role` is never written by this layer. The tax-module tables are in 27.3. `finance.recurring_item` also gains `pay_pool text NULL` (the paying pool) and `item_kind` (`bill`, `household_contribution`, `activity_cost`, `activity_income`).
- The income-model tables (`income_source`, `income_version`, `income_component`, `income_deduction`, `income_doc`, `reimbursement_link`) are in 25.2.
- `finance.cf_cache {person, kind, input_hash, seed, computed_at, expires_at, result jsonb, opening_safe_cents NULL}`: derived, droppable; holds no fact.
- `finance.audit` records every overlay change as for the B-slices; the agent's writes register in `undo_log`.

## 15. Household, attribution and privacy

- **Per-person scope.** Every query adds `person = $1` and the accounts the person is a holder of (§917). Safe-to-spend, reserves, calendar, forecast and the report are **that person's** numbers.
- **Joint accounts and shared costs.** The agreed/private split of the design-only `account_attribution` (DESIGN-NOTES §8b: `kind agreed|private`, shares per category) is a **dependency** of CF1+ for joint accounts: `agreed` shares are
  visible to both adults and applied equally; `private` shares are mine only and never appear in any route of another person. Until it ships, a joint account counts at the equal-split default of §920 and the screens say «assumed 50%».
  Common expenses already posted for the household (§920.1) enter the person's calendar only as the person's own share of the open balance, never as the other adult's items.
- **D4 holds.** No screen, tool or payload shows another adult's categories, merchants or accounts; a household view shows only the posted common expenses and each person's own totals.
- **No external calls.** The engine and the match crate run on loopback with no network, no file access and no body logging. The cash-flow layer makes **no web lookup** (the optional merchant lookup of §943.8.4 is a separate flag and not called here).
  **No language model is used** by this layer: every number and every explanation is produced by code. Notifications carry the amount and the item, never the account.
- **Privacy guard.** Fixtures and docs use invented data; the repository's privacy gate applies to all new files.

## 16. Python stays

Orchestration and loading (`plan/loaders`), the store, the routes under `view/`, the agent tools, the notification jobs with quiet hours, the safe-to-spend and distribution arithmetic (extended `afford`), the monthly report sums. The existing AI categoriser of §943.6 is untouched and not used here.
The Python path remains the fallback for the same operation until the Rust path passes its parity golden, as the match crate does today (`plan` wiring to the loopback endpoint with Python fallback).

## 17. Monthly report: «best month»

Month by month, per person, after `exclude_transfers`: **in** (income), **bills** (recurring items matched in the month), **spending** (variable), **set aside** (reserves, shown separately), **kept** = `in − bills − spending`
(set-asides are earmarks, not spending, and are reported on their own line). **Best month** = the month with the highest `kept` over the shown window, ties to the latest. A donut of where money went (by envelope, uncategorised first). A
trend line of `kept` and of recurring cost share. Every number is a sum of cents; the same function backs the screen and the agent.

## 18. Interfaces

- Routes (read, behind `FINANCE_PLAN_CASHFLOW`, shown under Budget): `GET …/cashflow/spendable` (month and until payday, allowance, terms), `…/allocation` (distribution), `…/forecast?days=`, `…/calendar`, `…/reserves`, `…/year`, `…/regularity`, `…/report`, `…/recurring/review`, `…/reconcile/expected`; appendix (CF13, built): `…/goals/{id}/whatif`, `…/debts/whatif`. Contract models added to `view/contract.py` additively and `schema.json` regenerated in the slice that adds them.
- Writes (person on screen, or an agent card): `…/reserves` (create, accept, edit), `…/occurrences/{id}/mark-paid`, `…/allocation` (targets of the month, reduce proportionally), `…/recurring/{id}/decision`, alert settings (quiet hours, thresholds); appendix: `…/goals`, `…/debts/terms`.
- Agent tools (read): `cashflow_spendable`, `cashflow_forecast`, `cashflow_upcoming`, `cashflow_reserves`, `cashflow_year`, `cashflow_regularity`, `cashflow_report`; proposals as cards for every write above. The instruction budget of the agent definition (§943.0) is respected by registering the tools as one family.

## 19. Tests

All with **invented data**; a golden fixture is regenerated from the Python reference by `gen.py` and checked by `cargo test` (`--check` fails when stale), as the existing goldens.

- **Pay period**: each rule with a month-end clamp, a weekend shift, a listed holiday, a 14-day cycle, an irregular income, two incomes, a late payday (extension up to 14 days, then fallback).
- **Annual detector**: a 36-month fixture with (a) an insurance with +4% a year and a one-month shift, (b) a vehicle tax with an exact amount, (c) an irregular service bucket, and **decoys**: a one-off large purchase, seasonal shopping every December with variable amounts, an annual refund, two instalments a year, a stopped subscription, a transfer to a person. Assertions: the three real ones found with ranges and expected months; **no decoy** produces a reserve; precision and recall on the fixture are reported and the thresholds are locked.
- **Reserves**: exact sums (largest remainder), catch-up, paid-above-plan, funded earmark, irregular cap, the no-double-count rule (3.4) with an item that moves from `S` to `R` when it enters the period.
- **Safe to spend**: `afford(X=0)` parity; `G`, `D`, `S` each alone; negative result; allowance on the last day; a manual-paid bill counted once.
- **Forecast**: with ranges degenerate, p10=p50=p90 and equals a hand-computed line; same seed same bytes at 1, 3 and 8 threads; percentile monotonicity; lowest-day date; a `first_below_buffer` fixture; limits.
- **Reconciliation**: paid, changed, late, missing, duplicate; mark-paid then the booked transaction arrives (counted once); a rejected match is remembered.
- **Goals and debts**: hand-checkable cases (a goal of 1,200 at 100 per payday on four irregular dates; one debt of 1,000.00 at 12% with a minimum of 110.00 per month: month 1 interest 10.00, principal 100.00, and so on to a closed form), snowball against avalanche on a fixture where they differ, `never_amortises`, rounding at the cent.
- **Households**: person A never sees person B's items in any payload (a planted marker string must not appear in any response, log or notification); an agreed share applies to both, a private share to one.
- **Month view**: an item with an accepted reserve is counted only through its set-aside in every month, including its due month; the Allocation's pool equals `spendable_month` (3.8); the buffer is not in the headline (it appears only in the projected-cash view).
- **Roles and pools**: a transfer inside the personal pool is neutral, a transfer to the household account is the household contribution and a sweep from the activity is a separate inflow once landed (never dropped by `exclude_transfers`); the household share counts once (contribution transfer or posted share); the activity pool never enters personal `L`; the insurance coverage is checked on its paying pool, merged-personal when topped up by hand; role suggestions need confirmation; changing a role recomputes without rewriting facts; a planted marker of another person's account never appears.
- **Activity ledger**: income, costs, net and the interim percentage tax reserve to the cent (the computed one is tested in 27.9); an annual cost on the activity feeds a reserve on the activity pool; the sweep is a separate line and counts only once landed.
- **Income model**: see 25.10.
- **Overlay off**: with every cash-flow table dropped, all §943 numbers are identical.
- **Regularity**: a fixture with a regular, a drifting, a late-prone, a missing and a new item gets the right class.
- **Year view and trend alerts**: a big expense that is covered, one `watch`, one `short` because of a rising variable-spend trend; thresholds at 180/90/30/3 days; repeat only on worsening or after 14 days; **quiet hours** defer and merge, including the 3-day notice; the daily cap; one «back on track»; the explanation numbers equal the engine's drivers; a seeded result is byte-identical.
- **Distribution**: the remainder is exact; a new reserve makes the plan exceed the spendable and the banner appears; proportional reduction sums exactly and never goes below spent; reserves cannot be taken from.

### 19.1 CF2 as built: kind vocabulary and threshold report

- Merchant-profile kinds are the fixed `store_subs.KINDS`; the detector reads `insurance` and `finance` as «annual by nature» (the finer kinds of 5.3 are accepted when a profile ever carries them) and `retail`, `food`, `transport` as «asks first». «Known profile of another kind» is any profile with an id or a name.
- **Threshold report** on the invented fixture of `shared/finance-match-golden` (`real-and-decoys`, 36 months, three real costs and six decoys, plus the semiannual instalments counted as a real cost in their own class): accept-ready candidates precision **4/4 = 1.00**, recall **4/4 = 1.00**; no decoy is accept-ready: the one-off large purchase has one occurrence, the variable December shopping leaves the amount band, the refund pair is removed, the transfer to a person has no merchant key, the own transfer is skipped, the retail store within the band is `maybe` and `needs_confirmation`, the stopped club is `ended`. The numbers are locked in `test_plan_cf2.py`; the defaults of 5 (band 3500 bp, anchor 10 days, gap 365 +- 21, 13 months of history, weights 30/25/20/15/10) did not need to change.
- Not in CF2 (kept for the slices that need them): the `recurring_item` columns of 14.3 and the reserve (CF4: an accepted candidate is kept in the existing subscription item (`cadence` is free text there, no CHECK: nothing to migrate) with its planned amount, month and the person's edits in `flags`; an ignore is only a `cf_ignored` flag, so a subscription the strict detector also lists stays listed), the occurrence states (built in CF3, 19.2), the irregular cap against discretionary spend (built in CF4, 19.3).

### 19.2 CF3 as built: occurrence states

- **Derived, not stored (8.1).** `plan/cashflow_occurrence.py` derives the occurrences at read time from the ACTIVE recurring items (cadence weekly to annual; irregular items have none), never before the item's first payment (nothing is «late» before the item existed). Window: due +- 10 days for annual and semiannual, +- 2 for the others, +- 1 for weekly; the person's edited month (annual and semiannual) and day move the anchor. Amount range: monthly-or-faster uses `[min, max]` of the last six booked amounts of the same merchant key and account when they vary (7), else a point; longer cycles use the last amount -15% to +15%, raised to the accepted planned amount. Only what the person decided is stored, in `finance.expected_occurrence` (`schema_plan_cf3.sql`, rollback twin): `skipped`, `manual_paid` (with the amount and `paid_on`), `confirmed`, `rejected`. The table is keyed by the item's **`sid`** and the due date (the id every B4/CF2 write uses; the pre-B4 numeric `recurring_item.id` is not used by any code), so it differs from the sketch of 14.2 on purpose: no `state`, `score` or `tx_id` cache columns, because they would be derived data; `decided_on` is the day of the action and `paid_on` the day the person says they paid, so an old payment does not expire at once.
- **Reach: a deviation from 8.1.** Listing only `[today - 45, today + 120]` would make `missing` unreachable for any cycle longer than a month (it fires at due + 1.6 cadences, annual due + 45 days) and would drop an annual item before it could be late. So an occurrence AFTER the item's last seen payment stays listed until it can no longer become `missing` (due + the missing delay + its window), at most about 300 days for a semiannual item; those up to the last payment keep the 45 days. The matcher is fed the last 340 days of movements (`HISTORY_DAYS`) so an old paid cycle is not shown as missing. With the spec's values an annual item has **no `late` day**: window end + grace (10% of 365 = 36 days) is due + 46, one day after `missing` (due + 45), so it goes from `expected` to `missing`; this is the arithmetic of 8.3 and is left as specified.
- **`expected_match` (10.8)** is in `eri-finance-match` (`src/expected.rs`, Python reference `plan/cashflow_expected.py`, golden kind `expected_match`); the contract is in `docs/dev/eri-finance-match.md`. Integer basis points, exact one-to-one assignment, a tie resolved by id on both sides.
- **«Auto» = the `transfers_auto` switch of the person's plan setting.** Off (the default), a match of 8500 or more is `suggested` (with `would_be`) and the person confirms with `occurrence_set`; on, it is applied. 6000 to 8499 is always `review`. A suggested or review occurrence is never `late`: the proposal is shown instead of an alarm.
- **Internal transfers (24.1)** never match a bill: the rows fed to the matcher are the same ones the screens read, with the paired own-to-own legs already retagged «trasferimento», which the matcher ignores (golden case `internal-transfer-decoys-never-match`).
- **Internal transfers** also need the pairing when only the `RESERVES` part is on: corrected in CF4 (`force_pairs`, 19.3).
- **Mark as paid (8.4)** is `occurrence_set` with `action: mark_paid` (optional `amount_cents`, `paid_on`): it stops the occurrence being late, is superseded by the booked movement as soon as it matches, and falls back to what the dates say after `grace + 7` days. The pending amount `P` of the cash balance is CF5's. Other actions: `skip`, `confirm`, `reject`, `undo`. Approved writes only, audited.
- **Regularity from the states (5.8).** `late_n` and `missing_n` of the profile stay derived from the booked history, which only sees a gap BETWEEN two payments. The states add what the dates cannot see: the cycles after the last occurrence that has a booked movement (`late` adds to `late_n`, `missing` to `missing_n`), the profile gains a `states` block and the class is re-evaluated by the same rules (`states_into_regularity`). A cycle inside the history keeps its date-derived count, so no cycle is counted twice. The two meanings of «missing» are reconciled by position: 5.8 is a skipped cycle between two payments, 8.3 is nothing for 1.6 cadences (annual: 45 days), which can only be a trailing cycle. Only the `/cashflow/recurring` queue applies it; the `subscriptions` op and the `subs_drift` golden are untouched, so strict and drift outputs are byte-identical.
- Routes (hidden, behind `FINANCE_PLAN_CASHFLOW_RESERVES` like the CF2 queue; no new variable): `GET /cashflow/occurrences`. Not in this slice: the calendar and its running balance (CF6), the pending amount `P` (CF5), the notifications for late or changed bills (CF7).

### 19.3 CF4 as built: recurring-item columns, reserves and the cap

- **Columns (14.2; the brief says «14.3», which is the recurring-item bullet of 14.2).** `schema_plan_cf4.sql` (rollback twin) adds to `finance.recurring_item`: `amount_low`, `amount_high` (whole cents, `bigint`, like every cent column of this layer), `season_month`, `season_day`, `drift_bp`, `annualised` (cents), `reserve_mode` (`none|sinking|smoothed`, CHECK) and `kind_signal`. **`cadence` is free text** (no CHECK in `schema.sql` or `schema_plan_b4.sql`, checked by a test), so the new values `annual`, `semiannual`, `irregular` need no migration and none was added: a CHECK now would only constrain existing data. The flags keep being written next to the columns (`range`, `planned_cents`, `edit`), so the rollback, which drops the columns, loses nothing the detector found. `recurring_set` (accept, edit) fills the columns; ignoring leaves them empty. CF3's amount range now prefers the stored detector range.
- **A reserve is the item with `reserve_mode` on, not an envelope row.** 6.1 says a reserve is an envelope of `kind = 'reserve'`. That would put a row in `finance.envelope`, which every B2 envelope screen and the afford `E` term read (`protect`, fixed kinds): with the layer on, every existing envelope number could move. So CF4 keeps the reserve on the item (`reserve_mode`, planned amount and due date derived from it) and the earmarks in `finance.reserve_earmark {person, item_sid, account_id, amount_cents}`; `recurring_item_id`, `due_on` and `planned_cents` of the envelope sketch are the item's own `sid`, next due date and planned amount. CF5 reads these on purpose when it computes the spendable amount. The by-hand reserve («a fund for the roof») and the envelope `rollover = cap` behaviour wait for that.
- **`cf_reserve_plan` (10.4) is in `eri-finance-match`, not `eri-finance-engine`** (10.1 says engine). It is deterministic arithmetic on caller-supplied facts (no randomness, no clock), is held to the match golden like the other cash-flow facts, and `eri.finance.match/v1` only gains an op. It can move to the engine contract unchanged. The schedule is by **largest remainder** (the first `need % n` paydays get one cent more); the spec's «ceil, the last takes the remainder» can go negative on a short need and is not used. `catch_up` = fewer than `min_runway_periods` paydays before the due date; the whole need is still spread to the due date, never past it, and the status is `behind` (with virtual funding there is no history of missed set-asides, so `behind` is a statement about the runway). `earmarked_so_far` is `accrued_target after this payday - funded`.
- **Cap (5.5).** The irregular set-asides (`ceil(annualised / 12)` a month each) total at most `plan_setting.irregular_cap_bp` (the CF0 column, now carried by `PlanSetting` and the setting route; default 15%) of the **average monthly discretionary spend**: the last three FULL calendar months the history covers (a partly covered month is not used), outflows only, after the own-transfer pairing (a paired leg is a transfer and out), without pending rows or investments, and without the payments of the person's ACTIVE recurring items (their merchant key and account: fixed costs have their own line or reserve). No full month, no cap. Above the cap the largest bucket (per month, then `sid`) is `not reserved: over_cap`, one at a time until the total fits; a total exactly at the cap stays. `min_runway_periods` is the CF0 column too.
- **Paydays** come from the `pay_period` answer of either engine (the end of the period, then the primary income's own rule; 30-day steps without a regular income).
- **The person's edit wins everywhere.** An edited amount replaces the detector's range and the planned amount (a point for a monthly-or-faster item, plus or minus 15% for a longer one; for an irregular cost the edited amount is the amount **per year**, which is the bucket's weight), an edited month and day replace the detected season, and `recurring_set` writes the edited values into the columns too (a later `accept` keeps them). CF3's occurrence range and the reserve's planned amount read the same helper values.
- **Internal transfers and the ROLES part (corrects CF3).** The pairing hook of `_load_txs` ran only with `FINANCE_PLAN_CASHFLOW_ROLES` on, so with only `RESERVES` on the CF3 occurrences could see an unpaired own-transfer leg (an anonymous standing order matches by account) and the CF4 discretionary base would count it. `_load_txs` now takes `force_pairs`, which the three gated read routes (`/cashflow/recurring`, `/cashflow/occurrences`, `/cashflow/reserves`) and the `occurrence_set` op pass: they apply the same overlay without needing the ROLES part. A route-level test with ROLES unset checks both.
- **Not built, on purpose (CF5 or later):** rolling a reserve to the next due date once the current occurrence is paid, `manual_paid` or skipped (a bill paid early still shows its full need until the due date), updating the planned amount to the amount actually paid and the negative carry of a bill paid above plan (6.2), and the no-double-count move of an item from the stock `S` to the flow `R` (3.4) when it enters the period: they belong to the spendable computation of CF5, which is the first consumer of these figures.
- Writes (approved, audited, with a preview that says nothing is moved and no number changes): `reserve_set` (`set` or `clear`; only for an ACCEPTED item: a candidate never has a reserve; `sinking` for quarterly, semiannual and annual, `smoothed` for irregular) and `earmark_set` (on one of the person's accounts carrying the `savings` role, for a `sinking` reserve; amount 0 removes it; clearing the reserve forgets its earmarks). Route (hidden, behind `FINANCE_PLAN_CASHFLOW_RESERVES`, no new variable): `GET /cashflow/reserves`. Not in this slice: the "ricordati" nudges (6.5, they are trend alerts of CF7), the `not fully covered` check of an earmark against the account balance (CF5 reads balances), and the by-hand reserve.

### 19.4 CF5 as built: the spendable amount

- **Where it is computed.** `plan/cashflow_spendable.py` (pure: no store, no clock) holds `spendable()`, which returns BOTH figures from the same terms: `until_payday` (3.2: `safe = L - R - E - S - G - D - C - P`, the daily allowance and the pace check) and `month` (3.8). `plan/cashflow_spendable_read.py` feeds it from the stores. **Placement follows 10.1** (safe-to-spend arithmetic is Python, next to `afford.py`): there is no Rust op and no golden case for it (a parity golden «may move it later»). The test that held `afford(X=0, include_variable=false, buffer=0)` to it is in `test_plan_cf5.py`; it needs both to look at the same window, and afford's window is the next income, so the test puts an income item at the period end.
- **`afford.py`, `read_afford.py` and every B2 number are untouched.** The budget consumes the spendable month through ONE additive key: `GET /envelopes` gains `spendable {spendable_month_cents, allocated_flexible_cents, remainder_cents, source, estimate}` only when `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_PLAN` and the person's two switches are on, only for the current month, and only if the computation succeeds; otherwise the response is byte-identical (a test compares the bytes with the part off, the layer off and the computation failing). The pool is the one of `/cashflow/spendable`, never recomputed in the budget. The Allocation itself is CF8.
- **Route and gate.** `GET /cashflow/spendable` (hidden, 404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, **`FINANCE_PLAN_CASHFLOW_PLAN`** and the person's switches are on; no new variable: PLAN is the part 14.1 already lists). Money is whole cents. The answer carries every term with the bills, reserves, goals and debts behind it, `notes`, `stale`, `missing`, the engines that answered and `estimate: true`. Without a balance of the personal pool `until_payday` is null and `missing` says why; it is never zero.
- **`L` by role (3.9).** The accounts whose resolved cash class is `spendable`: with the ROLES part on, the person's tags decide (the union of pools, the most cautious class wins); an untagged account, or ROLES off, follows the stored `liquidity_role`. Household, savings and side-activity accounts are never in `L`. A balance on a joint account is the person's share (`attribution.scale_balances`, as the affordability does).
- **`R`, `S`, `P` (3.4).** `R` is built from the CF3 occurrences, not from afford's `DueItem`: only `expected` and `late` count (a late bill is still owed; `paid`, `changed`, `early`, `duplicate` and `skipped` are out, `suggested` and `review` are booked), from the personal pool's own bills (another pool's bill is said in `notes`, never counted), with `max(0, A - F)` for a reserve bill (`F` the earmarks). The move from the stock to the flow that CF4 left open is done here: a reserve whose next due date is inside the period (or whose bill is in `R`) counts in `R` and nowhere else; any other reserve counts in `S` as `earmarked_so_far` (the sinking-fund target at the end of the period, minus what is funded). The target is computed by the reader (`cashflow_reserves.sinking_accrued_cents`), not by `cf_reserve_plan`, so the Rust op and its golden are unchanged: the planned amount accrues EVENLY from the previous occurrence (one cadence before the due date) and carries forward, `planned * k / n` with `n` the pay periods of the cycle and `k` those up to the next payday (past periods counted from the typical period length). A 1 200 annual reserve due in December therefore holds 100 after the January payday and 700 after July instead of restarting from zero each period; the set-aside of this payday is the difference between the two targets. The larger of this target and the `cf_reserve_plan` one is used. The set-aside of this payday (the flow) is returned beside it. An irregular bucket has no date: one month of its capped set-aside is held per period, in `S`. `P` is the `manual_paid` decisions whose movement has not been matched yet.
- **Goals and debts.** `schema_plan_cf5.sql` (rollback twin; applied with the other plan files) adds to `finance.goal` `contribution_cents`, `contribution_kind` (`per_payday|per_month`), `linked_envelope_id` and, **a deviation from 14.2**, `recurring_sid` (the recurring item that IS the standing order, so a contribution counts once, in `G`, and its bill is not also in `R`: 3.4), and creates `finance.debt_terms` (`debt_plan` is CF13 and is not created). `plan/store_goal.py` is the store (`goalsrc`, memory twin and Postgres); a loan record of §922 (`finance.liability_terms`) is read when the table exists and is a debt unless the person entered the same `liability_id`. A per-payday contribution counts once in the period; a monthly amount with no date counts whole in a period of 25 days or more and as its share of 30 days (half up) in a shorter one; a debt counts when its next instalment (the linked item's, the loan record's or the day of the month) falls inside the period, and a linked item with nothing due in the period counts nothing. Approved writes (preview says nothing is moved, audited, idempotent, stale-safe): `goal_contribution_set` (an amount of 0 removes it) and `debt_terms_set` (`set` or `close`; only the person's own manual entries).
- **Household (3.9), counted once.** The person's recurring contribution is read from the paired own transfers personal -> household of the last three full months (a pool flow, never income or spending; it needs the pairing of CF1b), its usual day of the month and whether this month's has already left; it counts in `R` only when that day falls inside the period. Without one, the person's share of the household account's own monthly costs: **the attribution of books slice C** (an agreed or private percentage per account and category, `books.attribution.household_attr`, cut movement by movement) where `FINANCE_BOOKS_ATTRIBUTION` is on and the account has one, said in `notes` as «from your attribution»; else the assumed 50% (`assumed_bp: 5000`, «assumed 50%»; the equal default of a joint account counts as assumed). The forecast's household transfer reads the same figure. Never both. A transfer inside the personal pool (income <-> spending) is neutral; one to savings is a pool flow and is in no term here unless a goal contribution names it.
- **The month (3.8).** `income` is the confirmed income schedules landing in the calendar month (an irregular one is not counted and is said), `fixed` the personal pool's bills of the month with no accepted reserve and no goal or debt behind them, `reserve_set_aside` the monthly equivalent of each reserve (`per_month`, plus the irregular ones), `household` as above, goals (a per-payday goal times the paydays of the month) and debts, `activity_sweep` zero until CF14. The month is the calendar month of today; a pay-period-aligned month is not built.
- **Derived instead of stored.** `spend_used_bp` needs the opening safe amount; it is derived (`safe + variable spend since the start`: the bills that left the balance also left `R`), so `finance.cf_cache.opening_safe_cents` stays unused for now. `variable spend` is the 9.1 definition (after the pairing, without transfers, investments, pending rows and the payments of the active recurring items, personal pool only); the pace check uses the usual daily spend (mean, outlier-capped: a median day is 0 whenever most days are free of spending, which reads as "nothing usually spent") of the last three full months the history covers, none when it covers no full month. The field keeps its historical name `median_daily_variable_cents`.
- **Not built, on purpose.** The agent tool (12 lists it in CF5; the brief asks for hidden read routes and approved writes only, so the tool is CF12), `buffer` in the headline (3.2: it never is), the by-hand reserve, rolling a reserve after its payment, the full «from the activity» line (CF14; a fixed expected amount is CF5b), and the Allocation (CF8). The pay-period-aligned month and the per-account split of the personal pool (`split_personal`, forecast only) are CF5b.

### 19.5 CF6 as built: the cash forecast and the calendar

- **Placement and the golden.** `cf_forecast` is an op of **`eri-finance-engine`** (`src/cashflow.rs`, contract in `docs/dev/eri-finance-engine.md`), as 10.1 says: it is seeded and sampled. The part that is arithmetic, the **deterministic line** (`paths: 0`), has a Python reference, `plan/cashflow_forecast.py`, and both answer the same cases to the cent: golden kind `cf_forecast` in `shared/finance-match-golden/cases.jsonl` (generated by `gen.py` from the Python; read by `cargo test -p eri-finance-engine --test cashflow` and by `test_plan_cf6.py`; the file also holds the requests both sides must refuse). The seeded draws are the engine's alone and are held by Rust tests: the same request gives the same bytes at 1, 3 and 8 threads, `p10 <= p50 <= p90`, a collapse to the deterministic line when nothing is uncertain, the limits, per-pool results and a transfer that conserves the total.
- **Degradation, decided.** 10.1 says an engine that does not know the op leaves the Python side with «forecast not available»; it also says it must not use f64 maths. The Python line is integer cents, so the door (`plan/cashflow_engine.py`) answers with the deterministic line and says so: `engine: python`, `bands: false`, `paths: 0`; an unreachable engine, a refusal or an `unknown_op` are the same case. The only new variable is **`FINANCE_ENGINE_URL`** (a loopback address; empty = no engine; a non-local URL is ignored), documented in `docs/operate/finance-plan.md`.
- **Pools (10.9) are used from the start.** The request always carries `pools[]`: `personal` (the accounts whose resolved cash class is spendable, with the person's buffer), `household` (the shared account), `savings`, and `activity` where the rental accounts are not in the personal pool; with no role set the stored `liquidity_role` decides. Every occurrence is paid from the pool of ITS account (a bill of the shared account drains the household pool, not the personal one). A standing own transfer is a `transfers[]` entry: the household contribution (the observed recurring transfer, its day of the month, or, when none was seen, the assumed 50% share from the 1st, labelled), and a goal's contribution to the savings pool on payday (a per-payday goal at every payday, a monthly one once a month; with no savings pool it is a bill). A transfer inside one pool is neutral. A goal or debt that is the same payment as a recurring item is that item's bill, once.
- **Items, the one list.** Expected and late bills of CF3 (a late one leaves today; a window is cut at today), manual-paid bills the bank has not booked (a bill dated today), recurring income, the confirmed income schedules (their rule, the stream's typical amount, the schedule's jitter as the window, the stream's confidence as the probability, between 0.5 and 0.99; an irregular income is said and left out), debt minimums (the linked item's own bill, else the loan record's or the manual entry's next date, monthly; a debt with no date is said and left out) and the variable spend. The calendar (7) is built from **the same list** `assemble` hands to the engine (a test), by week, with the personal pool's expected balance at the end of the week. A reserve's set-aside is an earmark, never an outflow: `earmarked_cents` is its own line.
- **Variable spend (9.1).** The daily totals of the personal pool over the last 12 months (at most 800 days; less than a week of history means none, and the answer says so): outflows after the own-transfer pairing, without transfers, investments, pending rows and the payments of the person's active recurring items, a day with nothing counting as 0, bootstrapped by weekday.
- **Bands.** `low`, `expected`, `high` of the screen are `p10`, `p50`, `p90` (the deterministic line has the three equal). The seed is one per person and day (`sha1(person|day)`), so the same request in a day gives the same bytes. **Lowest day and the words (3.5):** the day of the lowest `p50` (and the same inside `min(pay period, 90 days)`), and `warning.level` `may_dip` (`p10` under the buffer), `below_buffer` (`p50` under it) or `below_zero`, with a sentence that is a statement about the forecast and does not say what to do. `first_below_buffer` is the first day whose `p10` is under the buffer with the share of the worlds under it in basis points. The buffer is only here (3.2): it is not in the spendable headline.
- **Route.** `GET /cashflow/forecast?days=7..120` (default 90), hidden, behind **`FINANCE_PLAN_CASHFLOW_FORECAST`** (the part 14.1 already lists; no new part) and the person's switches, 404 otherwise; money in whole cents; no write (everything it schedules comes from what the person already set). `plan_setting.forecast_horizon_days` (CF0) is the default of `days` since CF5b. The trend alerts and the year view (`cf_coverage`) are CF7.
- **Not built, on purpose.** Inflation of prices, a scheduled transfer with a range or a probability under 1 other than the income schedules, the per-account split of the personal pool (built in CF5b), the activity pool's own sweep (CF14), and a cache of the result (`finance.cf_cache` stays unused: the computation is cheap and nothing is stored).

### CF5b as built: the leftovers of CF5 and CF6 that need nothing else

Four person settings (all in `finance.plan_setting`, edited with the person's own `PUT /native/plan/setting`; `schema_plan_cf5b.sql` adds three columns, rollback `schema_plan_cf5b_rollback.sql`; `forecast_horizon_days` is CF0's). Every one is at its old value by default and the output is then byte-identical (a test compares the bytes).

- **`forecast_horizon_days`** (7..120, default 90). `GET /cashflow/forecast` without `days` uses it; an explicit `days` always wins. The column was created in CF0 and never read until now.
- **`month_mode`: `calendar` (default) or `pay_aligned`** (3.8). Pay-aligned is the pay period itself: from one payday to the day before the next (`period.start` to `period.end - 1`, labelled by the month it starts in); the payday that OPENS the period funds it. `GET /cashflow/spendable` then returns `month.window {mode, from, to}` (absent in calendar mode) and the lines of the month are counted over that window; `until_payday` and every cash-based number are untouched. A period with no day in it (a payday not yet seen) falls back to the calendar month.
- **`activity_sweep_cents`** (0 = off): the «from the activity» line of 23.5, the part that needs no activity ledger. A fixed monthly amount the person expects from a side activity to their personal pool: it is its own line of the month plan (`lines.activity_sweep`) and `lines.activity_sweep_landed` says how much of it has already landed in the window (a paired own transfer from an activity account to the personal pool, 24.1). In cash terms it counts only once it has landed (the balance of the personal pool already holds it), so `until_payday` is untouched. With no side-activity account it is not counted and says so in `notes`. **Not built** (they need the activity ledger, CF14): `net_of_month`, the percentage form, `after_reserves` and the tax reserve.
- **`split_personal`** (false by default, 3.9). Only the FORECAST changes: the accounts tagged ONLY as income form the pool `personal_income`, every other account of the personal pool stays in `personal` (kind `personal` for both); the salary lands in the income pool, bills and the variable spend leave the spending pool, and the person's standing top-up (the own transfers `personal_income` -> `personal` of the last three full months, as a monthly transfer on its usual day) joins them as the transfer `top_up`. A split with no top-up seen says so in `notes` (the spending pool may look short). The spendable amount does not split: `L` is the cash the person has, so it stays the merged one. A bill or a household contribution paid from an income account is still placed in the spending pool (said here, not modelled). The engine ops are unchanged (two pools of the same kind are allowed); golden case `two-personal-pools-and-a-standing-top-up`.

### CF14 as built (first slice): the activity ledger, data model and read path

- **Flag.** `FINANCE_PLAN_CASHFLOW_ACTIVITY` (the part 14.1 already lists), **off by default**, plus the master, `FINANCE_PLAN_CASHFLOW` and the person's switch; 404 otherwise. Nothing else changes: an activity pool is never in the personal spendable amount (23.2) and this slice feeds no existing number.
- **Data.** `schema_plan_cf14.sql` (rollback `schema_plan_cf14_rollback.sql`): `finance.side_activity` (named so because `finance.activity` is the portfolio journal), `side_activity_category` (kinds `income|cost|tax_reserve|capital`), `side_activity_assign` (a transaction of the person belongs to at most one activity: `person` is added to the key) and `side_activity_tax_rule` (`amount_cents` is added for the interim `fixed_per_period`). The sweep table of 14.2 is not created yet. Ids, keys, basis points and cents only. Store: `plan/store_activity.py` (memory twin and Postgres, person scope on every call).
- **Ledger.** `plan/cashflow_activity.py`, pure and integer: what belongs to the activity is the movements of the accounts tagged `side_activity` and bound to it (the `activity_id` of the role, CF1b) plus any movement assigned to it; an assigned movement takes its category's kind, an uncategorised one is income when a credit and a cost when a debit; own transfers and pending movements are neither; `capital` is its own column (an outlay is positive); a `tax_reserve` category is money already set aside and is not counted. Per month and per year: income, costs, net, capital, the interim tax reserve (`none`, `percent_of_net` of a positive net half up, `fixed_per_period` for a month with activity; `computed` answers `null` and says so, it is CF20's) and the categories behind them.
- **Routes** (hidden, read only): `GET /cashflow/activities` and `GET /cashflow/activities/{id}/ledger?months=1..36&to=` (default 12 months to today; another person's activity is a 404).
- **Approved writes (CF14b).** `plan/ops_activity.py`: `activity_create`, `activity_category_set`, `activity_assign`, `activity_unassign`, `activity_rule_set`, `activity_rule_clear`, `activity_tax_set`. Same op contract and card flow as every plan write (`native/plan/{prepare,write}`; the `activity_` prefix maps to the cash-flow layer and the ACTIVITY part, so they answer 404 until `FINANCE_PLAN_CASHFLOW_ACTIVITY` and the person's switch are on). Idempotent, a moved revision is `StaleRequest`, each audited with its own action. They are in `CASHFLOW_OPS` of brain-assist so a card can carry them; the agent has no tool for them (CF12). Create refuses a second active activity with the same label; assign checks the movement is the person's, refuses own transfers and says «moves from X»; `activity_unassign` is its inverse. An **assignment rule** is persistent: the condition tree of the rule engine (`plan/rules.py`, validated by it, stored in `finance.side_activity_rule`, `schema_plan_cf14b.sql`, rollback `schema_plan_cf14b_rollback.sql` which runs BEFORE the cf14 one), a category key and a priority; `prepare` counts the matches of the last 400 days. A movement belongs to at most one activity: a by-hand assignment beats every rule, and a movement assigned by hand elsewhere or claimed by the rule of an OLDER activity is not counted again. The tax rule takes `method`, `rate_bp` (percent only) and `amount_cents` (fixed only); no free text.
- **The activity's reserves, forecast pool and per-role report (CF14c).** `plan/cashflow_activity_plan.py`, pure and integer; two hidden read routes behind the same flag: `GET /cashflow/activities/{id}/plan?months=1..24` and `GET /cashflow/role-report?month=YYYY-MM`. *Reserves (23.3):* a `cost` category that shows up in fewer than 6 of the last 12 months is lumpy (property tax, insurance, a repair) and gets a reserve of its twelve-month total over twelve, half up, per month; a category that recurs is a regular cost and gets none; the tax reserve is the interim one (year to date). The detector of 5 is not reused: it runs on the personal pool's recurring items, and the activity ledger is categories, so the rule above is the whole detector for the activity. *Forecast:* the twelve-month averages carried forward (income, net), the tax set-aside, the cash of the activity's own accounts growing by the net, the money held for tax apart (it resets in January) and `free` = cash - held; `sweepable_per_month_cents` = net after tax, never negative, is a SUGGESTION: no scheduled transfer is created and no table added (the fixed `activity_sweep_cents` setting stays the only sweep). Less than 3 months of history, an unknown balance and `computed` tax are said in `notes`. *Per-role report (23.6):* per role of the person's accounts, money in, out, net and movements of one calendar month, own transfers apart (`transfers_cents`), an account with several roles counted under each (said), plus each activity's own income, costs, net and tax reserve. The monthly report of CF9 is not on main yet (#450): this is its own route so CF9 can embed it later. A test pins that no personal number (spendable, forecast, year) imports the activity modules (23.2).
- **The web page (CF15, activity part).** «Attività» (`#/activity[/id]`, lights up «Budget e cassa», reached from «Conti e ruoli» and the palette): the list of activities with a create form; the ledger by month (income, costs, net, tax reserve) with a table alternative; the reserves and forecast card; the tax rule form (percent as basis points, fixed amount in cents, integer parsing only); categories; assignment rules (a merchant, or a word of the description); and the month by role. Writes are the five `activity_*` ops of CF14b through `plan/prepare` then `plan/write`; the page is read again after each one. The view proxy of brain-assist allows `cashflow/activities`, `cashflow/activities/{n}/ledger|plan` and `cashflow/role-report` (and the `months` query key) and nothing else. `GET /cashflow/activities` now also carries each activity's categories, rules and tax rule. Italian and English strings under `finance.activity.*`; demo data in `js/finance/demo-activity.js`. «Conti e ruoli» (role chips, setup, pairs) was already built in CF1/CF1b. **Not built:** assigning one movement by hand from the web (needs a movement picker; the op `activity_assign` exists), the apps (Kotlin), and the spendable breakdown by account.
- **Not built yet (the next slices of CF14):** the sweep as a scheduled own transfer and the percentage form, and the personal forecast's one-line summary of the activity (Year 9.4).

### CF13 as built: the goal and debt what-ifs (Appendix A)

- **Engine ops and the reference.** `cf_goal_eta` and `cf_debt_payoff` are ops of `eri-finance-engine` (`src/appendix.rs`, contract in `docs/dev/eri-finance-engine.md`); both are deterministic and integer (no `f64`, half away from zero), so the Python reference `plan/cashflow_appendix.py` and the Rust op answer the same cases to the cent: golden kinds `cf_goal_eta` and `cf_debt_payoff` in `shared/finance-match-golden` (`cargo test -p eri-finance-engine --test appendix`, `test_plan_cf13.py`). Because nothing is seeded, the routes answer from the Python reference and do not need `FINANCE_ENGINE_URL`. The reference figures of A.2 come out exactly (80 months and 2,915.82 baseline; snowball 35 and 1,117.29; avalanche 34 and 967.79) and a test holds them.
- **Conventions fixed by the build.** Goal: the balance earns `round(balance x annual_rate_bp / 3 650 000)` each calendar day on the balance at the START of the day, a contribution lands at the END of its payday, the ETA is the first day the balance reaches the target. `required_per_payday_cents` is the closed form `ceil(gap / paydays)` at rate 0 and the least integer that reaches the target on the same simulation otherwise (so it is exact against the simulation rather than a floating closed form). Debts: snowball takes the smallest CURRENT balance each month; what an extra cannot use cascades to the next debt of the order; a debt with a minimum under its interest and nothing reaching it is `never_amortises`; `due_day` is accepted and validated but does not move any payment (the plan is by month).
- **Routes (hidden, read only, `FINANCE_PLAN_CASHFLOW_APPENDIX` and the person's switch; 404 otherwise; money in whole cents).**
  - `GET /cashflow/goals/{goal}/whatif?target_cents=&current_cents=&contribution_cents=&kind=&extra=&annual_rate_bp=&target_date=&months=`: `goal` is the id of one of the person's goals (404 otherwise); `target_cents` and `current_cents` come from the caller (the Goals screen already has them; the goal store holds the contribution and the date, not the progress); `contribution_cents`, `kind` (`per_payday|per_month`) and `target_date` default to the goal's own; `extra` is a comma separated list of cents (at most 20); `months` (1..120, default 36) is how far the paydays are read. Paydays are the dates of the CONFIRMED primary income schedule (a `per_month` goal takes the first of each month); with none, the next payday of the pay period and a month apart, with a note. Answer: `{capability, unit, estimate, today, target_cents, current_cents, contribution_cents, annual_rate_bp, paydays (count), eta, periods, final_cents, target_date, required_per_payday_cents, what_if[{extra_cents, eta, periods, final_cents, days_saved, required_per_payday_cents, gap_per_payday_cents}], kind, goal, notes[], basis}`.
  - `GET /cashflow/debts/whatif?strategy=&extra_cents=&roll=&order=&max_months=`: the person's active debts that have a balance (a manual entry or a loan record of §922; one without a balance is returned in `skipped` with the reason, never guessed; a quarterly or yearly instalment is its monthly equivalent, said in `notes`). What is not in the query comes from the saved plan, then the defaults. Answer: the op's result (`start, strategy, extra_cents, roll_freed_minimums, max_months, debts[{id, payoff_month, payoff_months, interest_cents, status}], closure_order[], totals{months, interest_cents, all_paid}, baseline{...}, months_saved, interest_saved_cents, schedule[{month, interest_cents, paid_cents, balance_cents, balances[{id, balance_cents}]}], schedule_truncated, estimate}`) plus `skipped[]`, `notes[]`, `saved_plan` (or `null`) and `basis`; with no usable debt `debts: []` and a note.
- **The one write: `debt_plan_set`** (generic `POST /native/plan/prepare` and `/write`; the part it needs is `APPENDIX`, not `PLAN`): `{action: "set", strategy, extra_cents, roll_freed_minimums, order[]}` or `{action: "clear"}`; preview, idempotent, stale-safe (`rev`), audited (`debt_plan_set`, `debt_plan_clear`). One row per person in `finance.debt_plan` (`schema_plan_cf13.sql`, rollback `schema_plan_cf13_rollback.sql`). **Saving the plan changes no number of the spendable amount**: `D` holds the minimums only; the extra is shown, and counts in `G` only when the person enters it as a goal contribution (A.2.2). A web client that lists the cash-flow ops by hand (the screen allow-list of the brain-assist proxy) must add `debt_plan_set` to it.
- **Not built, on purpose.** The attributed share of a joint debt (A.2.1: the debt store holds the share it holds today), a chart (the screens draw it from `schedule`), interest-rate changes over time, and the agent surface (CF12).

### 19.6 Web screens as built: «Budget e cassa»

- **One zone, two tabs, the history stays.** Web menu «Flussi e budget» is «Budget e cassa» (`#/flows`); the phone tab bar of the web app says «Budget». The tabs are links: «Questo mese» (`#/flows/month`), «Cassa e anno» (`#/flows/cash`) and «Flussi», which opens the classic history views (`#/legacy`) unchanged. «Conti e ruoli» is `#/roles`, reached from the zone and from the palette, and lights up the same menu item.
- **Reads** (all through `/v1/finance/view/cashflow/*`, which the proxy forwards since the screens' PR; `forecast` takes `days`): `spendable`, `forecast`, `reserves`, `recurring`, `occurrences`, `roles`, `transfers`, `period`, plus `envelopes` for the split and `native/plan/setting` for the alerts. A part that answers 404 says «not turned on for you yet» in place; with every part off the zone shows one quiet message. Money speaks cents in `spendable`, `forecast`, `_cents` fields; euros in `reserves`, `occurrences`, `recurring`, `transfers`: the adapters (`cash-model.js`) return cents everywhere.
- **Writes** are the person's own screen edits: `plan/prepare` then `plan/write` with the frozen revision (`role_set`, `role_clear`, `pair_confirm`, `pair_clear`, `occurrence_set`, `recurring_set`, `reserve_set`, `earmark_set`, `goal_contribution_set`) and `PUT plan/setting` for the trend alerts. The proxy lists these in `CASHFLOW_OPS`, separate from `PLAN_OPS`: the agent tools and the card executor did not grow. After a write the part is read again and the result is said in a live line; a person who requires phone approval for every change is told so (403) and nothing is written.
- **Not on the screens, on purpose.** `debt_terms_set` is not offered: a debt's minimum payment is part of the debt's own record (kind, rate, due day, balance), and a screen that only knows the minimum would overwrite the rest. The Allocation editor of 12 is built since 19.10; where its read is off the split by envelope stays read-only here, as before. No buffer line is drawn in the projection because the read does not carry the buffer; the warning is the server's level, worded by the screen.
- **Accessibility.** Every chart has a text label, a legend with a word per mark, a keyboard crosshair (arrow keys) and a table in a `<details>`; the lowest day is a ring plus a label, never a colour alone; every state (late, at risk, paid) has an icon and a word. Hidden amounts are masked at the formatter, so no figure reaches the text, a label or a tooltip.

### 19.7 CF7 as built: the year view and the trend alerts

- **Placement.** `cf_coverage` is an op of **`eri-finance-engine`** (`src/cashflow/coverage.rs`, a child of the forecast module: it reuses its item compiler, pools, transfers and draws over a horizon of up to 600 days; contract in `docs/dev/eri-finance-engine.md`), as 10.1 says. Its **deterministic line** (`paths: 0`) has a Python reference, `plan/cashflow_coverage.py`, and both answer the same cases to the cent: golden kind `cf_coverage` in `shared/finance-match-golden/cases.jsonl` (`gen.py`; `tests/cashflow.rs` and `test_plan_cf7.py` read it; the file also holds the requests both must refuse). The seeded percentiles are the engine's alone, held by Rust tests (same bytes at 1, 3 and 8 threads, ordered, a collapse to the line, limits). Degradation is that of CF6: `plan/cashflow_engine.coverage` answers with the deterministic line and says so (`engine: python`, `bands: false`) when the engine is absent, refuses or does not know the op.
- **Trend (9.1, 9.5).** The projection uses the last three FULL months of the personal pool's variable spend (monthly totals after the own-transfer pairing, without transfers, investments, pending rows and the payments of active recurring items): their median plus the slope `(c - a) / 2` a month, damped by half beyond three months, never below zero. Fewer than three full months: no variable spend, said in `data_gaps`.
- **Which expenses are big (9.4).** Every accepted reserve (a quarterly, semiannual or annual item with `reserve_mode: sinking`, one entry per occurrence in the months, only the first carrying the earmarks) and any confirmed dated item whose high amount reaches `big_expense_ratio_bp` (default 5000, i.e. 50%) of the monthly spendable of CF5 (when the `PLAN` part is off or the computation fails there is no threshold and only the reserves are big). The other confirmed items are repeating bills of the months; a weekly item enters as its monthly equivalent; an irregular bucket enters as its monthly set-aside (the cap of 5.5 is the reserve screen's, not applied here); income, the household contribution, the goal contributions and the debt minimums are the items of the cash forecast (`cashflow_forecast_read.assemble`, the same list). A late bill and a bill marked paid but not yet booked are owed today.
- **Margins and statuses (9.5).** The cash of the item's PAYING pool the day before its window starts, minus that pool's buffer, plus the funds earmarked for it; `margin = cash - high`; `short` when the median margin is negative, `watch` under 20% of `high` or when the 10th-percentile margin is negative, else `covered`. Drivers (`variable_trend`, `earlier_big_expense`, `income_below_plan`) with their effect in cents, and the three levers with their arithmetic (`extra_per_payday_cents` for the paydays before the date, `max_variable_per_day_cents`, `shift_days`) come from the engine, never from a model; the screen's text is built in code from them and does not recommend.
- **Alerts (9.5, 6.5), `plan/cashflow_alerts.py`, pure.** Items are the big expenses of the year view (`trend:<id>`) and the reserves `behind` their plan within `reserve_lead_days` (`reserve:<sid>`, the nudge of 6.5: the same state, the same cap, the same quiet hours, no second pipeline). Thresholds: `short` within 180 days, `watch` within 90, any item not covered within 30, `short` within 3; repeat only on a worse status, a threshold further on, or 14 days with the item still not covered; one «back on track» after a notice and a recovery; a snooze (`alert_snooze`, an approved op with a preview that says no number changes, audited, stale-safe) silences an item until its date. **Quiet hours** (`plan_setting.quiet_from`/`quiet_to`, default 21:00-08:00, in `tz`, UTC without one): nothing is sent, the 3-day notice included; what is due waits and goes out as ONE digest after the window; at most `alert_daily_cap` (2) notifications a day, counted as distinct send times, so the items of one digest count once. **Off until the person turns it on** (`notify_trend`, `notify_reserve`): the derived cards are always returned. The digest says the item, the date and the numbers, never an account, and carries the «estimate» label.
- **Delivery.** `POST /cashflow/alerts/run` is one pass for the caller: it decides, sends ONE digest through brain-assist's notify (`FINANCE_NOTIFY_URL`, `FINANCE_NOTIFY_TOKEN_FILE`, the `AssistNotifier` of the sync job) and stores the rows of `finance.alert_state` ONLY when the digest was delivered, so an undelivered one is retried at the next pass and a delivered one is never repeated. The finance-agent has no per-person credential of its own, so the nightly and after-sync call is made by the host through the finance tool path of brain-assist, which carries the person; nothing in this repository schedules it.
- **Schema.** `schema_plan_cf7.sql` (rollback twin; applied with the other plan files): `plan_setting` gains `notify_reserve`, `alert_short_days`, `alert_watch_days`, `alert_final_days`, `alert_last_days`, `alert_daily_cap`, `alert_repeat_days` (each with a CHECK); `alert_state` gains `last_threshold` and `snoozed_until`. `PlanSetting` also carries the CF0 columns that had no field yet: `tz`, `reserve_lead_days`, `big_expense_ratio_bp`. All of them go through `PUT /native/plan/setting` (extra fields refused, values range-checked).
- **Routes (hidden, off by default, 404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, the part and the person's two switches are on; money in whole cents, `estimate: true`).**
  - `GET /cashflow/year?months=` (`YEAR`; 1 to 18, default 12): `{capability, unit, as_of, engine, bands, estimate, assumptions, months, big [{id, ref, label, kind (reserve|big), reserve, window [from, to], days, expected_cents, low_cents, high_cents, probability_bp, pool, funded_cents, cash_at_date_p50_cents, cash_at_date_p10_cents, margin_p50_cents, margin_p10_cents, status, monthly_set_aside_needed_cents, first_short_month, drivers [{kind, cents_per_month, effect_cents}], levers {need_cents, extra_per_payday_cents, max_variable_per_day_cents, shift_days} | null, explanation {status, text, why [..], short_by {p50_cents, p10_cents}, options [{kind, text, ...}]}}], month_strip [{month, big_total_cents, count}], pools [{id, kind, months [{month, date, p10_cents, p50_cents, p90_cents}]}], skipped, buckets, stale, data_gaps, notes, threshold_cents, basis}`.
  - `GET /cashflow/alerts` (`YEAR` and `ALERTS`): `{setting {notify_trend, notify_reserve, quiet_from, quiet_to, tz, short_days, watch_days, final_days, last_days, daily_cap, repeat_days, reserve_lead_days}, quiet_now, cards [{ref, kind, label, date, days, status, level, text}], due [ref], back_on_track [ref], deferred {reason (quiet_hours|daily_cap), until} | null, state [{item, last_status, last_sent_at, last_margin_cents, threshold, snoozed_until}], basis}`.
  - `POST /cashflow/alerts/run` (same gate): `{enabled, delivered, items, back_on_track, deferred, cards}`; with both switches off it returns `enabled: false` and sends nothing.
  - Write: the approved op `alert_snooze {item: "trend:<id>"|"reserve:<id>", until: "YYYY-MM-DD"|null}` through `native/plan/prepare` and `native/plan/write` (at most 400 days). Thresholds, quiet hours and the switches are the person's own settings (`PUT /native/plan/setting`). The agent tool for proposals is CF12 and is not built.
- **Not built, on purpose.** A cache of the year view (`finance.cf_cache` stays unused), the per-account split of the paying pool (`split_personal`), the activity pool's sweep (CF14), more than one occurrence per `big` entry in the engine (the caller lists each occurrence), the host's scheduling of the run route, and the agent tool (CF12).
### 19.8 CF8 as built: the Allocation of the spendable month

- **Placement.** Python, as 10.1 says (sums and one deterministic proportional reduction, held to a golden): `plan/cashflow_distribute.py` is pure integer arithmetic, `plan/cashflow_allocation_read.py` builds the screen's answer, `plan/ops_allocation.py` holds the two writes and `view/cashflow_allocation_routes.py` the route. The golden kind is **`cf_distribute`** in `shared/finance-match-golden/cases.jsonl` (generated by `gen.py`, read by `test_plan_cf8.py`; the Rust crates do not read it, so there is nothing to keep aligned there: no Rust op was added). Properties on random cases are tested too (the sums are exact, no target goes below its floor, the order of the rows is irrelevant).
- **One source of truth, no new table.** The pool is `spendable_month` of CF5 (`/cashflow/spendable`, never recomputed here); the targets are the FLEXIBLE envelopes' own month targets (`envelope_period.target`, written with `store.set_override`; a target equal to the envelope's base target removes the override). Fixed envelopes, reserves, goals and debts are not envelopes of this screen: they are already deducted from the pool, and `allocation_set` refuses any id that is not an active flexible envelope of the person. A reserve's set-aside is never taken from an envelope to make the plan fit.
- **Remainder and banner (12).** `remainder = pool - sum(targets)`, shown live and never forced to zero (a positive one is `unassigned_cents` and may stay). When the targets exceed the pool the answer carries a `banner` («your allocation is X above your spendable month») with two choices: `reduce_proportionally` (with the plan as a preview, `fits`, `unfit_cents`) and `edit_by_hand`. Nothing changes silently.
- **Reduction.** `reduce_proportionally(pool, rows)`: the excess is taken from what each envelope can still give, its target above what is already spent this month (a target never goes below what is spent), in proportion to that room, exact to the cent by the largest-remainder rule (ties to the smaller id), no envelope gives more than its room. When even the floors do not fit, the plan stops at the floors and says by how much (`unfit_cents`). A pool at or below zero is read as it is.
- **Suggested split (12).** The median monthly spend of each flexible envelope over the last three full months, **scaled down** to the pool by largest remainder when the medians would not fit, left as they are when they do (a suggestion; `suggestion.applied` is always false: nothing applies it but the person through `allocation_set`).
- **Only the current month has a pool.** Another month shows the targets with `pool_cents: null` and no banner; the writes refuse a month other than the current one.
- **Route (hidden, off by default; 404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_PLAN`, the envelopes feature `FINANCE_PLAN_ENVELOPES` and the person's two switches are on; no new variable).** `GET /cashflow/allocation?month=`: `{capability, unit, estimate, month, current, pool_cents | null, allocated_cents, flexible [{id, name, target_cents, spent_cents, available_cents, suggested_cents | null}], remainder_cents | null, unassigned_cents | null, over_cents, banner {text, over_cents, choices [{kind: reduce_proportionally, operation: allocation_reduce, fits, unfit_cents, preview [{id, target_cents, new_cents}]}, {kind: edit_by_hand, operation: allocation_set}]} | null, suggestion {scaled, total_cents, applied} | null, basis}`.
- **Writes (approved: `native/plan/prepare` then `native/plan/write`, audited, idempotent, stale-safe; the revision covers the targets, the spending and the pool).** `allocation_set {month?, targets: [{id, target_cents}]}` (1 to 60 flexible envelopes; the preview says the old and new targets and where the allocation stands against the pool, without forcing it) and `allocation_reduce {month?}` (refuses when the allocation fits, or when the pool cannot be computed). The single editor of a month's targets is this screen; «Budget e buste» keeps the definitions and shows the amounts read-only (0.1): `limit_set` with a month keeps working for existing callers.
- **Not built, on purpose.** The agent tool (CF12), the rollover rule's interaction with an override (it is the envelope's own, 12), and a reduction of more than one month.

### 25.11 CF16 first slice: what is built (flag `FINANCE_PLAN_CASHFLOW_INCOME`, off)

- **Data** (`schema_plan_cf16.sql`, rollback twin): `income_source`, `income_version` (a version is never edited: a raise adds one with a later `valid_from`), `income_component` (`bonus|overtime|allowance|extra_month|other`, `fixed|variable`, expected net with a low and a high, an optional month, a probability in basis points) and `income_share` (the basis points of a source that belong to each person of a pair or household; they sum to 10000 and the owner is one of them). The slice stores no document, extracted field or employer name beyond the person's own label: those are the later slices.
- **Pure module** `plan/cashflow_income.py`, integer cents and basis points, half up: the validators of 25.3 that need no document (net = gross - deductions within `max(1.00, 0.5%)`, tax withheld within the deductions, currency, components, duplicate start date, order, a change above 25% flagged as a warning), the pay-date calendar (monthly on the anchor day, weekly, biweekly), the split of an amount between people by largest remainder (the parts add up to the cent whoever asks; a tie goes to the owner), and `view`: a person a source is only shared with sees their share and nothing else (no label, gross, components or the other shares).
- **Forecast.** `forecast_items` makes the income items of `cf_forecast`: the fixed net as a certain item on each pay date, every component as its own item (a variable one with its band and probability, an extra month once, in the month it lands). `cashflow_forecast_read.assemble(income_model=...)` takes them in place of the income guessed from the transactions (25.4a: a confirmed version wins); with no version nothing changes.
- **Tax reserve on income (interim, 27.4).** `annual_incomes` builds the engine's `incomes` for the income year from the model (the person's share of every pay date of the year, an extra month or a bonus taxed in the ratio of the pay it comes with, the withholding of the version); `tax_reserve` asks the tax module (`tax/service.read(..., incomes=...)`, so the Rust engine and the shipped pack of the person's country) and returns the engine's monthly and planned reserve. The balance becomes a bill of the personal pool on the window the pack gives (a refund is not counted: 9.3). With no engine, profile or pack there is **no figure**; only if the person set a stop-gap percentage is that percentage of the average monthly net used, labelled `interim_percent`. No tax value, country or rule is in this code.
- **Not built, on purpose.** The stop-gap percentage is a parameter of the function but no setting stores it yet; the writes (create a source, confirm a version, set shares) are store methods with no approved op yet; ingestion from documents, review screens, expected-credit rows and reconciliation (CF17), reimbursements (CF18), the Rust `incomes` process with delay and bootstrap draws and the locale-pack loader (CF19), the monthly reserve in the spendable amount.

### 19.9 CF9 as built: the monthly report and the best month

- **Placement.** Python, as 10.1 says (sums over the person's own movements): `plan/cashflow_report.py` is a pure function of its parameters (the same one backs the screen and, later, the agent tool of CF12); the route is `view/cashflow_report_routes.py`. It is held to the golden kind **`cf_report`** in `shared/finance-match-golden/cases.jsonl` (generated by `gen.py`, read by `test_plan_cf9.py`; the Rust crates do not read it, so there is no Rust op to align) and to properties on random data (every figure is a sum of cents, `kept = in - bills - spending`, the donut adds up, the order of the rows is irrelevant). No schema, no write, no new variable.
- **Definitions (17).** Per month, for the person's PERSONAL-pool accounts (the roles of 3.9 when the `ROLES` part is on, else the stored liquidity role) and after the own-transfer pairing: `in_cents` (money coming in; a refund is income here), `bills_cents` (the payments of the person's ACTIVE recurring items: the same merchant key on the same account), `spending_cents` (every other outflow), `kept_cents = in - bills - spending`. A transfer, an investment and a pending row are neither income nor spending; a movement on another account is not counted. `recurring_share_bp = bills / in` in basis points (half up; null with no income). `set_aside_cents` is the monthly equivalent of the accepted reserves plus the irregular buckets, **a plan, shown for the current month only and never in `kept`** (the cash stays where it is: there is no history of a virtual set-aside); null without the `RESERVES` part.
- **Best month.** The month with the highest `kept` among the **full** months that have a movement (ties to the latest). The current month and a month the history does not cover entirely (the first one) are `full: false` and never win; with no covered month `best_month` is null.
- **Donut and trend.** `by_envelope` per month and `donut` for the window: where the money went (bills and spending) by envelope, the uncategorised part first (`_uncategorised`), then by amount; an envelope matches a movement by category; without the envelopes feature everything is uncategorised. `trend` is `kept` and the recurring share month by month.
- **Route (hidden, off by default; 404 unless the master flag, `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_PLAN` and the person's two switches are on).** `GET /cashflow/report?months=` (1 to 24, default 12; the last month is the current one): `{capability, unit, estimate: false, as_of, months [{month, full, current, in_cents, bills_cents, spending_cents, kept_cents, recurring_share_bp | null, set_aside_cents | null, by_envelope [{id, name, cents}]}], best_month {month, kept_cents} | null, donut {total_cents, parts [{id, name, cents, share_bp}]}, trend {kept [{month, cents}], recurring_share [{month, bp}]}, set_aside_note, basis}`. Whole cents, read only.
- **Not built, on purpose.** The agent tool (CF12), a per-activity report (CF14 uses the same pairing), and a history of set-asides.

### 19.10 CF8 and CF9 on the screens (web and apps)

- **Reads and writes.** The proxy forwards `cashflow/allocation` (`month`) and `cashflow/report` (`months`) and lists `allocation_set` and `allocation_reduce` among the screen-only `CASHFLOW_OPS` (still not agent tools or card-executor ops). The apps and the web call the same two steps as every other edit: `plan/prepare`, then `plan/write` with the frozen revision. `allocation_set` carries only `targets [{id, target_cents}]`; `allocation_reduce` carries nothing (the month is always the current one).
- **Placement, no new tab.** Both live in «Questo mese» (web) and in the Month screen of the Budget tab (apps). The **Allocation card** takes the place of the old read-only split card while `cashflow/allocation` answers, and the old card stays as the fallback when that read is off (404), so nothing is removed. The **report card** is the last card of the same screen, with a 6, 12 or 24 months selector.
- **Allocation.** One field per flexible envelope, a live line (spendable month, assigned, remainder) that follows what is typed, and the banner only when the targets exceed the pool: its words are built from the numbers, never taken from the server's sentence. The banner has the two choices of 12: «reduce in proportion» (the plan is listed BEFORE the click, one line per envelope that moves, and a note when even the floors do not fit; the click is the approval) and «edit by hand» (focuses the fields). A positive remainder is «unassigned» and raises nothing; without a pool nothing is compared and the reduction is not offered; another month is read only. The suggested split only fills the fields, nothing is written until the person saves. With amounts hidden the fields start empty (an empty field means unchanged) and the suggestion is disabled, because it would show numbers.
- **Report.** The best month is the server's; a partial month (the current one, or one the history does not cover) is shown and labelled, never best; the recurring share is a dash with no income; the set-aside is a line of its own for the current month and is not in «kept». The chart (in against bills and spending) and the donut each have their table.
- **Off by default.** No client flag: both cards follow the server (`FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_PLAN`, the envelopes feature for the Allocation, and the person's two switches, all off by default); a 404 hides the card.

## 20. Implementation plan: small PRs

Each slice is one branch, one PR, flag off, contract regenerated where it changes, invented-data tests, CI green. Hours include tests and docs. Order below is dependency order; slices in the same row are parallel.

| Slice | Content | Hours | Depends |
|---|---|---|---|
| CF0 | flags (incl. `ROLES`), `plan_setting` columns, **`account_role` table with rollback**, `cf_cache`, `alert_state`, empty routes (`capability off`), contract skeleton | 10 | - |
| CF1 | `pay_period` op **from the income-role accounts**, `account_roles` suggestions op, setup backend («Conti e ruoli»), income schedule, Python wiring, goldens | 22 | CF0 |
| CF1b | **internal-transfer pairing** (24.1) and the multi-role schema change (24.5a): matcher op, manual-confirm queue, `account_role` uniqueness | 18 | CF1 |
| CF2 | detector extension (annual drift, irregular, seasonality, ranges) **and the regularity profile**, review queue backend, decoy fixtures, threshold report | 26 | CF0 |
| CF3 | `expected_occurrence`, `expected_match`, mark-as-paid overlay, late/missing/changed states | 20 | CF1, CF2 |
| CF4 | reserve envelope kind, `cf_reserve_plan`, earmarks, «ricordati» nudges | 20 | CF2 |
| CF5 | **spendable** (role-aware: personal pool, household share, own-transfer neutrality) (computed once, consumed by the Allocation): month and until payday, `G`, `D`, `S`, `P`, daily allowance, `goal.contribution_cents` and debt minimum source (`debt_terms`), route (the agent tool moves to CF12) | 24 | CF1, CF3, CF4 |
| CF6 | `cf_forecast` with per-pool results, calendar, lowest day and warning (built: 19.5) | 30 | CF1, CF3 |
| CF7 | `cf_coverage` evaluated on the paying pool, year view, trend alerts, thresholds, quiet-hours delivery (built: 19.7) | 34 | CF4, CF6 |
| CF8 | distributing the spendable month (Ripartizione), banner and proportional reduction (built: 19.8) | 12 | CF5 |
| CF9 | monthly report, best month, trend (built: 19.9) | 10 | CF3 |
| CF10 | web screens inside Budget and cash: the two tabs (This month: Spendable, Allocation, Regularity; Cash and year: Projected cash, Reserves, Year) and the one-line spendable on Today | 36 | CF5-CF9 |
| CF11 | app screens (shared Kotlin core), localised strings | 28 | CF5-CF9 |
| CF12 | agent surface (cards, tools), notifications, instruction budget | 8 | CF5-CF8 |
| CF13 | Appendix A: goal what-if (`cf_goal_eta`) and debt payoff (`cf_debt_payoff`), low priority | 20 | CF5 |
| CF14 | **activity ledger** (rental sub-ledger, categories, interim tax-reserve default, optional sweep, per-role reports) | 28 | CF1, CF4 |
| CF15 | screens «Conti e ruoli» (role chips, setup, spendable breakdown by account) and the activity page, web and apps | 16 | CF1, CF5, CF14 |
| CF16 | income model: data, ingestion backend, validators (25) | 26 | CF1, CF3 |
| CF17 | income review screens, expected credits, reconciliation | 22 | CF16 |
| CF18 | reimbursements and net cost | 14 | CF16 |
| CF19 | engine income process, locale-pack loader | 16 | CF6, CF16 |
| CF20 | ERI Fiscale core: profile and residence, parameter-set loader, `tax_estimate` op, payments and withholdings ledger (27) | 34 | CF16 |
| CF21 | declared deductions and credits with evidence links; the 60%-donation style rules | 16 | CF20 |
| CF22 | tax calendar into the cash calendar, forecast, reserves, lowest day, alerts | 22 | CF20, CF6, CF7 |
| CF23 | first parameter sets (two countries) as data, custom-country editor, yearly update tooling | 30 | CF20 |
| CF24 | Fiscale screens, web and apps | 24 | CF20-CF23 |
| CF25 | the tax agent: template, IT and FR agent packs, linking to a residence, the advice flow and its proposal cards, the expense «deductible?» card | 30 | CF21, CF23 |
| **Total** | | **596** | |

Wallets, envelope moves and quick add are **not** in the plan (13; quick add dropped).

Suggested first release: CF0 to CF7 and the web screens Spendable, Projected cash, Reserves and Year (about 170 hours as decided, plus about 24 for the roles): spendable, preview, reserves and the year view with alerts are the owner's priorities; Piano, Regolarità, the report and the appendix follow.

## 21. Not done on purpose

ERI does not move money, open accounts, pay a bill, cancel anything, advise on investments or taxes, or run a zero-based budget. No forecast is a promise. No external service is called by this layer. Currency conversion beyond the day rate, bank-specific date
rules (cut-off times) and a «what if I buy X» in the forecast are later.

## 22. Decisions for the owner: all five accepted, **decided 2026-12-23**

1. **Renames: decided yes.** Web section «Flussi e budget» → «Budget e cassa»; mobile tab slot «Flussi» → «Budget» (nothing removed).
2. **Reserves: decided.** A reserve is an **in-account reminder** (no earmarked account is required), with an optional link to a savings account; the reserve set-aside **is** subtracted from the spendable; the buffer is **not**, it appears only on the projected-cash line.
3. **Wallets: decided.** A grouping of envelopes only (13); no real money in a wallet.
4. **Trend alerts: decided.** Thresholds 180/90/30/3 days, quiet hours 21:00-08:00 (nothing sent inside them), at most 2 a day, **off until the person turns them on**.
5. **Delivery order: decided.** CF0-CF7 first (about 170 hours with the web screens, as decided; the account-roles requirement adds about 24 hours inside CF0-CF7, and CF14/CF15, 44 hours, come after the first batch), then Allocation and Regularity, then Appendix A. One draft PR per slice, each behind flags that are off.

## 23. The activity ledger (a side activity such as a let property)

A **generic** sub-ledger, so the public core carries no country-specific tax rules.

1. **What it is.** An *activity* (`rental`, `self_employed`, `other`) with its own account(s) (role `side_activity`), categories of four kinds (`income`, `cost`, `tax_reserve`, `capital`) and its own view: income, costs, net, tax reserve, per month and per year. Transactions of the activity accounts belong to the activity by default; transactions of another account can be **assigned** to it by a rule (a cost paid from the spending account for the let property).
2. **Not mixed into personal spendable.** Personal `L`, `R`, `S`, `G`, `D` never include an activity pool (3.9).
3. **Its own annual costs and reserves.** Property tax, insurance and maintenance are detected by the **same** detector (5) on the activity's ledger and feed reserves (6) whose paying pool is the activity pool; their coverage, forecast and alerts are evaluated on the activity pool, shown in the activity view and, as a one-line summary, in Year (9.4) with the activity label.
4. **Tax reserve: computed by the tax module (27).** The reserve for the activity's taxes is **computed by ERI Fiscale** from the person's profile, the activity's income and costs and the versioned parameters of the person's country. Until the module exists (slice CF20), `activity_tax_rule` offers a **configurable interim default**: `none`, `percent_of_net` (a percentage the person types, as a stop-gap) or `fixed_per_period`; the moment the tax module is on for the person, `method = computed` replaces it. Local tax rules are never in the public core code (27.2).
5. **Optional sweep to personal.** A sweep is an **internal transfer** (24.1): paired, netted out, never income. `activity_sweep` (default **off**, only for the suggested amount): a monthly own transfer from the activity account to the personal pool of `net_of_month` **after the tax reserve and the activity's own reserve set-asides** (`after_reserves`, default true, so the annual costs of the activity stay covered), a fixed amount or a percentage. When enabled it is a scheduled own transfer (reconciled with `transfer_link`) and appears as a **separate line** («from the activity») in the monthly plan (3.8); in cash terms it counts only **once it has landed**, like any income (§943.9).
6. **Report.** Per activity: income, costs, net, tax reserve, reserves for annual costs, what was swept; per month and year; never mixed into the personal report except through the sweep line.
7. **Privacy.** Per person; a joint activity is shared only by an explicit agreed share (3.9); no description or account number leaves the person's own scope.

## 24. Decisions 2026-12-23 after the account-roles requirement

1. **Transfers between the person's own accounts are internal transfers.** Topping up the spending account by hand, a sweep from the activity account, any own-to-own move: **both legs (the outflow and the inflow) are paired and excluded from income and spending everywhere** (spendable, budget, flows, reserves), otherwise every total is inflated. Pairing rule: same amount, opposite sign, a date window, both accounts are the person's own; **an ambiguous candidate needs a manual confirm**. The personal pool is merged by construction (income + spending), so a top-up inside it is neutral. A sweep from the activity account needs **no special line** beyond the pairing; the explicit-rule, off-by-default idea survives only for **auto-pairing suggestions** (the engine proposes a pair, the person confirms). This refines the pool-flow rule of 3.9 for own-to-own moves; the pool-boundary flows (household contribution, savings funding) remain as described there.
2. **Sweep from the activity account:** the same as 1, an internal transfer, netted out.
3. **Taxes of the activity** depend on the regime of the country. In the generic case, where the activity result is **added to the person's personal tax return**, the tax reserve is computed by the tax module (27) on the **whole personal income (pool)**, not as a separate percentage per activity. The interim typed percentage (`activity_tax_rule`, 23.4) stays only as an **optional fallback until the module exists**.
4. **Household or joint account (shared by two people).** Expenses are paid from it. When one person pays something personally, the joint account later transfers money to that person's account to reimburse. That transfer is a **reimbursement linked to the original expense** (net cost per person, see 25.6), **not income and not a contribution**. The fixed-monthly-contribution case stays supported when it exists; never count both.
5. **CHANGED: an account may have several roles/functions.** An activity's transactions are still split by assigning them to the activity; the UI shows the roles as **tags** on the account.

### 24.5a What must change in CF0/CF1 for several roles (built in CF1b)

Checked against main (merged #281, #284); **built in slice CF1b** (`schema_plan_cf1b.sql` with `_rollback`, `store_roles.py`, `ops_cashflow.py`, `cashflow_routes.py`, `account_roles` with additive `roles[]`, `resolve_roles` in `cashflow_period.py`). As built: `role_set` takes `roles: [...]` (the whole set, which replaces the account's tags) or the old `role: x` (a one-element set); `role_clear` takes an optional `role` to remove one tag; the rollback keeps the FIRST tag set (the lowest id) of each account, while under CF0/CF1 a second write replaced the first, so a rolled-back account may show an older role than before the migration; the `activity_id` of a tag is carried by `RoleRow` and by the resolution.

- `finance.account_role` (`schema_plan_cf0.sql`) has `UNIQUE (person, account_id)`: it must become `UNIQUE (person, account_id, role)`. `pool` and `activity_id` stay per row, so each tag can carry its own pool or activity. An additive migration with its rollback, as for CF0.
- `store_roles.py`: `SQL_ROLES` returns one row per account and `SQL_SET_ROLE` upserts on `(person, account_id)`, which would overwrite; it must add and remove one `(account, role)` pair at a time (`SQL_CLEAR_ROLE` takes the role), and return a list of roles per account.
- `ops_cashflow.py` and `cashflow_routes.py` (role set/clear ops and routes) take and return a role set, with the old single-role payload still accepted (a one-element set).
- `eri-finance-match` and its Python reference: `account_roles` (`period.rs`, `cashflow_period.py`) returns **one** suggestion per account; it must suggest several tags with separate confidences, the `account_roles` contract output becomes additive (`roles: [...]` next to `role`, `v` stays 1) and the goldens change. `pay_period` takes the accounts with the `income` tag among their roles, not the single role.
- 3.9 read-time resolution: with several roles on one account, the cash-pool membership is the **union** and the liquidity class takes the most conservative one (`excluded` wins over `spendable`), unless a tag is bound to an activity, in which case only the transactions assigned to that activity leave the personal pool.
- Tests: an account with `income` + `spending`, one with `spending` + `side_activity`, rollback restoring the single-role numbers.

### 24.5b Pairing as built (CF1b)

`own_pairs` (10.8, `docs/dev/eri-finance-match.md`) proposes; **an unambiguous pair is neutral at read time** (a virtual `auto` link fed to the one filter `plan.filters.exclude_transfers`, never stored), **an ambiguous set waits in the queue** until the person confirms one option (`pair_confirm` stores a `confirmed` row of `finance.transfer_link`, kind `internal`, `sweep` when it leaves a side-activity account; `pair_clear` undoes it, or refuses a proposal as a stored `rejected` row the matcher never proposes again). Agents only propose: both writes are approved ops (phone card or screen). The hook in `_load_txs` proposes on a wider raw range than the window shown (a pair can straddle a month edge), so a pair is neutral in every window that shows one of its legs and ambiguity does not depend on the window; it is on only with `FINANCE_PLAN_CASHFLOW`, `FINANCE_PLAN_CASHFLOW_ROLES` and the person's two switches, and then also applies the person's stored links when `FINANCE_PLAN_TRANSFERS` is off. A pair across two pools (`class: pool_flow`) is excluded from category spend and income like any transfer and is reported as such, for CF5 to read as a pool flow. Read routes (hidden): `/cashflow/transfers` (pairs, queue, confirmed), `/cashflow/roles` (now with `roles[]` and the read-time `resolved` pools and liquidity class). Not in this slice: the pool flows themselves in spendable (CF5), scheduled own transfers in the forecast (CF6).

### 24.6 Changes to slices

Internal-transfer pairing (24.1) adds to the slices: **CF1** keeps the suggestions op and moves the multi-role change to CF1b; **CF5** (spendable) must read paired transfers as neutral (included in its 24 h, test added); **CF6** forecast treats scheduled own transfers as neutral inside the pool; **CF9** report and **CF14** (activity sweep) use the same pairing; a new slice **CF1b** (pairing: the matcher in `eri-finance-match` as an additive op, manual-confirm queue backend, reuse of `transfer_link`, plus the multi-role schema change; **+18 h**, depends on CF1) must land before CF5. The CF15 role screens show roles as tags. The total of the table becomes about **596** hours.

## 25. Income model from documents

The forecasting needs a **real income model**, not a guess from transactions. The person uploads an employment contract and payslips; ERI learns the structure of the income and the predictive parts (spendable, cash forecast with bands, lowest day, reserves, trend alerts) use it. Transactions remain the **fallback** (4) and the **reconciler** (25.5). Everything here is generic and **locale-pack based** (25.9); the public core carries no country-specific payslip layout or tax rule.

### 25.1 What is modelled

An **income source** (an employer, a side activity, a benefit) linked to a person and to an account of role `income` (3.9) or to an activity (23). It has **versions** (a raise or a new contract creates a new version) made of **components**: fixed pay, variable pay (bonuses, overtime, allowances), **extra months** (a 13th or 14th payment where they exist), **deductions** (taxes, contributions) and the **net** that actually lands, with the expected **payment dates** and **one-off events** (a reimbursement of an expense, 25.6).

### 25.2 Data model (additive, person-scoped, flag `FINANCE_PLAN_CASHFLOW_INCOME`, off)

- `finance.income_source {id, person, kind (employer|side_activity|benefit|other), label, account_id NULL, activity_id NULL, state, current_version}`.
- `finance.income_version {id, source_id, valid_from, valid_to NULL, currency, pay_frequency, gross_cents NULL, net_cents NULL, confirmed_by, confirmed_at}` (history is never edited, a change adds a version).
- `finance.income_component {id, version_id, kind (base|bonus|overtime|allowance|extra_month|other), nature (fixed|variable), schedule jsonb (a rule of 4.2, plus extra-month dates from the pack), typical_low_cents, typical_high_cents, dist jsonb (learned quantiles), last_seen}` and `finance.income_deduction {version_id, kind (tax|contribution|other), basis, amount_cents NULL, rate_bp NULL}`.
- `finance.income_doc {id, person, source_id NULL, doc_ref, doc_kind (payslip|contract|other), period, extracted_enc bytea, validators jsonb, state (proposed|confirmed|rejected), created_at, confirmed_at}`: **`doc_ref` is a pointer into Files**, never the content; **`extracted_enc` is encrypted** with the raw-ledger key mechanism (§925.5).
- Expected credits are `expected_occurrence` rows (14.2) with `item_kind='income'`, so the calendar of 7, the reconciliation of 8 and the regularity of 5.8 are one machinery.
- `finance.reimbursement_link {id, person, credit_tx, expense_tx, amount_cents, kind (full|partial), tag text NULL, created_at, undone_at NULL}`.

### 25.3 Ingestion flow

1. The person uploads the document to a **dedicated income folder of Files** that carries the **`.nobrain` marker** (`eri-files.md`: stage 6, the RAG writer, is never queued for such a folder), so the document is **never** chunked into the document index, **never** mirrored as Markdown, **not** reachable by the assistant's search or the household's sharing, and **not** pulled by the other document ingesters. Only the finance ingestion and the OCR proxy (for scans) read it; a test asserts that no stage-6 job exists for the folder and that no search returns a planted marker.
2. A **local model** produces a structured **proposal** only. The extraction call goes to a **local endpoint that must not persist request bodies**; if it is the shared gateway it uses a **dedicated key with body logging off** (a test asserts the setting). The proposal: for a payslip, employer label, period, pay date, gross, components, deductions, net, currency; for a contract, pay schedule, number of payments per year, extra months, notice period, bonus clauses, start date. Each field carries a confidence and a pointer to where it was read (page and box; no text copy).
3. **Deterministic validators** run before anything is shown as trusted: net = gross minus the sum of deductions within a tolerance (default `max(1.00, 0.5%)`), components add up to gross, the pay date falls in or after the period, currency is coherent, the change against the previous version is plausible (more than 25% is flagged), duplicates are detected. A failed validator is shown as such.
4. The **person reviews and confirms every field**: no silent acceptance, no field feeds the model until confirmed. A rejected proposal teaches nothing.
5. Confirmation creates or updates `income_version` (**versioned**: a raise or a new contract adds a version with its `valid_from`). The learned **layout mapping** the person confirmed once is stored privately (25.9).
6. Variable components learn a distribution (p10-p90 and a bootstrap history) from **at least three confirmed payslips** plus transactions; fewer gives a wide band and says so.

### 25.4 Expected-credit calendar

From the current version: for each pay date (rules of 4.2 and the extra months of the pack) an expected credit with a **window**, a **net range** (`low`, `expected`, `high`) and a probability. With no confirmed document the calendar falls back to the transaction-based schedule of 4, labelled «guessed from transactions».

### 25.4a How the income model feeds the numbers

- **Pay period.** `income_model` is a pay-period **basis** in 4.1 and 4.4 and takes precedence over detection from transactions: the window comes from the confirmed version and its schedule rules.
- **Spendable this month (3.8) counts the fixed net only.** Variable components (a bonus, overtime) count **once they have landed**, as §943.9 treats income. An **extra month** appears as **its own line in the month it lands**, with a one-tap offer to **fund reserves first** (a 13th month covering the October insurance is the natural story); it is never spread silently over the year.
- **The forecast uses the full distribution** (25.7), so a probable bonus widens the band without inflating the headline.

### 25.5 Reconciliation: expected credit against the income account

`expected_match` (10.8) pairs the expected credit with the actual credit of the `income` account. States as in 8.3 with explanations: **late**, **missing** (never «lost»), **different amount** («net is 118 lower: a deduction not in your model; upload the payslip»), **new component** («the credit includes 250 not in the model: bonus?»). Alerts follow the quiet hours of 9.5; every case feeds the regularity analysis (5.8). A confirmed payslip for that period explains the difference and updates the learned distribution.

### 25.6 Reimbursements

A credit that refunds an earlier expense (medical, travel) is **linked to the original expense** (a linked reimbursement is **excluded from income-stream detection and from expected-credit matching**, so it never appears as a «new component»), in full or in part, one credit to several expenses or several credits to one expense. Effects: the **net cost** of the expense (expense minus linked reimbursements) is what budgets, envelopes, the Year view and the reports show, **in the expense's month** for categories and reports and **on the landing day** for cash (a link in a later month recomputes the §943.7 rollover chain from the expense's month onward); the credit is **not income** and never enters `income_expected`. A link carries an optional free **tag** (for example `medical`) kept for later use by private or regional tax extensions; the core does nothing with it. A reimbursement that is expected but not yet received can be recorded as an expected credit with a probability. Suggestions come from the match crate (`reimbursement_suggest`, listed in 10.8: a credit not larger than a candidate expense, within 120 days, similar counterpart); the person confirms; a link is undoable.

### 25.7 Engine: the income process

`cf_forecast` and `cf_coverage` take, **additively** (without `incomes` they behave as in 10.3 and 10.7), income-process objects `incomes[{source, pool, fixed{window, cents}, variable{kind: "bootstrap"|"quantiles", history_cents[]|quantiles_cents{p10,p50,p90}}, extra[{date, cents, p}], delay_days{p50, p90}, p}]`. Per path, from the stream `(seed, path, source)`: the fixed part lands in its window, the variable part is drawn, extra months are added with their probability, the date is delayed by a draw from `delay_days`. Each source has its `pool` (3.9). Results keep their shape; `assumptions` names the model («income model v3 from 5 payslips» or «guessed from transactions»). `estimate: true`.

### 25.8 Privacy

Payslips and contracts are among the most sensitive data. **Local processing only**; the income folder is outside every document index (25.3); extracted fields **encrypted at rest** (the service refuses to enable the flag without the key, as §925.5); **per-person scoping**; **never sent to a cloud model** unless the person explicitly enables a BYOK model for this feature (a per-feature opt-in, off by default, with a plain warning, logged without content); **never in logs** (no body or field logging; a planted-marker test); **not visible to the household** unless shared explicitly; included in the export package `eri.finance.export/v1` as an encrypted `income` section with the same protections; deleting a document deletes its extracted fields and links.

### 25.9 Locale packs

Payslip layouts (field labels and synonyms, number formats), standard deduction kinds and **extra-month rules** for a country are **data packs** (`locale_packs/<code>/income.json`), loaded by configuration. The public repository ships only an **invented generic example pack**; real packs are private or regional extensions. The layout mapping learned from the person's own confirmation is stored in their private configuration, never in the repository.

### 25.10 Slices and tests

CF16 income data model, ingestion backend and validators (26 h); CF17 review screens, expected credits and reconciliation (22 h); CF18 reimbursements (14 h); CF19 engine income process and the locale-pack loader (16 h): +78 h. Tests (invented documents): validators (net, components, dates, currency, plausibility, duplicates), a raise creating a version, a variable component learning its distribution, reconciliation states with explanations, reimbursement net cost to the cent (full, partial, many-to-one), the income process seeded and byte-stable, **a planted marker in a payslip never appears in any response, log, notification or export of another person**, the BYOK path off by default.

## 26. Income model: decisions and proposals (2026-12-23)

**Decided 2026-12-23**

2. **Where documents live: Finance never receives uploads.** Contracts and payslips stay wherever the person keeps them (ERI Files, Paperless, a cloud-drive folder such as `Work/Payslips`). Finance **reads** them from the configured location (**a folder reference per person**, through the Files connector), **extracts the fields locally into the encrypted store and links back to the original**; **nothing is copied into Finance**. A payslip also gives the detailed gross, net and withholding, so the tax module (27) can say «you already advanced X; by the brackets you may owe or get back Y» (informational: it proposes and never files anything). Income arrives as a transfer anyway, so the **reconciliation of expected against received stays** (25.5).

**Proposed, not yet answered** (the recommendations stand)

1. **Cloud models for documents.** Never, unless the person turns on a BYOK model for this feature. Recommend **local only**, revisiting only if local extraction quality proves insufficient.
3. **Extra months.** In the month they land as a separate line, spread over the year, or reserves first? Recommend **in the month they land, as a separate line, offered to the reserves**.
4. **Order.** Ship the first batch as decided (income guessed from transactions), then CF16-CF19 right after; the forecast switches to the income model by itself when documents exist. Recommend **this order**.
5. **Your payslip layout and extra months.** A one-time «teach the layout» review on your own payslip, kept as a private pack outside the repository. Recommend **yes**.

## 27. ERI Fiscale: the tax module

A dedicated tax zone inside Finance whose results flow into the rest of the accounts. **Everything it produces is an estimate and is marked «estimate, not tax advice»** (as every forward-looking figure here). The **core stays generic**: country-specific values live in **versioned parameter sets** (data), never in code.

### 27.1 What it does

1. **Profile**: tax residence per person (country, and the region or municipality when a pack needs it), household situation, and the person's choices (a regime, an option).
2. **Estimate by year**: for a country and a tax year, from the income model (25: payslips give withholdings and the net), the activity ledger (23: rental or other side-activity income and costs), declared deductions and credits, and the payments already made.
3. **Predict what is owed and when**: balance due, instalments, and **expected refunds or credits and their timing** («next year in that period a credit arrives»).
4. **Feed the rest**: the **tax calendar** enters the cash calendar (7) and the forecast (9) as scheduled items with ranges; **reserves** (6) get a tax reserve computed for the payment month («how much to set aside for the tax payment in month X»); the **lowest-day check** and the **trend alerts** (9.5) include them; the activity's tax reserve (23.4) is computed here.

### 27.2 Architecture seams

- **Country plugins as data.** A country pack is a versioned parameter set: brackets, rates, allowances, deductions (with rules such as «a donation is deductible at 60% up to a ceiling»), credits (with ceilings, refundable or not), social-contribution rates, the **regime** of a side activity, payment and declaration calendars, rounding rules. A **rule vocabulary** expresses them; it is **initial and will be extended when the first two packs are encoded**. Candidate generic primitives: bracket schedule; percentage of a base with a ceiling; flat rate; divisor by household size with a cap on the benefit; reduction that tapers linearly with income; regional or municipal surcharge; and the **three kinds of relief kept distinct**: a deduction from the taxable base, a non-refundable reduction of the tax, and a refundable credit; floor and cap. **A pack rule the vocabulary cannot express blocks that pack and is never hard-coded**; **no country name appears in core code**. When the research drafts for the first two countries land, every rule in them is checked against this list before encoding.
- **Calculation in Rust**, `eri-finance-engine`, new ops (27.5), deterministic, integer cents, `estimate: true`. Python keeps orchestration, storage, documents and the profile.
- **Tax residence and profile inputs** are person data; **payments and withholdings ledger** (`tax_payment`: date, kind withholding|instalment|balance|refund, amount, year, source) filled from payslips (25) and from confirmed bank transactions the person tags.
- **Declared deductions and credits** (`tax_declared_item`: year, kind, base amount, evidence link to a **document in the income-style protected folder** (25.3), state proposed|confirmed): the donation example is one item whose pack rule gives 60% of the base within the ceiling. Nothing counts until confirmed; a missing evidence link is shown as a warning.
- **Calendar of tax events** (`tax_event`: declaration, balance, instalment, refund, with a window and a range) generated from the pack's calendar and the estimate; they become expected occurrences (14.2, `item_kind='tax'`), so reconciliation (8) matches the real payment or refund to the expectation.
- **Versioned parameter sets** carry `country`, `tax_year`, `version`, **source URLs** and an **«as of» date**; a set is never edited, a correction is a new version; the screen shows which version and date an estimate used. Yearly updates are a tooling step (27.8), reviewed by a human, never silent.
- **Custom country**: for a country without a pack, a **customisable mode**: user-defined brackets, rates, allowances, deductions, credits, or a **flat-tax mode**, entered in an editor and stored as a person-owned parameter set (same schema), labelled «custom, unverified».
- **Privacy**: the same rules as 25.8 (local, encrypted, per person, never to cloud models without the explicit BYOK opt-in, never in logs); the household sees nothing unless shared.

### 27.2a Checked against the first research drafts

The first two research drafts (a French and an Italian parameter set, kept outside the repository, status-tagged per value: verified, secondary source, unverified, unknown) were read against the primitive list of 27.2. Most rules fit; these **need primitives or metadata the list did not have** and are added to it (country names stay out of this document, only the shapes):

1. **Date-dependent parameters**: a ceiling or rate that changes on a date inside a year (by the date the expense was paid).
2. **Carry-forward** of unused relief or of a deficit for a number of years.
3. **Aggregate ceiling over a named group of reliefs**, with some reliefs inside the group and others outside it.
4. **Overflow**: the part above a ceiling is redirected to another relief with its own rate.
5. **Regime selection by a threshold** (a simplified regime with a flat abatement below a threshold, an actual-costs regime above), with an option the person exercises by a deadline.
6. **Income-dependent amounts**: a relief whose amount depends on the income band with a minimum floor, and a **phase-out** of a relief above an income level.
7. **Local surcharges from a lookup table** (a municipality or region code resolved to a rate).
8. **Calendars parameterised by residence** (deadlines that depend on a zone) and **estimated calendars** for a year whose official calendar is not yet published, flagged as estimated.
9. **Pack metadata**: per-value **confidence** (verified / secondary / unverified / unknown), `pending_law` for a rule adopted but not yet in force or challenged, so the estimate can say «at risk».

A rule that still cannot be expressed blocks that pack (27.2); nothing is hard-coded.

### 27.3 Data model (additive, person-scoped, flag `FINANCE_PLAN_CASHFLOW_TAX`, off)

`finance.tax_profile {person, country, region NULL, situation jsonb, regime jsonb, pack_version}`; `finance.tax_param_set {id, country, tax_year, version, as_of, sources jsonb, body jsonb, origin (pack|custom), person NULL}` (a pack row has no person; a custom row belongs to one); `finance.tax_payment`; `finance.tax_declared_item`; `finance.tax_event`; `finance.tax_estimate_cache {person, year, input_hash, computed_at, result jsonb}` (derived, droppable).

**Joint filing is an opt-in of both partners (`tax_profile.partner`).** The default is separate filings: each person's estimate uses only their own incomes. With `filing_mode = joint` (a couple, and the partner named in `partner`) the estimate sums the incomes of both people and applies the pack's household parts of the profile; it is built only when the partner's own profile is also joint and names this person back (the partner's consent; until then the state is `needs_partner_consent` and no figure is shown, and the other person's rows are never read). Set through `tax_profile_set` (`filing_mode`, `partner`); there is no UI toggle yet. Payments and declared items stay each person's own, and how a joint balance is shared between the two is a rule to verify with an official source.

### 27.4 How it feeds the numbers

- **Tax flows are owned by the tax module.** Instalments and balances debited from the bank, and refunds credited, are matched to `tax_event` rows (or tagged as tax by the person); once matched they are **excluded from the recurring detector (5), from income-stream detection and from expected-credit matching (25.5)**, so a refund is never a «new component» and an instalment is never also a recurring bill. This generalises the exclusion of 25.6: linked **reimbursements, tax flows and own transfers** are all outside income-stream detection and expected-credit matching.
- **Spendable (3.2, 3.8)**: tax payments due inside the period are `R` items (paid from the pool that pays them); the **monthly tax reserve** (computed so that, by the payment month, the expected balance due is set aside) is a reserve (6) of kind `tax` and is part of `S`.
- **Refunds and credits** are **expected inflows with a probability and a window**, in the forecast, never in the headline until they have landed (the rule of §943.9).
- **Forecast, lowest day, trend alerts** read the tax calendar like any big expense (9.4, 9.5), with a driver «tax» in the explanation.
- **Activity ledger** (23): the interim percentage default is replaced by the computed reserve when the module is on.

### 27.5 Engine contract (additive, cents)

`tax_estimate`: `params{country_pack (the parameter set body, resolved by Python), year, profile, incomes[{kind, gross_cents, withheld_cents, costs_cents, regime}], declared[{kind, base_cents}], payments[{date, kind, cents}], today}` → `result{liability_cents{low, expected, high}, withheld_cents, paid_cents, balance_cents{low, expected, high} (positive = owed, negative = refund), credits[{kind, cents, refundable}], deductions_applied[{kind, base_cents, effect_cents}], schedule[{kind, window, low_cents, expected_cents, high_cents, p}], breakdown[...], pack{country, year, version, as_of}, estimate: true, disclaimer}`. `tax_calendar`: the same inputs → only `schedule[]` for the cash ops. The uncertainty comes from the ranges of variable income and the date windows of the pack, drawn seeded in `cf_forecast`. The engine takes the parameter set as **data in the request** (no network, no file access).

**Implemented (2026-12-24):** op `tax_estimate` in `eri-finance-engine` ([contract](eri-finance-engine.md), golden cases in `tests/data/tax_estimate/`). The request is flatter than the sketch above (`packs` as documents plus `country` and `tax_year`, `household`, `residence`, `incomes`, `declared` where only `state: confirmed` counts, `payments`, `today`); the result carries `liability_cents` and `balance_cents` as `{low, expected, high}`, `advance_vs_due`, `reserve`, `schedule`, `at_risk_rules`, `skipped_unknown` and `not_modelled`. The `p` of a schedule item and `tax_calendar` as a separate op are not built yet: the calendar comes back inside `schedule`.

**Implemented (2026-12-24), the Python caller** (`integrations/portfolio-tracker/server/finance_agent/tax/`, flag `FINANCE_PLAN_CASHFLOW_TAX`, off by default; no deploy): the person's profile (country, filing mode, household `situation` and `members`, region, municipality, zone: generic codes), their income lines with the tax withheld (the income model of 25 is not built, so the payslip withholding is a person-entered figure for now), their payments, the `tax_declared_item` store and the override layer (`schema_plan_tax.sql`, applied by the tax store itself on first use and not listed in `plan_schema_files()`, rollback `schema_plan_tax_rollback.sql`; no `tax_event` or estimate cache yet). The hidden read route `GET /app/view/v1/cashflow/tax?year=` returns the estimate (liability and balance as low, expected, high), the reserve and the tax advanced against the tax due (informational), and the writes go through `POST /cashflow/tax/prepare` and `/write` with their own op table: **an agent card may only propose a declared item (`AGENT_OPS`); confirming, adding, dismissing, overrides and everything else are the person's own screen** (403 to a card, and `execute` refuses a card again). The call is `POST {FINANCE_ENGINE_URL}/v1/run` over loopback with the shipped packs of the country and year in the request (`FINANCE_TAX_PACKS_DIR`, carried by the finance-agent image); **there is no Python fallback for the maths: with no engine the state is `unavailable` and no figure is shown**, and `no_pack` is passed through as its own state. The override layer is a per-person list of `(rule, field, value)` over a number the pack already has; the caller writes the person's whole custom set (the engine replaces, it does not merge), with every confidence it could claim brought down to `unverified` (and a rule the person changed set to `unverified` too, because the engine skips an `unknown` one), an opaque owner key, and each override reported back as applied or not applied. A country with no shipped pack is served only by a flat-tax set the person writes.

**Implemented (2026-12-24), the tax agents as proposal generators** (`tax-packs/agents/<CC>/<year>-v<n>.json`, format `eri.fiscale.agent-pack/1`, [README](../../tax-packs/agents/README.md); IT 2026 and FR 2026): the expense-category catalogue of 27.10 as public data, translated from the reviewed research notes, each entry with its rule citation (and whether it was read on the official text), conditions, evidence checklist, declaration box, timing, a confidence never above the rule that computes it, its source and `pending_law` where it rests on a bill; entries the engine cannot compute are marked `not_modelled` and count for nothing in the estimate. The flow of 27.11 is `POST /cashflow/tax/candidates` (candidates for an expense from its tags, with the effect on the estimate as a «what if» that is never stored) and the op `tax_item_propose`: **an agent card may propose only an entry of the person's country catalogue** (the `rule_ref` is the entry, the kind must be the entry's, and the catalogue version and date are written by the server); a proposal counts for nothing until the person confirms it on their own screen; nothing is filed or sent anywhere. Not built: the link of an agent to a residence for a date range (one profile per person for now), and the brain-assist tool that calls these routes.

### 27.6 Reserves from the tax module

For each expected balance due in month `X`: the reserve covers the **balance after withholdings and after scheduled instalments** (instalments are `R` items, not part of `S`), planned with the **same planned-amount rule as 5.4** (`max(expected, 0.5·(expected + high))`) and the schedule of 6.2 over the paydays before `X`; a person with withholdings that already cover the liability gets zero. The explanation says why («rental income of the year, tax withheld through payroll, expected balance»).

### 27.7 Screens (Fiscale)

Residence and profile; estimate by year (liability, withheld, paid, balance due or refund); withheld against due; entry of deductions and credits with their evidence (the 60% donation as the worked example); the tax calendar; the **expected-refund timeline**; the custom-country parameter editor; always the «estimate, not tax advice» line and the pack version and date. On the phone Fiscale has **no tab-bar slot**: it is reached from Plans or the profile menu. With Fiscale on, the tax reserve **joins Reserves and is subtracted from the spendable** like any reserve.

### 27.8 Parameter sets and yearly updates

Packs for **two countries first (France and Italy)**, drafted from research notes kept outside the repository and **reviewed by a person before being committed as data** in their own directory with a **JSON Schema checked in CI** (28); values and source URLs live in the pack, not in code or in this document. Each year a tooling step proposes a new version from the sources, a human reviews the diff, and the pack is published with its «as of» date. A missing pack means the custom mode, never a silent guess.

### 27.9 Tests and risks

Tests with **invented parameter sets** (and, per exclusion of 27.4, one test each: an instalment is not a recurring bill, a refund is not a new income component, a reimbursement and an own transfer stay out of matching) (a toy two-bracket schedule, a toy credit and a toy percentage deduction with a ceiling, so the engine is tested without any real country): bracket maths to the cent, withholdings against liability, refund timing, declared deduction effect (the 60%-style rule), credit refundable and not, a custom set equals the same set shipped as a pack, a planted-marker privacy test, estimate marking, determinism. **Tax agent** (invented catalogue): a candidate is never added without confirmation; the added item carries rule, pack version and date, evidence link, source expense and who confirmed; a residence change switches agent and parameter set on its date (two partial estimates); an expense on a date with no linked residence gets no advice; the agent reads only what was granted; every answer carries the citation and the estimate marking. **Risks:** tax rules are intricate and change; hence versioned sets, visible version and date, human review, the explicit marking, and no filing or advice. A wrong pack is corrected by a new version, never by editing history.

### 27.10 The tax agent

The tax area is linked to the person's **tax agent**, a **specialist agent** in the existing architecture (§17 agents; §117 `consult_agent`, where the main ERI consults the roster and the person can also open a chat with the agent directly; §154 delegation). Today there are two (Italy, France), shipped as country packs; every person can **create their own country's tax agent from a template**.

1. **Template.** A tax-agent template carries: a **profile prompt** (role, language, the estimate-not-advice rule, the citation rule), the **country pack of sources** (the official sources the agent may read, indexed locally), the **parameter set** (27.2, the same one the engine uses), the **expense-category catalogue** (categories of expense that can give a deduction or a credit, each with its **conditions**, its **ceiling**, its **evidence checklist** and the **rule reference**), and its **tools**: the tax engine in `eri-finance-engine` (`tax_estimate`, 27.5), **document search restricted to the person's own documents and the indexed official sources**, and read access to the person's expenses and declared items **as allowed** (27.12). Packs for IT and FR ship; any other country is **user-creatable** from the same template (custom brackets, rates, credits or a flat tax, 27.2; a catalogue the person writes or imports), labelled «custom, unverified».
2. **Linking to a residence.** The person links an agent to a **tax residence** (a `tax_profile` row, 27.3) for a **date range**. When the residence changes, a new profile row starts on its date and the agent and the parameter set **switch by date range**: an expense is advised and estimated under the agent and set valid on **its own date**, so a move mid-year yields two partial estimates, never one blended guess. Unlinked residence: the tax area works in custom mode only and says so.
3. **One agent per residence at a time**; the roster (§117) lists them, and the main ERI routes tax questions to the one whose residence covers the date asked.

### 27.11 The advice flow

1. **Trigger.** An expense or a document (a receipt, an invoice, a donation acknowledgement) is looked at by the agent, on the person's request or from the expense detail («deductible?»).
2. **Candidates.** The agent proposes **candidate deductions or credits** from the catalogue, each with a **confidence**, the **why** (which condition matched, which did not), and the **rule reference with its «as of» date**.
3. **Missing evidence.** For each candidate the evidence checklist shows what is **present** and what is **missing** (a receipt, a payment proof by a traceable means, the beneficiary's status), with a link to the document in the protected folder when it exists.
4. **Proposal card.** A card with the rule, the conditions, the checklist, the **effect on the estimate** and on the **cash forecast** (the timing of the benefit: a refund or a lower balance), and two actions: **add the deduction** or **not now**.
5. **The person confirms.** Only then is the item added to the declared deductions and credits (27.3 `tax_declared_item`) **with provenance**: the rule reference, the pack version and date, the evidence link, the expense it came from, who confirmed and when. **Never added automatically**; a «not now» is remembered and can be reopened.
6. **Every answer** cites the rule and the «as of» date and says **«estimate, not tax advice»**; the agent never files, never contacts an authority, and says when the catalogue has no rule for a case.

### 27.12 Privacy of the tax agent

The agent sees **only what the person allows**: the person chooses, per agent, which accounts, expense categories, activities and documents it may read (default: none until the person grants them in the setup). **Local model by default**; a cloud model only through an explicit BYOK opt-in for this agent (off by default, with a plain warning, logged without content). Nothing leaves the household; its notes and proposals are per person and invisible to the other adult unless shared. The protected-folder rule of 25.3 applies to every document it reads; a planted marker never appears in another person's answer, log or export.

### 27.13 Maintenance: the yearly pack update

Each tax year a **tooling step** drafts the new parameter set **and** the agent pack (catalogue changes, new ceilings, new sources) from the official sources; a **human reviews a diff** (what changed against last year, rule by rule, with the source URL); the reviewed pack is published as a **new version** with its «as of» date, never an edit of the old one. A user-created country pack is updated by its owner with the same editor. The research drafts for the first two countries are kept outside the repository in a private research folder (`it-agent-pack`, `fr-agent-pack`, `it-params-2026.yaml`, `fr-params-2026.yaml`; **not arrived at the time of writing**) and are checked against the 27.2 primitive list before encoding.

## 28. Tax packs: decided 2026-12-23

Tax parameter packs are **public law**, while payslip-layout packs (25.9) and custom sets are personal; 27.8 and 25.9 therefore differ on purpose. **Decided yes:** the tax parameter packs **ship in the public repository as data**, **one directory per country** (for example `tax/IT`, `tax/FR`, and so on), each with its **sources** and a **JSON Schema checked in CI**. Every installation can **adjust the values manually** through a custom/override layer (which also serves any country without a shipped pack). **Payslip-layout packs and custom sets stay private.**

**Shipped (2026-12-24):** [`tax-packs/`](../../tax-packs/README.md) holds the first packs (IT 2026, FR 2025 and 2026) and the rules for updating them ([CONTRIBUTING](../../tax-packs/CONTRIBUTING.md)); CI loads every file through the loader and checks it against the schema. The loader gained two small things while the first packs were encoded (27.2: «extended when the first two packs are encoded»): an optional household `situation` on the household table and on the taper, and a `gaps` list where a pack says what the vocabulary could not express.

## Appendix A: goal and debt what-ifs (small, low priority)

The ideas of «save more per payday, reach the goal sooner» and «pay more, be debt free sooner». They are **not** part of the first release, live in Plans (not in Budget and cash), and never write. `goal.contribution_cents` and the source of debt minimums are created in **CF5** because `G` and `D` of the spendable need them; the what-if operations are CF13.

### A.1 Goals: `cf_goal_eta`

Params: `today`, `target_cents`, `current_cents`, `contribution_cents`, `paydays[]` (the **future contribution dates**, so irregular pay dates and several incomes are handled), optional
`annual_rate_bp` (default 0, daily compounding on actual days /365), optional `target_date`, and a list of `what_if[{extra_cents}]`. Result: `eta` (date or `null` if not reached within the list), `periods`,
`final_cents`, per what-if: `eta`, `days_saved`, `required_per_payday_cents` to reach `target_date` (closed form, rounded up). Reuse: the monthly `projection` op is for portfolio contributions by month
with returns; it is not reused because pay dates are irregular and the figures must be exact cents. The compounding convention is the one of `projection` (nominal annual rate, no costs) so a zero-rate result equals the sum of contributions.

### A.2 Debts: `cf_debt_payoff`

Params: `start` (month), `debts[{id, balance_cents, apr_bp, min_payment_cents, due_day}]`, `strategy` (`snowball` smallest balance first, `avalanche` highest rate first, `custom` with `order[]`), `extra_cents` per month,
`roll_freed_minimums` (default true), `max_months` (600). **Interest convention**: monthly interest = `round(balance × apr_bp / 120000)` half away from zero, added before the payment, on the opening
balance of the month. **Payment order**: each debt's minimum (capped at its balance plus interest) is paid first, then the extra plus freed minimums go to the first debt of the strategy still open;
ties broken by the smaller `id`. A minimum below the monthly interest on a balance that never falls is reported as `never_amortises` for that debt (not an error for the others).
Result: per debt `payoff_month`, `interest_cents`; totals `months`, `interest_cents`; the **baseline** (no extra, no rolling) and the deltas `months_saved`, `interest_saved_cents`; a `schedule` capped at 600 rows;
`estimate: true` (rates may change, payments are assumed made).

Illustrative figures from a reference calculation (the golden file is authoritative): three debts of 800.00 at 6% (min 25.00), 2,500.00 at 22% (min 60.00) and 6,000.00 at 4% (min 120.00); baseline
(minimums only, no rolling) 80 months and 2,915.82 of interest; with an extra 100.00 per month, snowball 35 months and 1,117.29, avalanche 34 months and 967.79.


#### A.2.1 Source

Balances and terms come from §922's `finance.liability_terms` (balance, rate, instalment) and from a person's manual entry (`debt_terms`: `label, kind, apr_bp, min_payment_cents, due_day` when no liability record exists, e.g. a card).
A debt's minimum counts in `D` once (not also in `R`) when linked to a recurring item. A debt owned jointly counts at the person's attributed share (15); a private share is never shown to another person.

#### A.2.2 What-if

A slider **extra payment per month** and a strategy toggle (snowball/avalanche); output as A.2: payoff dates, interest saved, months saved, the order of closure, a chart of balance by debt. The what-if never writes. Saving
the plan (`debt_plan {person, strategy, extra_cents}`) is a person write; `D` only ever contains the **minimums**, the extra is shown as a goal-like contribution and counted in `G` if the person sets it as a standing payment.



### 19.8 CF12 as built: the agent proposes cash-flow changes as cards

- **One tool, `finance_cashflow_write {op, args}`** in `brain-assist/assist/finance/cashflow_tools.py`, registered only while **`FINANCE_CASHFLOW_AGENT_ENABLED`** is on in brain-assist (off by default: with it off the tool list is byte-identical). It asks the finance service to validate and freeze the revision (`native/plan/prepare`, nothing written), then shows a `finance_write` approval card; the effect runs only on the person's approval, with the frozen arguments, the signed card proof and the revision. The executor refuses these ops while the flag is off. The service still needs the master plan flag, the cash-flow part and the person's own switch.
- **Ops the agent may propose** (`CASHFLOW_AGENT_OPS`): `reserve_set`, `earmark_set`, `occurrence_set` (mark paid, skip, confirm, reject, undo), `recurring_set`, `goal_contribution_set`, `alert_snooze`. **Screens only, on purpose:** `role_set`/`role_clear` (they decide the personal pool), `income_*`, `pair_*` (the transfers tool owns pairing), `debt_terms_set` (19.6) and the person's switches and thresholds.
- **The Allocation ops** `allocation_set {month?, targets: [{id, target_cents}]}` and `allocation_reduce {month?}` (CF8, the section «CF8 as built») are in `CASHFLOW_AGENT_OPS` too: same prepare, same card, same frozen revision. They are agent-only here; the screens call the service directly.
- **The read family of 18**, registered under the same flag, each one GET of the finance service for the person's own session (no card, nothing written; 404 from the service reads «not available»): `cashflow_spendable`, `cashflow_forecast {days?}`, `cashflow_upcoming` (the occurrences), `cashflow_reserves`, `cashflow_year {months?}`, `cashflow_regularity` (the review queue and regularity profiles), `cashflow_allocation {month?}` and `cashflow_alerts`. They are sensitive tools (refused on a non-local model) and idempotent. Their descriptions say where the ids for the write ops come from.
- **Not built:** `cashflow_report` (the monthly report has no service route yet) and a separate calendar tool (the calendar is part of `cashflow_forecast`).
