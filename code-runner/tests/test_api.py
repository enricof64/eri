# SPDX-License-Identifier: MPL-2.0
"""Control API (auth, errors, listing) and the egress proxy."""
import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from code_runner import api, egress, tokens
from code_runner.sessions import Manager

from conftest import EGRESS_KEY, make_repo, requires_git

H = {"Authorization": "Bearer runner-token"}
MODELS = [{"id": "eri-nothink"}]


@pytest.fixture
def client(env):
    m = Manager()

    async def factory(sess, run_no, model):          # never used: start=False
        raise AssertionError("no engine in API tests")

    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c
    api.MANAGER = None


def test_auth_required(client):
    assert client.get("/projects").status_code == 401
    assert client.get("/projects", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health").json()["status"] == "ok"


@requires_git
def test_projects_and_session_lifecycle(client, env):
    make_repo(env["root"] / "repo")
    (env["root"] / "docs").mkdir()
    rows = client.get("/projects", headers=H).json()["results"]
    assert {(r["path"], r["git"]) for r in rows} == {("repo", True), ("docs", False)}
    r = client.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "repo",
                                                  "task": "Do it", "model": "eri-nothink",
                                                  "models": MODELS, "start": False})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert r.json()["branch"].startswith("eri/code/do-it-")
    assert [s["id"] for s in client.get("/sessions?owner=alice", headers=H).json()["results"]] == [sid]
    assert client.get("/sessions?owner=bob", headers=H).json()["results"] == []
    ev = client.get(f"/sessions/{sid}/events?wait=0", headers=H).json()
    assert ev["events"][0]["type"] == "created"
    assert client.get(f"/sessions/{sid}/diff", headers=H).json()["files"] == []
    assert client.post(f"/sessions/{sid}/approvals/{'0' * 32}", headers=H,
                       json={"approved": True}).status_code == 404
    assert client.post(f"/sessions/{sid}/finish", headers=H, json={"action": "discard"}).json()["action"] == "discard"
    assert client.delete(f"/sessions/{sid}", headers=H).json() == {"deleted": True}
    assert client.get(f"/sessions/{sid}", headers=H).status_code == 404


@requires_git
def test_direct_exec_route_checks_the_owner_before_anything_else(client, env):
    """`!<command>` (SPEC §27.10) through the real route: a `by` that is not
    this session's own owner is refused, and never reaches `host_allowed`
    (`some-repo` here is not host_always and never got a grant — if the
    owner check ran AFTER the capability check, this would 403 with
    `code.direct_exec_host_off` instead and the test would catch that)."""
    make_repo(env["root"] / "some-repo")
    r = client.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "some-repo",
                                                  "task": "x", "model": "eri-nothink", "models": MODELS,
                                                  "start": False})
    sid = r.json()["id"]
    r = client.post(f"/sessions/{sid}/direct-exec", headers=H, json={"command": "echo hi", "by": "mallory"})
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "code.direct_exec_owner"


def test_direct_exec_route_missing_session(client):
    r = client.post("/sessions/no-such-session/direct-exec", headers=H, json={"command": "echo hi", "by": "alice"})
    assert r.status_code == 404


@requires_git
@pytest.mark.parametrize("body,status,code", [
    ({"mode": "worktree", "path": "../etc"}, 422, "path.invalid"),
    ({"mode": "worktree", "path": "nope"}, 404, "path.not_found"),
    ({"mode": "worktree", "path": "docs"}, 422, "workspace.not_git"),
    ({"mode": "new", "slug": "Bad Slug"}, 422, "slug.invalid"),
    ({"mode": "new", "slug": "docs"}, 409, "workspace.exists"),
    ({"mode": "direct", "path": "repo"}, 422, "workspace.is_git"),
    ({"mode": "new", "slug": "ok", "model": "gpt-5"}, 422, "request.invalid"),
])
def test_create_errors(client, env, body, status, code):
    make_repo(env["root"] / "repo")
    (env["root"] / "docs").mkdir()
    req = {"owner": "alice", "task": "x", "model": "eri-nothink", "models": MODELS, "start": False, **body}
    r = client.post("/sessions", headers=H, json=req)
    assert r.status_code == status, r.text
    assert r.json()["error"]["code"] == code


def test_mnt_user_root_refused(client, monkeypatch, use_platform):
    use_platform("unraid")
    from code_runner import config
    monkeypatch.setenv("CODE_ROOT", "/mnt/user/projects")
    monkeypatch.setenv("CODE_HOST_ROOT", "")
    config.reset()
    assert client.get("/projects", headers=H).status_code == 503
    assert client.get("/health").json()["status"] == "degraded"


@pytest.mark.parametrize("host,direct,ok", [
    ("", "", False),
    ("unix:///var/run/docker.sock", "", False),
    ("unix:///run/docker.sock/", "", False),
    ("unix:///var/run/docker.sock", "1", True),
    ("unix:///run/docker-proxy/docker.sock", "", True),
    ("tcp://code-docker-proxy:2375", "", True),
])
def test_health_requires_the_docker_proxy(client, monkeypatch, host, direct, ok):
    from code_runner import config
    monkeypatch.setenv("DOCKER_HOST", host)
    monkeypatch.setenv("CODE_DOCKER_DIRECT", direct)
    config.reset()
    h = client.get("/health").json()
    assert (h["status"] == "ok") is ok, h
    assert ok or any("DOCKER_HOST" in p for p in h["problems"])


# ── egress proxy ────────────────────────────────────────────────────────────

class Upstream:
    def __init__(self):
        self.requests = []

    def __call__(self, req: httpx.Request):
        if req.url.path.endswith("/priority"):
            return httpx.Response(200, json={"interactive": 0})
        self.requests.append(req)
        return httpx.Response(200, content=b'data: {"choices":[]}\n\ndata: [DONE]\n\n',
                              headers={"content-type": "text/event-stream"})


@pytest.fixture
def egress_client(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real-litellm-key")
    monkeypatch.setenv("CODE_LLM_UPSTREAM", "http://litellm:4000/v1")
    monkeypatch.setenv("CODE_PRIORITY_URL", "")
    up = Upstream()
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None


def _tok(models=("eri-nothink",), ttl=60):
    return {"Authorization": "Bearer " + tokens.mint(EGRESS_KEY, "s1", list(models), ttl)}


def test_egress_requires_session_token(egress_client):
    c, up = egress_client
    body = {"model": "eri-nothink", "messages": []}
    assert c.post("/v1/chat/completions", json=body).status_code == 401
    assert c.post("/v1/chat/completions", json=body,
                  headers={"Authorization": "Bearer real-litellm-key"}).status_code == 401
    assert c.post("/v1/chat/completions", json=body, headers=_tok(ttl=-5)).status_code == 401
    assert up.requests == []


def test_egress_model_and_path_allowlist(egress_client):
    c, up = egress_client
    assert c.post("/v1/chat/completions", json={"model": "gpt-4o", "messages": []},
                  headers=_tok()).status_code == 403
    assert c.post("/v1/embeddings", json={"model": "eri-nothink"}, headers=_tok()).status_code == 403
    assert c.get("/v1/models", headers=_tok(("a", "b"))).json()["data"] == [
        {"id": "a", "object": "model"}, {"id": "b", "object": "model"}]
    assert up.requests == []


def test_egress_forwards_with_real_key_and_tags(egress_client):
    c, up = egress_client
    r = c.post("/v1/chat/completions", json={"model": "eri-nothink", "stream": True, "messages": []},
               headers=_tok())
    assert r.status_code == 200 and b"[DONE]" in r.content
    req = up.requests[0]
    assert req.headers["authorization"] == "Bearer real-litellm-key"
    assert str(req.url) == "http://litellm:4000/v1/chat/completions"
    sent = json.loads(req.content)
    assert sent["user"] == "eri-code:s1" and sent["metadata"]["source"] == "eri-code"


def test_yield_to_interactive(monkeypatch):
    calls = []

    def handler(req):
        calls.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"interactive": 1 if len(calls) < 3 else 0})

    async def fast_sleep(_):
        return None

    monkeypatch.setattr(egress.asyncio, "sleep", fast_sleep)

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            conf = {"priority_url": "http://assist/v1/code/internal/priority", "priority_token": "pt",
                    "priority_wait": 30}
            await egress.yield_to_interactive(c, conf)

    asyncio.run(go())
    assert calls == ["Bearer pt"] * 3


# ── session modes (SPEC §25.16) ─────────────────────────────────────────────

@requires_git
def test_modes_api(client, env):
    make_repo(env["root"] / "repo")
    base = {"owner": "alice", "task": "Do it", "model": "eri-nothink", "models": MODELS, "start": False}
    r = client.post("/sessions", headers=H, json={**base, "mode": "worktree", "path": "repo", "session_mode": "plan"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "openspec.consent"
    r = client.post("/sessions", headers=H, json={**base, "mode": "worktree", "path": "repo", "session_mode": "nope"})
    assert r.status_code == 422
    r = client.post("/sessions", headers=H, json={**base, "mode": "worktree", "path": "repo", "session_mode": "auto"})
    sid = r.json()["id"]
    # the old `session_mode: auto` is Semi-auto (SPEC §25.22): no session cap by default
    assert r.json()["code_mode"] == "semi_auto" and r.json()["session_mode"] == "classic"
    assert r.json()["auto"]["caps"]["wall_s"] == 0
    assert r.json()["plan"] is None
    assert client.get(f"/sessions/{sid}/plan", headers=H).json()["error"]["code"] == "plan.none"
    r = client.post(f"/sessions/{sid}/plan/review", headers=H, json={"action": "approve"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan.none"
    r = client.post(f"/sessions/{sid}/mode", headers=H, json={"session_mode": "plan", "openspec_init": True})
    assert r.json()["code_mode"] == "plan" and r.json()["session_mode"] == "plan" and r.json()["from"] == "semi_auto"
    p = client.get(f"/sessions/{sid}/plan", headers=H).json()
    assert p["plan"]["state"] is None and p["docs"]["proposal"] is None and p["session_mode"] == "plan"
    r = client.post(f"/sessions/{sid}/plan/review", headers=H, json={"action": "approve"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "plan.state"
    # any direction now (SPEC §25.22); Semi-auto needs the confirmation, Full-auto the phone
    r = client.post(f"/sessions/{sid}/mode", headers=H, json={"code_mode": "semi_auto"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "mode.confirm"
    r = client.post(f"/sessions/{sid}/mode", headers=H, json={"code_mode": "full_auto"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "mode.full_auto"
    r = client.post(f"/sessions/{sid}/mode", headers=H, json={"code_mode": "classic"})
    assert r.json()["code_mode"] == "classic" and r.json()["session_mode"] == "classic"
    r = client.post(f"/sessions/{sid}/permission", headers=H, json={"permission_mode": "auto", "confirmed": True})
    assert r.json()["code_mode"] == "semi_auto" and r.json()["permission_mode"] == "auto"
    rows = client.get("/projects?details=true", headers=H).json()["results"]
    assert rows[0]["openspec"] is False


# ── egress: package registries (Auto mode) ──────────────────────────────────

class Registry:
    def __init__(self):
        self.requests = []

    def __call__(self, req: httpx.Request):
        self.requests.append(req)
        if req.url.host == "pypi.org":
            return httpx.Response(200, content=b'<a href="https://files.pythonhosted.org/packages/ab/x-1.0.tar.gz">x</a>',
                                  headers={"content-type": "text/html"})
        if req.url.host == "files.pythonhosted.org":
            return httpx.Response(200, content=b"TARBALL", headers={"content-type": "application/octet-stream"})
        return httpx.Response(200, json={"versions": {"1.0.0": {"dist": {
            "tarball": "https://registry.npmjs.org/left-pad/-/left-pad-1.0.0.tgz"}}}})


@pytest.fixture
def registry_client(monkeypatch):
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real-litellm-key")
    monkeypatch.setenv("CODE_REGISTRY_EGRESS", "1")
    up = Registry()
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app, base_url="http://code-egress:8080") as c:
        yield c, up
    egress.TRANSPORT = None


def _reg_tok(reg=True):
    return tokens.mint(EGRESS_KEY, "s1", ["eri-nothink"], 60, registries=reg)


def test_registry_needs_flag_claim_and_get(registry_client, monkeypatch):
    c, up = registry_client
    assert c.get("/registry/pypi/simple/x/").status_code == 401
    assert c.get("/registry/pypi/simple/x/", headers={"Authorization": "Bearer " + _reg_tok(False)}).status_code == 403
    h = {"Authorization": "Bearer " + _reg_tok()}
    assert c.put("/registry/npm/left-pad", headers=h).status_code == 405           # publish: never
    assert c.get("/registry/npm/-/v1/login", headers=h).status_code == 403
    assert c.get("/registry/pypi/legacy/", headers=h).status_code == 403
    assert c.get("/registry/pypi/simple/../../etc/passwd", headers=h).status_code in (403, 404)
    assert c.get("/registry/other/x", headers=h).status_code == 403
    assert up.requests == []
    monkeypatch.setenv("CODE_REGISTRY_EGRESS", "")
    assert c.get("/registry/pypi/simple/x/", headers=h).json()["error"]["code"] == "egress.registry_off"


def test_registry_pypi_and_npm_rewrite(registry_client):
    import base64
    c, up = registry_client
    basic = {"Authorization": "Basic " + base64.b64encode(f"eri:{_reg_tok()}".encode()).decode()}
    r = c.get("/registry/pypi/simple/x/", headers=basic)
    assert r.status_code == 200
    assert b"http://code-egress:8080/registry/pypi/files/packages/ab/x-1.0.tar.gz" in r.content
    assert str(up.requests[0].url) == "https://pypi.org/simple/x/"
    assert "authorization" not in up.requests[0].headers                  # the token never leaves
    r = c.get("/registry/pypi/files/packages/ab/x-1.0.tar.gz", headers=basic)
    assert r.content == b"TARBALL" and up.requests[1].url.host == "files.pythonhosted.org"
    h = {"Authorization": "Bearer " + _reg_tok()}
    r = c.get("/registry/npm/left-pad", headers=h)
    assert "http://code-egress:8080/registry/npm/left-pad/-/left-pad-1.0.0.tgz" in r.text


def test_registry_config_files():
    from code_runner.sessions import registry_config
    cfg = registry_config("http://code-egress:8080/v1", "ecs1.tok")
    assert "index-url = http://eri:ecs1.tok@code-egress:8080/registry/pypi/simple/" in cfg["pip.conf"]
    assert "registry=http://code-egress:8080/registry/npm/" in cfg["npmrc"]
    assert "//code-egress:8080/registry/npm/:_authToken=ecs1.tok" in cfg["npmrc"]


# ── egress: MCP servers with the bearer added by the proxy (SPEC §83.3) ─────

class McpUpstream:
    def __init__(self):
        self.requests = []

    def __call__(self, req: httpx.Request):
        self.requests.append(req)
        return httpx.Response(200, content=b'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n',
                              headers={"content-type": "text/event-stream", "mcp-session-id": "srv-sess-1"})


@pytest.fixture
def mcp_client(monkeypatch, tmp_path):
    (tmp_path / "mcp").write_text("real-mcp-bearer\n")
    monkeypatch.setenv("CODE_EGRESS_KEY", EGRESS_KEY)
    monkeypatch.setenv("CODE_LLM_KEY", "real-litellm-key")
    monkeypatch.setenv("CODE_MCP_BRAIN_URL", "http://eri-brain-mcp:8767/mcp")
    monkeypatch.setenv("CODE_MCP_CODING_URL", "")
    monkeypatch.setenv("CODE_MCP_TOKEN_FILE", str(tmp_path / "mcp"))
    up = McpUpstream()
    egress.TRANSPORT = httpx.MockTransport(up)
    with TestClient(egress.app) as c:
        yield c, up
    egress.TRANSPORT = None


def _mcp_tok(mcp=True):
    return tokens.mint(EGRESS_KEY, "s1", ["eri-nothink"], 60, mcp=mcp)


def test_egress_mcp_adds_bearer(mcp_client):
    c, up = mcp_client
    sess_tok = _mcp_tok()
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    r = c.post("/mcp/eri-brain", json=body,
               headers={"Authorization": "Bearer " + sess_tok, "Accept": "application/json, text/event-stream",
                        "mcp-session-id": "srv-sess-1", "Cookie": "x=1"})
    assert r.status_code == 200 and b'"result"' in r.content
    assert r.headers["mcp-session-id"] == "srv-sess-1"
    req = up.requests[0]
    assert str(req.url) == "http://eri-brain-mcp:8767/mcp"
    # the real bearer is added HERE; the session token never reaches the server
    assert req.headers["authorization"] == "Bearer real-mcp-bearer"
    assert sess_tok not in json.dumps(dict(req.headers))
    assert req.headers["mcp-session-id"] == "srv-sess-1" and "cookie" not in req.headers
    assert json.loads(req.content) == body
    # the response never echoes the bearer
    assert b"real-mcp-bearer" not in r.content and "real-mcp-bearer" not in json.dumps(dict(r.headers))


def test_egress_mcp_gates(mcp_client):
    c, up = mcp_client
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert c.post("/mcp/eri-brain", json=body).status_code == 401
    assert c.post("/mcp/eri-brain", json=body,
                  headers={"Authorization": "Bearer real-mcp-bearer"}).status_code == 401
    h_no = {"Authorization": "Bearer " + _mcp_tok(False)}
    assert c.post("/mcp/eri-brain", json=body, headers=h_no).json()["error"]["code"] == "egress.mcp"
    h = {"Authorization": "Bearer " + _mcp_tok()}
    assert c.post("/mcp/eri-coding", json=body, headers=h).json()["error"]["code"] == "egress.mcp_server"
    assert c.post("/mcp/elsewhere", json=body, headers=h).status_code == 403
    assert c.get("/mcp/eri-brain/..%2F..%2Fadmin", headers=h).status_code in (403, 404)
    assert up.requests == []


def test_egress_token_for_local_sessions(client):
    """SPEC §93.5: brain-assist asks for an egress token for a local `eri`
    session; only `local-…` ids, only the listed models, no extra claims."""
    body = {"sid": "local-0123456789abcdef", "models": ["eri-high", "eri-nothink"], "ttl_s": 600}
    assert client.post("/egress-tokens", json=body).status_code == 401
    r = client.post("/egress-tokens", headers=H, json=body)
    assert r.status_code == 200, r.text
    claims = tokens.verify(EGRESS_KEY, r.json()["token"])
    assert claims["sid"] == "local-0123456789abcdef"
    assert claims["models"] == ["eri-high", "eri-nothink"]
    assert "reg" not in claims and "mcp" not in claims
    assert r.json()["expires_in"] == 600
    for bad in ({**body, "sid": "0123456789abcdef"}, {**body, "sid": "local-xyz"},
                {**body, "models": []}, {**body, "ttl_s": 86400}):
        assert client.post("/egress-tokens", headers=H, json=bad).status_code == 422, bad


def test_egress_upstream_models_asks_the_proxy_with_a_fresh_token(client, monkeypatch):
    """19/12: brain-assist compares ERI Code's catalog with the LiteLLM key; the runner asks the egress proxy."""
    seen = {}

    def proxy(req):
        seen["url"] = str(req.url)
        seen["claims"] = tokens.verify(EGRESS_KEY, req.headers["authorization"][7:])
        return httpx.Response(200, json={"models": ["eri-nothink", "local"], "cached": False})
    real = httpx.AsyncClient
    monkeypatch.setattr(api.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(proxy), **kw))
    r = client.get("/egress/upstream-models", headers=H)
    assert r.status_code == 200 and r.json() == {"models": ["eri-nothink", "local"]}
    assert seen["url"].endswith("/upstream-models") and "/v1/" not in seen["url"]
    assert seen["claims"] is not None and seen["claims"]["models"] == []
    assert client.get("/egress/upstream-models").status_code == 401


def test_non_ascii_wrong_token_is_401_not_500(client):
    """compare_digest on str raises TypeError for non-ASCII: a refusal, never a 500."""
    r = client.get("/projects", headers={"Authorization": "Bearer t\u00f6ken".encode("latin-1")})
    assert r.status_code == 401
