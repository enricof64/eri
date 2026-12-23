# ERI Finance: settings and workflows (design, 2026-12-22)

Status: design plus the server side, in three slices (flag `FINANCE_BOOKS_ENABLED`, off by default). No screens yet: section 12 is the contract they will use.
All names and figures are invented (`alice`, `bob`, a savings account, a broker account). External services are described by role, never by name.
Paths are given as `integrations/*/server/finance_agent/` (the folder carries a provider name; see the plan's open question on a neutral rename).

This page is a **gap analysis and a delta**, not a second model. SPEC 943 (B1-B6, merged) already built most of the workflows the owner asked for.
What is new is written as new; what exists is mapped by name so the screens know which route to call.

## 1. The owner's requirements, and where each one lives

| Requirement | Where it lives | Status |
|---|---|---|
| Add an account | `POST /accounts` (manual account, statement import) and the bank link flow | exists; **slice A** adds rename, kind, card flag, liquidity role, archive and restore, in one op family |
| Add a new security | `native/portfolio/instruments.create_instrument`, `finance_activity_create` | exists as library and card op; **slice A** adds the screen-facing op `security_create` and the list |
| Link securities | `instruments.map_identifier` (an identifier is an alias of one instrument) | exists as library; **slice A** adds op `security_map` |
| Link a new security purchase to an outflow of an account | nothing (SPEC 877 does it inside the wrapper's provider) | **new, slice A**: `security_link`, a manually confirmed, partial **allocation** of an amount of an outflow to a purchase |
| Reconciliation of transactions (outflow and inflow, equal, within a window) | `finance.transfer_link`, `transfer_rule`, ops `transfer_link / transfer_unlink / transfer_reject / transfer_confirm_queue / transfer_mark_external / transfer_rule_set / transfer_auto_set`, `GET /transfers` | **exists** (SPEC 943.5). Nothing new; section 5 maps the names |
| Subscription management and automatic recognition | `finance.recurring_item`, `merchant_profile`, `merchant_alias`, ops `subscription_set / merchant_define / merchant_alias_delete`, `GET /subscriptions`, `POST /merchants/lookup` | **exists** (SPEC 943.8). Nothing new; section 6 maps the names |
| Budgeting | `finance.envelope`, `envelope_period`, ops `limit_set / limit_archive / rollover_set / limits_apply_suggested`, `GET /envelopes`, `/budget` | **exists** (SPEC 943.7). Slice C only makes the *amounts* attribution-aware (section 8) |
| Classification (house, car, ...) | flat category names, `category_rule` (grouped conditions tree), `category_override`, `category_suggestion`, ops `rule_* / category_set / category_apply_batch`, `GET /rules` | exists as flat names. **New, slice B**: a category **tree** (a group «House» over «Mortgage», «Utilities»), a **classification run** with an audit, the model wiring |
| Joint-account spending attributed 50% by default, editable per user | SPEC 917 (the operator's scope file declares `cointestato` and `titolari`), SPEC 920 (a *settlement* split with agreement) | **new, slice C**: `attribution_param`, per person, per account, optionally per category, with history |

## 2. Principles carried over (not re-decided)

1. **Facts are never rewritten** (943.2.1): every new row is an overlay or a setting. Dropping the new tables restores today's numbers.
2. **One filter** for what is not spend (`plan/filters.exclude_transfers`): the security link feeds that filter, it does not add a second one.
3. **Every write is an op** with `validate -> prepare (rev + safe preview) -> execute (idempotent, refuses a stale rev)` (`plan/opsbase.py`). The screens call the pair `books/prepare` and `books/write`, the agent only ever proposes through a phone card.
4. **The person always wins; the model only suggests** (943.2.4). Below the confidence threshold nothing is even shown as a suggestion.
5. **Per person, 404 not 403** for anything that is not theirs. A body never names another person (`extra=forbid`).
6. **Audit lines carry no values**: the audit text is the op name plus counts (`category_move`, `attribution_set`), never a name, an amount, a percentage or a label.
7. **Native mode only where the data is native.** The portfolio side (lots, cost basis) is the person's native portfolio. In wrapper mode the provider's portfolio is the person's and ERI never writes to it: the security link answers `409 books.wrapper_portfolio` there, and the account and category settings still work (they are the overlay of §943.3).

## 3. Entities and relations

New tables are written with `IF NOT EXISTS` in `native/schema_books_{a,b,c}.sql` (versions 970, 971, 972 in `finance.schema_version`; 960 is taken by shared ownership), each with a rollback file that drops only its own objects. Nothing existing is altered except additive columns where stated.

```
account (exists) ──< transaction (exists, facts)
   │ kind/is_card/liquidity_role/active (exists; slice A edits them)
   │
   ├─ portfolio_account ──< activity (BUY..) ──< lot, disposal (DERIVED: rebuilt by recompute, never written)
   │                             │
   │                  security_allocation (NEW A) >── out_tx (a bank outflow, the 12-hex id the screens show): amount, currency, lot
   │                             │                 many allocations per outflow, many per purchase; sums capped by the store
   │                             └── plan/filters.exclude_invested: the allocated part is «invested», the rest stays spending
   │
instrument (exists) ──< instrument_alias (exists; `security_map` adds one)

category (NEW B: person, name, parent) ──  category_rule.category / category_override.category / merchant_profile.category
                                           refer to a category BY NAME (exists), so the tree is a layer over the names
classification_run (NEW B) ──< rule_match (NEW B, last application per movement)

attribution_param (NEW C: person, account, category?, percent, valid_from/valid_to) >── account (cointestato, titolari)
envelope / envelope_period (exists) read amounts through `attribute` (C)
```

### 3.1 Account (slice A, edits only)

`finance.account` already has `name, kind, is_card, liquidity_role, active, tipo, titolari`. Ops: `account_create` (manual, personal, the existing `add_manual_account`), `account_update {account_id, name?, kind?, is_card?, liquidity_role?}`, `account_archive`, `account_restore`.

- **Archive, never delete.** `transaction.account_id` is `ON DELETE CASCADE`: a delete would destroy facts. Archive sets `active = false`; the account leaves net worth and the lists, its history stays and a restore is one op. An account in a **live** link (transfer or security) cannot be archived (`409`, the person unlinks first).
- **Joint accounts stay operator-declared** (SPEC 917, the comment in `view/writes.py`). Self-service never sets `tipo = cointestato` nor adds a holder: it would let one person publish a claim on another's view. Open decision 1.
- `kind` of a feed account is editable only between `bank | savings | cash | other`; `investment` and `loan` change the portfolio and the plan and are set at creation. `currency` is immutable.
- Account ids are the native ids of the person; another person's id answers `404`.

### 3.2 Security and the allocation of an outflow to a purchase (slice A)

A **security** is the existing `instrument` (isin, ticker, listing, aliases). `security_create` wraps `create_instrument` (idempotent on its derived id); `security_map` wraps `map_identifier` (an alias already owned by another instrument of the same person is refused, never moved).

**Allocation** = «`amount` of this bank outflow paid for this purchase». The two sides arrive independently (a statement or feed for the bank, a typed or imported BUY for the broker) and, unlinked, the outflow is counted as spend (the incident behind SPEC 877). It is **partial by design**: one outflow of 50,000 can be split across five securities of 10,000 each, and one purchase can be funded by several outflows.

`finance.security_allocation`: `id, person, activity_id` (the BUY as the person first knew it), `lot_activity_id` (the effective activity, the origin of the lot it feeds, found again through `lots.origin_activity_id`), `broker_account, out_tx, out_account, out_day, currency, amount_cents` (in the **outflow's currency**), `outflow_cents` (|outflow| when allocated), `state`, `decided_by` (a CHECK: only `person`), timestamps. One row per purchase/outflow pair; the rows of a pair are revived, never duplicated.

**Invariants**, enforced by the store in **one transaction under advisory locks on the outflow and on the purchase** (always taken in the same order, so two concurrent allocations cannot both pass):
1. the live allocations of an outflow sum to **at most its amount**; what is left (the **unallocated remainder**) stays visible and keeps counting as spending;
2. the live allocations of a purchase sum to **at most its cost plus the usual tolerance** (max(5.00, 2% of the gross), wider than the 943.5.5 transfer-fee tolerance on purpose: a purchase carries the broker's fee, taxes and accrued interest, SPEC 877);
3. both sides are in the same currency (no conversion is done: the allocation is in the outflow's currency), the outflow is a negative movement of a **different own** account, and it is not part of a transfer between own accounts.

**Effects**:
- *Spending*: the single filter (`plan/filters.exclude_invested`, called by the same overlay as the transfer links) retags the movement «invested» **keeping its id**; for a partial allocation it adds two derived rows (+remainder invested, −remainder in the movement's own category), so invested is exactly the allocated amount, spending exactly the remainder and the total is unchanged (golden tests: nothing double counted). The filter runs only while the plan's transfers feature is on for the person; the sheet and the message say so plainly when it is off. The books' own reads use the **raw** movements (`_load_txs(..., overlay=False)`) so an overlay never changes what an op can find.
- *Cost basis*: the purchase's fee is **derived from its live allocations**: while they are below the declared cost it stays the declared fee; once they cover it, the fee is `allocated − gross`, applied as a **correction row** (`supersedes`) through `entry.supersede_activity`. The next recompute rebuilds the lot with that cost. **Lots are derived and never written here.** The derivation is idempotent (`sync_fee`), so replaying an allocation that crashed after its row finishes it.

**State machine**: `proposed (derived, not stored) → confirmed | rejected`; `confirmed → undone`; `rejected → confirmed` and `undone → confirmed` only by the explicit op. Undo removes the row's effect and re-derives the fee from the allocations that remain (undoing one of two leaves the other).

**Confirmation is manual, always.** No allocation is made automatically, and the **agent may only propose**: `security_link`, `security_unlink` and `security_reject` refuse `via: card` and are not in any card path; the database refuses `decided_by <> 'person'`. `prepare` returns, with the preview, a **sheet** with the exact effect: the purchase (gross, declared fee, cost, already allocated), the outflow (amount, allocated before and after, unallocated after), the allocation, the effect (invested and still-spending cents, fee and **cost basis before and after**, `lots_created: 0`, the lots fed), the funding state, and a list of **checks** (`ok` or `warn`): currency, date (an outflow more than 3 days after, or 10 days before, the purchase), partial funding of the purchase, a fee correction because the allocations exceed the declared cost, a movement text that points at neither the security nor the broker. `write` needs the revision of that sheet **and the list of warning codes the person acknowledged** (`ack`); a missing revision, a stale one or an unacknowledged warning refuses the write. Every write is audited by operation name only.

**Suggestions** (derived on read, the person chooses). For each BUY not fully funded the read lists up to three candidate outflows, ranked by `books/ranker.py` (a protocol with a Python implementation; `eri-finance-match` v1 has no allocation-ranking op, only `reconcile`, `classify`, `subscriptions` and `attribute`, so when it gets one only that module changes): date proximity (0.40), amount on the **remaining** amounts, partial included (0.35), hints in the movement's text: ISIN, ticker, a word of the security's name or of the broker's (0.25). Each candidate carries its score, a `suggested_amount_cents` (never applied) and plain reasons; ambiguity is shown, never resolved by the server. A pair the person rejected is not proposed again.

**Wrapper mode**: the allocation needs the native portfolio; without it every securities op and read answers `409` with a sentence saying the wrapper keeps its own books.

### 3.2.1 The sale side: matching a sale to the purchase lots it relieves (slice A)

The mirror of 3.2: there a purchase is funded by outflows, here a **sale relieves purchase lots**. By default the native portfolio relieves the lots by the account's cost-basis method (FIFO unless the account says otherwise, SPEC 942.4). The person may **name the lot** a number of the sale's units come from. It is **partial by design**: a sale of 15 units can name 4 units of one purchase and let the method relieve the other 11, or be matched in full over several purchases (10 + 5, or 3 + 4 + 8); one purchase can be relieved by several sales.

**A match is an input fact, not a derived row.** Lots and disposals are rebuilt from scratch at every recompute and their ids are not stable, so a match is stored on its own: `finance.sale_lot_match` (`person, account_id, sell_root, lot_root, lot_opened_on, units, sale_day, state, decided_by`; `schema_portfolio_match.sql`, version 973, rollback `schema_portfolio_match_rollback.sql`). `sell_root` and `lot_root` are the first row of the correction chain of the sale and of the purchase (the ids the person first knew), so a corrected fee, price or quantity keeps the match; `lot_opened_on` tells apart the pieces of a purchase that a transfer carried in several lots. `units` are the units **on the day of the sale** (after any split before it). One row per sale/lot pair, revived and never duplicated; `decided_by` is a CHECK (`person` only). The store is the portfolio store (`lot_matches`, `match_lot`, `undo_match`, memory and Postgres twins): `recompute_account` reads the live matches itself, so **any** recompute (the op's, the job's, the CLI's) honours them, and a write moves the account's recompute watermark to the sale's day.

**Engine rule** (`EngineConfig.lot_matches`, pure, `lots.py`): only a `SELL` reads matches; transfers out and closing adjustments never do. The named lots are relieved first, in a fixed order, and **the account's own method relieves the rest** (LIFO and HIFO accounts included: the method is never hard-coded). A match the replay cannot apply (the lot was not open that day, is used up, holds fewer units, the matched units exceed the sale, or the account uses the `average` method, which merges lots) raises the engine issue `finance.portfolio_match_unusable` and falls back to the method for those units: the sale is **never refused** because of a match. With no match every output is byte-identical to before (the existing engine, golden-vector and property tests pass unmodified). The moving-average second figure is untouched. The Wealthfolio parity checker builds its own configuration without matches, on purpose: a hand match is the person's choice, not a provider fact, and would show up as a false difference.

**Invariants**, enforced by the store in one transaction under advisory locks on the sale and on the lot (always in the same order; on Postgres the two checks are inside the single write statement, so two concurrent matches cannot both pass; a test runs them concurrently on a real database):
1. the live matches of one sale sum to **at most its quantity**;
2. the live matches on one lot, over all sales, sum to **at most the units the lot opened with**;
3. the sale is a `SELL`; the lot is one of the **same security in the same account** open on the sale's day, whatever opened it (a purchase, an opening-balance `ADJUSTMENT open_lot`, a transfer in); `lot_opened_on` names one piece when a transfer carried a lot in several; the account does not use the `average` method;
4. **no collateral damage**: a match or an undo that would leave *another* sale's match without the units it names (a match frees or takes units the other sales' default picks rely on) is refused, with a sentence telling the person which side to undo first.

**Realised gain** is the engine's own: per piece `proceeds - cost relieved` (proceeds split by units, the last piece takes the remainder, so the pieces add up exactly), in the security's currency, plus the base-currency figures the engine already keeps. **No tax rule of any country lives here**: no holding period, no netting, no allowance, no wash-sale rule.

**State machine**: `confirmed -> undone` (the row stays: it is the audit of what the person once decided); `undone -> confirmed` only by matching again. Undo plus recompute gives back **exactly** the default (a test compares the derived digest).

**Confirmation is manual, always.** `sale_match` and `sale_unmatch` refuse `via: card` (the agent may only propose, as for the security link). `prepare` returns, with the preview, a **sheet** that replays the account **twice, with and without** the match: the sale, the lot (units open before the sale, units it opened with), the pieces relieved before and after (each marked `by_hand` or by the method), cost, proceeds and **realised gain before and after**, the account's realised gain on that security before and after, `lots_created: 0, lots_written: 0`, and the **checks**: `method_rest` (ok: the units not matched follow the method), `gain_changes` (warn: this sale's realised gain moves), `later_sales_change` (warn: other sales of the security take different lots, so the account's total moves by more than this sale's change). `write` needs the revision of that sheet (it covers the account's effective activities and every match of the account, so a new sale or another match makes a sheet stale) **and the warning codes acknowledged** (`ack`); a match the replay cannot apply is refused before anything is written. Every write is audited by operation name only (`books:sale_match`, `books:sale_unmatch`).

**Routes**: `GET sale-matches` (the person's sales, the lots each relieved and by which rule, the live matches); `POST prepare` / `POST write` with `sale_match {activity_id, lot_activity_id, units?, ack?}` (omitted `units`: the most that fits the sale and the lot) and `sale_unmatch {match_id}`. Wrapper mode answers `409` (the provider keeps its own books and ERI never writes to its portfolio).

**Known limits**: the lot cap compares units matched by different sales with the units the lot opened with; across a split between two sales pre- and post-split units are mixed (a reverse split can refuse a valid match, a forward split under-protects: the engine then falls back and says so). Stored lots, disposals and screens show a match only after the next recompute (the sheet and `GET sale-matches` replay on the spot). The portfolio export package does not carry the matches yet (they are the person's decisions, not ledger rows): export, then import elsewhere, loses them and the sales go back to the method.

**Not in this slice**: the other reading of a sale-side "link", the **proceeds of a SELL tied to a bank inflow** (the mirror of the outflow allocation, so that the proceeds count as «disinvested» and not as income); it needs the inflow side of the single transfer filter and is left for a follow-up. Nothing here changes how a bank inflow is counted.

### 3.3 Category tree and classification (slice B)

Categories are **names** today (`categorie.json`, `category_rule.category`, `category_override.category`, `merchant_profile.category`). The tree is a layer over the names so nothing that refers to a name changes:

`finance.category (person, name, parent NULL, kind expense|income, position, archived, created_at)`, unique `(person, name)`. A name used by a rule but missing from the table is a **root** (so an existing person sees today's flat list unchanged). Ops: `category_create` (on an archived name it brings the category back: that is the undo of an archive), `category_move` (re-parent; a cycle or more than three levels is refused; an implicit root, a name only a rule uses, gets its row on the first move), `category_archive` (refused while it has live sub-categories). A **rename** is not offered (it would rewrite rules, overrides and history): archive and create. A parent is a roll-up only: a movement is categorised with a leaf **or** any node. In this slice the tree is exposed for the screens (`descendants(name)` is the roll-up helper); **the server's aggregates (cash flow, categories, budget) are unchanged**, a later slice rolls them up.

Classification and suggestions are the plan's rules feature: `classify_run`, `suggestion_accept` and `suggestion_reject` answer `409` while the plan's categorisation (`FINANCE_PLAN_RULES` and the person's switch) is off, because a category set then would not show, and they never bypass the plan's own `category_set`; the model also needs the operator's `FINANCE_PLAN_LLM`. A run asks the model **once**, for at most 20 merchants (the proxy answers in 25 s); the rest is reported and the next run takes it.

**Classification run** (`classify_run`): applies the person's rules to the movements of the last N days and records the audit:
`finance.classification_run (id, person, at, engine, days, matched, suggested, model_calls)` and `finance.rule_match (person, tx_id, rule_id, category, run_id)` (the **last** application per movement; no description, no amount). It bumps `category_rule.hits`. Rules marked `mode = ask` and the model's suggestions go to the **review queue** (`category_suggestion`, existing); `mode = apply` rules need no row because they already categorise at read time.

**Engine.** The numeric core (`eri-finance-match`: classification rules, reconciliation, subscription detection, joint attribution) is Rust and not pushed yet. `books/engine.py` defines a `MatchEngine` protocol with the three calls this code needs (`classify`, `attribute`, and the existing `reconcile` and `detect` for later), a **Python implementation that wraps the existing code** (`plan/rules.py`, `plan/transfers.py`, `plan/subscriptions.py`) and a **Rust implementation over localhost HTTP** (`FINANCE_MATCH_URL`, JSON in and out, a `contract` version handshake, short timeout). Every answer carries `engine: "python" | "rust"`; if the Rust engine is configured and **unreachable** the answer is the Python result with `engine: "python"` and `engine_note: "rust unavailable"` (never silent, never an error for the person). A **parity golden test** feeds the same invented movements to both and is skipped until the binary exists. The JSON contract in `docs/dev/eri-finance-match.md` (not pushed at the time of writing) wins over this paragraph; the client is the only place that changes.

**Model hook.** `categoriser.suggest` already takes an injected `llm`, refuses a non-local model and a non-closed answer. Slice B adds the real callable: a prompt in English with the closed category list (name and one line), the batch of merchant **keys**, a direction and an amount **band** (never an exact amount, an account, a date or a description), and a **strict JSON schema** `{"items":[{"key","category","confidence","why"}]}` validated field by field (unknown key, unknown category, confidence outside 0..1, or a `why` over 200 characters discards the item). The service has no model client today (the one in brain-assist belongs to the agent). Slice B adds a small OpenAI-compatible client in the finance service, configured by `FINANCE_BOOKS_LLM_URL`, `FINANCE_BOOKS_LLM_MODEL` and a key file, and **refused unless the operator declares the URL to be the local gateway** (`FINANCE_BOOKS_LLM_LOCAL=1`, SPEC 73.9); the callable is injectable for tests. If none is configured the hook returns nothing and the queue stays empty. The model **only suggests**: rules and the person decide; accepting a suggestion is `category_set`. Learned rules from corrections stay as 943.6.3 (open decision 3: auto-creation remains «propose, never silently»).

### 3.4 Attribution of joint-account spending (slice C)

SPEC 917 declares joint accounts and their holders in the operator's scope file, and the shared-ownership design keeps them out of `shared_item` (its section 2.4), so **no new holder model is needed**. What was missing is *how the spending is split* between the holders in each one's own readings. **Owner decision: it depends on the counterpart.**

| Counterpart | Kind | Who decides | Who sees it |
|---|---|---|---|
| another **Brain user** (a second holder on this server) | **agreed** | a bilateral split in basis points: proposed by one holder, **accepted by every other**; a change is a **new proposal** and the old value holds until it is accepted (the state machine of PR #228: `proposed, accepted, declined, revoked, superseded`) | **both** parties see the agreed percentage; nobody else |
| a holder **not on this server** (`Joint.external`: a joint account with a single Brain holder) | **private** | the author's own percentage; **no consent flow, nothing is ever sent or shown to anyone else** | the author only |
| neither chosen | default | an equal share among the holders (100/n, so 50% for two), derived from the number of holders, never stored | n/a |

Tables (`schema_books_c.sql`, version 972): `finance.attribution_agreement` (`kind = 'agreed'`; `account_id`, `category` ('' = all), `parts` jsonb `{person: basis points}`, `proposed_by`, `state`, `accepted_by[]` (the proposer is in it from the start), `valid_from`, `valid_to` (exclusive), `supersedes`; partial unique indexes: one open accepted agreement and one pending proposal per account and category) and `finance.attribution_param` (`kind = 'private'`; `person`, `account_id`, `category`, `percent`, dated rows closed and superseded). Both keep **history**: a change closes the previous row at the new day, never edits it; closed months keep what they had (a change cannot reach back before the first day of the current month nor more than a year ahead).

Ops: `attribution_propose {account_id, percent | parts, category?, valid_from?}` (two Brain holders: `percent` is the proposer's own, the other gets the rest; three or more: `parts` for every holder, summing to 100% (less only for an external remainder)), `attribution_respond {agreement_id, accept}` (a party who did not propose; answering twice changes nothing), `attribution_revoke {agreement_id, valid_from?}` (either party ends an accepted agreement from a day: back to the default, the past is kept), `attribution_set` / `attribution_reset` (private, **refused when another Brain holder exists**: that is an agreement). Every op is idempotent, takes a frozen `rev`, and is audited by name only; the shared stores serialise changes of one key with advisory locks (found necessary by the real-Postgres test).

Resolution for a movement of account A, category C, on day D: the accepted agreement of (A, C) valid on D, else of (A, all categories), else the person's private row (external accounts only), else the default. A **proposal changes nothing until accepted**. A private row is ignored once another Brain holder exists (and never exposed to them).

**The parts always add up.** Money is integer cents, shares integer basis points; one movement is cut by the **largest-remainder rule** over the holders in a fixed order (the Brain holders sorted by id, then the external holder; ties to the earlier), for either sign, so the parts add up to the movement exactly and **every holder computes the same parts**: the two holders' views of one account add up to the account, for any number of holders. This is the semantics of the `attribute` op of `eri-finance-match` v1 (PR #243: basis points, default, per-category, dated history, `largest` remainder, external counterparts flagged `third_party`); the Python here is the reference, and the Rust op can be called behind the engine interface once wired (the response carries which ran).

**Privacy.** A holder's private choice is never selected for anyone else (every statement filters on the person); an agreement is selected only for the persons named in its `parts`; a stranger sees nothing and answers `404`-like sentences; the family view has no field for any of it. Golden tests plant a marker in alice's private percentage and scan every response bob and a stranger can get.

**Where it applies: everywhere the person reads their own spending**, behind one flag, `FINANCE_BOOKS_ATTRIBUTION` (off by default: byte-identical to today, a test pins it per route): cash flow, categories (spending by category), the Sankey, the budget (its totals, its categories and its recurring) and the plan's envelopes, daily spend and waterfall; the agent's monthly flows, spending per category, top merchants, anomalies and emergency-fund readings; and **affordability**, which pairs the spending with the account balances, so the cash on a joint account is counted at the person's share too (`scale_balances`). **Not attributed, on purpose**: the movements of ONE account (the bank detail and `daily-spend/day` keep the real amounts), transfer matching and rules (they compare real amounts), the net worth and the household view, and what the two owe each other (SPEC 920). Golden tests per route use the joint-only scope and assert that the two holders' figures add up to the whole on every one.

## 4. Per-person authorisation and what the family view may see

| Rule | How |
|---|---|
| Every read and write is for the caller only | the person comes from the signed identity (`identity.identify`), never from the body; stores take `person` in every statement |
| Another person's id answers `404` | accounts, activities, links, categories, params: a lookup always filters by the caller |
| The family view never shows this layer | the household body has no field for a category, a movement, a link, a rule or a percentage; this slice adds none |
| Joint account: a holder sees their own parameter only | the other holder's row is never selected: statements filter `person = caller`; a golden test plants a marker in the other holder's data and scans every response |
| The default is derived from `titolari` | the number of holders is a count, never a name |

A **golden authz matrix** per route (the caller, the other holder of a joint account, a stranger) is part of each slice.

## 5. Reconciliation (exists): the state names the owner asked for

`transfer_link.status` is `auto | confirmed | rejected | undone | stale`. The owner's words map one to one: **proposed** is a queue entry (computed by the matcher, `GET /transfers` -> `queue`, not a row); **accepted** = `confirmed` (or `auto` when the person opted in); **rejected** = `rejected`; **undone** = `undone`; a feed correction that invalidates a pair is `stale`. Ops: accept `transfer_link`, reject `transfer_reject`, undo `transfer_unlink`, bulk `transfer_confirm_queue` (up to 25), opt-in `transfer_auto_set`. Idempotent: a repeated op is `«Already linked»` and writes nothing; the partial unique indexes allow a movement in at most one live link. The window (0 to 3 business days, up to 5 per pair), the fee tolerance and the score are 943.5.2-943.5.5 and are not repeated here. **Nothing is built in this design** except the security link, which *reuses* this table.

## 6. Subscriptions (exists): the state names

`recurring_item.state` is `candidate | active | paused | ended | dismissed`. The owner's words: **detected** = `candidate` (shown as «maybe»), **confirmed** = `active`, **ignored** = `dismissed`, **cancelled** = `ended`. Op `subscription_set {sid, action}` moves between them and every move is idempotent and audited; `merchant_define` teaches ERI what a merchant is and every **future** payment is recognised through `merchant_alias`; `POST /merchants/lookup` is the opt-in web lookup (off by default per person). Nothing new here.

## 7. Budgets (exists) and where attribution reaches

`envelope` (category names, per-month target, rollover `none | carry | cap`, `kind fixed | flexible`, `protect`) and `envelope_period` (derived `spent`, recomputable). With `FINANCE_BOOKS_ATTRIBUTION` on, the budget reads take the person's part of their joint accounts like every other reading of their spending (section 3.4): `books.attribution.apply_for` is called by `view/routes._txs` (cash flow, categories, Sankey, budget, recurring, attention) and `plan_env_routes._txs` (envelopes, daily spend, waterfall, affordability), so a response never mixes whole and attributed figures.

## 8. Idempotency, undo, audit

- **Idempotency**: an op executed twice with the same arguments changes nothing the second time (the unique indexes and an «already» check before every write); a card replays safely.
- **Revisions**: `prepare` returns `rev` (a hash of the rows the op touches, never of unrelated runs); `write` with a stale `rev` answers `409` and writes nothing.
- **Undo**: security link (`security_unlink`), category move (`category_move` back), account archive (`account_restore`), attribution (the history row is superseded again, nothing is deleted), classification (`rule_match` rows are replaced by the next run; accepting or rejecting a suggestion is `category_set`). Facts are never deleted by any op here.
- **Audit**: `finance.audit` lines are the op name plus a count; **no value** (no amount, no name, no percent, no label) ever enters an audit line, a log line, an error text or a card preview. Previews are returned to the caller only and state the effect in words, with the caller's own amounts where they help; they never enter an audit line, a log or an error.
- **Failure**: a store that is down is `503 books.unavailable`, never a partial write; the multi-step confirm of the security link is ordered so that a crash leaves a state the next replay completes (transfer link first, supersede second, security row last; the replay finds the first two and finishes).

## 9. Migrations

Additive and idempotent in the native schema style (`CREATE ... IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, `DO $$ ... $$` guards for constraints), applied by `ensure_schema()` of each store, in numbered files, one per slice, each with a rollback that drops only its own tables. No column of an existing table is changed. Rolling back a slice loses only that slice's overlay rows, never a fact.

## 10. Flags

`FINANCE_BOOKS_ENABLED` (needs `FINANCE_NATIVE_ENABLED` and `FINANCE_VIEW_ENABLED`); with it off every route answers `404` and the OpenAPI document is unchanged. `FINANCE_BOOKS_ATTRIBUTION` (slice C) switches the attribution into the envelope reads. `FINANCE_MATCH_URL` (slice B) points at the Rust engine; empty means Python. No per-person switch: these are the person's own settings, there is nothing to hide from them.

## 11. Proxy (brain-assist)

Reads are added to `PATH_RX` as explicit paths (`books/accounts`, `books/securities`, `books/security-links`, `books/sale-matches`, `books/categories`, `books/classification`, `books/attribution`) and the writes as two explicit routes in `assist/finance/writes.py` (`POST /v1/finance/books/prepare` and `POST /v1/finance/books/write`, the same shape as `plan/prepare` and `plan/write`), always `via: screen` and the caller's own identity. A person who set `require_cards` in their plan settings is refused on `books/write` (403) like on `plan/write`: every change then goes by phone approval. No op is offered to the agent in this version: an agent change goes through a card in a later slice.

## 12. Contract for the screens

| Route (under `/app/view/v1`) | Purpose |
|---|---|
| `GET books/accounts` | the person's accounts with flags, archived ones, the joint ones marked `joint: true` |
| `GET books/securities` | the person's securities with aliases and whether each is in a live link |
| `GET books/security-links` | linked purchases, and the proposals (BUY without a link, candidate outflows) |
| `GET books/sale-matches` | the person's sales with the lots each relieved (by hand or by the method), the live matches (3.2.1) |
| `GET books/categories` | the tree with the number of rules and suggestions per node |
| `GET books/classification` | last run, the review queue, the engine in use |
| `GET books/attribution` | the caller's rows, history, the effective value per joint account and whether it is the default |
| `POST books/prepare`, `POST books/write` | `{operation, args, via: "screen"}` -> `{rev, preview}` / `{ok, message}` |

Ops: `account_create, account_update, account_archive, account_restore, security_create, security_map, security_link {activity_id, out_tx, amount?, ack}, security_unlink, security_reject, sale_match {activity_id, lot_activity_id, units?, ack}, sale_unmatch {match_id}, category_create, category_move, category_archive, classify_run, suggestion_accept, suggestion_reject, attribution_set, attribution_reset`.

## 13. Tests that pin this

Unit and property tests of the maths and state machines (seeded random where useful); a golden authz matrix per route (caller, other holder, stranger) with planted-marker leak scans; idempotency (same op twice) and undo (apply, undo, compare the state) per op; the flags-off snapshot (status body and OpenAPI unchanged); a real-Postgres test per slice (skipped without `BOOKS_TEST_PG_DSN`, run against a throw-away container: schema twice, round trip, unique indexes, rollback); an engine parity test (skipped until the binary exists).

## 14. Decisions of the owner (23/12) and what is still open

Decided: (1) joint accounts stay **declared by the operator**; (2) attribution is an **agreed split** between Brain users and a **private** parameter for an external counterpart (section 3.4); (3) attribution applies **everywhere** the person reads their own spending, flagged for a safe rollout; (4) the security-outflow link is **manual only** (the agent proposes, the person confirms on a sheet) and a **partial allocation** (section 3.2).

Still open, small: whether the household view should show the *agreed* percentage of a joint account (today it shows nothing of it); whether the proposal of a split should also notify the other holder (today they see it in their own list); whether `eri-finance-match`'s `attribute` and an allocation-ranking op should replace the Python reference once wired (the interfaces are in place: `books/engine.py`, `books/ranker.py`).
