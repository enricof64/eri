# ERI Finance: the Connections section

Where the person sees how each bank feed is doing and acts on it. It lives at the top of the Data tab of the web page
(`eri-brain-dashboard/js/finance/connections.js`, flow in `data-tab.js`), so the bank's return page and `link/complete` are the existing ones.

## What it shows (per connection, then per account)

Provider, bank, last successful sync, next planned sync, the last error in words, a pause by the call guard (a 429 block, a policy), calls
used today against the allowance (and how many remain), the consent end (a warning within 14 days, a clear «expired» state), and a stale flag
when a feed has had no fresh data for more than `FINANCE_PLAN_STALE_DAYS` days. Accounts show only the masked tail already stored.
The server sends codes (error class, pause, reason a sync cannot run); the words are the i18n catalog's (IT + EN), with the server's English
sentence as the fallback for a code the page does not know.

## Routes (all hidden from the agent's OpenAPI document; off with `FINANCE_VIEW_ENABLED`, writes also with `FINANCE_WRITES_ENABLED`)

| Route | What |
|---|---|
| finance-agent `GET /app/view/v1/native/connections` | read only; opaque `ref` per connection, never the provider session id |
| finance-agent `POST /app/view/v1/native/connections/remove {ref}` | stops a feed; the accounts and movements stay (they become statement-fed) |
| brain-assist `GET /v1/finance/view/native/connections` | forwards the read |
| brain-assist `POST /v1/finance/view/sync {account?}` | runs the call guard's dry run first: with no call left it answers `409 finance.sync_deferred` with the reason and the next allowed time and makes NO card; otherwise a card says how many requests it will use (op `sync_connection`) |
| brain-assist `POST /v1/finance/view/connections/remove {ref}` | a card (op `remove_connection`) |

Renewing a consent is not a new route: the page calls `link/start` again with the connection's own `provider`, `institution_id` and the country
(the part before `:` of the id), and finishes with `link/complete` after the bank returns to `FINANCE_LINK_REDIRECT_URL`. Every write is a card.

## Known limits

- A renewal is a new link: the accounts it shares appear as new accounts and the old ones keep their history (account bridging is not done, SPEC 933).
- No provider here can revoke a consent: removing a connection only stops ERI; the consent ends at the bank on its own date.
- «Disable» (a reversible pause) is not offered; the policy type has no such flag. Removing is.
- A connection whose bank id has no country prefix cannot be renewed from the page; the page says to link it again from «Link a bank».
