## 943. ERI Finance: the native budget, reconciliation of own-account transfers, rules, subscriptions and «can I afford it?» (2026-12-15, branch `docs/finance-budget-spec`)

Specification. **Documentation only: no code, no schema file, no `schema.json` or golden vector is changed by this section, no flag is flipped, nothing is deployed.** It builds on §900 (read contract), §903 and §908 (web and app budget screens, read only today), §904 (native store; `envelope`, `envelope_period`, `goal`, `recurring_item` are *model only* there), §919 (writes behind a phone approval), §924 (source per person), §925 (raw ledger), §932 (call budget), §936 (agent surface), §937 (setup agent) and §942 (the same layout of a spec with slices, reused here). Implementers do not take a new spec number: each amends *this* section with a sub-heading «943.15.N Slice B<N>: status».

Owner requirement, translated: good budget management with good charts; reconciliation of transactions between the person's **own** accounts so that internal transfers are neither spend nor income; subscription management that recognises subscriptions from transactions, says what each one *is*, and points at optimisation potential; ERI can look up on the web what a platform is, **and** the person can tell ERI what a merchant is, after which ERI recognises all **future** payments to it; and a chat answer to «can I afford X?». It must work in native and wrapper mode with the same surface (§924), on the web and in the Android/iOS apps (shared Kotlin core).

### 943.0 What was read, and what was not verified

- **Read from the repository**: the contract models (`view/contract.py`: `Budget` with its still empty `envelopes: List[dict]`, `Categories`, `Recurring`, `Sankey`, capability `envelopes`), `view/bank.py` (`budget_view`, `categories_view`, `recurring_view`, `attention`), `cashflow.py` (`merchant`, `mkey`, `categorize`, `pair_transfers`, `recurring`, `anomalies`, the cadence table `FREQ`), `native/schema.sql` (`transaction.category` as the person's own correction, `category_rule`, the model-only `envelope`, `envelope_period`, `goal`, `recurring_item`), the agent definition `integrations/portfolio-tracker/agent/eri-finance.json` (90 of 100 tool names used, `finance_*` and `oapi__finance__native_*` already allowed as families, instructions at 7,976 of 8,000 characters), the Wealthfolio-side tools that stay as they are (`abbonamenti_ricorrenti`, `cerca_trasferimenti_mancanti`, `riclassifica_trasferimento`, `cerca_uscita_collegata`, `top_esercenti`, `fondo_emergenza`), and §903, §904, §908, §919, §924, §936, §942.
- **The landscape** comes from a research note of 2026-12-15 (kept outside the repository). Its items are tagged by the note itself as verified from a fetched source, background knowledge, or not verifiable; most vendor pages were affiliate reviews. **Only ideas and algorithm concepts are used here; nothing is copied.** Findings that this design leans on: envelope budgets (YNAB, Actual Budget) are loved by committed users and are the hardest to adopt, per-category limits with optional rollover are easier; a per-card «payment» category makes card payments pure transfers; Actual Budget creates a mirror transaction for a transfer and refuses a bulk «make transfer» unless the two sides are on different accounts with equal and opposite amounts; Monarch excludes «Transfer» and «Credit Card Payment» from budget, cash flow and spending totals; Firefly III's rule engine cannot mix AND and OR in one rule (a documented complaint); learning categorisers that turn corrections into rules cut cost and variance; a rolling 30-day forecast is the market's paid differentiator. **Not verified**: how any competitor *auto-detects* transfers (not documented in what was read), Lunch Money's transfer handling, and every price quoted in the note.
- **Licences.** Firefly III, Sure/Maybe, Kresus and Ghostfolio are AGPL-3.0 and this repository is MPL-2.0: **study only, never copy**. Actual Budget is MIT per a comparison page, not confirmed in its LICENSE file: still re-implemented, not copied. Closed products are feature observation only: no assets, no wording, no private APIs. Everything below is **clean-room**.
- **Not verified here, on purpose**: any bank's descriptors, the real hit rate of the matching and detection heuristics on the owner's data (the scored report of 943.13 decides the thresholds), the web sources a lookup will find, and any consumer-protection or data-protection rule about automated categorisation (none is relied on; every automated decision is shown and reversible).

### 943.1 Scope and non-goals

In scope: reconciliation of own-account transfers (`transfer_link`) and its effect on every aggregate; category limits per month with optional rollover (envelopes) and pace; a rule engine and an LLM categoriser whose corrections become rules; recurring and subscription detection with a merchant knowledge base the person can teach; optimisation hints; the affordability answer; the contract additions, the agent tools, the approval cards and the charts on web and apps.

Not in scope, on purpose: see 943.17 (full list). In short: ERI never cancels, pauses or changes anything at a merchant or a bank, never moves money, never writes to Wealthfolio, never changes the wrapper's own budget, and gives no financial, tax or legal advice.

### 943.2 Principles

1. **Facts are never rewritten.** Transactions stay as the bank (or the raw ledger, §925) gave them. Transfers, categories, merchants and subscriptions are **derived or overlay rows** pointing at transactions: dropping the overlay restores today's numbers exactly (a test, 943.13).
2. **One filter for everything.** A single function (`plan/filters.exclude_transfers`) is the only place that decides a transaction is not spend or income; the cash-flow, categories, Sankey, budget, recurring, forecast and the charts all call it. No screen filters on its own (that is how two screens end up disagreeing).
3. **Honest about confidence.** Every automatic decision carries a score, a short reason and an undo; below the threshold it is a suggestion in a queue, never applied.
4. **Order of authority**: the person's own rule or definition > a learned mapping > the LLM > «uncategorised / unknown». The person always wins and the engine never overrides a person's choice.
5. **Writes by the agent are cards** (§919, §936): frozen arguments, owner approval, never auto, never decided by «yes» in chat. What the *engine* does on its own (an auto-link above the threshold) is derived data under the person's one-time opt-in, logged and undoable, and is **not** an agent write.
6. **The surface is the same in both modes.** The bank side is ERI's own feed in wrapper and native mode alike (§900); the new overlay lives in the finance store and needs only the store, never the person's mode (the same rule as §936). A person on the wrapper gets exactly the same budget, transfers, subscriptions and affordability; only the investment side differs.
7. **Off by default, per person.** 943.12.
8. **Numbers are shown step by step.** No bare yes/no, no figure without its basis (§900), no zero standing for missing data.

### 943.3 Native and wrapper mode (§924), what differs

| | Native | Wrapper |
|---|---|---|
| Bank transactions, balances | ERI store (feeds, statements, raw ledger) | ERI's bank feed through `txsource` (unchanged, §900) |
| Overlay (links, rules, envelopes, merchants, subscriptions) | `finance.*` plan tables | **the same tables**, same store (the store need not be the person's source) |
| Investment accounts as a transfer counterparty | native `finance.account` of kind `investment` | a **virtual own account** (`external_own_account`) carrying the mapped Wealthfolio account id; the investment activities themselves stay Wealthfolio's |
| Wealthfolio's own budget, categorisation rules | n/a | untouched and still readable through the existing tools (`get_budget`, categorisation tools); ERI's plan is a separate layer and **the screen says which budget it shows** (capability line, 943.10). ERI writes nothing to Wealthfolio. |
| Switching mode (§924) | overlay unchanged | overlay unchanged; it travels in the export package `eri.finance.export/v1` as new sections `transfer_links`, `rules`, `envelopes`, `merchants`, `subscriptions` |

### 943.4 Data model

New file `native/schema_plan.sql` with `schema_plan_rollback.sql`, **additive and idempotent** (`CREATE … IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`), applied by `PgStore.ensure_schema()` like `schema_portfolio.sql`, bound parameters only, every table carries `person` and the per-person role scoping of §904. Each slice adds only the part it needs, in its own numbered file (`schema_plan_b1.sql`, …) so slices do not conflict.

- **Transfers (B1)**
  `finance.transfer_link {id, person, out_tx, in_tx NULL, counterpart_account NULL, kind (internal|card_payment|sweep|investment|external_own), status (auto|confirmed|rejected|undone), score numeric(4,3), reason jsonb, fee_tx NULL, fx_rate NULL, fx_cost NULL, decided_by (engine|person|agent_card), created_at, decided_at}` with partial unique indexes on `out_tx` and on `in_tx` **where status in (auto, confirmed)** (a transaction is in at most one live link) and `UNIQUE (out_tx, in_tx)` for the remembered rejections. `in_tx` is NULL only for a one-sided link whose `counterpart_account` is an `external_own_account`.
  `finance.external_own_account {id, person, label, kind, wealthfolio_account_id NULL}`: «an account of mine that ERI does not read» (a partner-free, person-owned virtual account), never a bank detail.
  `finance.transfer_rule {id, person, account_a, account_b, text_pattern NULL, amount NULL, cadence NULL, origin (learned|person), confirmed_n, created_at}`.
  `finance.account` gains `is_card boolean DEFAULT false` and `liquidity_role text DEFAULT 'spendable' CHECK (… IN ('spendable','reserve','excluded'))` (B1 and B5; defaults chosen from `kind`: bank, cash = spendable; savings = reserve; investment, loan, other = excluded).
- **Rules and categories (B3)**
  `finance.category_rule` (exists: `scope, pattern, category, priority`) gains `person`, `conditions jsonb` (a grouped tree, 943.6.1), `origin (person|learned|accepted_llm)`, `enabled`, `hits`, `last_hit`, `created_at`. The old `pattern` column keeps working (a rule with no `conditions` is read as a contains-match, so existing rows and `cashflow.categorize` behave as today).
  `finance.category_suggestion {tx_id PK, category, confidence, model, rationale text (≤200 chars), state (open|accepted|rejected|stale), created_at}`.
  `transaction.category` stays the person's own correction (§904) and is the top authority.
- **Envelopes (B2)**: `finance.envelope` and `finance.envelope_period` (exist, §904) gain `kind (fixed|flexible)`, `cap_amount numeric NULL` (for `rollover='cap'`), `protect boolean` (counted as committed in 943.9), `position`; `envelope_period.spent` is a **cache** recomputed from transactions (never authoritative); `finance.plan_setting {person PK, enabled, transfers_auto, buffer_mode (months|amount), buffer_value, afford_include_variable, week_start, updated_at}`.
- **Merchants and subscriptions (B4)**
  `finance.merchant_profile {id, person, name, kind (subscription|utility|retail|food|transport|health|insurance|finance|other), what_it_is text, service_group NULL (a free label such as «music streaming», used to spot overlap), url NULL, sources jsonb [{title, url, fetched_at}], origin (person|web|llm), confidence, confirmed_by NULL, created_at}`.
  `finance.merchant_alias {id, person, key, match jsonb (descriptor key; optional account, optional amount band, optional direction), merchant_id, origin (person|web), created_at}` — **the learned merchant→profile rule**.
  `finance.merchant_lookup_cache {key PK, result jsonb, sources jsonb, fetched_at, expires_at}`: **global, keyed only by the normalised merchant name**, holds no person, amount, account or date.
  `finance.recurring_item` (exists, model only) is **promoted** rather than duplicated: it gains `person`, `merchant_id NULL`, `account_id NULL`, `last_amount`, `last_seen`, `first_seen`, `state (candidate|active|paused|ended|dismissed)`, `price_history jsonb`, `trial_until NULL`, `origin (detected|person)`, `user_label`, `flags jsonb`, `direction (out|in)` (recurring income is detected too, for the forecast window), `updated_at`.
- **Audit and undo**: the existing `finance.audit` records every overlay change (who: engine, person, agent card; before and after, no amounts beyond what the row already holds); effectful tools register in `undo_log` (§235) as reversible with their inverse op (943.11).
- **Derived**: the proposal list of the matcher, envelope `spent`, the detector's candidates and the affordability inputs are recomputed on demand or after every sync and never hold facts.

### 943.5 B1: reconciling transfers between the person's own accounts

**Goal.** Pair the two legs of one movement across the person's own accounts, keep both transactions untouched, link them, exclude both from spend and income everywhere, and keep an audit trail that can be undone. This replaces the greedy `cashflow.pair_transfers` (four days, no score, no tie handling, no memory) behind the same single filter; the old function stays as the fallback while `FINANCE_PLAN_TRANSFERS` is off.

#### 943.5.1 Candidates

Booked transactions of the person's accounts in scope (the person's personal accounts, plus joint accounts they are a holder of, §917), not already in a live link, not manually categorised as real spend by the person, within the **match horizon** (default 60 days back; the matcher re-runs after **every sync** and after every import, because the second leg often arrives a day later). **Pending transactions are never linked** (a provisional match is shown in the queue as «waiting for the other side to be booked»).

#### 943.5.2 Pair rule (hard conditions)

A pair (outflow `o`, inflow `i`) is a candidate only if **all** hold:

1. different accounts, both own; 2. opposite signs; 3. same currency and `|o| = |i|` **to the cent**, or the fee/FX cases of 943.5.5; 4. booking dates within the window `W`: **0 to 3 business days** by default (Monday to Friday; an optional per-installation holiday list `FINANCE_HOLIDAYS`, default empty), configurable per account pair up to 5 (weekends, instant against standard SEPA, bank holidays). The window is counted from the **earlier** booking date.

#### 943.5.3 Score (soft), in [0, 1]

`score = 0.30·A + 0.15·D + 0.25·T + 0.20·P + 0.10·U`, weights installer-tunable (defaults above, locked by the golden vectors).

- `A` amount: 1.0 exact; 0.7 when the fee case of 943.5.5 applies.
- `D` date: 1.0 same day, 0.8 one business day, 0.55 two, 0.3 three, 0.15 up to five.
- `T` text, from the two descriptors: 1.0 when one side contains **the other account's mask** (last four characters, never the full number) or the person's own holder name together with a transfer word; 0.6 for a generic transfer word alone («transfer», «virement», «giroconto», «savings», «own account» in the person's languages); 0 otherwise. The word lists are a **mechanism with an invented example** in the repository, per language, extendable by the installer; no bank is hard-coded.
- `P` prior: 1.0 when a `transfer_rule` for this account pair (and pattern or amount) exists or ≥3 earlier pairs were confirmed; 0.5 for one confirmation; 0 otherwise. A **rejected** pair has score 0 and is never re-proposed (`status=rejected`).
- `U` uniqueness: 1.0 when this is the only candidate on both sides; 0.5 when one side has two; 0 otherwise.
- **Evidence override**: mask match (`T=1`) + exact amount + same or next business day + unique ⇒ `score = max(score, 0.92)`, so a first-ever clear transfer can auto-link without a prior.
- **Cap**: with `T=0` and `P=0` the score is capped at 0.80 (a round amount alone is never auto-linked: rent-sized and 100-unit sweeps collide by nature).

#### 943.5.4 Resolution

1. Build all candidate pairs with `score ≥ 0.60`.
2. **One-to-one assignment** over the bipartite graph (outflows against inflows) maximising the total score, ties broken by the smaller total date distance, then by the smaller `id`s; solved exactly (the graphs are tiny; a Hungarian or a bounded-degree matching, an implementation choice) or with the greedy-by-score fallback when a component exceeds 12 per side (then the component goes to the **review queue as a whole**).
3. **Ties never auto-link**: when the best two assignments of a component differ by less than 0.05 in total score the component goes to review with both options shown.
4. Tiers: `score ≥ 0.90` → **auto-link** (only if the person opted in, 943.5.7; otherwise review); `0.60 ≤ score < 0.90` → **review queue**, one tap «Yes, same money» or «No»; `< 0.60` → ignored.
5. A confirmation raises the pair prior and may create a `transfer_rule` (943.5.6); a rejection stores the pair as rejected and lowers `P` for similar descriptors by nothing (a rejection is about *this pair*, not a rule).

#### 943.5.5 Fees, FX, cards, sweeps, investments, one-sided

- **Fees**: when `|o| − |i|` is a positive delta ≤ the fee tolerance (`min(5.00, 2%)` in the account currency, installer-tunable), link as a transfer with `A = 0.7` and emit the delta as **its own derived expense line** (`fee_tx` not a bank transaction but a derived row `fee` with the category «Bank fees»); the outflow keeps its full amount, so the books still reconcile with the statement.
- **FX**: different currencies are compared in the person's base currency at the ECB reference rate of the earlier booking day (already in `market/ecb.py`), tolerance 1.5% (3% over a weekend), `A = 0.7`; the difference is booked as **FX cost** (`fx_rate`, `fx_cost` on the link), not spend.
- **Credit card repayment** (`is_card` account): the repayment leg on the current account pairs with the positive «payment received» leg on the card. **Purchases stay categorised spend when they occur; the repayment is a transfer** (spend is counted once). For **deferred-debit cards** that show one lump debit on the current account with no purchase detail: if the card account is connected, link the lump to the card account's payments; if it is **not** connected, **do not mark it as a transfer**: show it as an «unallocated card settlement» card with a prompt to connect or import the card account, and count it as spend meanwhile (the safe error: a visible lump, not a hidden one).
- **Savings sweeps and standing orders**: ≥3 confirmed or auto pairs with the same account pair and amount (or the same amount ±0) at a regular cadence ⇒ a learned `transfer_rule` (kind `sweep`) with cadence; the next occurrence **auto-links** at the evidence of the rule (`P = 1`) and the forecast treats it as a non-spend scheduled transfer. A changed amount on a rule is a normal candidate again.
- **Investment buys**: cash to an investment account is a transfer to an asset account (kind `investment`); aggregates exclude it from spend, the budget and cash-flow views show it on the **«invested»** line (as the Sankey already does), and the person decides per account whether it counts as «saving» in the savings ratio (`plan_setting`, default yes for kind `investment`). In wrapper mode the investment account is the virtual own account.
- **One-sided external own transfers** (the counterpart account is not connected): offer «this went to my own account X» and link the single leg to an `external_own_account` (a virtual account carrying a label), so the budget is not polluted and the person is not forced to connect everything. The leg is excluded from spend as the other kinds.
- **Reversals and refunds** are *not* transfers (same payee, opposite sign, same account): out of scope, left to categorisation.

#### 943.5.6 Rules memory and undo

- A confirmed pair for the third time, or a person's «always» tap, creates a `transfer_rule` (account pair, optional text pattern, optional amount, optional cadence); rules are listed, editable and deletable by the person; deleting a rule never unlinks past links.
- **Undo**: any link can be undone from the list «Linked transfers» (one tap): the status becomes `undone`, both transactions return to normal spend and income, the audit row records who. `undone` pairs are remembered like rejections. An undo of an auto-link also lowers the confidence of the same rule (and, after two undos in 30 days, switches that rule to «review only»).
- A **deleted or changed source transaction** (a feed correction, a re-import) invalidates the link by id: the link is marked `stale` and the pair re-enters matching.

#### 943.5.7 Auto-link opt-in

Until the person accepts it, **every match is a suggestion** (the queue). The first time the queue is shown, a one-line card offers «Link clear transfers automatically from now on (you can undo any)»; the choice is `plan_setting.transfers_auto`. With it on, ≥0.90 links happen on sync; a weekly digest lists them with undo. The agent can read the queue and propose the opt-in setting only as a card.

#### 943.5.8 Effect on reports

Every aggregation (cash flow, categories, Sankey, budget, recurring, anomalies, charts, forecast, affordability) takes its transactions through `exclude_transfers`. The net worth is unaffected. Both legs keep their own date. A person-visible **«Transfers»** list (web and app) shows linked pairs, the queue, the learned rules and the unallocated card settlements, each with its basis.

### 943.6 B3: rules, categorisation and learning from corrections

#### 943.6.1 Rule engine

A rule is `{conditions, category, priority, origin, enabled}`. **Conditions are a grouped tree** with `all` and `any` nodes of leaves (the documented limitation of a flat AND/OR is avoided by design): leaf fields are `merchant` (normalised key), `text` (contains, or an anchored regular expression with a **length and backtracking guard**), `amount` (range), `account`, `direction (in|out)`, `day_of_month`, `kind`. First match by `priority` (person's rules above learned rules, ties by `id`) wins; a person's per-transaction `category` always wins over any rule. A **dry-run** shows how many past transactions a rule would change before it is saved (B3's «preview», also on the card).

#### 943.6.2 Order of categorisation

`transaction.category` (the person's) → matching **person rule** → **learned rule** → **merchant profile's category** (943.8) → **LLM suggestion** (only suggests; applied only when accepted or when the rule it creates is accepted) → «uncategorised». Transfers are decided **before** categories (943.5): a linked transaction has the category «Transfer» and is excluded.

#### 943.6.3 LLM categoriser

- **Local model only** (`LLM categorisation` uses the base model through the existing path; on a non-local model the feature is refused like every finance tool, SPEC 73.9). Input is a **batch of normalised descriptors** (merchant key, direction, amount band, the person's category list with a one-line description each); output is a category and a confidence per descriptor, with a rationale of ≤200 characters. Constrained to the person's category list (a closed set); an unknown label is discarded. Cached by merchant key so the same merchant is classified once.
- A suggestion with confidence below 0.6 stays «uncategorised» with the model's runner-up shown; 0.6 and up appears as a **suggestion** in the review list («Groceries? — accept / change»); it is **never applied silently**.
- **Corrections become rules**: when the person changes or accepts a category for a merchant, the engine proposes «Always put <merchant> in <category>?» with the preview count; accepting creates a `learned` rule (conditions: the merchant key, plus the amount band when the merchant has been seen in two categories, which stops «one rule to rule them all»). Two contradicting corrections for the same key in 30 days turn the rule into «ask me» instead of flipping silently. Cost and variance fall with use because the LLM is called only for keys no rule knows.
- Split transactions and tags are **not** in the first slice (the model reserves `split` and `tag` columns only when needed); see 943.17.

### 943.7 B2: category limits, envelopes and rollover

**Model.** Default is **category limits per month** (simple), not forced zero-based: an envelope is `{name, category_ids[], period=month, target, rollover (none|carry|cap), cap_amount, kind (fixed|flexible), protect}`. A «to be assigned» zero-based layer is a later opt-in (943.17).

**Per envelope, per month** (`envelope_period`): `target`, `carried_in`, `spent` (cache), and derived `available = target + carried_in − spent`, `remaining_ratio`, **pace** (the share of the month elapsed against the share of the limit spent, so «you have spent 70% of Groceries on day 12 of 30» is one number), and the **projected month-end spend** = `spent + pace_rate·days_left` where `pace_rate` is the median daily spend of the category over the last three full months, floored at 0 (a simple, explainable estimate; a band is a later slice).

**Rollover.** `none`: unused or overspent does not move. `carry`: the closing balance (positive **or negative**) is the next month's `carried_in`. `cap`: carry capped at `cap_amount` (a sinking fund that stops growing). A month closes when the server's current month moves on (the month is the server's word, §903), closing is **idempotent and recomputable** from transactions (the cache can be dropped), and editing the target of a past month recomputes only the chain after it.

**Spending belongs to the envelope** whose `category_ids` contain the transaction's category after 943.6; a category in two envelopes is refused at write time. Transfers are excluded (943.5), refunds reduce `spent`, a split is a later slice. The «uncategorised» pot is a **system envelope** shown first so nothing hides.

**Suggested limits.** From the last three full months' median per category (never from a partial month): «Set Groceries to 420?»; accepted through a card (agent) or one tap (screen, 943.11).

### 943.8 B4: subscriptions, merchant knowledge and the person's own definitions

#### 943.8.1 Merchant normalisation

Start from `cashflow.merchant` and `mkey`. Add: payment-processor prefixes and wrappers stripped to the real merchant where the descriptor carries one (a documented, installer-extendable list of generic *shapes* such as `PAYPAL *`, `SQ *`, `STRIPE`, with an invented example, no merchant database in the repository); card and reference digits removed; city and country tokens dropped by position; accent and case folded. Output `key` and `display`. **Transfers between people (credit transfers, instant payments to a named person) are never looked up and never become subscriptions**: they have no merchant.

#### 943.8.2 Detection

Group outflows by `(key, currency, account)`; inside a group **cluster amounts** (1-D, a band of 8% around the cluster median) because one processor bills several services; each cluster is a candidate stream. One payment per day (several debits on the same day are one charge, as `cashflow.recurring` does today).

- **Cadence** from the gaps' median, with these classes and tolerances (`FREQ` is extended, not replaced): weekly 7±2, monthly 30±4 (and a **day-of-month anchor** ±3 days with month-end clamping, which beats raw gaps for 29-31-day months), bimonthly 61±5, quarterly 91±8, semiannual 182±12, annual 365±15. The cadence must hold for ≥60% of the gaps.
- **Occurrences**: ≥3 for weekly to quarterly, ≥2 with the **same amount** for semiannual and annual.
- **Confidence** `c = 0.35·regularity + 0.25·amount_stability + 0.20·count_factor + 0.20·merchant_signal` (merchant_signal: 1 if a profile of kind subscription exists, 0.5 if the key is known, 0 otherwise). `c ≥ 0.75` → **active candidate** listed as detected; `0.5 ≤ c < 0.75` → «maybe» section; below → nothing. A person's definition makes it `origin=person`, confidence 1.
- **Recurring income** (salary, rent received) uses the same detector on inflows (`direction=in`) so the forecast knows when money arrives; it is not a «subscription» and is not shown as one.

#### 943.8.3 Events (all derived, shown as cards and, optionally, notifications)

- **Price change**: last amount vs the median of the previous three: change ≥2% and ≥0.50 → «Price up from A to B (+x%, +y per year)»; also decreases.
- **Late / missed charge**: today > `next_due` + grace (`max(3 days, 10% of the cadence)`) → «expected, not seen»; > 1.6 × the cadence → `state=ended` candidate «seems stopped» (asks the person; ERI never assumes it is cancelled).
- **Duplicate or overlapping services**: two active subscriptions with the same `service_group` («music streaming ×2»), or the same merchant billed from two accounts → «overlap» (a statement of fact with the combined annual cost, never «cancel one»).
- **Trial to paid**: a first charge ≤1.00 (or a descriptor token for «trial») followed within 7-35 days by a full charge from the same key, or a first full charge after a zero-amount authorisation → «trial seems to have turned into a paid subscription (from <date>)».
- **Renewal alert**: for annual and semiannual items, a card and (if the person turned it on) a notification (`notify()`, §Brain Assist) **14 days before** `next_due`, with the amount, never the account.

#### 943.8.4 What each one IS: the merchant knowledge base

For every detected merchant the screen shows a **profile**: name, one line «what it is», kind, `service_group`, category and sources. Resolution in this order, stopping at the first hit:

1. the person's own **`merchant_alias`** (a definition they gave, 943.8.5);
2. a **cached web lookup** (`merchant_lookup_cache`, TTL 90 days);
3. a **web lookup now**, behind the existing search tools (`web_search`, `read_url`, SPEC §830/§931/§929): query built **only from the normalised merchant display name** (plus the generic word «subscription» or «company»); results summarised **by the local model with citations**; the profile keeps `sources` (title, URL, fetch date); a claim without a source is not stored. If the search returns nothing plausible or several unrelated companies, the profile stays **unknown** and the agent asks the person (never guesses);
4. **unknown** → the person is asked («what is this payment?»).

The web lookup is behind its own flag (`FINANCE_PLAN_WEB_LOOKUP`) and a daily cap (the same discipline as the market layer: a counter file, stale cache on outage). **Privacy** (943.12): nothing but the merchant name leaves the server.

#### 943.8.5 The person teaches ERI: learned merchant → subscription mapping

The person (in the screen or in chat: «that charge from X is my gym») gives a definition `{descriptor or a selected transaction, name, kind, optional service_group, optional category, optional cadence hint}`. ERI shows a **preview**: «this will match N past payments (list) and every future one whose descriptor reads like `<key>` [optionally: from account A, between amounts a and b]». The preview is the guard against over-broad rules («AMAZON» is a retailer *and* a subscription: the definition may add an amount band or an account). On approval (a card from the agent, one tap from a screen, 943.11):

- a `merchant_profile` (`origin=person`) and a `merchant_alias` row are written;
- **past** transactions of the key are re-derived (the overlay changes, no transaction is rewritten) and the subscription's history is rebuilt;
- **every future payment** whose normalised descriptor matches is recognised at sync, attributed to the profile and its subscription (`recurring_item`), categorised by the profile's category, and an unexpected amount raises the price-change event, an unexpected new match raises «new payment to <name>» once;
- the alias can be edited, narrowed or deleted; deleting it returns the transactions to the generic merchant key.

Both partners on a joint account see the profile of that joint account (the definition belongs to the account's household scope, §917); a personal account's definitions are personal. (An owner decision, 943.16.)

#### 943.8.6 Optimisation hints, never actions

Ranking: the active subscriptions by **annual cost**, descending, with the yearly total. Flags attached only when a rule fires and shown with their basis: `price_up` (943.8.3), `overlap`, `trial_to_paid`, `annual_cheaper` (only when a **cited source** gives the provider's annual price: «annual plan costs B per year against 12×A, saving D (source, date)»), `unused_unknown` is **not** a flag (ERI has no usage data and says so). **Alternatives** appear only when a lookup finds them in cited sources, with the price and the date of the source, and are worded as «options to look at», not recommendations; no affiliate links, no ranking by commission. **ERI never cancels, pauses, downgrades or contacts a merchant, and never fills a cancellation form**: the person does it. A «cancel helper» (the link to the provider's own cancellation page, when found in a cited source) is a later, read-only slice (943.17).

### 943.9 B5: «can I afford X?»

A read-only tool (`native_can_i_afford`, 943.10) returning **the steps and a verdict**, never a bare yes/no and never advice.

**Inputs**: `amount` (positive), optional `date` (default today; a future date extends the horizon), optional `category`/`envelope`, optional `account` (default: all spendable), optional `with_income` (default false).

**Terms** (single currency, the person's base; other currencies converted at the day rate and flagged):

- `L` **liquidity** = Σ balances of accounts with `liquidity_role = spendable` as of their last booked day (a stale feed is flagged with the date). `reserve` accounts (savings) are **not** counted but shown separately as «reserve: R_total» (the person may include them with a setting).
- `B` **safety buffer** = `plan_setting`: either a fixed amount or `buffer_value × monthly essential spend` (essential = the median of the last three full months of the categories flagged essential, excluding transfers); default **1.0 month** of essential spend.
- `H` **horizon** = the date of the next expected income from recurring income (943.8.2), else the month end; never shorter than 7 days; with an explicit future `date`, `H = max(date, …)`.
- `R` **recurring and subscriptions due** = Σ amounts of active `recurring_item`s (direction out) with `next_due ∈ (today, H]` not yet charged this cycle; confirmed and detected-active items count in full; «maybe» candidates are listed and **not** subtracted (they are shown as a note).
- `E` **envelope commitments** = Σ over envelopes with `protect = true` or `kind = fixed` of `max(0, available)`, for the *unspent part of this month*, **excluding** amounts already counted in `R` (an envelope backed by a detected recurring item is counted once, in `R`).
- `V` **expected variable spend** until `H` = for the envelopes **not** in `E`: `min(available, pace_rate × days to H)` (943.7), floored at 0; included by default (`afford_include_variable`), switchable; excluded when the person switches it off.
- `X` the amount; `C` card settlements pending (the unallocated lump of 943.5.5, if known) subtracted too.

**Formula.** `safe_to_spend = L − B − R − E − V − C` and `after = safe_to_spend − X`.

**Verdict** (words, with the numbers beside them):

- `after ≥ 0.10·B` → «Yes, with room: after X you would still have <after> above your buffer until <H>».
- `0 ≤ after < 0.10·B` → «Tight: it fits, but only <after> would remain above your buffer until <H>».
- `after < 0` and `L − R − E − X ≥ 0` → «Not without using your buffer: you would be <|after|> into the buffer you set (the buffer is yours to decide)».
- `L − R − E − X < 0` → «No: it would leave the account <short> short before <H>».

If a `category`/`envelope` is given the answer adds «this takes <envelope> from <available> to <available − X> (you set <target>)». The steps are returned as a **table** (term, amount, basis), in the person's language, with `as_of` and the freshness of each input, the **assumptions** (expected income not counted unless `with_income`; maybe-subscriptions not counted; the variable estimate) and the missing data («two accounts have no feed», «the card is not connected»). **Not a financial advice statement**: the agent adds one neutral sentence only when the result depends on an unknown (never a legal disclaimer wall). The tool never reads other people's accounts, never writes, never reserves money; «reserve this amount» is a goal/envelope write through a card (943.11). An unreachable store or a feed older than `FINANCE_PLAN_STALE_DAYS` (default 3) makes the answer say so before the numbers.

### 943.10 Contract, API and tools

**Read contract (additive to `finance-read-v1`; optional fields and optional routes only, no v2).** New capabilities in `meta.capabilities` (default false): `transfer_links`, `plan_rules`, `envelopes` (exists; true when B2 is on), `subscriptions`, `affordability`, `daily_spend`. `Budget.envelopes` becomes a typed optional list (`Envelope {id, name, kind, target, carried_in, spent, available, pace, projected, rollover, category_ids}`) read by clients that know it; **a client that does not know it ignores it** (the existing `List[dict]` stays valid, versioning rule of §900). New hidden routes (`GET /app/view/v1/…`, not OpenAPI agent tools, flag-gated, 404 when off): `transfers` (linked, queue, rules, unallocated card settlements), `subscriptions` (items, events, profiles, optimisation flags, yearly totals), `rules`, `daily-spend?month=` (heatmap input), `waterfall?month=`, `affordability?amount=&date=&category=` (the same function as the tool), `merchants/lookup` (POST, 943.12, rate limited). The **capability line** of the Budget screen says «Budget: ERI plan» and, in wrapper mode, that Wealthfolio's own budget is untouched.

**Writes from the screens** go through the existing routes family `POST /app/view/v1/native/plan/…` (hidden from OpenAPI, the person's own token only, work-space or unrestricted tokens refused, `FINANCE_WRITES_PER_HOUR` shared). Direct edits (943.11) are of the person's own data and are logged and undoable.

**Agent surface.** Tool names are **families** so the cap does not grow: `eri-finance.json` already allows `finance_*` and `oapi__finance__native_*` (90 of 100 names are used; this section adds **zero new names** to `tools` and a test asserts the count stays ≤ 100 and that the instructions stay ≤ 8,000 characters). **The Finance prompt is not touched** (7,976 of 8,000): guidance lives in the tool descriptions, as §942 does.

Reads (finance-service OpenAPI GETs, operation ids in the allowed family `native_*`, no approval):

| Operation | Returns |
|---|---|
| `native_budget_status(month?, envelope?)` | envelopes with target, spent, available, pace, projected; uncategorised pot; the basis |
| `native_transfers_review(state?, limit?)` | the queue (pairs with scores and reasons), recent auto-links, rules, unallocated card settlements |
| `native_subscriptions(state?, flags?)` | items, events (price change, late, overlap, trial, renewal), profile, yearly cost, optimisation flags and cited alternatives (when looked up) |
| `native_can_i_afford(amount, date?, category?, with_income?)` | the steps table, verdict, assumptions, missing data (943.9) |
| `native_merchant_lookup(name)` | profile from the person's definition or the cache; otherwise runs the web lookup (flag, cap) and returns it with sources — **the only read that can reach the web**, and only through the existing search tools |

Writes (brain-assist tools of the `finance_*` family, one **multi-operation** tool per domain, each ending with «nothing was done yet», offered through the agent's allow-list like §936, refused on a non-local model like every finance tool):

| Tool | Card ops | What it does |
|---|---|---|
| `finance_transfer_write(op, …)` | `transfer_link`, `transfer_unlink`, `transfer_mark_external`, `transfer_rule_set`, `transfer_confirm_queue` (one card listing N pairs with frozen ids) | link or unlink a pair, mark one-sided own transfers, create or delete a rule, confirm a reviewed batch, switch auto-link on |
| `finance_plan_write(op, …)` | `limit_set`, `limit_archive`, `rollover_set`, `limits_apply_suggested`, `plan_setting_set` | create or change an envelope, its target, rollover and `protect`; the buffer and the include-variable setting |
| `finance_rule_write(op, …)` | `rule_add`, `rule_update`, `rule_delete`, `category_set`, `category_apply_batch`, `merchant_define`, `merchant_alias_delete`, `subscription_set` (confirm, dismiss, pause, rename, set cadence hint) | rules and categories, the merchant definition that teaches ERI (943.8.5), and the state of a subscription |

The tools live in `assist/finance_plan_tools.py` and are executed by the same `finance_write` executor chain as §919 and §936 (the ops table merges, as §936.5 notes). They validate, take the person from the signed session, refuse a spaces or unrestricted token, a secretary or a channel token, and put a card in front of the owner.

**Registry updates** (every slice that adds a tool): the idempotency declarations, the eval coverage list (routing evals per op, in Italian and English), and `undo_log` (943.11). New write tools are in `llm._SENSITIVE_TOOL`; the read operations that can reach the web are **not** offered on a non-local model.

### 943.11 Approval cards and the undo log

- **Cards.** Every agent write above is a `finance_write` card (§919): frozen arguments, the same nonce, biometric unlock and 15-minute expiry, never `auto`, never decided by «yes» in a chat. A card states in the person's language *what changes and what it will do to the numbers*: «Link Savings → Main, 100.00, 3 Mar and 4 Mar (score 0.93). After this the month's spending is 100.00 lower and income unchanged»; a batch card lists the pairs with a cap of 25 per card; `limit_set` shows old and new target and the effect on the month's available; `merchant_define` shows the preview match list (943.8.5) and the privacy line «only the name "<X>" will be looked up on the web, if you allow it». `rule_add` shows the dry-run count. A change in the database between the request and the approval that makes the frozen arguments stale (a transaction already linked, a rule changed) is **refused by the finance service**, not approved blind (the `rev` freezing of §936.4: the server reads the current revision at request time and freezes it).
- **Screens' direct edits.** A person using their own screen is the owner: limits, categories, rule edits, one-tap confirm of a queue item, definition of a merchant are **direct writes of own data** (as §920 for the split), not cards; each is logged in `finance.audit` and undoable. The agent, which is not the owner, **always** asks a card (§936.4). (The owner may require cards for the screens too, 943.16 question 2.)
- **Undo.** Domain-level undo is built in (`transfer_link.status = undone`, rule `enabled=false`, alias deletion, envelope restore from `finance.audit` before-state), works independently of the generic log, and is reachable from the lists and the digest. In addition each write tool registers in `undo_log.REVERSIBLE` with its inverse op, so the generic undo stays consistent (the generic log is *record only* today, §235: the registration is declarative). Auto-links by the engine are `decided_by=engine` and listed in the weekly digest with one-tap undo.
- **Idempotence.** Every write op carries an idempotency key (the card id); applying a card twice changes nothing twice; the matcher re-run changes nothing for a pair already linked or rejected.

### 943.12 Flags, privacy and the person's switch

**Flags (all off by default).** `FINANCE_PLAN_ENABLED` (master; needs the native store and `FINANCE_VIEW_ENABLED`; needs `FINANCE_NATIVE_ENABLED` only for the store, **not** for the person's mode, §936) plus one flag per feature so each slice can be dark-launched alone: `FINANCE_PLAN_TRANSFERS` (B1), `FINANCE_PLAN_ENVELOPES` (B2), `FINANCE_PLAN_RULES` and `FINANCE_PLAN_LLM` (B3), `FINANCE_PLAN_SUBSCRIPTIONS` and `FINANCE_PLAN_WEB_LOOKUP` (B4), `FINANCE_PLAN_AFFORD` (B5), `FINANCE_PLAN_CHARTS` (B6 and B7 server-side data routes). **Per-person switch**: `finance.plan_setting.enabled`, set on the Finance setup screen next to the source switch (§924, §937), default false; the master flag says it is *available*, the switch says it is *on for this person*. With the master or the person's switch off, the routes answer 404 and the screens, tools and the agent show nothing: **today's behaviour byte-identical** (a snapshot test).

**Privacy.**

- **Nothing about the person leaves the server except the merchant name in a web lookup.** The query is the normalised **display name only** (and the generic word «subscription» or «company»): never an amount, a date, an account, a mask, an institution, a person, a description line or a counterparty name. A test asserts on the **recorded outgoing request** (as the market layer's `MarketHttp.sent`): the request string contains the merchant name and the generic word, nothing else. Descriptors that look like a **person** (a credit transfer or instant payment to a named individual, the word lists of 943.5.3 inverted) are **never looked up**; names shorter than 3 characters or that are all digits are never looked up.
- Lookups use only the existing search tools (`web_search`, `read_url`, with their allow-lists, caps and fallbacks, SPEC §830, §929, §931), **cite sources** (title, URL, fetch date) and cache **globally by the name** (no per-person data in the cache; deleting a person leaves nothing of theirs in it).
- LLM categorisation and the lookup summary run on the **local model**; on a non-local model both are refused. The descriptors sent to the model are the merchant keys, direction and an amount **band** (never an exact amount, never an account).
- Merchant definitions, rules, links and subscriptions are **per person**; joint accounts follow §917/§920's sharing; the household total never reveals one person's personal rule or definition (a privacy test on the serialised JSON of the household route).
- **No amount or merchant in a log line or a notification title.** A renewal notification says «renewal in 14 days» and the profile name; the amount appears only after the person opens the app.
- The repository contains **no real merchant, bank, descriptor, name or amount**: mechanisms and invented fixtures only (the repository privacy guard still applies to every commit).

### 943.13 Tests plan (nothing run here)

All data invented; **no live provider, search or model call** in any test (search and model are fakes; the web-lookup test asserts on the recorded request).

- **B1** (pure, golden vectors `contract/finance-read-v1/golden_vectors_plan.json`, shared with Kotlin `commonTest` and the web tests as TODO stubs, the same convention as §942.15.1): pair rule (sign, account, amount to the cent, window in business days including weekend and a holiday), score table, tier boundaries 0.60/0.90, evidence override, cap at 0.80, **one-to-one assignment** on ties (two identical 100.00 sweeps and two accounts), tie goes to review, fee delta, FX tolerance, card repayment (connected card links; unconnected deferred-debit lump is **not** a transfer), sweep rule learned at the third confirmation, one-sided external, pending never linked, a changed source row makes the link stale, undo restores spend and income exactly, **single filter** (every aggregate called with and without links), idempotent re-run, rejected pair not re-proposed. Property tests: a link never changes any account balance or the net worth; total spend + total income excluding links equals the same total from the raw legs minus link amounts.
- **B2**: rollover none, carry (positive and negative), cap; closing a month twice gives the same result; editing a past target recomputes the chain only after it; a category in two envelopes refused; refunds; the uncategorised pot; pace and projection on invented months; `spent` cache dropped and rebuilt identical.
- **B3**: grouped AND/OR conditions, priority, the person's `category` beating every rule, existing `cashflow.categorize` unchanged for rows with no `conditions` (a snapshot), regex guard (a catastrophic pattern is refused), dry-run count equals the applied count, LLM output outside the closed category set discarded, confidence tiers, a correction proposes a rule with the right preview, two contradicting corrections make «ask me», the LLM is **not called** for a key a rule already covers, the local-model gate.
- **B4**: merchant normalisation on invented descriptors (processor wrapper, digits, city), amount clustering of one processor into two streams, cadence classes with their tolerances, a 31-day month with a day-of-month anchor, the occurrence counts, confidence tiers, price increase and decrease, late and ended, duplicate service group, trial to paid, renewal at 14 days, recurring income detected but not listed as a subscription; knowledge base resolution order (person > cache > web > unknown), **a definition recognises past and future payments**, narrowing by amount band and account, preview equals applied, alias deletion restores the key, the **privacy test on the recorded lookup request**, a person-to-person transfer is never looked up, a claim without a source is not stored, flag and cap, cache TTL and stale-on-outage, optimisation flags: `annual_cheaper` only with a cited price, no flag without its basis, no alternative without a source.
- **B5**: the formula term by term on invented months (liquidity roles, buffer modes, horizon from recurring income and the 7-day floor, due items inside and outside the horizon, a duplicated amount counted once between `R` and `E`, include-variable on and off, a foreign currency flagged, a reserve account shown not counted), each verdict boundary (0.10·B, 0, shortfall), stale feed message, the steps table equals the numbers of the verdict, read-only (no write call possible: the function has no store write handle), person scoping.
- **B6, B7**: every new contract route validates against the models with the flags on and off; **flag off is byte-identical to today** (snapshot); the screens' states (loading, empty, error, none found are different), the text alternative and data table of every chart, direction never by colour alone (arrow and sign), no amount in a log; the charts exclude linked transfers (a fixture with a link: bars equal the filtered totals), the strings in English and Italian, TalkBack and VoiceOver labels as a checklist (**not verified without a phone**, as §908.3).
- **Cross-cutting**: schema applied twice and rolled back (each slice file); role scoping (one person never sees another's links, rules, profiles); the agent definition test (≤ 100 tool names, instructions ≤ 8,000 characters, the new tool names match the family patterns); idempotency declarations, eval coverage and `undo_log` registry tests extended; a **cards test** (every write op creates a card and executes nothing before approval; stale frozen arguments refused; a card of another owner refused); household privacy; `exclude_transfers` is the only caller-visible filter (a grep-style test fails when a view filters transfers on its own); wrapper and native produce the same plan outputs on the same bank feed (a two-backend parametrised test, as `test_view_routes.py`).
- **Real-data scoring is an operator step, not an implementer's**: a read-only report (`python -m finance_agent.plan.report`) runs the matcher and the detector over the owner's real history and prints **counts and scores only** (no merchant, descriptor or amount in the report): the owner reads it and the thresholds of 943.5 and 943.8 are adjusted from it before any flag is turned on.

### 943.14 Charts (B6 web, B7 apps)

All charts: server-computed data, the same numbers in a table under each (§903), **every chart excludes linked transfers** through the single filter, loading / empty / error states, direction shown by arrow and sign and not only colour, no zero for missing data, no brand logo, strings in English and Italian, a text alternative.

| Chart | Data | Notes |
|---|---|---|
| **Budget vs actual bars with a pace marker** | envelopes of the month | bar = spent, tick = target, vertical marker = share of the month elapsed (so «ahead of pace» is visible), carried-in shown as a lighter segment |
| **Category donut + 6-month trend** | exists (§903) | unchanged, now on the transfer-filtered data |
| **Month waterfall** | `waterfall?month=` | income → fixed → recurring → variable by category group → savings/invested → remaining (or a deficit step) |
| **Calendar heatmap of daily spend** | `daily-spend?month=` | one cell per day, scaled with a legend; tap = that day's movements |
| **Subscriptions** | `subscriptions` | a bills calendar (next due dates), the annual cost ranking as a bar list, price-change markers on a small timeline |
| **Transfers** | `transfers` | the review queue with each pair's two legs side by side, linked list, rules; not a chart but the same screen family |
| **Rollover / sinking fund** | envelopes with `rollover` | stacked: carried-in, this month's target, spent |
| **Affordability result** | `affordability` | a step-by-step bar (liquidity down to «after») with the buffer as a line |
| **Forecast band** (tier 2, later) | recurring + pace | 30-day projected balance with p20-p80 band; **not** in the first release (943.17) |

Web: the existing chart helpers and §903's sparkline, donut and Sankey layout code are extended (no new chart library without a decision); apps: the Kotlin core (§905) gets the models and the pure helpers (pace, rollover, waterfall steps) with the shared golden vectors, the screens (§908) get the new sections; **the apps change as little as the specification needs** (additions only, declared in the PR).

### 943.15 Delivery plan: slices, order, parallelism (implemented behind flags; no production flag flips)

**Rules for every slice.** Everything ships **off** (943.12); nothing is deployed, no flag is flipped, no production data is touched; all fixtures invented; no live call; the Finance prompt is not touched; each slice owns its schema file and lists its tests; **at most three implementers at once and only on file-disjoint slices**. Hot shared files (`view/contract.py`, the `finance_writes`/`finance_agent_tools` ops table, `undo_log`, the registry tests, `eri-finance.json`) are edited by **appending**, rebase before merge, and by the slice that needs them only.

| Slice | Content | Depends on | Owned files (indicative) | Size |
|---|---|---|---|---|
| **B1** transfers | matcher, links, rules memory, undo, `exclude_transfers`, queue, `transfer_*` read + `finance_transfer_write` | nothing | `plan/{transfers,filters,scoring}.py`, `native/schema_plan_b1.sql`, `view/plan_routes.py` (transfers part), `assist/finance_plan_tools.py` (transfer part), vectors file part, tests | L |
| **B2** limits and envelopes | envelopes with rollover, pace, projection, suggestions, `Budget.envelopes`, `finance_plan_write` | nothing hard; **soft on B1** (uses `exclude_transfers`; start with the existing filter and rebase) | `plan/envelopes.py`, `native/schema_plan_b2.sql`, `view/` additions, tools part, tests | M |
| **B3** rules and categorisation | rule engine (grouped), dry-run, LLM suggestions, corrections to rules, `finance_rule_write` (rules/categories part) | nothing | `plan/{rules,categoriser}.py`, `native/schema_plan_b3.sql`, tools part, tests | M |
| **B4** subscriptions and merchant knowledge | normalisation, detector, events, profiles, web lookup, the person's definition rule, optimisation flags, `merchant_define`, `subscription_set` | B3 (alias and rule plumbing) and B1 (the filter); the web lookup part can start earlier | `plan/{subscriptions,merchants,lookup}.py`, `native/schema_plan_b4.sql`, tools part, tests | L |
| **B5** can_i_afford | the formula, the steps table, `native_can_i_afford`, the route | B2 (envelopes) and B4 (recurring due); can start on the interfaces with stubs | `plan/afford.py`, `view/` route, tool description, tests | S |
| **B6** charts, web | the new web sections (Budget limits, Transfers, Subscriptions, heatmap, waterfall, afford card), `daily-spend`, `waterfall` routes | B1, B2 (B4 for subscriptions charts) | `web/…` finance pages, `view/` routes, tests | M |
| **B7** charts, apps | Kotlin models and helpers, Android and iOS screens | B6's contract stable (the golden vectors) | `apps/…/core/finance`, app screens, strings, tests | M |

**Order.** Wave 1, in parallel: **B1 ∥ B3** (and **B2** as a third, file-disjoint, with the soft dependency on `exclude_transfers`). Wave 2: **B4** (needs B1 and B3), with **B2** if not finished. Wave 3: **B5 ∥ B6** (B5 needs B2 and B4, B6 needs B1 and B2). Wave 4: **B7** (needs B6's contract) and the operator's real-data report. **B1, B2, B3 are mutually independent** and can all run at once; B5 can start earlier on stubs; B6 can begin with the B1/B2 charts while B4 finishes. Every slice is one small PR, mergeable alone and dark.

**Acceptance per slice**: the tests of 943.13 for its part; schema twice and rollback; the flag off makes today's behaviour byte-identical; the agent-definition tests pass; the PR amends this section with its «943.15.N status» (built, verified, **not verified**), and updates 943.0 when a «not verified» item gets verified.

**Risks**: false positives of the matcher on round recurring amounts (mitigated by the cap, the tie rule, the opt-in and the one-tap undo); descriptors that hide a person's name in a lookup (mitigated by the never-look-up rule and the test on the recorded request); a rule that is too broad (the preview); two budgets in wrapper mode (the capability line); an LLM that makes up a merchant (sources required, otherwise unknown).

#### 943.15.1 Slice B1: status (2026-12-16, built, all behind flags, nothing deployed)

Built: `plan/transfers.py` (pure matcher: hard pair rule, score, evidence override, one-to-one assignment with the tie rule, fee and FX cases, card/investment/sweep kinds, rule learning, stale links, unallocated card settlements), `plan/filters.py` (`exclude_transfers`, the single filter, wired into `app._load_txs` so every view and legacy tool reads it; the greedy `pair_transfers` is skipped only for a person with the feature on), `plan/store_links.py` (Memory + Postgres, per person), `native/schema_plan_b1.sql` + rollback, ops `transfer_link`, `transfer_unlink`, `transfer_mark_external`, `transfer_rule_set`, `transfer_confirm_queue`, `transfer_auto_set` (and `transfer_reject`, screens only), the `GET transfers` route, `python -m finance_agent.plan.run {match,report}`. Deviations: the link row also keeps `amount_cents`, the two account ids and the two booking days (for the lists, rule learning and stale detection; no description); `plan_setting` is created by the B1 file because every slice needs the person's switch; the golden vectors are one file per slice (`golden_vectors_plan_b<N>.json`). **Not verified**: Postgres paths (never run against a database here), real-data hit rate (the operator's `plan.run report` decides the thresholds), the FX path on real feeds (the feed rows carry no currency yet: the engine supports it, the wiring passes the base currency), the Kotlin/web `commonTest` copies of the vectors (stubs only).

#### 943.15.2 Slice B2: status (built)

`plan/envelopes.py` (limits per month, rollover none|carry|cap, pace, projection, suggested limits, uncategorised pot, idempotent closing), `plan/store_env.py`, `native/schema_plan_b2.sql` + rollback, ops `limit_set`, `limit_archive`, `rollover_set`, `limits_apply_suggested`, `plan_setting_set` (never `enabled`, `transfers_auto`, `lookup_allowed`, `require_cards`: those are the person's own switches), the typed optional `Envelope` and `Budget.envelopes` (filled by `/budget` when the plan is on) and the capability flags in `/status`. **Not verified**: Postgres; the default buffer counts all spending as essential (no category carries an essential flag yet: open question).

#### 943.15.3 Slice B3: status (built)

`plan/rules.py` (grouped all/any tree, regex guard, priority, dry run, order of categorisation), `plan/categoriser.py` (closed set, tiers, learning from corrections, local-model gate; the model callable is injected), `plan/store_rules.py`, `native/schema_plan_b3.sql` + rollback, ops `rule_add`, `rule_update`, `rule_delete`, `category_set`, `category_apply_batch`, `plan/category_overlay.py` (applied in `_load_txs`), `GET rules`. The person's own category is an overlay (`finance.category_override`), not a write to `transaction.category` (wrapper mode has no row to write). **Not done**: nothing calls `categoriser.suggest` yet (needs the local-model wiring and a job), and accepting a suggestion has no op. **Not verified**: Postgres, the model path.

#### 943.15.4 Slice B4: status (built)

`plan/merchants.py`, `plan/subscriptions.py` (detector, events, optimisation flags), `plan/lookup.py` (name-only query, recorded request, never-look-up rules, cache, cap), `plan/store_subs.py`, `native/schema_plan_b4.sql` + rollback, ops `merchant_define`, `merchant_alias_delete`, `subscription_set`, `GET subscriptions`, `POST merchants/lookup`, visible reads `native_subscriptions` and `native_merchant_lookup`. **Not done**: the «new payment to <name>» event (needs persisted seen-state), sharing a joint-account definition with the other holder, the production wiring of `app.state.plan_search` / `plan_summarise` (no search or model is called until they are set). **Not verified**: Postgres, any real search result, the thresholds on real data.

#### 943.15.5 Slice B5: status (built)

`plan/afford.py` (pure, read-only), `plan/read_afford.py`, `GET affordability`, visible read `native_can_i_afford`; the recurring terms come from B4's active items when the subscriptions feature is on. In wrapper mode the bank balances are not in the feed, so the answer says so in `missing` instead of using zero. **Not verified**: wrapper/native equality on a real feed.

#### 943.15.6 Slice B6: status (2026-12-17, web complete, behind the flags, nothing deployed)

**Built.** The server side was already there (`GET daily-spend`, `waterfall`, `envelopes`, `transfers`, `rules`, `subscriptions`, `affordability`, the direct `native/plan/{prepare,write}`): this slice adds ONE additive optional route, `GET daily-spend/day?day=` (the outflows behind one heatmap cell; model `DayMovements`, `schema.json` regenerated, golden vectors `golden_vectors_plan_b6.json`, brain-assist `PATH_RX` and `QUERY_KEYS`, the nginx allowlist and the allowlist tests updated together; 404 with the flags or the person's switch off like its siblings). New in `eri-brain-dashboard`: `js/finance/plan-charts.js` (pure SVG/HTML: budget-vs-actual bar with tick and pace marker, calendar heatmap as a grid of buttons with a five-level legend, running-total step chart used for the month waterfall and the affordability steps with the buffer as a line, price-change timeline), `js/finance/plan-screens.js` (the sections), the contract's new read paths and the two POST paths, `page.js` (loading per section, writes), `css/finance.css`, the English and Italian strings, and the nginx allowlist (six GETs added to the Finance read block; a POST-only block for `finance/view/plan/(prepare|write)`, 8 kB body). Five new Budget views, each shown **only** when the server declares its capability: **Limits** (`envelopes`: bars with pace marker, carried-in segment, left/over with arrows, projected month-end, suggested limits with one-tap set), **Month** (`daily_spend`: heatmap, tap a day for its total and count, and the waterfall), **Transfers** (`transfer_links`: review queue with both legs side by side, link / «not the same money», linked list with undo, rules with delete, unmatched card settlements), **Subscriptions** (`subscriptions`: bills calendar, annual cost ranking, price-change timelines, events, «maybe» items), **Can I afford it?** (`affordability`: amount and date, verdict with a mark, steps chart, notices). Every chart has its numbers in a table underneath (`.fx-sr`), a text alternative, loading / empty / error states **per section** (one failing read leaves the others on screen), direction as arrow plus sign, no logo, no new library. The screens' writes use `plan/prepare` (freezes a revision) then `plan/write` with `rev`: a refusal says why (403 cards required, 409 data changed). Linked transfers are excluded by the server's single filter; each section says so. **Flag off is byte-identical**: a snapshot test holds the hashes of the four Budget views and the shell, taken before the change, in both languages, with no capability, with `{}` and with every capability false.

**Tests run (green):** `node --test eri-brain-dashboard/tests/*.test.mjs` (2,100+ tests incl. `finance-plan`, `finance-plan-page`, the extended i18n and allowlist tests), `scripts/i18n-generate.mjs --check`, `i18n-check`, `i18n-lint`, `ui-lint`.

**Not verified.** Any real browser rendering (layout, the heatmap grid at phone width, contrast in the light theme, dark theme of the new colours): only markup was tested; screen reader (VoiceOver, TalkBack, NVDA) behaviour is a checklist, not run; the nginx blocks were not loaded into a running nginx (`nginx -t`) and no request went through them; the direct writes were tested against a fake client, not the finance service and not Postgres; the affordability form on a wrapper-mode feed (no bank balances: the answer says `unknown`); numbers on real data. **Added in the second pass (web now complete):** a target typed by hand on every limit (`limit_set` through prepare + write); the auto-link switch on Transfers (the person's own `PUT plan/setting {transfers_auto}`, nginx allows PUT only there); the rollover / sinking-fund stacked picture as its own card (carried-in, limit, spent; a negative carried-in is hatched); the movements behind a heatmap cell (`daily-spend/day`, its own loading/error state, capped at 100 with the true count). **Not built:** B7 (Kotlin models and the Android and iOS screens); the category donut is unchanged client code (it reads the server's already transfer-filtered data). Also not verified for the new parts: the PUT through a running nginx, and the day list on a real feed (the pytest uses invented rows).

#### 943.15.7 Agent surface: status

Three brain-assist tools `finance_transfer_write`, `finance_plan_write`, `finance_rule_write` (`assist/finance_plan_tools.py`): the finance service validates and freezes a revision (`native/plan/prepare`), a `finance_write` card is shown, the executor sends the frozen arguments and the service refuses stale ones (409). Registered in the idempotency declarations, the eval-coverage exceptions, `undo_log.NO_EFFECT` (the card, not the tool, has the effect, as for the other finance writes: the domain's own undo reverses it) and the sensitive-tool pattern. The five visible reads (`native_transfers_review`, `native_budget_status`, `native_can_i_afford`, `native_subscriptions`, `native_merchant_lookup`) are always registered but LISTED in the finance OpenAPI document only while `FINANCE_PLAN_ENABLED` is on (a route class whose `include_in_schema` reads the flag), so with the plan off the tool surface is byte-identical; with it on the host's `MCP_MAX_TOOLS` must be 106. The agent definition lists the families already, so its `tools` array and prompt are unchanged. The `finance_*` write tools are registered always but refuse (card never created) while the plan is off for the person.

### 943.16 Owner decisions (2026-12-15: the owner accepted ALL four recommended defaults below)

1. **Auto-link at ≥0.90**: on by default, or only after the person's one-time opt-in. **Recommended: opt-in** (first queue shows the offer; everything is a suggestion until then), with the weekly digest and one-tap undo after.
2. **Screens' direct edits**: direct writes of own data with the audit and undo (as §920), or a phone card for every write including from the screens. **Recommended: direct from the screens, cards for the agent** (§936.4); a setting can require cards everywhere.
3. **Safety buffer and liquidity**: default `B` = one month of essential spend or a fixed amount; and whether `reserve` (savings) accounts count as liquidity. **Recommended: one month of essential spend, savings shown but not counted, each switchable.**
4. **Web lookup and sharing**: web lookup of a merchant **name** on by default on the owner's own server (the only data leaving) or per person opt-in; and whether a merchant definition on a **joint** account is shared with the partner. **Recommended: lookup per person opt-in, off by default; definitions on a joint account shared with the account's holders, personal-account definitions private.**

### 943.17 Not done, on purpose

Cancelling, pausing, downgrading or contacting any merchant, filling a cancellation form, or any automatic action at a bank or merchant (the person does it); moving money, standing orders, paying a bill; financial, tax or legal advice (the affordability answer is arithmetic with its basis); any write to Wealthfolio or any change to its budget and rules; zero-based «to be assigned» and a per-card payment category (a later opt-in layer); split transactions and tags (a later slice); a forecast band and 30/90-day projection (tier 2, builds on 943.8 and 943.9); goals and sinking funds beyond the envelope cap (the model's `goal` stays as §904); mine / yours / ours and settle-up beyond §917 and §920; receipt or e-mail matching to transactions; anomaly detection beyond the existing `anomalies`; scenario what-ifs; a cancellation helper; a hosted merchant database or a list of merchants, banks or descriptors in the repository; affiliate or commission-ranked alternatives; sending any amount, account or person to a web service or a non-local model; reading usage data to claim a subscription is unused; deleting or editing any bank transaction; a change to `finance-read-v1` other than optional fields, optional routes and capability flags; an automatic flag flip or deploy.
