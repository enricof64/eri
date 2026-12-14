## 933. ERI Finance: a bank provider per connection, the link flow with `provider`, the Powens callback, the adoption route (2026-12-14, branch `feat/finance-provider-per-connection`)

Slice B of the native-migration program. Server only, **off by default** (the same switches as §919: `FINANCE_VIEW_ENABLED`, the native store, `FINANCE_WRITES_ENABLED`);
nothing deployed, no bank or provider was called while writing it.

### 933.1 Behaviour

- **Enable Banking and Powens side by side.** `Connection.provider` always said which adapter reads a connection and the sync job already builds it from there
  (`sync_all(..., provider_for(conn.provider))`). What was global was only the link flow (`FINANCE_BANK_PROVIDER`). Now every link picks its provider and each
  connection keeps it; one person can hold an Enable Banking and a Powens connection at once. To change the provider of a bank, link it again with the other one
  (one provider per account in the pilot: two providers on the same account duplicate movements until the reconcile mode of the raw ledger exists).
- **Resolution of the provider for a link:** the `provider` of the request, else `FINANCE_BANK_PROVIDER`, else the only provider that is configured; none of them = 404
  that says to send one. An unknown or unconfigured id = 404 `the bank provider 'x' is unknown or not configured on this server` (never names a credential); a malformed id = 422.
  `link/complete` ignores the default entirely: it uses the provider the **pending request was started with**, and refuses a provider that is not that one.
- **finance-agent `/app/view/v1/native/*`** (hidden from OpenAPI, person identity from the signed header, as §919):
  `GET providers` -> `{providers: [{id, configured, default, caps}]}` (no secret, path or URL); `GET institutions?country=&provider=`; `POST link/start
  {institution_id, country, provider?}` -> `{url, state, provider, valid_until}`; `POST link/complete {state?, code?, connection_id?}` (at least `code` or
  `connection_id`) -> `{institution, provider, consent_expires_at, accounts[]}`; `POST connections/{session_id}/adopt {institution_id?, provider?="enable_banking"}` -> same shape.
- **brain-assist `/v1/finance/view/*`** (card first, §919.1): `link/start` takes `provider` (kept in the frozen payload only when given), `link/complete` takes the three
  optional fields (`connection_id` is blanked with `code` and `state` once settled), and the new `POST connections/{session_id}/adopt` makes a `finance_write` card of op `adopt_session`.

### 933.2 The Powens callback

Powens documents `?connection_id=<id>` on the success redirect and does not promise that `state` is echoed. So the link no longer depends on it:

- `PowensProvider.start_consent` creates the Powens user at start (`/auth/init`), takes a temporary code of that user (`/auth/token/code`), keeps the user token in the token vault and
  **binds the link request (our `state`) to that user in the vault** (`link:<state>` -> user id, not a secret). The webview opens with that code; the address carries no token or secret.
- `complete_callback(code, connection_id, state, person)`: with the bound user, `connection_id` (when given) must be one of that user's connections, else refused and the request stays open;
  the binding is spent only once the link worked. With no binding but a `code` (an anonymous user) the code is exchanged as before. Nothing usable = a clear error.
- The service resolves **our** pending request from `state`, or, when the bank sent none, from the person's **only** waiting request; with two or more waiting a state-less callback is refused
  (never somebody else's, never a guess). The web «Data» page reads `code`, `state`, `connection_id`, whatever subset is there, and posts it as it came.
- Fixtures in the tests pin: `connection_id` alone, `connection_id` + `state`, `code` + `state` (+ connection), a state-less callback with one and with two waiting links, a connection the user
  does not have, a replay, a callback of another person.

### 933.3 Adoption: the seam

The operation is slice F's (SPEC §932, `native/adopt.py`). This slice owns only the route and one seam, `service.adopt_session(store, provider, person, session_id, institution_id, adopter=None)`, which calls
`native.adopt.adopt_session(store, provider, person, session_id, institution_id) -> (Connection, [StoredAccount])` and answers **501 `session adoption is not available in this build`** while that module is not
there; the operation persists the connection and accounts itself. A `ProviderError` from it (a session of another application, expired) is a 422 with its message. `app.state.session_adopter` replaces it in tests.

### 933.4 Tests and what is verified

`finance-agent tests/test_native_provider_per_connection.py` (17, run on both identity modes: 33 cases) and the Powens adapter tests (+5, the start test rewritten); `brain-assist tests/test_finance_writes.py` (+4);
`mem0-dashboard tests/finance-data.test.mjs` (+1, the return parser). Fake transports and invented data only.
**Not verified**: any live call: Powens has never run against the real service (the `/auth/init` and `/auth/token/code` shapes follow its public reference; the first real link is the first real test, and the
`connection_id` / `state` behaviour of its redirect is still the documented-only one), Enable Banking is unchanged. Not done: per-connection policy overrides (the budget guard's, slice F, owns the policy type),
a provider picker on the web page (the default applies there), re-link with `account_ref` bridging.
