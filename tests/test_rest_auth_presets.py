# SPDX-License-Identifier: MPL-2.0
"""Dedicated MCP credentials (docs/dev/mcp-token-scoping.md): a token whose row has a reserved name (`mcp-brain-a`, ...) is held,
at the REST front door shared/rest_auth.py, to the routes of its preset. Deny by default; every other token is untouched.

The drift guard at the bottom reads the MCP sources: a tool that starts calling a route the preset does not list fails HERE,
not in production."""
import ast
import hashlib
import importlib
import re
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared"))
sys.path.insert(0, str(ROOT / "packages"))
import rest_auth  # noqa: E402

B, C, X, PLAIN = "b" * 40, "c" * 40, "x" * 40, "p" * 40
NAMES = {B: "mcp-brain-a", C: "mcp-coding-b", X: "mcp-combined-a", PLAIN: "claude-code-laptop"}


def _sha(t):
    return hashlib.sha256(t.encode()).hexdigest()


class _Cur:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self): return self
    def __exit__(self, *a): return False

    def execute(self, sql, params):
        self.h = params[0]

    def fetchone(self):
        n = self.rows.get(self.h)
        return ("all", None, n) if n else None


class _Conn:
    def __init__(self, rows):
        self.rows = rows

    def __enter__(self): return self
    def __exit__(self, *a): return False
    def cursor(self): return _Cur(self.rows)
    def rollback(self): pass
    def close(self): pass


def _b(t):
    return {"Authorization": f"Bearer {t}"}


@pytest.fixture
def client(monkeypatch):
    def make(mode="enforce", broken=False):
        monkeypatch.setenv("REST_AUTH_MODE", mode)
        importlib.reload(rest_auth)
        app = FastAPI()
        rows = {_sha(t): n for t, n in NAMES.items()}

        def conn():
            if broken:
                raise RuntimeError("db down")
            return _Conn(rows)
        rest_auth.install(app, conn)

        @app.api_route("/{p:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
        async def any_route(p: str): return {"ok": True}
        return TestClient(app)
    yield make
    importlib.reload(rest_auth)


def test_names_are_the_same_as_the_actor_resolvers():
    from brain_core.auth.actor import MCP_PRESET_NAMES
    assert tuple(sorted(rest_auth.PRESET_NAMES)) == tuple(sorted(MCP_PRESET_NAMES))
    for n in MCP_PRESET_NAMES:
        assert rest_auth.preset_of(n)
    for n in ("mcp-brain", "mcp-brain-c", "mcp-brain-a2", "internal-services", "", "MCP-BRAIN-X", "mcp-evil-a"):
        assert not rest_auth.preset_of(n)


BRAIN_OK = [
    ("GET", "/v1/memories/"), ("POST", "/v1/memories/"), ("POST", "/v1/memories/search/"), ("GET", "/v1/memories/abc-1"),
    ("PATCH", "/v1/memories/abc-1"), ("DELETE", "/v1/memories/abc-1"), ("POST", "/v1/ask"), ("GET", "/v1/graph/entity/Bob"),
    ("GET", "/v1/journal/"), ("POST", "/v1/journal/"), ("POST", "/v1/journal/audio"), ("GET", "/v1/location/current"),
    ("GET", "/v1/location/points"), ("GET", "/v1/projects/"), ("POST", "/v1/projects/"), ("POST", "/v1/knowledge/search"),
    ("POST", "/v1/knowledge/note"), ("POST", "/v1/knowledge/append"), ("GET", "/v1/tasks/lists"), ("GET", "/v1/tasks/"),
    ("POST", "/v1/tasks/"), ("PATCH", "/v1/tasks/a1b2c3"), ("GET", "/v1/crm/contacts"), ("GET", "/v1/crm/contacts/12"),
    ("POST", "/v1/crm/activities"), ("POST", "/v1/crm/notes"), ("POST", "/v1/crm/reminders"), ("GET", "/v1/users/"),
    ("GET", "/v1/users/by-email/a%40example.test"), ("POST", "/v1/search"), ("GET", "/v1/document"),
    ("POST", "/v1/documents/query"), ("GET", "/v1/sources"),
]
CODING_OK = [
    ("POST", "/v1/memories/search/"), ("GET", "/v1/sessions/"), ("POST", "/v1/sessions/"),
    ("GET", "/v1/knowledge/project-doc/my-repo"), ("POST", "/v1/knowledge/project-doc/my-repo"),
    ("GET", "/v1/internal/spaces/sp1/context"), ("GET", "/v1/internal/spaces/sp1/projects"),
    ("GET", "/v1/users/by-email/a%40example.test"),
]
# what no preset may ever reach: administration, minting, erase/export, grants, connectors, ingest, other internal routes
FORBIDDEN = [
    ("POST", "/v1/mcp-tokens/"), ("GET", "/v1/mcp-tokens/"), ("DELETE", "/v1/mcp-tokens/3"), ("GET", "/v1/mcp-tokens/owned/bob"),
    ("GET", "/v1/admin/instance"), ("PATCH", "/v1/admin/instance"), ("GET", "/v1/admin/spaces"),
    ("POST", "/v1/admin/erase"), ("GET", "/v1/admin/export/user/bob"), ("GET", "/v1/me/export"),
    ("POST", "/v1/memory-access/grants"), ("DELETE", "/v1/memory-access/grants"), ("POST", "/v1/users/bob/grants"),
    ("POST", "/v1/users/"), ("PATCH", "/v1/users/bob"), ("DELETE", "/v1/users/bob"),
    ("POST", "/v1/users/bob/google/connect"), ("POST", "/v1/users/bob/microsoft/connect"),
    ("GET", "/v1/internal/notes/x"), ("GET", "/v1/internal/groups/family/members"), ("GET", "/v1/internal/erased-users"), ("GET", "/v1/internal/forgotten-docs"),
    ("GET", "/v1/internal/integrations/bob"), ("POST", "/v1/internal/spaces/sp1/projects"),
    ("GET", "/v1/internal/spaces/sp1/projects/p1/moves"), ("POST", "/v1/capture/x"),
    ("POST", "/v1/jobs/ingest"), ("DELETE", "/v1/source/some/doc"), ("POST", "/v1/ask/answer"),
    ("DELETE", "/v1/crm/notes/1"), ("PATCH", "/v1/crm/contacts/1"), ("DELETE", "/v1/tasks/a1b2c3"),
    ("GET", "/v1/me"), ("GET", "/v1/spaces"), ("GET", "/v1/admin/audit"),
]


@pytest.mark.parametrize("m,p", BRAIN_OK)
def test_brain_preset_reaches_the_routes_of_the_brain_tools(client, m, p):
    assert client().request(m, p, headers=_b(B)).status_code == 200


@pytest.mark.parametrize("m,p", CODING_OK)
def test_coding_preset_reaches_the_routes_of_the_coding_tools(client, m, p):
    assert client().request(m, p, headers=_b(C)).status_code == 200


@pytest.mark.parametrize("tok", [B, C, X])
@pytest.mark.parametrize("m,p", FORBIDDEN)
def test_no_preset_reaches_the_forbidden_set(client, tok, m, p):
    r = client().request(m, p, headers=_b(tok))
    assert r.status_code == 403 and r.headers.get("X-Error-Code") == "token.preset", (tok, m, p)


def test_the_presets_are_narrower_than_each_other(client):
    c = client()
    assert c.get("/v1/crm/contacts", headers=_b(C)).status_code == 403          # coding: no CRM
    assert c.get("/v1/internal/spaces/s/context", headers=_b(B)).status_code == 403   # brain: no space internals
    assert c.get("/v1/crm/contacts", headers=_b(X)).status_code == 200          # the union has both
    assert c.get("/v1/internal/spaces/s/context", headers=_b(X)).status_code == 200


def test_the_union_is_exactly_the_two(client):
    rules = rest_auth.PRESET_RULES
    assert set(rules["combined"]) == set(rules["brain"]) | set(rules["coding"])


def test_every_other_token_is_unchanged(client):
    c = client()
    for m, p in FORBIDDEN:
        assert c.request(m, p, headers=_b(PLAIN)).status_code == 200, (m, p)


@pytest.mark.parametrize("path", [
    "/v1/memories/../admin/erase", "/v1/memories/%2e%2e/admin/erase", "//v1/memories/", "/v1/memories//x",
    "/v1/memories/a/b", "/v1/ask/", "/v1/ask/x", "/v1/crm/contacts/12/birthday-notify", "/v1/crm/contacts/x",
    "/v1/users/by-email/a/b", "/V1/memories/", "/v1/memories/x\n", "/v1/location/current/x"])
def test_the_allowlist_is_exact(path):
    for m in ("GET", "DELETE", "POST", "PATCH"):
        assert not rest_auth.preset_allows("combined", m, path), (m, path)


def test_methods_are_part_of_the_rule(client):
    c = client()
    assert c.delete("/v1/journal/", headers=_b(B)).status_code == 403
    assert c.put("/v1/memories/1", headers=_b(B)).status_code == 403
    assert c.delete("/v1/sessions/", headers=_b(C)).status_code == 403


def test_the_cached_verdict_keeps_the_preset(client):
    c = client()
    assert c.get("/v1/memories/", headers=_b(B)).status_code == 200          # fills the caches
    assert c.get("/v1/admin/instance", headers=_b(B)).status_code == 403     # a cache hit is still held to the allowlist
    assert c.get("/v1/admin/instance", headers=_b(B)).status_code == 403


def test_a_lookup_that_failed_in_log_mode_keeps_a_known_preset_held(client):
    c = client(mode="log")
    assert c.get("/v1/memories/", headers=_b(B)).status_code == 200          # known now
    rest_auth._cache.clear()
    c2 = client(mode="log", broken=True)                                     # the database is gone
    assert c2.get("/v1/admin/instance", headers=_b(B)).status_code in (200, 401)   # fresh process: nothing known, log mode
    # same process: the preset learned earlier still binds
    rest_auth._presets[_sha(B)] = "brain"
    r = c2.get("/v1/admin/instance", headers=_b(B))
    assert r.status_code == 401


def test_an_unknown_token_is_denied_as_before(client):
    assert client().get("/v1/memories/", headers=_b("z" * 40)).status_code == 401


def test_legacy_rows_with_two_columns_still_work(monkeypatch):
    """A fake or old cursor that returns (scope, capabilities) only: no name, no preset, no crash."""
    class Cur(_Cur):
        def fetchone(self): return ("all", None)
    class Conn(_Conn):
        def cursor(self): return Cur(self.rows)
    importlib.reload(rest_auth)
    assert rest_auth._verify_hash(lambda: Conn({_sha(PLAIN): "x"}), _sha(PLAIN)) == "all"
    assert rest_auth._presets.get(_sha(PLAIN)) is None


# ── drift guard ───────────────────────────────────────────────────────────────
def _calls(path: Path):
    """(method, path) of every REST call a server's source makes to the Brain or the RAG api."""
    src = path.read_text()
    found = set()
    for m in re.finditer(r'\.(get|post|patch|delete|put)\(\s*f"\{(?:ERI_BRAIN_API_URL|RAG_API)\}(/[^"]*)"', src):
        found.add((m.group(1).upper(), _concrete(m.group(2))))
    for m in re.finditer(r'_tasks_call\(\s*"([A-Z]+)",\s*f?"(/[^"]*)"', src):
        found.add((m.group(1), _concrete("/v1/tasks" + m.group(2))))
    return found


def _concrete(p: str) -> str:
    p = re.sub(r"\{int\([^}]*\)\}", "12", p)
    p = re.sub(r"\{[^}]*\}", "x1", p)
    return p.split("?", 1)[0]


def test_the_scanner_finds_the_calls():
    brain = _calls(ROOT / "eri-brain-mcp/server.py")
    assert len(brain) >= 25 and ("GET", "/v1/memories/") in brain and ("POST", "/v1/search") in brain
    coding = _calls(ROOT / "eri-coding-mcp/server.py")
    assert ("GET", "/v1/internal/spaces/x1/context") in coding and ("POST", "/v1/sessions/") in coding


def test_every_route_the_brain_mcp_calls_is_on_the_brain_preset():
    missing = sorted(c for c in _calls(ROOT / "eri-brain-mcp/server.py")
                     if not rest_auth.preset_allows("brain", *c))
    assert not missing, f"the Brain MCP calls routes the mcp-brain preset does not allow: {missing}"


def test_every_route_the_coding_mcp_calls_is_on_the_coding_preset():
    calls = set()
    for f in ("server.py", "architecture.py", "docs_tools.py", "kiwix.py"):
        calls |= _calls(ROOT / "eri-coding-mcp" / f)
    missing = sorted(c for c in calls if not rest_auth.preset_allows("coding", *c))
    assert not missing, f"the Coding MCP calls routes the mcp-coding preset does not allow: {missing}"


def test_the_oidc_lookup_of_the_shared_auth_is_on_both_presets():
    src = (ROOT / "shared/brain_auth.py").read_text()
    assert "/v1/users/by-email/" in src
    assert rest_auth.preset_allows("brain", "GET", "/v1/users/by-email/a%40example.test")
    assert rest_auth.preset_allows("coding", "GET", "/v1/users/by-email/a%40example.test")


def test_the_shared_helpers_make_no_brain_rest_call_of_their_own():
    """brain_oauth (talks to the OIDC issuer), mcp_factory and the eri-mcp launcher never use the Brain's REST credential or URL."""
    for f in ("shared/brain_oauth.py", "shared/mcp_factory.py", "eri-mcp/eri_mcp/__main__.py", "eri-mcp/eri_mcp/gating.py",
              "eri-mcp/eri_mcp/config.py"):
        text = (ROOT / f).read_text()
        assert not re.search(r"BRAIN_REST_TOKEN|ERI_BRAIN_API_URL|RAG_API", text), f
