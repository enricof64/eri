# Adding an agent tool server

> Before building a server of your own, read [`integration-contract.md`](integration-contract.md): when the product has a native interface (MCP, OpenAPI) the generic part is a connector to it, and your server only adds what it lacks.

A **tool server** is a small HTTP service that gives a specialised agent its
abilities. ERI Chef (`integrations/mealie/`), ERI Finance (`integrations/portfolio-tracker/`) and ERI
Health (`integrations/open-wearables/`) are tool servers. brain-assist reads the server's
OpenAPI document, turns each operation into a tool named
`oapi__<slug>__<operation_id>`, and calls it **on behalf of the person who is
chatting**. A signed identity comes with every call, plus that person's own
connector credentials when the operator trusts the server.

Contract: SPEC §19 (connectable MCP/OpenAPI servers, §19.3 security, §19.7
OpenAPI), SPEC §32 (connector credential broker), SPEC §30 (ERI Chef, the
first one).

> **Which one to copy.** Start from **`finance-agent`**, **`health-agent`** or
> **`chef-agent`**: all three verify the signed broker identity (§32), fail
> closed (503) without `<NAME>_BROKER_JWKS`, and pass a `ReplayGuard` so an
> identity token is good for one request. `chef-agent` also accepts the older
> `X-Connector-Token` (§30.6) for the Mealie token, never for the person. The
> smallest complete example is
> [`integrations/broker-example/server.py`](../../integrations/broker-example/server.py).

## Layout

```
integrations/pantry/            # one directory per EXTERNAL SERVICE the agent wraps
├── server/                     # the tool server: code, image, tests
│   ├── Dockerfile              # build context = repo root
│   ├── requirements.txt        # fastapi, uvicorn[standard], httpx, cryptography
│   ├── requirements.lock       # generated: scripts/lock-requirements.sh integrations/pantry/server
│   ├── pantry_agent/
│   │   ├── __init__.py
│   │   ├── app.py              # FastAPI app, routes, lean OpenAPI
│   │   ├── identity.py         # service key + broker verification -> Caller
│   │   └── upstream.py         # client for the service you wrap (takes a transport for tests)
│   └── tests/
│       ├── conftest.py         # fakes behind httpx.MockTransport, header helpers
│       ├── test_app.py
│       └── test_identity.py
├── agent/eri-pantry.json       # the agent preset (name, instructions, tools…)
├── scripts/register.py         # registers the server + agent in brain-assist (stdlib only)
└── sql/                        # only if the server needs database objects (e.g. a read-only role)
```

The image keeps the name of the service (`pantry-agent`), not of the directory:
the catalog entry in `.github/images.json` points at the Dockerfile with
`"dockerfile": "integrations/pantry/server/Dockerfile"`.

## 1. Identity: who is calling

There are two layers, and both live in `identity.py`:

1. **Service key** (optional). `Authorization: Bearer <PANTRY_API_KEY>`,
   compared with `hmac.compare_digest`. Support `PANTRY_API_KEY_FILE` as well.
2. **Caller.** Use `brain_core.broker.verify()` to check `X-Brain-Identity`.
   It is an Ed25519 JWS with `iss=second-brain` and `aud=<your base URL>`, and
   it lives about 2 minutes. `verify()` also checks that `X-Brain-User` and
   `X-Brain-Connectors` match the signed claims.

Adapted from `integrations/portfolio-tracker/server/finance_agent/identity.py`:

```python
import hmac, json, os
from dataclasses import dataclass, field
from fastapi import HTTPException, Request

_KEYS: dict = {}

@dataclass
class Caller:
    user: str
    connectors: dict = field(default_factory=dict, repr=False)   # never print credentials

def check_key(request: Request) -> None:
    key = os.environ.get("PANTRY_API_KEY", "").strip()
    if key and not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                                       f"Bearer {key}".encode()):
        raise HTTPException(401, "missing or wrong key")

def _jwks():
    src = os.environ.get("PANTRY_BROKER_JWKS", "").strip()     # URL, or inline JWKS JSON in tests
    if src and src not in _KEYS:
        from brain_core.broker import Jwks
        _KEYS.clear(); _KEYS[src] = Jwks(json.loads(src)) if src.startswith("{") else Jwks(src)
    return _KEYS.get(src)

def identify(request: Request) -> Caller:
    check_key(request)
    keys = _jwks()
    if keys is None:
        raise HTTPException(401, "broker identity not configured")          # new servers: fail closed
    from brain_core.broker import BrokerError, verify
    aud = os.environ.get("PANTRY_BROKER_AUDIENCE", "http://pantry-agent:8000")
    try:
        c = verify(request.headers, audience=[a.strip() for a in aud.split(",") if a.strip()], keys=keys)
    except BrokerError as e:
        raise HTTPException(401, f"invalid broker identity ({e.code})") from None
    return Caller(c.user, dict(c.connectors or {}))
```

Notes:

- **Fallback (opt-in for development).** finance and health fall back to the
  *unsigned* `X-Brain-User` only when the JWKS variable is unset AND
  `FINANCE_ALLOW_UNSIGNED_IDENTITY=1` / `HEALTH_ALLOW_UNSIGNED_IDENTITY=1` is
  explicitly set (development only). Without the opt-in, they fail closed (503)
  when no JWKS is configured. A new server should **fail closed** always, as
  above.
- **No person in parameters.** Never accept "which person" as a query or body
  parameter. The caller is `Caller.user`, and nothing else.
- **No fixed person in config.** Do not add a "primary user gets the env
  credentials" shortcut. finance has one (`FINANCE_PRIMARY_USER`) for legacy
  reasons. Everybody must go through their own connector.
- **Per-person data.** Data the server keeps itself is keyed by `Caller.user`.
  If it is sensitive, encrypt it per person, as `health_agent/store.py` does
  with AES-GCM and a master key file.

## 2. The caller's credentials (`x-second-brain`)

Declare which connectors you need at the **root** of the OpenAPI document:

```python
doc["x-second-brain"] = {"connectors": ["pantry"]}      # keys from packages/brain_core/connectors/
```

brain-assist sends `X-Brain-Connectors` (base64url JSON `{connector: config}`),
and only the intersection of two sets:

- what you **declare**;
- what the operator **grants** with `MCP_BROKER_TRUSTED=http://pantry-agent:8000`
  in brain-assist's environment.

Without the grant, you get the identity but no credentials. If the connector
does not exist yet, add it first (see [connectors.md](connectors.md), the
"credentials for a tool" kind).

Some operations work **without** the connector, such as knowledge lookups or
arithmetic. Mark each of these `{"x-second-brain": {"connector": "optional"}}`
so brain-assist still offers them to people who have not linked the service
(§32.7). Derive the marker from the dependency tree, and never list the
operations by hand (`integrations/portfolio-tracker/server/finance_agent/app.py`, `lean_openapi`):

```python
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

def _depends_on(dep, target):
    return any(d.call is target or _depends_on(d, target) for d in dep.dependencies)

def lean_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    doc = get_openapi(title=app.title, version=app.version, description=app.description, routes=app.routes)
    optional = {r.operation_id for r in app.routes
                if isinstance(r, APIRoute) and r.include_in_schema and r.operation_id
                and not _depends_on(r.dependant, upstream_client)}   # the dependency that needs the connector
    for item in doc.get("paths", {}).values():
        for op in item.values():
            if isinstance(op, dict):
                op.get("responses", {}).pop("422", None)            # less noise for the model
                if op.get("operationId") in optional:
                    op["x-second-brain"] = {"connector": "optional"}
    doc["x-second-brain"] = {"connectors": ["pantry"]}
    app.openapi_schema = doc
    return doc

app.openapi = lean_openapi
```

If routes are mounted with `include_router`, walk those as well; see
`integrations/open-wearables/server/health_agent/app.py`.

**SSRF.** A connector config carries a URL that the *person* typed. Accept it
only when it matches the configured base URL or `PANTRY_ALLOWED_URLS`
(`allowed_wf()` in finance, `allowed_wearables()` in health); otherwise return
400. A server that fetches arbitrary web URLs must resolve them and require
public addresses (`brain_core.netguard`: resolve once, pin the address, check every
redirect hop; chef-agent's `web.py` and `video.py`). Every id that becomes a path
segment of an upstream call (a slug, a list id, a connector's user id) must match
`^[A-Za-z0-9_-]+$` and be `quote`d: httpx removes dot segments, so `../users/self`
would otherwise leave the intended path with the person's token. See
[security.md](security.md#4-ssrf).

## 3. Routes: what the model sees

```python
from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import PlainTextResponse

app = FastAPI(title="ERI Pantry", version="1.0.0",
              description="What is in the pantry, per person.", docs_url=None, redoc_url=None)

async def persona(request: Request) -> Caller:
    return identity.identify(request)

async def upstream_client(request: Request, who: Caller = Depends(persona)):
    cfg = who.connectors.get("pantry")
    if not isinstance(cfg, dict) or not cfg.get("token"):
        raise HTTPException(409, "Pantry is not linked: Settings → Connected modules → Pantry.")
    return request.app.state.client_factory(cfg)              # tests swap the factory

P = dict(dependencies=[Depends(persona)], response_class=PlainTextResponse)

@app.get("/health", include_in_schema=False)
async def health():
    return {"ok": True}

@app.get("/items", operation_id="cerca_dispensa", **P,
         summary="Search the caller's pantry by name or category; empty = items expiring soonest")
async def cerca_dispensa(q: str = Query("", description="free text"),
                         limit: int = Query(10, ge=1, le=30),
                         up=Depends(upstream_client)):
    items = await up.search(q, limit)
    return "\n".join(f"- {i['name']} ({i['qty']}), expires {i['expires']}" for i in items)[:3800]
```

Conventions, taken from the three existing servers:

- **`operation_id`.** Always set it explicitly, in snake_case, as a verb or
  noun. It becomes the tool name `oapi__<slug>__<operation_id>` (64-character
  limit), and agent presets reference it, so renaming it breaks presets. The
  existing agents use Italian ids because their users speak Italian. Choose
  one language per server and keep to it.
- **LLM-facing text.** `summary=` and each `Query(description=…)` or
  `Field(description=…)` are what the model reads; the handler docstrings are
  not. Say when to use the operation, what an empty parameter means, and any
  rules ("ask before…").
- **Responses.** Return `PlainTextResponse`: compact lines or a markdown
  table, under ~3800 characters. brain-assist clips at 4000. Never return raw
  JSON dumps.
- **Health check.** `/health` is excluded from the schema and needs no
  identity. `docs_url=None`.

## 4. Writes and approvals

brain-assist classifies tools by HTTP method:

- **GET/HEAD** is a read.
- **Everything else** is a write, and a write **creates a phone approval**
  unless the owner marked that tool `trusted` at registration.

So:

- Use GET for reads. If you must use POST for a large structured body that
  writes nothing (chef's `calcola_cottura`), list it as trusted in
  `register.py`.
- **Do not build your own two-step.** A confirmation code or `conferma=true`
  flag that the server returns to the model is no gate: the model reads it and
  sends it in the same turn. And a POST that is not named or described like a
  preview (`proponi_`, `preview_`, `anteprima_`, a summary starting «Step 1»,
  «Dry run»…) always costs a phone approval, so a preview call is a second tap.
  Make the write ONE POST, leave it NOT trusted, and let the approval card
  (which shows the frozen arguments) be the confirmation. Health and finance
  work this way; chef's writes that only ADD are trusted by choice
  (`register.py`), everything that overwrites or deletes asks.

### Per-agent choices (SPEC §891)

Those defaults are per server. A person can refine them per AGENT in Agent Studio → the agent → *Tool permissions*:
every integration expands into all its tools with `Allow` / `Ask` / `Deny`. `Ask` forces the phone/computer approval
card for that tool (also for a read, also for a `trusted` tool); `Deny` hides it from the agent; `Allow` runs a write
without the card, except inside the safety floor (names that delete, send, pay, share, touch credentials or control
hardware, the confirm step of a two-step tool, `AGENT_TOOL_FLOOR`, a `never` rule of the approval policy). Nothing to
do in a tool server: the choices are made on the classification you already ship (`readOnlyHint`, `destructiveHint`,
the method). API: `GET/PUT /v1/agents/{id}/tool-modes`. A secret may also be a file the operator keeps on the server
(`MCP_SECRET_FILES_DIR/<owner>/<file>`, `auth.file` on the connector): it is read at every call and never shown.

## 5. Register the server and the agent

`scripts/register.py` uses only the standard library. It is a dry run unless
you pass `--commit`, and it is idempotent: it matches by slug and by agent
name. Copy `integrations/portfolio-tracker/scripts/register.py`. It talks to brain-assist's own
API with the `sbmcp_` token of an owner listed in `MCP_OWNERS`:

- `GET /v1/mcp/servers`, then either `PATCH /v1/mcp/servers/{id}` or
  `POST /v1/mcp/servers`.
- `POST /v1/mcp/servers/{id}/test`.
- `GET /v1/agents?scope=mine`, then either `PATCH /v1/agents/{id}` or
  `POST /v1/agents` with the preset JSON.

The server object it sends:

```python
server = {"name": "ERI Pantry", "slug": "pantry", "type": "openapi",
          "url": os.environ["PANTRY_URL"],                # e.g. http://pantry-agent:8000
          "enabled": True, "offer_to_eri": False,         # agent-only: plain ERI does not see these tools
          "timeout_s": 60,
          "tools": {"aggiungi_dispensa": {"trusted": False}}}   # every write: approval unless trusted
if key:
    server["auth"] = {"header": "Authorization", "value": "Bearer " + key}   # stored encrypted
```

```bash
ERI_URL=https://assist.example.org ERI_TOKEN_FILE=~/.eri-token PANTRY_URL=http://pantry-agent:8000 \
  python3 integrations/pantry/scripts/register.py            # dry run
  python3 integrations/pantry/scripts/register.py --commit
```

The **preset** (`agent/eri-pantry.json`) uses the fields described in
[brain-assist-tools-and-agents.md](brain-assist-tools-and-agents.md#agent-presets).
Its `tools` list names your operations with a wildcard, plus the built-ins the
agent needs:

```json
{"name": "ERI Pantry", "emoji": "🥫", "color": "#8a6d3b", "visibility": "private", "model": null,
 "description": "Knows what is in your pantry.",
 "tools": ["oapi__pantry__*", "ask_brain", "remember", "ask_user"],
 "starters": ["What expires this week?"],
 "instructions": "You are ERI Pantry… Act only on the caller's pantry. Before any write, show a preview and ask."}
```

brain-assist validates a registered server's URL with `netguard`. Private
addresses are refused unless they are allowed by `MCP_ALLOWED_NETWORKS` or
`MCP_ALLOWED_HOSTS` (see `.env.example`). The operator sets one of these when
tool servers run on the internal Docker network.

## 6. Docker, Compose, CI

- **Dockerfile** (copy `integrations/portfolio-tracker/server/Dockerfile`):
  - start `FROM` the same pinned base as finance-agent
    (`python:3.14.8-slim-bookworm@sha256:…`), and install
    `requirements.lock` with `pip install --require-hashes -r` (add the
    service to `TARGETS` in `scripts/lock-requirements.sh`, then run it:
    [pinning.md](pinning.md));
  - copy only `packages/brain_core/__init__.py` and
    `packages/brain_core/broker.py` from the shared library;
  - run as a non-root `USER`, `EXPOSE 8000`, with a `HEALTHCHECK` on
    `/health`;
  - `CMD uvicorn pantry_agent.app:app --host 0.0.0.0 --port 8000 --proxy-headers --no-server-header`.
- **`docker-compose.yml`**:
  - give the service its own profile (`profiles: ["pantry"]`);
  - set `image: ${SB_IMAGE_PREFIX:-…}/pantry-agent:${SB_TAG:-latest}` plus a
    `build:` section with `context: .`;
  - keep secrets as `*_FILE` mounts;
  - set `PANTRY_BROKER_JWKS: http://brain-assist:8000/v1/broker/jwks` and
    `PANTRY_BROKER_AUDIENCE: http://pantry-agent:8000`;
  - publish no ports.
  
  In a comment, document the `MCP_BROKER_TRUSTED` line the operator must add
  to brain-assist. New variables go in `.env.example`.
- **`.github/workflows/images.yml`**: add one entry to `.github/images.json` (read by `images.yml`) that lists
  every path the Dockerfile copies, including the `brain_core` files:

  ```json
  {"name": "pantry-agent", "dockerfile": "integrations/pantry/server/Dockerfile",
   "percorsi": ["integrations/pantry/server/Dockerfile", "integrations/pantry/server/requirements.lock",
   "integrations/pantry/server/pantry_agent", "packages/brain_core/__init__.py", "packages/brain_core/broker.py"]}
  ```
- **`.github/workflows/checks.yml`**: add a step
  `working-directory: integrations/pantry/server`, `run: python -m pytest tests -q -ra --tb=short`
  next to the other agents. If you need a test dependency that is not in
  `.github/requirements-ci.txt`, add it there and regenerate its lock.

## 7. Tests (offline)

`tests/conftest.py` does four things:

1. Puts the agent directory and `<repo>/packages` on `sys.path`.
2. Builds a fake upstream: a class whose `handler(request) -> httpx.Response`
   records its calls, served through `httpx.MockTransport`.
3. Injects the fake through `app.state.client_factory`.
4. Builds headers for **fictional** people.

From `integrations/portfolio-tracker/server/tests/conftest.py`, adapted:

```python
def bundle(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

ALICE = {"X-Brain-User": "alice", "X-Brain-Connectors": bundle({"pantry": {"url": URL, "token": "tok-alice"}})}

@pytest.fixture
def client(fake, monkeypatch):
    from fastapi.testclient import TestClient
    from pantry_agent import app as appmod
    for k in ("PANTRY_API_KEY", "PANTRY_API_KEY_FILE", "PANTRY_BROKER_JWKS"):
        monkeypatch.delenv(k, raising=False)
    appmod.app.state.client_factory = lambda cfg: Upstream(cfg, transport=httpx.MockTransport(fake.handler))
    with TestClient(appmod.app, headers=ALICE) as c:
        yield c
```

Tests every tool server should have:

- `/health` and `/openapi.json` work without identity.
- **Every** operation in `/openapi.json` refuses a request with no identity,
  and the upstream is never reached. Walk the document; see
  `integrations/mealie/server/tests/test_identity.py`.
- Signed identity, from `integrations/open-wearables/server/tests/test_identity.py`:
  1. Generate an Ed25519 key in the test.
  2. Set `PANTRY_BROKER_JWKS` to the inline JWKS.
  3. Mint a token.
  4. Assert 401 for each of: an unsigned request, the wrong `aud`, a spoofed
     `X-Brain-User`, and a swapped connector bundle.
- Two people: bob's call never uses alice's credentials or data.
- The `x-second-brain` declaration, and the `connector: optional` markers on
  exactly the operations that do not need the connector.
- Writes: the preview/confirm gate.

Run the tests: `cd integrations/pantry/server && python -m pytest tests -q`.

## Checklist

- [ ] The signed identity is verified and the server fails closed. No person comes from parameters, and no person's name is in config.
- [ ] Connectors are declared in `x-second-brain`, optional operations are derived, and connector URLs are allowlisted.
- [ ] Every operation has an explicit `operation_id`, a clear `summary` and parameter descriptions, and returns text under 3800 characters.
- [ ] Writes are non-GET, are untrusted by default in `register.py`, and have a server-side preview/confirm gate when they matter.
- [ ] The Dockerfile, the compose service (own profile), `.env.example`, the `.github/images.json` entry and the `checks.yml` step are in place.
- [ ] Offline tests cover identity, isolation between two people, the declaration and writes.
- [ ] SPEC: a new numbered section for the agent, if it adds anything to the contract (`python3 scripts/spec-new.py "slug"`, see AGENTS.md).
