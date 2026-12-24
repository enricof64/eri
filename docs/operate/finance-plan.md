# ERI Finance, the plan: own-account transfers, spending limits, rules, subscriptions, "can I afford it?"

The plan layer sits on top of the bank feed of both modes (wrapper and native): the same surface for everybody, only the investment side differs.
Specification: SPEC §943. **Everything is off by default, per feature and per person**; nothing is rewritten: every result is an overlay row that points at
a movement, and dropping the overlay (the rollback file of each slice) restores today's numbers exactly.

## Switch it on

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_PLAN_ENABLED` | master flag: the plan is *available* (it needs `FINANCE_NATIVE_ENABLED` for the store and `FINANCE_VIEW_ENABLED`, not the person's native mode) |
| `FINANCE_PLAN_TRANSFERS` | B1 reconciliation of transfers between the person's own accounts |
| `FINANCE_PLAN_ENVELOPES` | B2 monthly category limits with rollover, pace and projection |
| `FINANCE_PLAN_RULES`, `FINANCE_PLAN_LLM` | B3 categorisation rules; suggestions by the local model |
| `FINANCE_PLAN_SUBSCRIPTIONS`, `FINANCE_PLAN_WEB_LOOKUP` | B4 subscriptions and merchant knowledge; a web lookup of a merchant *name* only |
| `FINANCE_PLAN_AFFORD` | B5 the "can I afford X?" answer |
| `FINANCE_PLAN_CHARTS` | B6 the data routes of the charts (daily spend, waterfall) |
| `FINANCE_PLAN_CASHFLOW` | the cash-flow layer (`docs/dev/eri-finance-cashflow.md`): the master of its parts, off by default, and every part also needs the person's own cash-flow switch (`cashflow_enabled`). Parts: `FINANCE_PLAN_CASHFLOW_{ROLES,RESERVES,FORECAST,YEAR,ALERTS,PLAN,ACTIVITY,INCOME,TAX,APPENDIX}` |
| `FINANCE_PLAN_CASHFLOW_ROLES` | CF1: the pay period derived from the income account, account-role suggestions and their confirmation (`role_set`, `income_confirm`). CF1b (same flag, no new variable): an account may carry several roles (`role_set` with `roles`, `role_clear` with `role`; `schema_plan_cf1b.sql`, rollback `schema_plan_cf1b_rollback.sql`), and transfers between the person's own accounts are paired and left out of income and spending (`/cashflow/transfers`, the approved writes `pair_confirm` and `pair_clear`). The rollback keeps one role per account (the first set). With `FINANCE_MATCH_URL` set the facts come from the Rust crate, else from the Python reference |
| `FINANCE_PLAN_CASHFLOW_RESERVES` | CF2: the annual and irregular recurring-cost detector (drift, seasonality, ranges, regularity profile), its read-only review queue (`/cashflow/recurring`) and the approved write `recurring_set` (accept, ignore, edit). Detection reuses the `subscriptions` op of the match crate in `annual_mode: drift` (36 months of history; the strict mode and every other number stay byte-identical). A candidate is listed, never counted; the reserve itself arrives with CF4. CF3 (same flag, no new variable): the expected payments of the active recurring items with their states (`/cashflow/occurrences`: expected, paid, changed, early, late, missing, duplicate, skipped, manual_paid, and suggested or review while a movement waits for the person) and the approved write `occurrence_set` (mark paid, skip, confirm or refuse a movement, undo); `schema_plan_cf3.sql`, rollback `schema_plan_cf3_rollback.sql` (only the person's decisions are stored). With `transfers_auto` on in the person's plan setting a good match is applied, else only suggested. The `expected_match` op needs no new crate setting: with `FINANCE_MATCH_URL` it is the Rust crate, else the Python reference. CF4 (same flag, no new variable): the recurring-item columns of 14.2 (`amount_low`, `amount_high`, `season_month`, `season_day`, `drift_bp`, `annualised`, `reserve_mode`, `kind_signal`; `schema_plan_cf4.sql`, rollback `schema_plan_cf4_rollback.sql`; `cadence` stays free text, nothing to migrate), the reserve plan (`/cashflow/reserves`: the set-aside schedule of the accepted annual, semiannual and quarterly costs by largest remainder, the catch-up flag and the cap on the irregular ones against the average monthly discretionary spend, read from the plan setting `irregular_cap_bp` and `min_runway_periods`) and the approved writes `reserve_set` (switch a reserve on or off for an accepted cost) and `earmark_set` (earmark part of a savings account; ERI moves no money). A reserve is an estimate and changes no other number until the spendable amount (a later step) reads it. The `cf_reserve_plan` op needs no new setting either: with `FINANCE_MATCH_URL` it is the Rust crate, else the Python reference |
| `FINANCE_PLAN_CASHFLOW_PLAN` | CF5: the spendable amount, computed once on the cash side by account role (`/cashflow/spendable`: «available until payday» with the daily allowance, and «spendable this month», every term with what is behind it), the standing contribution of a goal (`goal_contribution_set`) and the minimum of a debt (`debt_terms_set`, with a loan record of §922 read when it exists; `schema_plan_cf5.sql`, rollback `schema_plan_cf5_rollback.sql`). With it on, `/envelopes` gains one `spendable` block (the pool of the month and what the flexible limits hold); with it off every budget answer is byte-identical. No new variable: it is the `PLAN` part. The agent tool comes later; nothing here moves money |
| `FINANCE_PLAN_CASHFLOW_FORECAST` | CF6: the projected cash of each pool (personal, household, savings) for 7 to 120 days with its bands, the lowest day with its words, the first day under the buffer and the calendar of the same items by week (`/cashflow/forecast`; read only, nothing is moved and nothing is stored). With `FINANCE_ENGINE_URL` set and answering the bands are the 10th, 50th and 90th percentile of 2000 seeded worlds; without it the answer is the single deterministic line and says so (`bands: false`). No new part: it is the `FORECAST` part |
| `FINANCE_PLAN_CASHFLOW_APPENDIX` | CF13: the what-ifs of the cash-flow appendix: when a goal is reached and what each payday would have to be for a target date (`/cashflow/goals/{id}/whatif`), and when the debts are paid off under snowball, avalanche or a custom order against paying the minimums only (`/cashflow/debts/whatif`), plus the approved write `debt_plan_set` that saves the person's plan (`schema_plan_cf13.sql`, rollback `schema_plan_cf13_rollback.sql`). Read only, hidden routes, off by default, nothing is moved and no number of the spendable amount changes (`D` holds the minimums only). The arithmetic is exact integer cents and does not need `FINANCE_ENGINE_URL` |
| `FINANCE_ENGINE_URL` | CF6: the Rust numeric engine (`eri-finance-engine`, `docs/dev/eri-finance-engine.md`) over a local address, e.g. `http://127.0.0.1:8802`; empty = the Python deterministic line; a non-local URL is ignored (the amounts stay on this host). The op used is `cf_forecast`; an engine that does not know it is treated as unavailable |
| `FINANCE_PLAN_STALE_DAYS` | a bank feed older than this many days is said to be stale before any number (default 3) |
| `FINANCE_HOLIDAYS` | comma-separated ISO days that are not business days for the transfer window (default none) |
| `FINANCE_PLAN_CASHFLOW_TAX` | ERI Fiscale (`docs/dev/eri-finance-cashflow.md` 27), off by default: the hidden route `/cashflow/tax` (the estimate of an income year: liability and balance as low, expected, high; the reserve to set aside; the tax advanced against the tax due, informational) and its approved writes (`/cashflow/tax/prepare`, `/cashflow/tax/write`: profile, incomes, payments, declared items, overrides). **An estimate, not tax advice; it files nothing.** The calculation is the Rust `tax_estimate` op only, called over `FINANCE_ENGINE_URL` (the same variable as CF6, above): with no engine the state is `unavailable`, never a figure. A declared item counts only once a person confirms it; an agent card can only propose one, and only an entry of the person's country catalogue (`tax-packs/agents/<CC>/`, the same folder as `FINANCE_TAX_PACKS_DIR`): `POST /cashflow/tax/candidates` (tags, amount and date of an expense) returns the candidates with the rule citation and its date, the conditions, the evidence needed and the effect on the estimate as a «what if» that is never stored; nothing is added until the op `tax_item_propose` and nothing counts until the person confirms. `schema_plan_tax.sql` (applied by the tax store itself the first time a tax route is used), rollback `schema_plan_tax_rollback.sql` (the person's profile, incomes, payments, items and overrides; the shipped packs are files and are not touched) |
| `ERI_FINANCE_ENGINE_BIN` | tests only: the path of a built `eri-finance-engine` binary. Where it is set, `tests/test_tax_caller.py` holds the request the tax caller builds to the REAL engine (which rejects unknown fields); unset, that test is skipped |
| `FINANCE_TAX_PACKS_DIR` | ERI Fiscale: the folder of the shipped parameter packs (`<CC>/<year>-v<n>.json`, see `tax-packs/README.md`). Default `/app/tax-packs` (the finance-agent image carries them), else the checkout's `tax-packs/` |

`FINANCE_WRITES_ENABLED` (brain-assist) lets the agent ask for the writes below as phone cards.

**Card proof.** `via: card` in the body of `native/plan/write` is only a claim. The service takes a write as an approved card only with the header
`X-Finance-Card-Proof`: an HMAC that brain-assist makes after the person approved on the phone, over the person, the operation and the frozen
arguments (with their `rev`), good for ten minutes. Set the **same** secret on both sides: `FINANCE_CARD_SECRET` (or `FINANCE_CARD_SECRET_FILE`)
on brain-assist and on the finance service. Without it on the service no write counts as a card (the cards fail, the person's own screens keep
working); a `via: card` without a valid proof is refused (403) and never skips `require_cards`. Every write also needs the `rev` returned by
`prepare` (422 without it). `plan_setting_set` changes the plan knobs only: the person's own switches (`enabled`, `require_cards`, `cashflow_enabled`,
`lookup_allowed`, `transfers_auto`) are changed on their setup screen (`PUT native/plan/setting`), never by a card.

**Host setting.** With `FINANCE_PLAN_ENABLED` on, the finance service lists five more read-only operations in its OpenAPI document (`native_transfers_review`, `native_budget_status`, `native_can_i_afford`, `native_subscriptions`, `native_merchant_lookup`), which the finance agent admits through its `native_*` family. They count against the MCP tool cap: set `MCP_MAX_TOOLS` to **106** (101 without the plan) *before* you turn the plan on, or the cap silently drops a tool. With the plan off the document, the tools and the agent are exactly as before.

1. **Per person.** After the flags, each person turns the plan on from their own Finance setup screen (`PUT native/plan/setting`, `enabled`). Until then every
   route answers 404 and the screens and the agent show nothing: the behaviour is byte-identical to before (a test pins it).
2. **Schema.** `PgStore.ensure_schema()` applies `schema_plan_b1.sql` ... `schema_plan_b4.sql` (additive, idempotent) only with `FINANCE_PLAN_ENABLED`. Each has a
   `_rollback.sql` next to it; take a dump first if the links, rules or limits must be kept.
3. **Transfers.** Two movements on two own accounts with the same amount to the cent (or a small fee / FX difference), within 0 to 3 business days, are scored;
   `>= 0.90` is linked automatically only after the person's one-time opt-in (`transfers_auto`, offered as a card), `0.60..0.90` is a suggestion with a one-tap
   confirm, a tie always goes to review. A link is undoable from the list; a rejected or undone pair is never proposed again. Linked movements are neither
   spending nor income in the cash flow, categories, Sankey, budget, recurring and the charts (one filter, `plan.filters.exclude_transfers`). A deferred-debit
   card lump with no card account connected is **not** hidden: it stays spending and is listed as an unallocated settlement.
4. **Keep it current.** Run the matcher after every bank sync, from the same host cron:
   `docker compose exec -T finance-agent /usr/local/bin/python3 -m finance_agent.plan.run match` (`--dry-run` writes nothing). It makes no bank and no model call.
5. **Before turning anything on: score your own history.** `python -m finance_agent.plan.run report` prints counts and score bands only (no merchant,
   descriptor, account or amount). Read it, adjust the thresholds if needed, then turn the flag on.
6. **Writes.** The agent never writes directly: `finance_transfer_write`, `finance_plan_write` and `finance_rule_write` each ask the finance service to validate
   and freeze a revision, then put a phone card in front of the person; the effect runs only on approval, with exactly the frozen arguments, and is refused
   if the data moved since. The person's own screens edit directly (audited, undoable) unless `require_cards` is set in their settings.

## ERI Fiscale: turning it on (an estimate, not tax advice)

`FINANCE_PLAN_CASHFLOW_TAX` is off by default. Nothing in this section is deployed by a merge: it is the order to follow when you choose to.

1. **The engine.** The calculation is the Rust `eri-finance-engine` and nothing else (no Python port). Run it as a sidecar that shares the network namespace of the finance
   agent (`network_mode: "service:finance-agent"`, sketch in [eri-finance-engine.md](../dev/eri-finance-engine.md) section 9), then set `FINANCE_ENGINE_URL=http://127.0.0.1:8802`
   in the finance agent's environment file. With the variable empty or the engine down, `/cashflow/tax` answers `state: unavailable` and shows **no figure**.
2. **The packs.** The finance-agent image carries `tax-packs/` (parameter packs and the tax agents' catalogues); `FINANCE_TAX_PACKS_DIR` only moves the folder. A country or year
   with no pack answers `no_pack`: the person can write a flat rate and an allowance of their own (labelled custom, unverified). A new pack year is a file, not a deploy of code.
3. **The flags.** The master `FINANCE_PLAN_ENABLED`, `FINANCE_PLAN_CASHFLOW` and `FINANCE_PLAN_CASHFLOW_TAX`, plus each person's own plan and cash-flow switches. Until all are on, the
   routes answer 404 and are not in the OpenAPI document.
4. **Schema.** `schema_plan_tax.sql` (applied by the tax store itself the first time a tax route is used, additive, idempotent; it is not in the list of the other plan files); rollback `schema_plan_tax_rollback.sql` drops only the five `finance.tax_*` tables
   (the person's profile, income lines, payments, declared items and overrides). The packs are files and are not touched. Take a dump first if those must be kept.
5. **What it does and does not do.** It estimates the tax of an income year (low, expected, high), the reserve to set aside, and the tax already advanced against the tax due
   (from the withholding the person enters with each income and the payments they record: informational). The tax agents **only propose**: an agent card may add a
   possible deduction or credit of the country catalogue to the list, it counts for nothing until the person confirms it on their own screen, and nothing is ever filed or sent to
   an authority. A person's own numbers (an override) replace the whole shipped set for that person and say so.
6. **Privacy.** Everything is per person; the person's key never reaches the engine (a custom set carries an opaque owner key), and no amount, kind or reference is written to a log line.
   A second person never sees, confirms or changes another's items.

## Privacy

Nothing about a person leaves the server except, if the person allowed it, the *name* of a merchant in a web lookup (never an amount, date, account or person).
Suggestions and the lookup summary run on the local model only. No amount or merchant is written to a log line or a notification title.

## Not done, on purpose

ERI never cancels, pauses or contacts a merchant or bank, never moves money, never writes to Wealthfolio, gives no financial advice (the affordability answer
is arithmetic with its basis). Split transactions, tags, zero-based budgeting and the forecast band are later slices (SPEC §943.17).
