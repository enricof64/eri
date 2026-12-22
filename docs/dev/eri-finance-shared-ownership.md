# ERI Finance: shared ownership (design addendum, 2026-12-22)

Status: design plus the server side (flag `FINANCE_SHARES_ENABLED`, off by default). No app screens yet: section 13 is the contract the screens will use.
Not in this change (next slice): folding the shared lines and adjustments into the native net worth and the household snapshot of SPEC 917, and the app/agent relay of the new routes (section 13).
All names and figures are invented (`alice`, `bob`, a family mortgage of 200000). External services are described by role, never by name.
Paths are given as `integrations/*/server/finance_agent/` (the folder carries a provider name; see the plan's open question on a neutral rename).
Builds on SPEC 917 (household and consent), 922 (assets, owners), 926 (entities, register) and `docs/dev/eri-finance-plan.md`.

## 0. No privileged owner: the author and the other holders

There is no "owner" of a shared mortgage. Whoever records the item on **their** server is only its **author** (the technical write-control of the published total and of the external rows);
they then share it with the other person, who accepts and gets it on their own server. If the other person creates it instead, they share it with the first. **The screens never show an owner.**
The state machine is symmetric: **a proposal may come from either side and is answered by the other**:

| Proposal | Proposed by | Answered by |
|---|---|---|
| a share for an ERI person | the author | that person |
| a change of my own share | the holder (`shared_share_request`) | the author |
| a new total | a holder (`shared_value_propose`) | the author |
| the author's own share, the author's own total | the author (immediate: it is their own record) | - |

**How a disagreement shows.** The accepted total and the accepted shares stay what everybody reads until the other side accepts. The author sees the pending proposals (`pending_total`, and share rows in state
`proposed`); the proposer sees their own pending proposal; nobody else sees it. A rejected proposal is kept in the history with its state. The word *author* in this document is the stored `owner` column; no message or screen uses "owner".

## 1. The rule in one paragraph

Every ERI user has their **own** finance instance: own ledger, own accounts, own net worth. Nothing is shared by default and nothing is shared by
membership of a household. What two or more people hold *together* (a mortgage, a house, a stake in a company) is modelled explicitly as a
**shared item**: one record with a published total, plus one **share** per holder. Each holder records "I hold X% (or a quota Q/N) of this item";
the other holder is either a **linked ERI person** (consent-based: their instance mirrors the share only after they accept) or an **external
counterpart** (a free label, no account, no consent, asserted by the author and flagged as such everywhere). A person's shared lines count **only
their own accepted share** (`GET /shared/summary`; wiring them into the native net worth is the next slice, section 10). The family view is a **consolidated** wealth view of the members who opted in (section 10); a member who did not opt in has **no figure** (not zero).

## 2. Why a new model (what exists today, and the single-counting rule)

Three things already say "who holds what", and a fourth must not become a second truth:

| Today | Limits that matter here |
|---|---|
| `finance.asset_owner.share_percent` (SPEC 922) | persons only, `numeric(5,2)`, **no history, no consent**: adding an author row makes the asset visible to that person without their agreement |
| joint accounts in the operator's scope file (`cointestato`, `titolari`; SPEC 917) | an account listed by the operator; counted once when every holder opted in; no percentage |
| `finance.shareholder` (SPEC 926) | company register, external labels with `third_party`; per entity, not for a mortgage or a house |

Decision: **`shared_item` + `shared_share` is the only source of truth for the items it covers.** To keep one counting path:

1. A shared item is a record of its own with its own published total series. It does not copy or modify a row of `asset`, `liability_terms` or a joint account.
2. A holder may point their own share at the line of **their own books** that carries the whole item (`local_ref`: an asset or an account id). The summary then reports that line as an **adjustment** (keep `percent` of it) instead of adding a second line, so a net worth that applies the adjustments never counts it twice.
   Without a `local_ref` the share is a line of its own. **Today the existing net worth and household reads do not apply adjustments or lines** (a test pins that they are unchanged); that integration is the next slice.
3. One line of one person's books can be the `local_ref` of at most one live share (store check).
4. An item that is a scope-file joint account is **not** meant to be modelled here: the joint account keeps its SPEC 917 rule. A shared item is for things the operator's file does not list. This is a rule of use: **documented, not enforced** (the store does not know the operator's file).
5. The old `asset_owner` rows keep working exactly as today for assets created without this feature; this layer never writes them. New shared things go through this layer.
   (A later migration can turn a co-owned asset into a shared item; it is deliberately not part of this change.)

## 3. Data model

Schema file `native/schema_shares.sql` (version 960, additive, `IF NOT EXISTS`, rollback `schema_shares_rollback.sql`; no existing table is altered).

- **`shared_item`**: `id`, `author` (the person who recorded it), `kind` (`liability | asset | stake | other`), `label`, `currency` (one per item), `units_total` (denominator of quota
  shares, optional), `status` (`active | frozen | closed`), `freeze_reason` (`dispute | deceased | departed`), `frozen_by`.
- **`shared_item_value`**: the total the author **publishes** (a balance for a liability, a value for an asset): `(item, on_date, amount)`, append-only, one per day.
  The author is the only writer; this is what a counterpart sees as "the total" (consent to a share is consent to see this series).
- **`shared_share`**: `id`, `item_id`, `holder_kind` (`brain_person | external`), `person` (ERI only) or `label` (external only, optional, third-party data),
  **either** `percent numeric(7,4)` **or** `units` (quota over `units_total`) - a database check enforces exactly one - `valid_from`, `valid_to` (exclusive end, null = open),
  `state` (`proposed | accepted | declined | revoked | asserted | left`), `visibility` (`own | all`), `supersedes`, `proposed_by`, `decided_on`, `local_ref_kind/id`.
- **`shared_rule`**: a dated split of flows that is not the share (`parts`: holder key to percent, sum exactly 100).
- **`shared_flow`**: a repayment, interest, cost or income of the item with its **stored parts** per holder (section 7).
- **`shared_audit`**: append-only `(item, share, actor, action)`; never an amount, a label or a percentage.

A holder key is `p:<person>` for an ERI person and `x:<id of the first row>` for an external holder, stable across versions of that share.
The author's own share is an ordinary `shared_share` row (accepted at creation); there is no special case in the maths.

Percent is exact (`Fraction` in code, four decimals in the column); quotas stay exact (`1/3` of an item is `33.3333...%`, three of them are exactly 100).

## 4. Consent state machine (ERI counterparts)

```
author proposes ──► proposed ──accept (holder)──► accepted ──revoke (holder or author)──► revoked
                       │                              │
                       └──decline (holder)──► declined └─ a change = a NEW proposal that supersedes it (accepted replaces, declined leaves it)
person removed from the server ──► left          author records an external holder ──► asserted (no consent)
```

- Only the **author** proposes, and only a proposal for the author themselves is immediate. Only the **named person** accepts or declines. Nobody can accept for another.
- **A change of an accepted share is a new proposal.** The old row keeps holding until the new one is accepted; then the old row's `valid_to` becomes the new row's `valid_from`.
  The author can never move another person's share alone; a declined change leaves the old share untouched.
- **Revoking** is always possible for the holder (also on a frozen item: a dispute cannot hold consent hostage) and for the author (for any row but their own). The row ends
  today, history stays. The author's own share is **unchanged** and the item reports `counterpart_left` and a larger `unlisted_percent`; nothing is moved to 100%.
- Acceptance, decline, revoke and visibility are **screen-only**: the approval-card path refuses them (`finance.share_screen_only`). An agent can add an item, publish a total and record a flow; it can never consent for anybody.
- Every ERI-facing error is a stable code (`finance.share_not_found | forbidden | frozen | capacity | invalid | conflict | pending | ref_taken`), never carrying a name, label, percent or amount.

**Capacity.** The sum of the shares of an item is at most 100 **at every date**: checked at the start of a new row and at every later date another row starts inside its life, exactly (fractions),
inside the same write that stores it (Postgres: the item row is locked, so two concurrent proposals cannot both pass). A pending proposal reserves its room; a declined or revoked one frees it.
Less than 100 is allowed and reported as `unlisted_percent`; more than 100 is refused and **never rescaled**.

## 5. Mirrored share and who sees what

"Mirror" is not a copy: the counterpart's accepted share row *is* their instance's holding (the row carries their person). Accepting it is what makes the item appear for them.
What a party reads is decided in **one function** (`shares/project.py`), so the rules below are testable as a matrix:

| Reader | Sees | Does not see |
|---|---|---|
| author | everything: all rows (external labels flagged `third_party`), totals, every flow with all parts, rules, audit | - |
| accepted holder | name, kind, currency, status, the published totals, **their own** share and its versions, the sum of all the other holders as one number (`others_percent`), **their own part** of each flow | other holders' names, labels, percentages, other parts, rules, audit |
| accepted holder granted `visibility = all` (by the author, per holder) | additionally the list of holders with their percentages (an external label included: the author chose to show it) | rules, audit, others' flow parts |
| unanswered proposal | name, kind, currency, who proposed, the proposed share | totals, other holders, flows, status |
| holder whose share ended | their own rows, and the totals and their flow parts **up to the day it ended** | anything newer |
| stranger, declined proposal, a person who left the server | **nothing: 404** (never 403, so existence is not revealed) | everything |

The other person's ledger, accounts, categories and movements are never part of an item. A holder's `local_ref` is theirs only and is never projected to anybody else.

## 6. Valuation and liabilities

- The author publishes a total series (section 3). The holder's value is the **exact split of the whole total** (section 7), so the parts of all holders plus the unlisted remainder equal the total to the cent.
- **Liability** (mortgage): the published total is the residual balance; a holder's amount is `balance x share`. **Asset / stake / other**: `value x share`. Net worth is `assets - liabilities` per currency.
- An item with no published total is listed under `missing`, **never counted as zero**. A frozen item still counts and says `frozen`.
- One currency per item; amounts are never summed across currencies (the summary returns one total per currency), as everywhere in ERI Finance.
- A share that is typed as a quota keeps its quota: it follows the item's denominator, not a rounded percent.

## 7. Flows, allocation, rounding

A **flow** is a repayment, interest, cost or income of the item (a transaction in the author's ledger is *not* copied; only a date, a kind and an amount are recorded here).

- Allocation basis on the flow's date: the dated **rule** if there is one (for example 70/30 of the instalment on a 50/50 house), otherwise the shares that hold that day (accepted or asserted;
  a proposal does not hold). The unclaimed remainder is reported as `unlisted` so the parts always add up.
- **Money is integer cents, shares are exact fractions; no float decides a cent.** Rounding: exact amounts to the cent half-even on input; the split is by the **largest remainder**,
  ties to the smaller holder key (so the result does not depend on input order), every part within one cent of its exact share, the parts sum to the total exactly. 1000.01 over 50/50 is 500.01 and 500.00.
- **Parts are stored when the flow is recorded.** A later change of a share or a rule never rewrites a past flow. A holder reads only their own part (`my_part`).
- Recording a flow is idempotent on its id (the same frozen card replays safely); the same id with other figures is a `conflict`.

## 8. History

Shares are dated rows, never edited in place (the only in-place changes are `state`, `valid_to`, `visibility`, `local_ref`). A change closes the previous row at the new `valid_from`.
A holder reads all versions of their own share. Values are append-only per day. Flows keep their stored parts. The audit lists who did what and when.

## 9. External counterparts

A counterpart who is not on the server is a `share` with `holder_kind = external` and an optional free `label`: the author asserts "this person holds X%". No consent flow exists, no account,
no contact data, nothing else about them. Every report flags such a row `third_party = true` (and the household and export say "asserted by the author"). The label is personal data of a
third party: optional, suggested as an aggregate ("other partners"), never in a push, log, error, search index or agent prompt, and never shown to another ERI holder unless the author granted `visibility = all`.
If the counterpart later joins the server, the author proposes an ERI share and ends the external row (history stays); nothing is migrated silently.

**Invariant: an external counterpart is never contacted and never learns that the Brain exists.** The system sends **no** message, invitation, e-mail, push, link or notification to or about an external
counterpart, ever; no outbound hook exists in the shares code. There is no field that stores a contact (no e-mail, phone, address, link); a free label is all the record holds. No report, export or screen meant to be
shared outside the author's own session includes an external label unless the author explicitly chooses to. The family view and every holder's body omit it (a holder sees it only if the author granted that holder
`visibility = all`). Tests: the shares modules import nothing that can send; a share has no contact field; a whole external flow runs with any network connection forbidden; no other person's body and no family body
contains the label. When an external counterpart later joins the server, the author may propose an ERI share and close the external line by hand; there is **no automatic matching by name**.

## 10. Net worth maths and the family view

- **Person view** (`GET /shared/summary`; not yet part of `/net-worth` or `/overview`): `summary(person)` returns lines (their part of each item), adjustments (`keep_percent` of a line already in their books) and per-currency totals. Only their own accepted, live share counts.
  The other holders' shares are never added: with every holder known, the parts of an item add up to the item once; with an external or unlisted part, the rest simply belongs to nobody here.
- **Whether the counterpart accepts does not change the author's own number.** The author's share is what the author holds; a declined proposal leaves 50% unlisted, not 100% owned.
- **Family view** (`GET /shared/household`): the **consolidated** wealth view of the family members who opted in: consolidated net worth, allocation (by class: financial, other assets, shared assets,
  liabilities, shared liabilities; and by currency) and trend, built **only** from (a) each opted-in member's own published totals (the SPEC 917 `household_share`) and (b) their own accepted part of
  each shared item. A member who did not opt in contributes nothing and appears as **not shared** (`personal` and `shared_items` are `null`, never zero) and under `excludes`. An item between two members adds up
  to the item once (each member's part). The body never contains another member's accounts, movements, categories or an item they did not accept: no label, no item id, no counterpart.
  Trend today covers the shared items (from their published totals, one point per date and a last point for today); the personal part of the trend needs the household snapshot to keep history: next slice.
- **One flag, per person, in their own settings:** "include my wealth in the family consolidated view" is the SPEC 917 consent (`household/consent`): **default off**, individually reversible, effective on the next request,
  unchanged. Per-item sharing is accepted item by item (section 4). When an item is shared and the other person accepts, it enters the family view **for those members who also opted in**; sharing an item never
  publishes anything to the family on its own.

## 11. Privacy

- Per-person authorisation on every read and write: a stranger gets 404; the body never names another person (`extra=forbid`); a holder cannot write the author's values, flows, rules or external rows (403 with a stable code).
- Revoking is always possible and takes effect on the next request. The other person's data never leaks through a shared item: only the published total and the reader's own rows and parts.
- Nothing logs a name, a label, a percent or an amount; push/card text is one generic sentence per operation (`CARD_TEXT`); previews carry no figures.
- Export: a person's own rows; an external label is marked `third_party`.

## 12. Edge cases

| Case | Behaviour |
|---|---|
| The other person leaves the server | `person_left`: their share rows end today, lose their name (`former member`), their `local_ref` is cleared; the author's share is unchanged; nothing is rescaled. The author's own history (stored flow parts keyed `p:<name>`, rules, the audit actor) still names the person: it is the author's record of what happened, not the leaver's data |
| The **author** leaves | the item freezes (`departed`); holders keep their own rows and the last totals, flagged; only an operator action can reopen it |
| A holder dies, or a dispute | any accepted party freezes (`deceased` / `dispute`): no value, flow, share or rule can be written; **leaving stays possible**; the freezer unfreezes, or the author when the freezer is no longer a party |
| Same holder proposed twice | `pending` until the first is answered |
| Backdated change | allowed from a date after the previous row started; past flows keep their stored parts |
| A declined or revoked proposal | frees its room; the author may propose again |
| A change that would exceed 100 at some later date | refused, nothing stored |
| Idempotent replay of a card | the same id returns the same row; a stale revision is refused (409) |

## 13. Server surface (the contract for the screens)

Flag `FINANCE_SHARES_ENABLED` and a native database. Flag off: 404 `finance.shares_disabled`, the status body and OpenAPI document are unchanged, no capability. Flag on: capability `shared_ownership`.
All routes are under `/app/view/v1`, person-token only, hidden from the public document, like every §900 route.

| Route | Purpose |
|---|---|
| `GET /shared` | the caller's items (each projected for the caller) and their summary |
| `GET /shared/{id}` | one item, or 404 |
| `GET /shared/summary` | lines, adjustments (`local_ref` scaling), `missing`, per-currency totals |
| `GET /shared/{id}/split?amount=&on=` | read-only: how an amount would split (author: all parts; holder: `mine`) |
| `GET /shared/household` | the consolidated family view (totals, allocation, trend) of the opted-in members; `null` for the others |
| `POST /shared/prepare`, `POST /shared/write` | the approved ops; `via: screen \| card` |

Ops: `shared_item_create`, `shared_value_set`, `shared_value_propose` and `shared_value_respond` (a holder proposes a total, the author answers), `shared_share_request` (a holder proposes a change of their own share), `shared_share_set` (author: ERI person -> proposal, own share -> immediate, label -> external), `shared_share_respond`, `shared_share_revoke`,
`shared_share_visibility`, `shared_share_link`, `shared_rule_set`, `shared_flow_add`, `shared_freeze`, `shared_unfreeze`. Card-allowed: only `shared_item_create`, `shared_value_set`, `shared_flow_add`.
Removing a person from the server calls `ShareStore.person_left` (operator job, not a route).

**Reaching the routes from the apps (follow-up, not in this change).** brain-assist relays only allowlisted GETs (`PATH_RX` in its finance view) and `PUT household/consent`; asset writes travel through the
`/native/assets/prepare|write` alias. The new `/shared/*` reads and the `/shared/prepare|write` pair need the same: an allowlist entry and a `/native/shared/{prepare,write}` alias, plus the card relay for the three
card-allowed ops. Until then the routes are reachable only by a client that talks to the finance service directly with the person's signed identity. A create without a frozen `rev` makes a **new** item every time:
screens and cards call `prepare` first (its `rev` carries the new id), which makes a replay idempotent.

## 14. Tests that pin this

Unit and property tests of the maths (seeded random: sums exact, order-independent, one-cent bound, quota round trip); the state machine (consent, capacity at every date, history, freeze, departure, flows);
a pinning test that the existing `/net-worth`, `/overview`, `/household` and `/accounts` bodies do not change when an item is shared; a golden matrix of who sees what (author, accepted holder, pending, ended, declined, stranger) with planted-marker leak scans; route tests (flag off, consent end to end, screen-only, household block);
and a real-Postgres test (skipped without `SHARES_TEST_PG_DSN`, run against a throw-away container): schema twice, round trip, concurrent proposals cannot both pass 100%, departure, rollback.

## 15. Decisions taken (owner's answers, 2026-12-22)

1. **Who writes the total:** nobody is "the owner". The creator is the author of the record; the other holder proposes totals and share changes and the author answers (section 0).
2. **Existing co-owned assets (`asset_owner` rows):** left exactly as they are; a future conversion into shared items, on consent.
3. **Family view:** consolidated (net worth, allocation, trend), one optional per-person flag, default off, plus per-item acceptance (section 10).
4. **External counterparts:** label-only, never contacted or exposed; later joining means a manual ERI proposal, no automatic matching (section 9).
