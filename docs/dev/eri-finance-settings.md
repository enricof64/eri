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
| Link a new security purchase to an outflow of an account | nothing (SPEC 877 does it inside the wrapper's provider; the native side has the one-sided `transfer_link` kind `investment` but nothing ties it to a BUY) | **new, slice A**: `security_link` |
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
   │                  security_link (NEW A) >── out_tx (a bank outflow, the 12-hex id the screens show)
   │                             │                 │
   │                             └── transfer_link (exists) kind 'investment', one-sided: keeps the outflow out of spend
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

### 3.2 Security and the link to an outflow (slice A)

A **security** is the existing `instrument` (isin, ticker, listing, aliases). `security_create` wraps `create_instrument` (idempotent on its derived id); `security_map` wraps `map_identifier` (an identifier is added as an alias of an instrument; an alias already owned by another instrument of the same person is refused, never moved).

**Security link** = «this BUY in my broker account was paid by this outflow of my bank account». It exists because the two sides arrive independently (a statement or feed for the bank, a typed or imported BUY for the broker) and, unlinked, the outflow is counted as spend (the incident behind SPEC 877).

`finance.security_link`: `id, person, activity_id, broker_account, out_tx, out_account, out_day, amount_cents, gross_cents, fee_before_cents, fee_after_cents, transfer_link_id, state, decided_by, created_at, decided_at`.
Unique indexes: one **confirmed** link per `(person, out_tx)` and per `(person, activity_id)`; a rejected or undone pair is remembered by `(person, activity_id, out_tx)`.

Rules (all must hold; otherwise `prepare` refuses with a sentence, nothing is written):
1. the activity is a **BUY**, not voided, of an investment account of the person; the outflow is a **negative** movement of a **different own** account of the person, same currency;
2. `amount >= gross` (quantity x unit price, cash would go negative otherwise) and `amount - gross <= max(5.00, 2% of gross)` (wider than the 943.5.5 transfer-fee tolerance on purpose: a purchase carries the broker's fee, taxes and accrued interest, SPEC 877; every link is confirmed by hand), measured in integer cents;
3. neither side is in another live link; the outflow is not already a live `transfer_link`.

Effects of **confirm** (one unit, undoable):
1. a one-sided `transfer_link` (kind `investment`, `counterpart_account` = the broker account, status `confirmed`) so every aggregate treats the outflow as «invested», not spent (`exclude_transfers`, 943.5.8). **The filter runs only while the plan's transfers feature is on for the person** (master flag, `FINANCE_PLAN_TRANSFERS` and their switch): with it off the link is kept and the preview says plainly that the outflow keeps counting as spending until it is turned on. The filter **re-tags** the movement (`investimento`), it does not remove it, so a replay still finds it;
2. the BUY's **fee closes the gap** (`fee = outflow - gross`, the SPEC 877 model): done as a **supersede** of the activity through `entry.supersede_activity` (a correction is a new row with `supersedes`), which marks the account dirty; the next recompute rebuilds lots and the **cost basis becomes the outflow** to the cent. **Lots are derived and are never written by this code.** When the gap is already within the activity's fee, no supersede happens;
3. the `security_link` row (`confirmed`) holding `fee_before_cents` for the undo.

**Undo** (`security_unlink`): the transfer link goes `undone`, the activity is superseded back to `fee_before_cents`, the link row goes `undone`; both sides return to their previous state and the pair is remembered, never proposed again. Replaying an already applied op is a no-op (`«Already linked»`).

**State machine**: `proposed -> confirmed | rejected`; `confirmed -> undone`; `rejected -> confirmed` (the person changes their mind, through the explicit op), `undone -> confirmed` likewise. `proposed` is **computed, not stored** (the list of candidates is derived on read from BUYs without a live link and outflows within the window), so nothing needs cleaning up. Only the person confirms; **nothing is linked automatically** in this version (open decision 4).

**Proposals** (read): for each unlinked BUY the list shows up to 3 candidate outflows within 7 days, same currency, within the tolerance, never an outflow already in a live link, ranked by closeness of amount then date. Ambiguity (two candidates equally close) is shown as such and never resolved by the server.

### 3.3 Category tree and classification (slice B)

Categories are **names** today (`categorie.json`, `category_rule.category`, `category_override.category`, `merchant_profile.category`). The tree is a layer over the names so nothing that refers to a name changes:

`finance.category (person, name, parent NULL, kind expense|income, position, archived, created_at)`, unique `(person, name)`. A name used by a rule but missing from the table is a **root** (so an existing person sees today's flat list unchanged). Ops: `category_create`, `category_move` (re-parent; a cycle is refused), `category_archive`. A **rename** is not offered (it would rewrite rules, overrides and history): archive and create. A parent is a roll-up only: a movement is categorised with a leaf **or** any node, and the reports roll up with `descendants(name)`.

**Classification run** (`classify_run`): applies the person's rules to the movements of the last N days and records the audit:
`finance.classification_run (id, person, at, engine, days, matched, suggested, model_calls)` and `finance.rule_match (person, tx_id, rule_id, category, run_id)` (the **last** application per movement; no description, no amount). It bumps `category_rule.hits`. Rules marked `mode = ask` and the model's suggestions go to the **review queue** (`category_suggestion`, existing); `mode = apply` rules need no row because they already categorise at read time.

**Engine.** The numeric core (`eri-finance-match`: classification rules, reconciliation, subscription detection, joint attribution) is Rust and not pushed yet. `books/engine.py` defines a `MatchEngine` protocol with the three calls this code needs (`classify`, `attribute`, and the existing `reconcile` and `detect` for later), a **Python implementation that wraps the existing code** (`plan/rules.py`, `plan/transfers.py`, `plan/subscriptions.py`) and a **Rust implementation over localhost HTTP** (`FINANCE_MATCH_URL`, JSON in and out, a `contract` version handshake, short timeout). Every answer carries `engine: "python" | "rust"`; if the Rust engine is configured and **unreachable** the answer is the Python result with `engine: "python"` and `engine_note: "rust unavailable"` (never silent, never an error for the person). A **parity golden test** feeds the same invented movements to both and is skipped until the binary exists. The JSON contract in `docs/dev/eri-finance-match.md` (not pushed at the time of writing) wins over this paragraph; the client is the only place that changes.

**Model hook.** `categoriser.suggest` already takes an injected `llm`, refuses a non-local model and a non-closed answer. Slice B adds the real callable: a prompt in English with the closed category list (name and one line), the batch of merchant **keys**, a direction and an amount **band** (never an exact amount, an account, a date or a description), and a **strict JSON schema** `{"items":[{"key","category","confidence","why"}]}` validated field by field (unknown key, unknown category, confidence outside 0..1, or a `why` over 200 characters discards the item). The service has no model client today (the one in brain-assist belongs to the agent). Slice B adds a small OpenAI-compatible client in the finance service, configured by `FINANCE_BOOKS_LLM_URL`, `FINANCE_BOOKS_LLM_MODEL` and a key file, and **refused unless the operator declares the URL to be the local gateway** (`FINANCE_BOOKS_LLM_LOCAL=1`, SPEC 73.9); the callable is injectable for tests. If none is configured the hook returns nothing and the queue stays empty. The model **only suggests**: rules and the person decide; accepting a suggestion is `category_set`. Learned rules from corrections stay as 943.6.3 (open decision 3: auto-creation remains «propose, never silently»).

### 3.4 Attribution parameters (slice C)

SPEC 917 declares joint accounts in the operator's file and the shared-ownership design keeps them out of `shared_item` (its section 2.4), so **no new holder or consent model is needed**. What is missing is how a holder's *own* views count the spending of a joint account.

`finance.attribution_param (id, person, account_id, category NULL, percent numeric(7,4), valid_from date, valid_to date NULL, set_at, superseded_by NULL)`.

- **A per-person view parameter**: «of the spending on joint account X, **I** count P% (optionally per category) in **my** budgets and my category totals». It is **independent per person**: Alice's 60% and Bob's 50% are two private choices; they may add up to more or less than 100 and the server never compares them and **never returns another holder's value**. The agreed split between the two (who owes whom) remains the SPEC 920 settlement and is untouched. This keeps one split notion for settling and one private notion for viewing, and does not create a third.
- **Default**: when a person has no row for a joint account they hold, the default is `100 / number of holders` (so **50%** for two), computed from `titolari`, never stored. The default is shown as default, not as a choice.
- **Resolution** for a movement of account A, category C, on day D: the row of `(person, A, C)` valid on D, else the row of `(person, A, NULL)` valid on D, else the default. Outflows and inflows of the joint account are scaled by the same percentage, so a refund nets the spend it reverses.
- **Dated, never edited in place**: a change closes the previous row at the new `valid_from` and inserts a new one (`superseded_by`); a past month keeps the percentage it had. `valid_from` may be backdated to the first of the current month at most (a backdate that rewrites closed months is refused).
- **Maths**: percentages are exact fractions (`Fraction`, four decimals in the column); money is integer cents; the person's part of one movement is `cents x percent / 100` rounded **half-even** to the cent. A month total is the **sum of the rounded parts** (so the list and the total agree). The shared-ownership code uses largest-remainder because it splits one amount among several holders; here one holder is shown, so there is nothing to distribute and half-even per movement is the exact choice.
- Only a holder can set it (`person in titolari` of an operator-declared joint account); for any other account the op answers `404`.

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

## 7. Budgets (exists)

`envelope` (category names, per-month target, rollover `none | carry | cap`, `kind fixed | flexible`, `protect`) and `envelope_period` (derived `spent`, recomputable). Slice C changes **only the amount** that feeds `spent` for a person's joint-account movements: `books.attribution.apply(txs, params, accounts)` returns the movements with `cents` scaled to the person's part, called where the plan loads movements for the envelope reads when `FINANCE_BOOKS_ATTRIBUTION` is on. With the flag off, or on a person who set nothing and holds no joint account, the numbers are byte-identical to today (a test pins it). With a joint account and the default, the person's envelopes count 50% of its spending, which is the owner's stated rule.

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

Reads are added to `PATH_RX` as explicit paths (`books/accounts`, `books/securities`, `books/security-links`, `books/categories`, `books/classification`, `books/attribution`) and the writes as two explicit routes in `assist/finance/writes.py` (`POST /v1/finance/books/prepare` and `POST /v1/finance/books/write`, the same shape as `plan/prepare` and `plan/write`), always `via: screen` and the caller's own identity. A person who set `require_cards` in their plan settings is refused on `books/write` (403) like on `plan/write`: every change then goes by phone approval. No op is offered to the agent in this version: an agent change goes through a card in a later slice.

## 12. Contract for the screens

| Route (under `/app/view/v1`) | Purpose |
|---|---|
| `GET books/accounts` | the person's accounts with flags, archived ones, the joint ones marked `joint: true` |
| `GET books/securities` | the person's securities with aliases and whether each is in a live link |
| `GET books/security-links` | linked purchases, and the proposals (BUY without a link, candidate outflows) |
| `GET books/categories` | the tree with the number of rules and suggestions per node |
| `GET books/classification` | last run, the review queue, the engine in use |
| `GET books/attribution` | the caller's rows, history, the effective value per joint account and whether it is the default |
| `POST books/prepare`, `POST books/write` | `{operation, args, via: "screen"}` -> `{rev, preview}` / `{ok, message}` |

Ops: `account_create, account_update, account_archive, account_restore, security_create, security_map, security_link, security_unlink, security_reject, category_create, category_move, category_archive, classify_run, attribution_set, attribution_reset`.

## 13. Tests that pin this

Unit and property tests of the maths and state machines (seeded random where useful); a golden authz matrix per route (caller, other holder, stranger) with planted-marker leak scans; idempotency (same op twice) and undo (apply, undo, compare the state) per op; the flags-off snapshot (status body and OpenAPI unchanged); a real-Postgres test per slice (skipped without `BOOKS_TEST_PG_DSN`, run against a throw-away container: schema twice, round trip, unique indexes, rollback); an engine parity test (skipped until the binary exists).

## 14. Open decisions for the owner

1. **Joint accounts: self-service or operator-declared?** Recommendation: operator-declared as today. Self-service would let one person declare a joint account with another without that person's consent.
2. **Attribution: a private view parameter or an agreed split?** Recommendation: private per-person view parameter (this design), with the SPEC 920 settlement left as the agreed split. If both must agree, it becomes a settlement setting and this table is not needed.
3. **May the model create learned rules by itself?** Recommendation: no, it only suggests; a rule is created when the person accepts a correction (the 943.6.3 behaviour).
4. **Security link: confirm by hand or auto when unambiguous?** Recommendation: by hand first (it changes cost basis); an opt-in auto-link can follow the same pattern as `transfers_auto` once the hit rate is known.
