# Finance participations and companies («Partecipazioni e società»): stakes as assets, companies as entities (2026-12-13)

Status: design only, nothing built. Extends `2026-12-finance-assets.md` (SPEC §922, read it first: categories, ownership, valuations, links, privacy, household rule) and is specified by SPEC §923.
All names, percentages and amounts are invented (`alice`, `bob`, «Example Holding Ltd»); no real company, partner or figure appears here.

## 1. Why, and the principle

Many people hold a small stake in a company or an investment vehicle (20%, 5%, a few units of a club deal), and some own a small company that has its own accounts, investments and assets.
§922 can hold a `business` asset with one value; it cannot say «I own 20%», it does not know the other partners, it has nowhere for dividends, a shareholder loan or the company's own accounts.

Principle: **two different things, never mixed in a total.**

1. **The stake** (`equity_stake`, an asset in §922) is what *I* own: a percentage of an entity. Only the stake counts in my net worth, never the content of the company.
2. **The entity** (`finance.entity`) is the company itself: it has its own accounts, assets, liabilities and transactions, viewed on its own page with its own totals. Its content is **not consolidated** into anybody's personal totals (that would count the same money twice: once as the stake, once as the company's account).

Rules inherited from §922: every number says where it comes from and how old it is; a machine never changes a value the person typed; the scope of a record wins over any link.

## 2. Boundary with the Team editions

This is the **first step**, not a Team module. What is in: an entity with a member list, a register of shareholders, its own accounts, investments, assets, liabilities, transactions, the stake of each ERI member, distributions, shareholder loans. What is **not** (it is where this design runs into the Team editions, `docs/design` Team edition notes, and stops):

| Out here, belongs to Team | Why it is the boundary |
|---|---|
| Double-entry bookkeeping, chart of accounts, closing the year, balance sheet and P&L statements | needs an accountant workflow and legal formats |
| VAT, invoicing, payroll, tax returns, social contributions | jurisdiction-specific, regulated |
| Roles beyond `owner`/`member` (accountant, auditor, approver), approvals by several people, audit trail export for a third party | the Team permission model |
| Consolidating several entities, intercompany, multi-entity dashboards | Team reporting |
| Cap-table events (rounds, dilution, vesting, options) | the register keeps a percentage, not a legal cap table |
| Non-ERI shareholders as users | external partners are **never** ERI users here (section 4) |

Where it overlaps (an entity with several ERI members) the first step already works for two or three people who all use ERI Finance; it does not pretend to be a company back office.

## 3. Model

### 3.1 The entity

`finance.entity {id, name, kind (company|vehicle|partnership|other), currency, status (active|dormant|closed), created_by, created_at, notes}` and `finance.entity_member {entity_id, person, role (owner|member), accepted, invited_by, accepted_at}`.

- Scope of an entity's rows is `entity:<id>`: a fourth scope next to `person:`, `joint:`, `household`. **Readable only by accepted members.** Nothing else grants sight: not a project, a link or a conversation.
- Owned by the entity (additive columns, nullable): `finance.account.entity_id`, `finance.asset.entity_id`, liabilities as loan accounts of the entity. Transactions of an entity account carry the scope of the account. The entity's own page totals: `equity = accounts + assets − liabilities`, with a `basis` (which items, which dates, what is stale), exactly as §922.
- An entity without any data of its own is legal (just a name and a register): the person only wants the stake.
- Native only in the first phases. In wrapper mode the entity record, the register and the stake live in the ERI sidecar (like §922 assets); entity-owned accounts that exist in the wrapper are linked by reference later (phase A7).

### 3.2 The register of shareholders

`finance.shareholder {id, entity_id, kind (me_or_member|external|treasury), person (ERI person, only for member), label (free text, external only, optional), percent numeric(7,4), units?, unit_nominal?, as_of, note?}`.

- **External shareholders** are not ERI users: the register keeps a free `label` (a first name, «Other partners», or empty) and a `percent`. **Nothing else about them**: no e-mail, no tax id, no address, no contact link, no document. The label is third-party personal data, so it is optional and the screen suggests the aggregate «other shareholders».
- `Σ percent ≤ 100` is a hard check at write (`finance.entity_register_invalid`, 422). **Less than 100 is allowed** and shown as «not listed: x%»; it is never scaled up. **More than 100 is refused**, it is never normalised silently. `treasury` counts toward the sum (own shares).
- Each ERI member edits only **their own row**; the owner edits the external rows and the entity data. Members see the whole register (they are partners in the same company), non-members see nothing.
- The percentage is the truth; `units` are informative (price per unit × units can fill a valuation in the form).
- If the same fact is recorded twice with different numbers (alice says bob holds 30, bob says 20) there is no second copy: bob's percentage lives in **his** row only, alice cannot change it; she can leave a `note`, and a mismatch note raises a `register_mismatch` attention card for the owner, never a blocking error.

### 3.3 The stake as an asset

New `AssetCategory` **`equity_stake`** (§922 categories keep their meaning: `business` stays «a business I run, valued as a whole, no register»). `Asset.stake?{entity_id?, entity_name, stake_percent, shareholder_id?, units?, cost_basis, valuation_method, shareholders_summary}`.

Two percentages that must not be confused:

- `asset_owner.share_percent` (§922): how the **stake itself** is split between ERI people (alice and bob co-own the holding: 50/50 of it).
- `stake.stake_percent`: how much of the **entity** the holding is (20%). When `shareholder_id` links the asset to a register row, `stake_percent` is read from that row (single source), never typed twice.

**Valuation** (`AssetValuation.method`, the rest of the §922 valuation machinery is reused: dated, sourced, append-only, manual wins):

| method | `amount` is | label in `basis` |
|---|---|---|
| `stake_value` (default) | the value the person gives to the whole stake | «declared value of the stake» |
| `net_equity` | `entity equity × stake_percent ÷ 100`, from the entity's own books, **floored at 0** (limited liability) | «share of the company's net equity as of {date of the oldest input}» |
| `historical_cost` | what was paid plus contributions, minus capital returned; not revalued | «at cost» |

`net_equity` is never applied on its own: when the entity has books, ERI proposes it as a **pending estimate** (the §922.6 mechanism: stored `accepted=false`, banner, Approve/Ignore as an approved write), so a machine never overwrites a number the person typed. A stake with no valuation at all counts as **0 and says so** in `excludes` («stake without a value»), never as its cost.

### 3.4 Totals and the household

- My total counts `value_total × my asset_owner share` of each stake, once. The entity's accounts and assets are **not** added (section 1). `basis.includes` names the stakes with value dates; `basis.excludes` names the entities whose books are not counted «by design: counted through the stake».
- **Several ERI members of the same entity** each hold their **own** stake asset. In the household (§917) the rule is the one of a co-owned asset and of a joint account: **only the stake of a person who gave consent is counted**; a member who did not opt in appears as «not shared», without a figure. The entity's content is not summed into the household either (no double count); the entity page shows the members' stakes only to members.
- **Look-through is not a total**: the entity page may show «your 20% of equity = X» as information with its date, never added to a total that already holds the stake.
- A stake can be **negative in no case**; liabilities of the entity do not flow to the person (limited liability). A personal guarantee given by a person is a note on the stake, not a number.
- Currency: the stake has its own currency (usually the entity's); FX at the valuation date, labelled, as §922.

### 3.5 Distributions, contributions, returns

Movements are **transactions linked to the stake** (§922: `asset_link(kind='transaction')`, no column on `finance.transaction`), with new kinds beside the §922 cost/income kinds:

| kind | direction | effect |
|---|---|---|
| `dividend` | income | counted in `distributions_received` (the amount **received**, net; withholding is a note, no tax computation) |
| `capital_return` | income | reduces `cost_basis`, not income |
| `capital_contribution` | outflow | raises `cost_basis`, not a cost |
| `shareholder_loan_out`, `shareholder_loan_repayment` | outflow / income | move the shareholder loan (3.6), neither cost nor income |
| `fee` | cost | cost of holding the stake (advisory, platform) |

Metrics, over confirmed links only (§922.5: unconfirmed excluded and counted): `distributions_received`, `yield_on_cost = distributions ÷ cost_basis`, `yield_on_value = distributions ÷ value`, `total_gain = value + Σ distributions − Σ contributions + Σ capital_returns`, `multiple = (value + distributions + capital_returns) ÷ contributions`, and a money-weighted return computed with the same routine that already serves investment accounts (§904), labelled «money-weighted, on the dates you recorded». No result is shown with fewer than two dated flows. Association rules and the «never silent on another adult» rule of §922.5 apply unchanged.

### 3.6 Shareholder loans («finanziamento soci»)

`finance.shareholder_loan {id, asset_id, entity_id?, principal_initial, principal_residual, residual_as_of, rate_annual?, maturity_date?, subordinated, note}`.

- For the lender it is a **receivable**, shown on the stake page as «loan to the company», **counted in the lender's net worth at `principal_residual` and labelled «not discounted, credit risk of the company»**, never merged into the stake value. For the entity it is a liability (a loan account of the entity) **only if the entity's books are kept in ERI**; if both sides are in ERI they are paired by the shareholder loan id and a gap between the two residuals raises an attention card.
- Interest received is a transaction kind `shareholder_loan_interest` (income). A loan **from** the company **to** the person is an ordinary §922 liability.
- A stake with a loan and a negative `net_equity` does not make the receivable zero: the two are separate lines; the screen shows both.

## 4. Privacy

- Visibility by scope: entity rows to accepted members only; the stake asset to its owners (§922.3). The household gets name, category, share-weighted value of consenting people (and the same «not shared»).
- External shareholders: a free label and a percent, optional label. **Never** in a push, log, error, telemetry, `ask_brain` index, valuation-provider call, project page, document or agent prompt unless the person asked about that entity and the screen would show it. The agent tools return the register of an entity only to members.
- Never in a push or lock-screen card: values, percentages, loan amounts, the names of companies or partners. A push may say «A company needs your attention».
- Export (`2026-12-finance-raw-ledger.md` section 8) contains the person's own register rows and the entity's rows **for members**; an external label in an export is flagged `third_party=true`.
- Project link kind `finance_asset` (§922) resolves a stake through the caller's identity; an entity is not a project kind and cannot be linked to a project in the first step.

## 5. Alternatives considered and rejected

| Alternative | Why not |
|---|---|
| Consolidate the company into the owner's totals (look-through as the headline) | double counts money, ignores minority rights and limited liability, and makes a 20% stake look like 100% of the cash |
| Model the stake as a plain `business` asset with a free note | no percentage, no register, no distributions, no entity data: today's gap |
| Make partners ERI users or contacts with fields | outsiders are not users; collecting data on third parties for a personal tool is the wrong default |
| Normalise percentages that do not sum to 100 | hides an error or a missing partner; the person's 20% must stay 20% |
| Count every member's stake in the household whether or not they consented | breaks §917 consent; same rule as the joint account |
| Put the entity under the household scope | a company is not a household, and a member who left would keep seeing it |
| Full bookkeeping first | it is the Team product; this step must be useful with a spreadsheet's worth of data |

## 6. Decisions for the owner

1. **What a member of an entity sees by default**: the whole entity page (books and register) after accepting the invitation (recommended: they are partners), or only the register and their own stake unless the owner opens the books to them.

## 7. Phases (small PRs, in order, each with the contract schema regenerated, tests, flag `FINANCE_ENTITIES_ENABLED` default off, on top of §922 phase 1)

| # | Scope | Not included |
|---|---|---|
| A1 | `finance.entity`, `entity_member` (owner only), register, stake asset (`equity_stake`), `stake_value` valuation, totals and `basis` | accounts of the entity, distributions, apps |
| A2 | Distribution and contribution kinds, links, `cost_basis`, returns metrics | rules |
| A3 | Entity-owned accounts, assets, liabilities, entity page totals, `net_equity` pending estimate | wrapper accounts |
| A4 | Shareholder loans, lender receivable, entity liability pairing | interest schedules |
| A5 | Invitation and acceptance of other ERI members, per-row editing, household consent rule, `register_mismatch` card | roles beyond owner/member |
| A6 | Kotlin core and app screens, en+it strings | desktop-specific work |
| A7 | Wrapper: link a Wealthfolio account to an entity by reference | writing entities to Wealthfolio |

Not included anywhere in this plan: bookkeeping, tax, VAT, cap-table events, non-ERI partners as users, consolidation, valuation of private companies by a provider (the §922.6 interface could host one later, nothing shipped).
