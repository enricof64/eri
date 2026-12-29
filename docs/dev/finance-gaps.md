# ERI Finance: spec against code, gap list (2026-12-25)

Checked against `origin/main` at `e12e90073`. Every item says where the spec is, whether the code is on main, which flag gates it (all flags are **off by default**; the master is
`FINANCE_PLAN_ENABLED`, the cash-flow parts are `FINANCE_PLAN_CASHFLOW_<PART>`), and whether tests pin it. «PR» means an open pull request that carries the item; this list does not
duplicate that work. Paths are under `integrations/*/server/finance_agent/` unless written in full.

## Cash-flow plan (`docs/dev/eri-finance-cashflow.md`, section 20)

| Slice | In code on main | Flag | Tests | Note |
|---|---|---|---|---|
| CF0-CF1b roles, pay period, own-transfer pairing | yes | `CASHFLOW` + `ROLES` | `test_plan_cf0/cf1/cf1b` | the weekend rule of the FX pairing is pinned by `test_finance_gaps_pins.py` |
| CF2-CF4 detector, occurrences, reserves | yes | `RESERVES` | `test_plan_cf2/cf3/cf4` | |
| CF5, CF5b spendable | yes | `PLAN` | `test_plan_cf5/cf5b` | the household share is fixed at 50% (`SHARE_BP`), see gap 4 |
| CF6 forecast, CF7 year and alerts | yes | `FORECAST`, `YEAR`, `ALERTS` | `test_plan_cf6/cf7`, Rust `cashflow.rs` | the host does not schedule `alerts/run` |
| CF8 Allocation | PR #449 | `PLAN` | in the PR | the web editor of the Allocation depends on it |
| CF9 monthly report | PR #450 | `PLAN` | in the PR | |
| CF10 web screens | yes, except the Allocation editor | the parts above | `eri-brain-dashboard/tests/finance-cash-*.test.mjs` | |
| CF11 app screens | yes (Budget zone, roles, goals, cash, month) | the parts above | `FinanceBudgetTest`, `FinanceControllersTest` | no Allocation, no report until #449/#450 |
| **CF12 agent surface (cards for the cash-flow ops)** | **no** (`CASHFLOW_OPS` is screens only) | none yet | none | gap 1 |
| CF13 goal and debt what-ifs | yes | `APPENDIX` | `test_plan_cf13` | |
| CF14 activity ledger (side activity) | flag name only | `ACTIVITY` | none | not started |
| CF15 screens «Conti e ruoli» + activity page | roles screens yes, activity page no | | | follows CF14 |
| CF16-CF19 income model from documents, reimbursements, engine income process | no | `INCOME` | none | not started; needs ERI Files documents |
| CF20-CF22 Fiscale core, declared items, tax in the calendar | caller, profile, declared items, overrides, `/cashflow/tax` | `TAX` | `test_tax_*` and Rust `tax_estimate`, `tax_packs*` | calendar into reserves/alerts: check CF22 before claiming it |
| CF23 first parameter sets | FR 2025 and 2026, IT 2026 | | `tax_packs_shipped.rs` | values are data and need human review (see each pack README, «Review before relying on it»); no IT 2025 pack: do not write one without the official sources |
| CF24 Fiscale screens | app: a read-only «Taxes» screen under Settings (estimate, parameters, credits, calendar, declared items; the view proxy allows `cashflow/tax` only); web: not yet; no edits on the phone | `TAX` | `FinanceTaxTest`, `test_finance_tax_proxy.py` | |
| CF25 tax agent | proposals generator on main (`tax/proposals.py`, `tax/agentpacks.py`) | `TAX` | yes | |

## Cross-cutting items

| Item | In code | Flag | Tests | Note |
|---|---|---|---|---|
| Numeric engine as a service | the crate yes, the compose profile is PR #452 | `FINANCE_ENGINE_URL` | Rust + `test_plan_cf6/cf7` | without it forecast bands and `tax_estimate` answer «not available» (degradation is tested) |
| Plan write trust (`via`, `rev`) | yes (PR #446 merged): `rev` required, `via=card` needs the signed proof | | `test_plan_*` | replay and stale revision are pinned in `test_finance_gaps_pins.py` |
| Family view (SPEC 917/920) | yes | `FINANCE_VIEW_ENABLED` | `test_finance_household*` | |
| Beni (assets, 922) and participations (926) | yes | `FINANCE_ASSETS_ENABLED`, `FINANCE_ENTITIES_ENABLED` | `test_finance_asset_tools`, `test_finance_entity_tools` | |
| Raw ledger (925) | yes, append-only | `FINANCE_RAW_ENABLED` | `test_raw_pg_real.py`, `test_finance_gaps_pins.py` | an approved purchase or sale never touches it (pinned, gap 2) |
| Agent records purchases and sales | yes: `finance_activity_create/supersede` write the native activity store behind a card | `FINANCE_PORTFOLIO_ENABLED` + `FINANCE_WRITES_ENABLED` | `test_finance_portfolio_tools.py`, `test_portfolio_store_entry.py` | linking a bank outflow to a purchase (`security_link`) and `sale_match` are screens only on purpose (`_no_agent`) |
| Plan schema on a real Postgres in CI | yes, `tests-realdb` runs it with the plan flags | | `realdb.yml` | the `*_live_pg.py` files still skip without a DSN |

## Gaps, ranked by value

1. **CF12, the agent surface of the cash-flow layer.** The agent cannot propose a reserve, an earmark, an expected occurrence, a recurring-item edit, a goal contribution or an
   alert snooze; the person edits them on screen. A card tool over a safe subset, behind its own flag, closes it (next PR).
2. **Purchases and sales through the agent must leave the raw ledger untouched.** True by construction, now pinned by a test.
3. **Allocation editor and monthly report on web and app** (blocked on #449, #450).
4. **Household share in CF5/CF6 is fixed at 50%** although the attribution of the household account exists (Books C): spendable and forecast ignore a 60/40 split. Touches
   files that #449 and #450 change, so it waits for them.
5. **CF14 activity ledger, CF16-CF19 income model**: not started; they are the largest remaining slices (about 130 hours in the plan).
6. **Alerts are not scheduled by anything in the repository** (`alerts/run` is called by the host).
7. **Tax packs**: IT has one year, FR two; each pack lists the rules that need a human check. Only an owner with the official sources can extend or confirm them.
8. **Provider names in a folder name** (`integrations/portfolio-tracker/server/finance_agent`): a mechanical rename, tracked in `eri-finance-plan.md`.
