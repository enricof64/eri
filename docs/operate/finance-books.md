# ERI Finance, the books: accounts, securities and the purchase-to-outflow link

The books are the person's own **settings and workflows** over the plan layer and the native portfolio. Design: `docs/dev/eri-finance-settings.md`.
Everything is off by default and acts only for the caller; nothing is rewritten (every row is an overlay, archived rather than deleted).

## Switch it on

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_BOOKS_ENABLED` | the books are available. They need `FINANCE_NATIVE_ENABLED` and `FINANCE_VIEW_ENABLED`; securities and the purchase link also need `FINANCE_PORTFOLIO_ENABLED` (a person whose portfolio is the wrapper's gets a `409` saying so, and the account settings still work) |
| `FINANCE_MATCH_URL` | slice B: the Rust match engine (`eri-finance-match`) over a local address (empty = the Python reference; a non-local URL is ignored, the movements never leave the host). If it is set and unreachable or malformed, the run falls back to Python and the answer says so |
| `FINANCE_BOOKS_LLM_URL`, `FINANCE_BOOKS_LLM_MODEL`, `FINANCE_BOOKS_LLM_KEY_FILE`, `FINANCE_BOOKS_LLM_LOCAL` | slice B: the model that may SUGGEST a category (OpenAI-compatible, strict JSON). Off unless the URL and the model are set AND `FINANCE_BOOKS_LLM_LOCAL=1` declares the URL to be the local gateway. The finance service must be on a network that reaches it (`eri-ai`): an operator step in the compose file, not done by this change |
| `FINANCE_BOOKS_ATTRIBUTION` | slice C: every reading of the person's own spending counts THEIR part of the joint accounts they hold (see the slice C section). Off: every figure is exactly what it is today |
| `BOOKS_TEST_PG_DSN` | tests only: a throw-away Postgres for `tests/test_books_*_live_pg.py` (never a real database; skipped when unset) |

No per-person switch: these are the person's own settings. With the flag off every `books/*` route answers `404` and the OpenAPI document is unchanged.

## What the screens call (all `GET`/`POST` under `/v1/finance/view/books/...` in brain-assist, forwarded as the caller)

`GET accounts`, `GET securities`, `GET security-links` (allocations, per-outflow remainders, ranked proposals); `POST prepare` and `POST write` with `{operation, args}` (always `via: screen`; the proxy refuses an
operation it does not know by name). `prepare` returns the current `rev` and a preview and writes nothing; `write` with that `rev` is refused with `409` when the
data moved, and replaying the same call changes nothing.

- brain-assist's `books/write` route needs `FINANCE_WRITES_ENABLED` (like every screen write); `books/prepare` and the reads do not.
- A person with `require_cards` in their plan settings is refused on `books/write` (403): their changes go by phone approval.
- The cost basis follows the corrected fee at the next recompute of the account, not at the moment of the write.
- The outflow stops counting as spending only while the plan's transfers feature is on for the person (`FINANCE_PLAN_TRANSFERS` and their switch); otherwise the link is kept and applies when it is turned on, and the preview says so.

## Slice B: categories and classification

- `GET books/categories` (the tree, names used by rules shown as implicit roots), `GET books/classification` (last run, the engine in use, whether a local model is configured, the review queue).
- Ops: `category_create` (also brings an archived one back), `category_move`, `category_archive` (three levels at most, no rename: archive and create), `classify_run {days, use_model}`, `suggestion_accept`, `suggestion_reject`.
- `classify_run`, `suggestion_accept` and `suggestion_reject` need the plan's categorisation on for the person (`FINANCE_PLAN_ENABLED`, `FINANCE_PLAN_RULES` and their switch), else `409`; the model also needs `FINANCE_PLAN_LLM`. A run asks the model once, for at most 20 merchants, and says how many are left.
- A run **changes no category**. It records which rule decided which movement, queues the suggestions of rules marked «ask» and, with `use_model`, of the local model; the person accepts (`suggestion_accept` is the plan's own `category_set`) or dismisses. A decided suggestion is never reopened.
- The model sees merchant keys, a direction, an amount band and the closed category list: no description, no exact amount, no account, no date. Its answer is validated field by field; anything outside the contract is discarded and the 0.6 confidence threshold of SPEC 943.6.3 applies.
- Learning from the person's own categories (suggest, optionally apply, undo; off by default): `docs/operate/finance-learn.md`.
- Schema `schema_books_b.sql` (971), rollback `schema_books_b_rollback.sql` (drops the tree and the audit of runs only).
- The JSON of the Rust engine is a draft in `books/engine.py`, to be aligned with `docs/dev/eri-finance-match.md` when it is published; `tests/test_books_b_engine_parity.py` runs when `FINANCE_MATCH_URL` is set.

## Slice C: attribution of joint-account spending

- Joint accounts are declared by the operator (scope file, SPEC 917). **Two Brain holders: an AGREED split** (`attribution_propose`, the other holder `attribution_respond`s; either may `attribution_revoke`; a change is a new proposal and the old value holds until accepted; both see the agreed percentage). **A holder not on this server: a PRIVATE percentage** (`attribution_set` / `attribution_reset`), seen by its author only, no consent flow. Default: an equal share.
- `GET books/attribution`: the caller's own joint accounts, their agreements (proposed, accepted, history), their private rows, the value in force today. Never another person's private choice; a stranger gets nothing.
- `percent` is a string from 0 to 100 with at most two decimals (basis points). A change cannot reach back before the first day of the current month nor more than a year ahead; nothing is deleted.
- It is a **reading**: it changes what the person sees, never what the two owe each other (SPEC 920).
- `FINANCE_BOOKS_ATTRIBUTION` turns it on everywhere the person reads their own spending (cash flow, categories, Sankey, budget totals and categories, envelopes, daily spend, waterfall, affordability including the joint cash, and the agent's monthly flows, categories, top merchants, anomalies and emergency fund). **Turning it on changes the numbers of everybody who holds a joint account**, because the default applies. Off: byte-identical to today. The movements of one account keep their real amounts.
- Schema `schema_books_c.sql` (972), rollback `schema_books_c_rollback.sql`. The stores serialise changes of one key with advisory locks.

## Schema and rollback

`schema_books_a.sql` (version 970) is applied by the books store at first use, after the base and plan-B1 files (it needs the account flags). It only adds
`finance.security_allocation`. Rollback: `schema_books_a_rollback.sql`. **Undo the allocations from the app first**: each one corrected the fee of its purchase and unlinking restores it; without them the outflows count as spending again.

## Allocating an outflow to purchases

The person allocates an **amount** of a bank outflow of one own account to a BUY of the broker account (same currency): one outflow can fund several purchases, one purchase can be funded by several outflows, the allocations of an outflow never exceed it and those of a purchase never exceed its cost plus max(5.00, 2%). The allocated part counts as invested, the rest stays spending and stays visible; once a purchase is fully funded its fee is corrected (a new activity row, the old one stays) so the cost basis equals what was paid; lots are derived and never written. **Only the person confirms**: `prepare` returns a sheet (exact effect, checks) and `write` needs its revision plus the warning codes acknowledged; the agent is refused. Undo restores both sides. A crash in the middle is completed by running the same op again. Candidate outflows are proposed, ranked, never applied.

## Matching a sale to purchase lots

A sale relieves purchase lots by the account's cost-basis method (FIFO unless the account says otherwise). The person may **name the lot** a number of the sale's units come from, a part of the sale or all of it (`sale_match`); the method relieves the rest. A match is an **input of the recompute**, not a derived row: it is kept in `finance.sale_lot_match` (`schema_portfolio_match.sql`, version 973, applied with the portfolio schema; rollback `schema_portfolio_match_rollback.sql`, which only drops that table: the next recompute then relieves every sale by the method again, and the activities are untouched). The matched units of a sale never exceed the sale, those on a lot never exceed what it opened with. **Only the person confirms**: `prepare` returns a sheet that replays the account with and without the match and shows both realised gains; `write` needs its revision plus the warning codes acknowledged; the agent is refused. Undo (`sale_unmatch`) plus recompute restores the default exactly. A match the replay cannot apply (a lot not open that day, an account on the average method) is refused at the sheet, or, if the data changed later, reported as the engine issue `finance.portfolio_match_unusable` and the sale falls back to the method. The Wealthfolio parity check ignores matches. Realised gain is the engine's `proceeds - cost relieved` and follows no tax rule. Read: `GET sale-matches`. No flag of its own: it lives behind `FINANCE_BOOKS_ENABLED` and the native portfolio.

## Operating notes

- A joint account is declared by the operator in the scope file (SPEC 917). The books never create or edit one.
- Everything about allocations and sale matches needs the native portfolio; in wrapper mode the securities and sale routes answer 409.
- Audit lines are `books:<operation>` and carry no name, amount or label.
- Run the real-Postgres test against a scratch container, then remove it: `BOOKS_TEST_PG_DSN=postgresql://owner:pw@127.0.0.1:PORT/db python -m pytest tests/test_books_a_live_pg.py tests/test_books_sales_live_pg.py` (the owner is a non-superuser role)
  (the role must not be a superuser).
