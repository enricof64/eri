# brain_core.auth: unified authorisation

One resolver in place of the four mechanisms that had grown separately
(`actor()` in `eri-brain-api/server.py`, `shared/rest_auth.py`, `shared/brain_auth.py`
and the checks scattered endpoint by endpoint).

| file | content | imports FastAPI |
|---|---|---|
| `actor.py` | `Actor`, `ActorResolver`, `AuthConfig`, `Registry` | no (optional) |
| `deps.py` | ready-to-use `Depends(...)` dependencies | yes |
| `headers.py` | header names + `strip_forwarded()` | no |
| `tokens.py` | the MCP token verdict (row + registry snapshot → verdict), shared by eri-brain-api and eri-rag-api ([docs/dev/token-verdict.md](../../../docs/dev/token-verdict.md)) | no |
| `test_auth.py` | unit tests, no network/DB/containers | no (targeted skip) |

`actor.py` and `headers.py` do not import FastAPI: the same logic runs in the
MCP servers and in any script. `HTTPException` is taken from FastAPI if
present, otherwise from Starlette: they are the same hierarchy and FastAPI handles
both with the same handler.

---

## The model

An `Actor` is **who calls, how they proved it, and what they can act on**:

```python
Actor(user_id="bob", is_admin=False, via="oidc",
      email="bob@…", scopes=["bob", "family", "assistant"])
```

`scopes` arrives already expanded: the user, the shared groups they belong to
(`family`) and the agents that share a group with them; an agent's membership in
a group *is* the administrator's grant to that group's members.

### Two different questions, kept apart

| check | concerns | example |
|---|---|---|
| `ensure_self_or_admin(uid)` | personal **configuration** | connections, services, MCP tokens |
| `ensure_scope(uid)` | **data** | memories, documents, journal |
| `ensure_admin()` | registry and global configuration | creating users, shared connectors |

Bob *reads* the data of `family` (`ensure_scope("family")` passes) but does not
manage its connections (`ensure_self_or_admin("family")` denies). Confusing the
two is the easiest way to hand a group member control of the
group.

The administrator passes anyone's `ensure_scope`. This is not an oversight: whoever can
rewrite the registry could grant themselves every scope in a single call anyway, and pretending
otherwise would only give a false sense of isolation.

### Order of precedence

```
OIDC identity  >  admin token  >  MCP token  >  service token
```

**The identity wins over the admin token, and that is the central point of the
module.** Behind an authenticating proxy the service/admin token is
injected on *every* request, identical for everyone: if it won, any
connected user would appear as an administrator, the exact opposite of what
OIDC login is meant to establish. The identity is the most specific information
and therefore decides.

The MCP token precedes the service token only because it is more restrictive (it carries
a scope), so the choice cannot widen privileges. The two prefixes are
distinct anyway (`sbmcp_` versus the value of `BRAIN_REST_TOKEN`).

### The four credentials

1. **OIDC identity**: `X-Forwarded-Email` set by oauth2-proxy. Read
   **only** if `BRAIN_TRUST_IDENTITY_HEADER=1`, because it is credible only
   when nobody can send it directly: on an open LAN anyone would
   write it. `is_admin` comes from the registry (`brain_users.is_admin`), not
   from the header. A deactivated user is denied: deactivation is the only
   revocation we have on the identity, since the session is issued by the proxy.
   An authenticated email that is not in the registry → **403**, never a silent fallback
   to the admin token (that would be a promotion disguised as a fallback).
2. **Admin token**: `X-Admin-Token` == `BRAIN_ADMIN_TOKEN`, constant-time
   comparison. If the variable is not configured the mechanism is simply
   off (no 503: the other three must be able to work on their own).
3. **MCP token**: `Authorization: Bearer sbmcp_…`, verified by an injected
   callable (in eri-brain-api the local function, elsewhere `POST
   /v1/mcp-tokens/verify`). `is_admin` stays **False** even with scope `all`:
   it is a credential handed to an external client, it sees data but does not
   reconfigure the registry. Verification failure → 503, never a pass.
4. **Service token**: `Authorization: Bearer <BRAIN_REST_TOKEN>`, calls
   between containers. Scope `all` on data, `is_admin` **False**: that token is held by
   ingest, mcp and dashboard; if it gave administrative privileges,
   compromising any container would be enough to rewrite the users.

No credential → **403**. `BRAIN_ALLOW_ANONYMOUS=1` restores the old
single-user behaviour (actor = primary user, without privileges), but the
default is fail-closed.

### `strip_forwarded()`

`X-Forwarded-Email` counts as an identity only if **nobody** can write it themselves. A
proxy must therefore *overwrite* those headers, never propagate them: if it lets them
through, the first client that sends `X-Forwarded-Email: alice@…` becomes
Alice. This is the pattern of advisory **GHSA-7x63-xv5r-3p2x** on oauth2-proxy
(header smuggling), where identity headers already present in the incoming request
reached the upstream without being cleaned.

It is used in two places: in a home-made gateway, *before* adding the authentic
headers; and in an internal client that relays a request to another
service, so as not to carry an identity collected from outside.

```python
from brain_core.auth import strip_forwarded
upstream_headers = {**strip_forwarded(request.headers),
                    "x-forwarded-email": verified_email}
```

---

## Installation in the service

The module **does not import `server.py`**: the user registry arrives as a callable,
so it is testable and reusable by the other services.

```python
from brain_core.auth import deps

# registry() is already eri-brain-api's 60s-cached function: it returns
# {"users": {...}, "groups": {...}, "primary": "alice"}
deps.configure(registry_reader=registry,
               mcp_verifier=verify_mcp_token_local)   # optional
```

A service that reads the registry over HTTP simply passes another
callable with the same return shape.

---

## Migrating an endpoint

### Before

```python
@app.get("/v1/users/{user_id}/services")
def list_user_services(user_id: str,
                       x_admin_token: str = Header(""),
                       x_forwarded_email: str = Header("")):
    act = actor(x_admin_token, x_forwarded_email)
    uid = norm_user(user_id)
    require_self_or_admin(act, uid)
    ...
    return {"user_id": uid, "services": out, "actor": act}
```

Three headers repeated in every signature, three calls to remember in the right
order, and `rest_auth.allowed_user()` hidden inside `norm_user`, i.e. the
token's scope checked in a different place from everything else.

### After

```python
@app.get("/v1/users/{user_id}/services")
def list_user_services(user_id: str,
                       act: Actor = Depends(deps.self_or_admin())):
    uid = user_id.strip().lower()
    ...
    return {"user_id": uid, "services": out, "actor": act.as_dict()}
```

`act.as_dict()` returns exactly the shape of the old dictionary
(`user_id`, `is_admin`, `via`, `email` + `scopes`), so the dashboard does not
change.

### The other two forms

```python
# administrator only
@app.post("/v1/users/")
def create_user(req: UserCreate, act: Actor = Depends(deps.require_admin)):
    ...

# data: it is enough that the user is within the scope (family, multi-scope MCP token…)
@app.get("/v1/memories/{user_id}")
def memories(user_id: str, act: Actor = Depends(deps.require_scope())):
    ...

# just the actor, the function body decides the rule
@app.post("/v1/mcp-tokens/")
def create_token(req: TokenCreate, act: Actor = Depends(deps.require_actor)):
    if not act.is_admin and not act.allows(req.user_scope):
        raise HTTPException(403, "…")
```

`self_or_admin()` and `require_scope()` read the user from the **path param**
`user_id` (configurable name: `self_or_admin("owner_id")`), and otherwise from the
query string. For a fixed user: `self_or_admin(literal="alice")`.

---

## Tests

```bash
cd /srv/second-brain
python3 -m pytest packages/brain_core/auth/test_auth.py -q
```

No network, no database, no containers: the registry is a literal dictionary
and MCP token verification is a lambda. Tests that use
`TestClient` skip themselves where FastAPI is not installed (`importorskip`),
the rest runs anyway because `actor.py` does not depend on it.
