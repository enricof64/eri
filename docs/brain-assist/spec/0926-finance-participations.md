## 926. ERI Finance: participations and companies in Beni (2026-12-13, branch `docs/finance-raw-ledger`)

Specification of the design `docs/design/2026-12-finance-participations.md` (read it for the model, the boundary with the Team editions and the rejected alternatives). Extends SPEC §922 (assets), §917 (household) and §919 (approved writes). **Documentation only: no code, no schema file, no `schema.json` is changed.** Off by default behind `FINANCE_ENTITIES_ENABLED` (requires `FINANCE_ASSETS_ENABLED`).

### 926.1 Contract (read, v1 additions; optional fields only)

- **Types**: `AssetCategory` gains `equity_stake` (`business` keeps its §922 meaning). `Asset.stake?{entity_id?, entity_name, stake_percent, shareholder_id?, units?, cost_basis, valuation_method (stake_value|net_equity|historical_cost), shareholders_summary}`. `Entity {id, name, kind (company|vehicle|partnership|other), currency, status, role (owner|member), equity?, equity_as_of?, basis, register[{holder_label, kind (me|eri_member|external|treasury), percent}], unlisted_percent}`. `ShareholderLoan {id, asset_id, entity_id?, principal_initial, principal_residual, residual_as_of, rate_annual?, maturity_date?, subordinated}`. `AssetProfitability` gains, for a stake, `distributions_received, yield_on_cost, yield_on_value, total_gain, multiple, money_weighted_return, n_confirmed, n_unconfirmed`.
- **Routes** (`GET /app/view/v1/…`, §900 envelope, capabilities `entities, equity_stakes, shareholder_loans`, default false): `entities`, `entities/{id}`, `entities/{id}/register`, `entities/{id}/accounts`, `assets/{id}/stake`, `assets/{id}/shareholder-loans`. brain-assist forwards them as reads.
- **Errors**: `finance.entity_not_found` 404 (also for a non-member, never 403), `finance.entity_register_invalid` 422 (Σ percent > 100, or a negative one), `finance.entity_disabled` 404, `finance.stake_invalid` 422.
- **Totals**: my total counts `value_total × my owner share` of each stake, once; the entity's own accounts and assets are **never** added (`basis.excludes` says «counted through the stake»); an entity «look-through» is information beside the total. A stake without a value counts 0 and is listed in `excludes`. `net_equity` is floored at 0 and offered only as a **pending estimate** (§922.6 mechanism). A shareholder loan is a receivable at `principal_residual`, labelled «not discounted, credit risk of the company», separate from the stake.

### 926.2 Store (native `finance`, next `schema_version` after §922's)

`finance.entity`, `finance.entity_member {entity_id, person, role, accepted, invited_by, accepted_at}`, `finance.shareholder {id, entity_id, kind, person?, label?, percent numeric(7,4), units?, unit_nominal?, as_of, note?}` (CHECK `percent` in [0,100]; Σ ≤ 100 checked at write), `finance.shareholder_loan`, additive nullable `entity_id` on `finance.account` and `finance.asset`, new scope `entity:<id>` readable only by accepted members. Transactions of the stake use `asset_link(kind='transaction')` with the new kinds `dividend, capital_return, capital_contribution, shareholder_loan_out, shareholder_loan_repayment, shareholder_loan_interest, fee`; **no column is added to `finance.transaction`**.

### 926.3 Rules

- External shareholders are **not users**: a free optional `label` and a `percent`, nothing else. Members see the whole register, a non-member nothing. Each ERI member edits only their own row; the owner edits the external rows.
- `asset_owner.share_percent` (how the holding is split between ERI people) and `stake_percent` (how much of the entity the holding is) are different; a linked stake reads `stake_percent` from its register row.
- **Percentages**: less than 100 is allowed (shown as «not listed»), more than 100 is refused, nothing is normalised; the person's 20% stays 20%.
- **Several ERI members of one entity** each hold their own stake; the household counts only the stakes of people who gave consent (the joint-account rule, §917), the entity's content is never summed into it.
- `dividend` is income received (net, no tax computation); `capital_return` lowers and `capital_contribution` raises `cost_basis`, neither is income or cost. The association rules and the «never silent on another adult» rule of §922.5 apply unchanged.
- **Privacy**: values, percentages, loan amounts and names of companies or partners never appear in a push, lock-screen card, log, error, telemetry, valuation-provider call, project page or `ask_brain` index; an agent tool returns an entity's register only to members; exports flag external labels `third_party=true`.
- **Team boundary** (not built here): bookkeeping, VAT, invoicing, payroll, tax, roles beyond owner/member, cap-table events, consolidation, non-ERI partners as users.

### 926.4 Agent tools

Reads (compact, with the `basis` line): `entities_list`, `entity_detail`, `stake_detail`. Writes, each one call behind the §919 card, never confirmed by the agent: `entity_create`, `shareholder_set`, `stake_create`, `stake_set_value`, `shareholder_loan_set`. `operation_id`s final at implementation; descriptions in English.

### 926.5 Phases

A1 entity, register, `equity_stake` asset, declared value, totals. A2 distributions, contributions, cost basis, returns. A3 entity-owned accounts and assets, entity totals, `net_equity` pending estimate. A4 shareholder loans. A5 invitation and acceptance of other ERI members, household consent, `register_mismatch` card. A6 Kotlin core and screens (en+it). A7 wrapper: link a wrapper account to an entity by reference. Each phase: contract regenerated, tests, flag off.

### 926.6 Tests and what is verified (target)

Planned, none run (documentation). Invented golden vectors (stake value, net equity floored at 0, cost basis, yields, multiple, money-weighted return with fewer than two flows refused) shared with the Kotlin `commonTest`; register checks (Σ ≤ 100, under 100 not scaled, over refused, own-row editing only); the stake counted once and the entity content never added; household counts only consenting stakes; **privacy on the serialised JSON of every route, tool result, log line and push**: an external label, a percentage and a loan amount planted in the data never appear outside the members' responses; a non-member gets 404 on an entity, a register or a stake; the schema applies twice; flag off gives 404.

**Not included, on purpose**: everything in the Team boundary above, automatic valuation without approval, any company-valuation provider, consolidation of an entity into personal totals, tax computation. **Open decision (Enrico)**: what an accepted member sees by default (the whole entity page, recommended, or only the register and their own stake).
