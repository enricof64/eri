## 910. Finance: the Powens bank-feed adapter (2026-12-13, branch `fin-powens`)

Second implementation of the neutral `BankFeedProvider` of §904 (the first is Enable Banking). Server only, **off unless the operator selects the
provider**, nothing deployed. The store, the sync job and the screens do not change: they only see the neutral records.

### 910.1 Contract

- `finance_agent/native/powens.py`, registered as `powens`. Calls (domain API `/2.0` of the operator's own Powens application): `GET /connectors` (the
  institutions; the logo is the URL Powens gives, never shipped), the **Webview** address for the consent (built locally, no call), `POST
  /auth/token/access` (the temporary `code` becomes a user token), `GET /users/me/connections[/{id}[/accounts]]`, `GET /users/me/accounts/{id}`,
  `GET /users/me/accounts/{id}/transactions` (follows the `_links.next` page link, refuses a link that leaves Powens' own domain, accepts one that repeats the `/2.0` prefix; the connection state is checked before any rows are read).
- **One Powens user per link.** The user token is a secret: it lives in a **token vault file on the host** (`FINANCE_POWENS_TOKEN_FILE`, JSON, mode
  0600, atomic write), never in the `finance` schema, a log or a response. The connection id is `<user>:<connection>`; a connection whose user is
  missing from the vault is an expired consent («link the bank again»).
- **Consent end.** The bank decides it, so `start_consent` returns no end date; it is read from the connection when present. A connection in a state
  that needs the person (`SCARequired`, `webauthRequired`, `wrongpass`, `actionNeeded`, …) or past its expiry raises `ConsentExpired`, which the sync
  job already turns into the «link the bank again» card; a 401/403 on a data call does the same, on the token call it is a plain provider error.
- Only booked movements (not `coming`, not `deleted`); the sign is Powens' own; only the last four characters of an account number are kept; the
  account's currency is read once per window.
- Configuration (host files): `FINANCE_POWENS_DOMAIN`, `FINANCE_POWENS_CLIENT_ID(_FILE)`, `FINANCE_POWENS_CLIENT_SECRET(_FILE)`,
  `FINANCE_POWENS_TOKEN_FILE`; `FINANCE_POWENS_BASE_URL` overrides the host for a proxy or a test.

### 910.2 Tests and what is verified

`tests/test_native_powens.py` (fake transport, invented data): institutions and the webview address, the code exchange and the vault, no secret in any
object or message, balances, pagination with pending/deleted skipped, the off-domain link refused, every consent-lost case, the vault mode and
atomicity, the registry. **Not verified**: the live Powens API (no sandbox account yet): the field names follow the public reference and the first real
call is the first link. **Not done**: the HTTP endpoints that start a link (SPEC §904).
