# ERI Finance, the books: accounts, securities and the purchase-to-outflow link

The books are the person's own **settings and workflows** over the plan layer and the native portfolio. Design: `docs/dev/eri-finance-settings.md`.
Everything is off by default and acts only for the caller; nothing is rewritten (every row is an overlay, archived rather than deleted).

## Switch it on

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_BOOKS_ENABLED` | the books are available. They need `FINANCE_NATIVE_ENABLED` and `FINANCE_VIEW_ENABLED`; securities and the purchase link also need `FINANCE_PORTFOLIO_ENABLED` (a person whose portfolio is the wrapper's gets a `409` saying so, and the account settings still work) |
| `BOOKS_TEST_PG_DSN` | tests only: a throw-away Postgres for `tests/test_books_*_live_pg.py` (never a real database; skipped when unset) |

No per-person switch: these are the person's own settings. With the flag off every `books/*` route answers `404` and the OpenAPI document is unchanged.

## What the screens call (all `GET`/`POST` under `/v1/finance/view/books/...` in brain-assist, forwarded as the caller)

`GET accounts`, `GET securities`, `GET security-links`; `POST prepare` and `POST write` with `{operation, args}` (always `via: screen`; the proxy refuses an
operation it does not know by name). `prepare` returns the current `rev` and a preview and writes nothing; `write` with that `rev` is refused with `409` when the
data moved, and replaying the same call changes nothing.

- brain-assist's `books/write` route needs `FINANCE_WRITES_ENABLED` (like every screen write); `books/prepare` and the reads do not.
- A person with `require_cards` in their plan settings is refused on `books/write` (403): their changes go by phone approval.
- The cost basis follows the corrected fee at the next recompute of the account, not at the moment of the write.
- The outflow stops counting as spending only while the plan's transfers feature is on for the person (`FINANCE_PLAN_TRANSFERS` and their switch); otherwise the link is kept and applies when it is turned on, and the preview says so.

## Schema and rollback

`schema_books_a.sql` (version 970) is applied by the books store at first use, after the base and plan-B1 files (it needs the account flags). It only adds
`finance.security_link`. Rollback: `schema_books_a_rollback.sql`. **Undo the links from the app first**: each confirmed link also has a one-sided transfer link
that keeps the outflow out of spending, and the purchase's fee was corrected to close the gap; unlinking restores both.

## The purchase-to-outflow link in one paragraph

A BUY in the broker account is linked, by the person and never automatically, to the outflow of another own account that paid it (same currency, the outflow
covers the cost and exceeds it by at most max(5.00, 2%)). The outflow then counts as invested, not spent, and the purchase's fee is corrected (a new activity row,
the old one stays) so that the cost basis equals what was paid; lots are derived and are never written. Undo restores the fee and the spending. A crash in the middle
is completed by running the same op again.

## Operating notes

- A joint account is declared by the operator in the scope file (SPEC 917). The books never create or edit one.
- Audit lines are `books:<operation>` and carry no name, amount or label.
- Run the real-Postgres test against a scratch container, then remove it: `BOOKS_TEST_PG_DSN=postgresql://owner:pw@127.0.0.1:PORT/db python -m pytest tests/test_books_a_live_pg.py`
  (the role must not be a superuser).
