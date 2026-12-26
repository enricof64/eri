# ERI Finance matching cores (`eri-finance-match`)

Status: crate, loopback binary and a shared golden file. **Nothing calls it yet**: Python still runs
`plan/transfers.py`, `plan/rules.py`, `plan/subscriptions.py` and `plan/merchants.py` in production, and
`FINANCE_PLAN_TRANSFERS` and friends are unchanged. Switching a caller over is a later slice.
All names and figures in this page, in the tests and in the golden file are invented.

Python keeps orchestration, data access and the AI suggestions. Rust is the fast, tested core of four
deterministic jobs (SPEC 943.5, 943.6, 943.8 and the household split of SPEC 920):

| Job | Module | What it does |
|---|---|---|
| Reconcile | `transfers` | proposes the two legs of a movement between a person's own accounts |
| Subscriptions | `subs` | finds recurring payments and their events |
| Classify | `rules` | a rule engine with explanations, conflicts and dry runs |
| Attribute | `attrib` | splits joint-account spending per person from editable parameters |
| Annual, irregular, regularity | `annual` | the `drift` mode of `subscriptions`: annual and irregular recurring costs with drift, season and range, and the regularity profile (cash-flow layer, CF2) |
| Pay period, roles | `period` | the pay period from the income account's credits and the account-role suggestions (cash-flow layer, CF1) |

Layout: library `rust/crates/eri-finance-match` (pure: no I/O, no clock, no network), binary
`rust/bins/eri-finance-match-server` (`eri-finance-match run | serve`). One crate and no shared types
crate: `docs/dev/rust.md` allows a shared crate once a second Rust consumer exists. The sibling
`eri-finance-engine` (performance, forecast) is a different crate; if both end up needing the same
transaction type, that is the moment to extract it.

## The contract `eri.finance.match/v1`

One envelope. In: `{"v":1,"op":"<op>", ...fields}`. Out: `{"v":1,"op":"<op>","result":{...}}`, or
`{"v":1,"error":{"code","message"}}` with `code` one of `bad_json`, `bad_request`, `unsupported_version`,
`unknown_op`, `limit_exceeded` (HTTP 400, 400, 400, 400, 413). Unknown fields are ignored (additive
changes keep `v`); a change of meaning bumps `v`.
Money is **integer cents** (outflows negative), dates are ISO `YYYY-MM-DD`, ids are the caller's strings
(unique per request). Error messages never repeat user text beyond a short clipped excerpt.

Shared inputs: `Tx {id, date, cents, account, desc, merchant?, category?, currency="EUR", pending?, manual_spend?, kind?, tipo?}`
and `Account {id, name?, kind="bank", mask?, currency, is_card?, holders?[], person?, joint?}` (`mask` is the
last four characters at most).

Ops: `describe` (contract, ops and limits), `reconcile`, `subscriptions`, `classify`, `explain`, `rule_test`,
`validate_rule`, `normalise`, `attribute`, `family_view`, `pay_period`, `account_roles` (cash-flow layer, slice CF1), `own_pairs` (slice CF1b), `expected_match` (slice CF3), `cf_reserve_plan` (slice CF4; the contract lists 15 ops).

### `reconcile`

In: `accounts[]`, `txs[]`, `skip[]` (ids already in a live link), `rejected[[out_id,in_id]]` (never re-proposed),
`rules[]` (transfer rules: `{id, account_a, account_b, text_pattern?, amount_cents?, cadence?, kind?, review_only?}`),
`confirmed[{out_account,in_account,n}]` (prior), `rates[{currency, rate, from?}]` (base units per one unit, caller
supplied: the crate has no network) and `params`:

| Param | Default | Meaning |
|---|---|---|
| `window` | 3 | business days, counted from the earlier booking (Mon-Fri, minus `holidays[]`) |
| `window_by_pair[{a,b,days}]` | none | per account pair, 0..5 (instant against standard SEPA, bank holidays) |
| `weights` | `[.30,.15,.25,.20,.10]` | amount, date, text, prior, uniqueness |
| `fee_abs_cents`, `fee_ratio` | 500, 0.02 | a positive delta up to `min(500, 2%)` is a fee, emitted as `fee_cents` |
| `fx_tol`, `fx_tol_weekend`, `base` | 0.015, 0.03, EUR | different currencies compare in `base` through `rates` on the earlier day |
| `words[]` | invented generic list | transfer words (no bank wording is hard-coded) |
| `max_component` | 12 | components with more movements per side than this go to review whole (0 = solve any size) |
| `cross_person` | false | allow a pair across two accounts with different `person` |
| `many_to_one` | false | also propose one movement against two (sums to the cent), never auto |
| `include_pending` | false | pending legs become "waiting for booking", never auto |
| `auto` | false | the person opted in: clear pairs (score >= 0.90) go to `auto` |
| `today`, `horizon_days` | none, 60 | candidates older than the horizon are ignored |

Rule: a candidate pair has opposite signs, different accounts, the same currency and the same amount to the cent
(or the fee / FX case), a date within the window, and passes the person guard. Score
`0.30A + 0.15D + 0.25T + 0.20P + 0.10U`: amount (1.0 exact, 0.7 fee or FX), date (1.0, .8, .55, .3, .15 by
business days), text (1.0 other account's mask or own holder name with a transfer word, 0.6 a transfer word),
prior (a transfer rule or 3 confirmations 1.0, one 0.5), uniqueness (1.0 sole candidate on both sides, 0.5 one
side). Evidence override (mask + exact + next business day + unique -> 0.92); cap 0.80 with no text and no prior;
`review_only` and pending cap below 0.90; candidates below 0.60 are dropped.
Resolution: connected components, then an **exact maximum-weight assignment (Hungarian)** on integer values
(score in thousandths, then the smaller total date distance, then a rank penalty over ids sorted ascending),
not a greedy pass. If the best two assignments differ by less than 0.05 the whole component is a **tie** and goes
to review with both options. Nothing is linked before the person opts in.

Out: `auto[]` and `review[]`; a `review` entry is `{why: ""|"tie"|"large", pairs[], options[[...]]}` (`pairs`
holds the single proposal when `why` is empty); each pair is `{out, in, score, reason[], kind, fee_cents, fx_rate,
fx_cost_cents, rule_id, wait_for_booking, days_apart}`; `splits[{side,one,many[],score,reason[]}]` (flag),
`unmatched_out[]`, `unmatched_in[]` (listed, sorted), `stats`. The output does not depend on the order of the input.

### `subscriptions`

In: `today` (default: the latest date), `txs[]` (put `tipo: "trasferimento"|"investimento"` on transfers: they are
skipped), `merchants{key: {id,name,kind,service_group,category,person_defined}}`, `processor_shapes[]`.
Method: merchant key, then groups by `(key, account, currency, direction)`, 1-D amount clusters (8% band; a price
step is one stream, interleaved clusters are two services), the cadence from the median gap (weekly 7+-2, monthly
30+-4 with a day-of-month anchor and month-end clamping, bimonthly 61+-5, quarterly 91+-8, semiannual 182+-12,
annual 365+-15; at least 60% of the gaps; 3 charges, 2 equal ones for semiannual and annual), confidence
`.35 regularity + .25 amount stability + .20 count + .20 merchant signal` (>= 0.75 `active`, >= 0.5 `maybe`),
`next_due`. A payment to a named person is never a subscription. Inflows use the same detector (salary, rent).
Out: `streams[]` (`sid` = sha1 prefix as in Python, `cadence`, `n`, dates, `last_amount_cents`,
`median_amount_cents`, `price_history[[date,cents]]`, `yearly_cents`, `monthly_cents`, `confidence`, `tier`,
`status` = `active|late|stopped` derived from `today`, `trial_from`, `tx_ids`), `events[]`
(`price_up|price_down`, `late`, `ended_candidate`, `renewal` 14 days ahead, `overlap`, `trial_to_paid`,
`duplicate_charge`; each with a plain `basis` and numbers in `data`), `totals` (monthly and yearly cost of the
active outflow streams, monthly income). ERI never says "cancel" and never assumes a payment was cancelled.

**`annual_mode` (cash-flow layer, CF2).** Extra top-level parameters, all optional: `annual_mode` (`strict` = the answer above, byte for byte, the
default; `drift`), `history_months` (13-60, 36), `drift_band_bp` (501-10000, 3500), `anchor_days` (0-30, 10), `irregular` (false). A bad value is
`bad_request`; an older crate ignores them and returns no block. In `drift` mode `streams`, `events` and `totals` are still the strict ones and the
response gains `annual: {streams[], irregular[], regularity[]}` (a separate block, so the strict answer cannot change):

- **`annual.streams[]`**: annual (365 +- 21 days, or the same calendar month +-1 and day +-`anchor_days` one year on) and semiannual (182 +- 21) costs
  of outflows, built from the most recent run of occurrences whose amounts each stay within `drift_band_bp` of the previous one. Rows already explained
  by a strict stream of a shorter class (weekly to quarterly) are left out, refunds (same key, an inflow of about the same amount within 45 days) are
  removed first, and a history under 13 months (today minus the earliest movement) gives nothing unless the person defined the merchant. Per candidate:
  `sid` (same formula as the strict streams: a strict annual keeps its id and has `in_strict: true`), `cadence`, `n`, dates, `next_due`,
  `season{month, day, anchor_bp, anchor_confidence}`, `drift_bp` (median change between consecutive amounts, clipped to [-500, +1000]; 0 with one
  prior value), `range{low_cents, expected_cents, high_cents}` (`expected = last * (1 + drift)`, `low = 0.95 * min(last two)`,
  `high = 1.10 * max(last two, expected)`; +-15% around the last amount with two occurrences), `planned_cents` (the reserve plans on the middle of
  expected and high), `confidence_bp` (`30 anchor + 25 amount band + 20 merchant kind + 15 count + 10 descriptor stability`, in percent of 10000; a retail,
  food or transport kind is capped at 6000 and `needs_confirmation`), `tier` (`active` >= 7500, `maybe` >= 5000), `state` (`candidate`, or `ended` after 1.5
  cycles without a charge: no `next_due`), `accept_ready` (`candidate`, `active`, no confirmation needed: the only state a review queue may offer as a
  one-step accept), `reasons[]` (codes), `price_history`, `tx_ids`. Amounts are integers; the median of an even count is truncated toward zero.
- **`annual.irregular[]`** (needs `irregular: true` and 24 months of history): a merchant with 3-12 charges in the window whose gaps have a coefficient of
  variation above 0.5, or two charges and a known profile signal; never a retail, food or transport kind, never a key a strict or annual stream already
  has. `annualised_cents` = the sum over the years actually covered (at most `history_months / 12`), `per_month_cents` = its ceiling /12,
  `reserve_mode: smoothed`, confidence at most 6000, always `maybe`. The cap against the person's discretionary spend belongs to the reserve slice (CF4).
- **`annual.regularity[]`**: for every strict outflow stream and every annual candidate still running, over the last 12 occurrences: `date_spread_cd`
  (and `date_spread_days`; the spread of each occurrence's offset from its cycle), `amount_cv_bp` (and `amount_cv`), `drift_bp` (year on year), `rises`,
  `late_n` (an offset above the grace of the cadence), `missing_n` (skipped cycles; both come from the dates until the occurrence states of CF3), and a
  `class`: `stopped`, `new` (fewer than 3), `at_risk`, `irregular_timing`, `drifting`, `regular`, plus `variable_amount` for a loose amount with tight timing
  (the table of 5.8 leaves that case open). Thresholds scale with the cycle (1 for a month, 12 for a year).

The service door is `plan/cashflow_match.recurring` (the Rust crate over localhost when `FINANCE_MATCH_URL` answers with a block, else the Python
reference `plan/cashflow_annual.py`); the cases are the golden kind `subs_drift`.

### `pay_period`, `account_roles` (cash-flow layer, CF1)

Facts about the past for `docs/dev/eri-finance-cashflow.md` (3.1, 3.9, 4). Python reference: `finance_agent/plan/cashflow_period.py`
(the service falls back to it when `FINANCE_MATCH_URL` is empty or the crate does not answer); the cases are in the golden file, kinds
`pay_period` and `account_roles`. Additive: `v` stays 1, the older ops are untouched.

`pay_period` in: `today`, `txs[]`, `accounts[]`, `params{holidays[], mode = auto|manual_day|calendar_month, day (1-31, manual_day), primary
(a stream id the person picked), income_accounts[]}`. Inflows of the income accounts (the person's own pick, else every account that is not a
card, savings, investment or loan) are used; transfers, investments, pending movements and refunds (the same payee spent in the same account
within 30 days) are left out. Credits are grouped by merchant key and account, several on one day count once, and the last 12 days are fitted
(at least 3) to the first rule that explains at least 80% of them, in this order: `last_business_day`, `nth_weekday` (n <= 4),
`every_n_weeks` (7, 14 or 28 days, +-1), `shifted` (a nominal day moved back over a weekend or a listed holiday, also over the month
boundary; only when a shift really happened, else it is a plain day), `day_of_month` (month-end clamping, +-1 business day); none fits:
`irregular` (window from the p10 and p90 of the gaps). Confidence in basis points: `5000 share + 2000 min(n,12)/12 + 3000 amount stability`
(share of amounts within 8% of the median). Out: `streams[{id (sha1 prefix of key|account|in|pay), key, account, rule, anchor, jitter_days,
confidence_bp, confidence, primary, n, last_date, next_date, median_cents}]` and `period{start, end, basis = schedule|manual|fallback,
confidence_bp, days_total, days_elapsed, days_left (inclusive of today, at least 1), late_days, note}`. The primary is the person's pick or the
largest median amount times confidence among the regular streams of confidence >= 0.60; only it moves the period. A late payday (today past
the window end) extends the period day by day up to 14 days with `note = payday_not_seen`; after that, and with no regular primary, the period
is the declared fallback (`note = no_regular_payday`, end = the following expected date or today + 31 days at most). Bad `mode` or `day` is
`bad_request`.

`account_roles` in: `today`, `txs[]`, `accounts[]`, `streams[]` (from `pay_period`: only `account`, `rule`, `confidence_bp` are read),
`params{side_activity[] (the person's own flag), joint[]}`. Out: `suggestions[{account, role, confidence_bp, confidence, reasons[]}]` sorted by
account, one primary `role` per account, **never applied** (the caller asks the person). CF1b adds, next to `role`, `roles[{role, confidence_bp,
confidence, reasons[]}]`: every tag the account may carry, the primary first with the same values as the scalar fields (an income or side-activity
account that also carries everyday spending gets a second `spending` tag with its own confidence). `v` stays 1; an old reader ignores `roles`. Signals: a savings kind; the person's flag; regular credits on a
schedule; a joint account or more than one holder; the bank or cash account with the most everyday debits (at most 200.00 each, at least five in
90 days). Cards, investments and loans get none.

### `own_pairs` (cash-flow layer, CF1b)

Transfers between the person's OWN accounts (`docs/dev/eri-finance-cashflow.md` 24.1). Python reference: `own_pairs` in `plan/cashflow_period.py`; Rust:
`src/pairs.rs`; golden kind `own_pairs`. Integer cents only, no scores, and **proposals only**: the crate never decides for the person. In:
`today`, `txs[]`, `accounts[]`, `params{window_days (0-10, default 3, calendar days), own_accounts[] (default: every account of the request),
linked[] (tx ids already in a live link), rejected[[out, in]] (pairs the person refused or undid), roles{account: [role]}}`. A pair is a movement out
(negative) of one own account and a movement in (positive) of another one with the same amount (same currency) and booking days at most
`window_days` apart; pending movements, ones the feed already calls a transfer or an investment, ones marked real spend, `linked` ones and `rejected`
pairs are not considered. Out: `pairs[{out, in, amount_cents, out_account, in_account, out_day, in_day, days, class, kind, state = "auto", reasons[]}]`
for the pairs whose two movements have **no other candidate** (both legs are neutral: `neutral[]`, sorted ids); `queue[{outs[], ins[], amount_cents,
options[{out, in, days}], truncated}]` for every other connected set of candidates, with all options and **nothing chosen** (the person confirms one
with the approved write `pair_confirm`; at most 100 options are listed); `window_days`. `class` is `pool_flow` when `roles` give both accounts a pool and
the pools are disjoint (personal, household, activity, savings), else `internal`: both are excluded from category spend and income, a pool flow stays
visible as a flow between pools (3.9). `kind` is `sweep` when only the outflow account carries the `side_activity` tag, else `internal`. Output is
sorted by ids, so the same input gives the same bytes. A bad window is `bad_request`.

### `expected_match` (cash-flow layer, CF3)

Expected occurrences of the person's recurring items against the booked payments (`docs/dev/eri-finance-cashflow.md` 8.2-8.3). Python reference:
`plan/cashflow_expected.py`; Rust: `src/expected.rs`; golden kind `expected_match`. Integer cents and basis points only. In: `today`, `txs[]`,
`occurrences[{id, item, direction (out|in, default out), from, to, due, low_cents, expected_cents, high_cents, key, account, cadence_days (default 30),
decided ("" | skipped | manual_paid), decided_on, confirmed_tx, rejected[]}]` (at most 5000; `0 < low <= expected <= high`, `from <= to`), `params{grace_days
(0-60; default per occurrence max(3, cadence_days/10)), auto (default false), linked[] (tx ids already in a transfer)}`. The occurrences are derived by
the caller from the ACTIVE recurring items: the crate keeps no state.

A movement is a candidate for an occurrence when the sign agrees (out: negative), its merchant key equals the occurrence's `key` (an empty key, a standing
order with no merchant, matches by `account`), it is booked in `[from - 3, to + grace]`, and it is not pending, not a transfer or an investment, not marked
real spend, not `linked` and not in the occurrence's `rejected`. Score in basis points = `(40 key + 30 amount + 20 date + 10 account) / 100` with every
factor in 0..10000: amount 10000 at `expected`, 8500 elsewhere inside the range, falling by `dist * 17000 / bound` to 0 outside it (`bound` is `low` or
`high`); date 10000 inside the window, falling linearly over the margin (3 days before, `grace` after); account 10000 when equal. Only 6000 and above is an
edge. The assignment is the exact one-to-one maximum per connected component (the crate's Hungarian solver; the Python reference is a verbatim port, rows
and columns sorted by id with a rank penalty, so a tie resolves the same way on both sides); a `confirmed_tx` is forced, whatever its score.

Out: `matches[{occ, item, tx, score_bp, state, auto, would_be?, delta_cents, days_late, extra_txs[]}]`, `unmatched_occurrences[{occ, item, state}]`,
`unmatched_txs[]` (candidates left over), `grace_days`. States of a match: from 8500 (or confirmed) `paid`, `changed` (amount outside the range), `early`
(booked before the window), `duplicate` (a second movement also scores 8500 or more: `extra_txs`); with `auto` off an unconfirmed one is `suggested`
and `would_be` carries the state it would take; from 6000 to 8499 `review` (never automatic). Unmatched: `skipped`, `manual_paid` (until `decided_on` +
grace + 7 days, then it falls back to what the dates say), `missing` (today > due + 1.6 cadences; annual, 300 days or more: due + 45 days), `late` (today >
`to` + grace), else `expected`. Output is sorted by id. A bad value is `bad_request`.

### `cf_reserve_plan` (cash-flow layer, CF4)

The set-aside schedule of the annual reserves and the cap on the irregular ones (`docs/dev/eri-finance-cashflow.md` 6, 10.4). Python reference: `plan/cashflow_reserve.py`; Rust: `src/reserve.rs`; golden kind `reserve_plan`. **Placement:** 10.1 puts the future in `eri-finance-engine`; this op is deterministic arithmetic on facts the caller supplies (no randomness, no clock), is held to the match golden like the other cash-flow facts and keeps the contract `eri.finance.match/v1` (an additive op). It can move to the engine contract unchanged if 10.1 is applied to the letter. In: `today`, `params{paydays[] (ISO, increasing, at most 400), min_runway_periods (1-24, default 3), irregular_cap_bp (0-10000, default 1500), discretionary_monthly_cents (absent: no cap), reserves[{id, planned_cents, funded_cents (default 0), due}], buckets[{id, annualised_cents}]}` (at most 2000 reserves and buckets, ids unique). Out: `reserves[{id, planned_cents, funded_cents, need_cents, due, runway_periods, schedule[{payday, set_aside_cents}], accrued_target_by_period[{payday, accrued_target_cents}], per_month_cents, catch_up, status}]`, `buckets[{id, annualised_cents, per_month_cents, reserved, reason}]`, `irregular{total_cents, uncapped_total_cents, cap_cents, cap_bp, discretionary_monthly_cents, cap_applied, over_cap}`, `estimate: true`.

`need = max(0, planned - funded)`. It is set aside on the paydays `p` with `today <= p < due` (a payday today counts, the due day does not), at least one (none: a single entry dated today): every payday gets `need / n` and the first `need % n` one cent more (largest remainder, so the schedule sums to the need to the cent). `accrued_target` after a payday is `min(funded, planned)` plus what was set aside up to it. `per_month_cents = ceil(need / months_left)`, whole calendar months to the due date, at least 1. `runway_periods` is the number of such paydays before the one-entry fallback; `catch_up` is a need with fewer than `min_runway_periods` of them (the whole need is spread to the due date, never past it) and the status is `behind`; no need is `ahead`; else `on_track`. A bucket sets aside `ceil(annualised / 12)` a month; with a discretionary figure the cap is `discretionary * irregular_cap_bp / 10000` (rounded down) and, while the reserved total is above it, the largest bucket (per month, then id) is `reserved: false, reason: over_cap`; exactly at the cap nothing is dropped. A bad value is `bad_request`.

### `classify`, `explain`, `rule_test`, `validate_rule`, `normalise`

A rule is `{id, category, conditions, priority=100, origin=person|learned|accepted_llm|default, mode=apply|ask,
enabled, tags[], attribution{person: basis points}}`. `conditions` is a tree of `{"all":[..]}`, `{"any":[..]}`,
`{"not":{..}}` over leaves `merchant`, `text {contains|regex}`, `amount {min,max}` (units, absolute), `account`,
`direction`, `day_of_month`, `kind`; depth <= 4, <= 20 leaves; a regex is anchored, <= 80 characters and has no
nested repetition. `select`: `first` (default: by origin, priority, id) or `scored` (within one origin the most
specific rule wins). Order of authority: linked transfer, the person's own category, rules (person, learned,
accepted, default), the merchant profile (`profiles{key: category}`), an accepted suggestion, `Uncategorised`.
An `ask` rule never applies, it appears as `proposal`.

`classify` {rules, txs, own{id:cat}, linked[], profiles, suggestions, report_conflicts} gives per movement
`category, source, rule_id, tags, attribution, proposal, merchant_key, merchant`; with `report_conflicts`,
`report{conflicts[{winner,loser,count,examples}], never_wins[], matches_nothing[]}`. `explain` {rules, tx, ...}
answers "why this category": every rule in order with `matched`, `winner`, `shadowed_by` and a per-condition trace.
`rule_test` {rule, rules, txs, own} is the dry run before saving: `matched`, `changed`, `kept` (the person's
own categories are never changed), `changed_ids`, and `plan`, the **query plan** for "apply to similar past
transactions" (a conservative database pre-filter: `merchant_keys, accounts, text_contains, direction,
min_cents, max_cents, day_of_month, exact`). `validate_rule` {conditions} -> `{valid, error?, plan?}`.
`normalise` {descriptions[]} -> `{items[{key,display,person_like}]}` (card and POS noise, processor wrappers,
accents, case; byte-identical to `cashflow.mkey`, because stored rules carry these keys).

### `attribute`

In: `people[{id, label?, external?, family_view?}]` (their order is the tie order), `accounts[]` (`joint`,
`person` = owner), `txs[]`, `categories{id: cat}`, `skip[]` (linked transfers), `rule_overrides{id: shares}`, `viewer?`,
and the parameters, which the person edits (a **share** is `{person: basis points}`, 10000 = 100%; people left out
share the rest equally; all named means exactly 10000):

```
"default":     {"alice": 5000}                       # default 50%: the other person gets the rest
"by_category": {"Home": {"alice": 3000, "bob": 7000}}
"history":     [{"from": "2026-06-01", "default": {...}, "by_category": {...}}]   # effective-dated overlays
"tx_overrides": {"<tx id>": {...}}
"remainder":   "largest" | "people_order"
```
Precedence per movement: its own override, the classifying rule's override, the category share, the default
share (all as in force on the movement's date), then an equal split. A movement on a non-joint account goes 100%
to its owner. Whole cents are split by largest remainder: **the parts always add up to the movement**, for any
number of people and either sign; a person with a 0 share never gets a cent.
Out: `rows[{id, source, shares_bp, parts_cents}]`, `by_person`, `cells[{person,category,month,cents}]` (see the viewer rule below),
`family`, `totals{total_cents, attributed_cents, unattributed_cents, closes}`.

Household rules that travel with the numbers (shared ownership design, `eri-finance-shared-ownership.md`):
* **The family view has ONE switch: the household consent of SPEC 917**, opt-in, default OFF, per person.
  This crate stores nothing and audits nothing: the caller fills `people[].family_view` from that consent, and the
  Python store keeps the switch and writes the audit row. `family.members` lists every member; one who did not
  consent has `totals: null` (no figure, not zero) and is named under `excludes`. The `family_view` op is only a pure
  helper that returns the new switch map and the shape of the audit line (`action`, `person`, `actor`, `at`: never an
  amount); calling it persists nothing.
* **External counterparts are label-only.** A person with `external: true` (someone outside the household who holds
  the rest of a company, say) can receive a part so that sums close, is flagged `third_party`, never appears in
  `family`, has no switch, and the crate has no way to contact anyone: it has no network and no clock.
* **Categories stay private (D4).** Per-category cells are returned only for the `viewer` named in the request; with no
  `viewer` there are none (`cells_visible_to: null`), and `"viewer": "*"` is the explicit trusted server-side ask for
  every person's cells, never for a screen.
* A shared item with no privileged owner (a mortgage either person creates and shares) is not modelled here: the
  household split of SPEC 920 and the shared items of the ownership design keep their own rules; this crate only
  computes shares from the parameters it is given.

## Binary and limits

`eri-finance-match run` reads one request on stdin and writes the answer on stdout (exit 0 ok, 2 contract
error, 1 usage). `eri-finance-match serve`: `POST /v1/match`, `GET /health`, **loopback only** (a non-loopback
`ERI_FINANCE_MATCH_LISTEN` is refused; default `127.0.0.1:8798`). `ERI_FINANCE_MATCH_MAX_BODY` (64 MiB),
`ERI_FINANCE_MATCH_MAX_TXS` (500000), `ERI_FINANCE_MATCH_MAX_RULES` (5000), `ERI_FINANCE_MATCH_CONCURRENCY` (2; more
gets 429), `ERI_FINANCE_MATCH_TIMEOUT_SECS` (120). No database, no outgoing connection, no file access, no logging of bodies.

## Held to Python

`shared/finance-match-golden/` (`gen.py` from the Python reference, `--check` fails when stale) holds merchant
keys (byte for byte), transfer pairs and tiers, streams and events, and rule verdicts. Read by
`cargo test -p eri-finance-match --test golden`. Deliberate differences from the Python:

1. Reconcile solves any component exactly (Hungarian) instead of a bitmask DP; `max_component` keeps the spec's 12 as the default. Held by `tests/divergences.rs` and `test_finance_match_divergences.py`.
2. The FX weekend test is "a Saturday or Sunday inside the range" on both sides. The Python used to test `toordinal() % 7 in (5, 6)` (a Friday or a Saturday); fixed, and held by the `fx_transfers` golden cases.
3. A rule's merchant leaf falls back to the merchant derived from the description when the transaction has no `merchant` (explicit test on both sides).
4. Subscription money is cents (Python floats; an explicit test on both sides checks one cent); confidences agree to a thousandth. `duplicate_charge`, `status`, `totals`, `not` conditions, `scored` selection, tags, attribution overrides, conflicts, explanations, query plans, many-to-one, `cross_person`, pending legs and the whole attribution engine are new.

## Tests and numbers

Unit tests per module, `tests/golden.rs`, `tests/props.rs` (proptest: a valid assignment, every movement shown
exactly once, deterministic, order free, idempotent; shares always sum to the total), and a timing run on
200000 invented transactions (400 monthly subscriptions over 36 months, 5% own-account transfers, the rest
card noise): `cargo test --release -p eri-finance-match --test bench -- --ignored --nocapture`.
Measured on the shared build host with other jobs running, best of two runs: see the PR description for the figures.
`many_to_one` bounds its search by date like the one-to-one path but is not benchmarked at scale; pass `today`
(60-day horizon) to keep the pool small in real calls.

## Follow-ups (not in this slice)

* Python `plan/rules.validate` does not accept `not`, so a `not` rule cannot be stored until it does.
* The Python FX weekend test looks at a Friday or a Saturday (`toordinal() % 7 in (5, 6)`); the Rust side uses Saturday and Sunday.
* Nothing calls the crate yet: the wiring of `finance_agent/plan` to the loopback endpoint (with the Python as fallback) is the next slice.
