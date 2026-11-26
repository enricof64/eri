## 640. TRIP per person: a connector with the person's token, sent under the header the server expects (2026-11-26, branch `feat/trip-per-person-connector`)

### 640.1 Problem

TRIP (trip planner, `trip:8000`, OpenAPI) has its own users and reads the caller from `X-API-Token`. It was wired as one
tool-server row per person, each with that person's token in the row's stored auth header. A manual workaround: the row
owner decides who may use it, and nothing in Second Brain knows whose token it is. The per-person machinery of §30.6/§32
(connector in the registry, token injected by brain-assist) only sent `X-Connector-Token`, a name TRIP ignores.

### 640.2 Decision

1. **Connector `trip`** (`packages/brain_core/connectors/trip.py`, per-user, credential-only): `url` (optional, only
   informative: the server uses the address the operator chose) and `token` (secret, required). It appears by itself in
   *Impostazioni → Moduli collegati* of every person. **No environment fallback** (not even for the primary user): a
   token is never lent to somebody else.
2. **Mapped header** in the operator's list: `MCP_USER_CONNECTORS=trip=http://trip:8000;header=X-API-Token`. The entry
   grows an option list after `;`; today only `header=<Name>`. For a server under such an entry every call carries
   `X-Brain-User` and `<Name>: <the caller's token>` and NOT `X-Connector-Token` or `X-Connector-Url` (the secret travels
   under one name, the one the server reads). The name is reserved for that server (the model cannot set it; it
   overrides a stored header of the same name, compared case-insensitively). An unknown or repeated option, a malformed
   name, a protocol header (`Host`, `Cookie`...), brain-assist's own names or a `+` bundle make the **whole entry
   ignored**, never half-applied. Entries without options behave exactly as before (Mealie, media bundles, finance and
   health via the broker are untouched).
3. **One shared registry row, one token per person**: a single `trip` tool server (owner `family`, OpenAPI,
   `http://trip:8000`) with **no** stored auth header. Whoever has not linked TRIP gets "Trip is not connected for this
   user… Moduli collegati" and the server is not called; the stored header is empty, so there is nothing to fall back to.

### 640.3 Tests

`packages/brain_core/connectors/test_registry.py` (connector shape, no fallback), `brain-assist/tests/test_openapi_userconn.py`
(parsing and rejections, two people with their own token, no token for a third, stored same-name header loses, model
cannot forge the header, registry down = no call).

### 640.4 Operator steps

1. brain-assist env: `MCP_USER_CONNECTORS=…,trip=http://trip:8000;header=X-API-Token` (the URL exactly as the row is saved).
2. Each person: *Moduli collegati → TRIP*, paste their own TRIP API token.
3. Replace the per-person rows (`trip`, `trip-chiara`) with ONE row: type OpenAPI, URL `http://trip:8000`, slug `trip`,
   owner `family`, **empty** auth. Delete the two old rows afterwards. Order matters: link the tokens first, or the
   people lose TRIP in between.
