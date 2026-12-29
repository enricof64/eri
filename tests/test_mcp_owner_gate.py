# SPDX-License-Identifier: MPL-2.0
"""MCP servers: owner-only tools and per-caller CRM identity.

Multi-user audit 2026-10-11, findings 6 and 7:
  - eri-coding-mcp: every tool is the owner's (repo graphs, coding-session
    journal, SiYuan "Projects" docs). A family member with a valid token or
    OIDC login must be refused; `repo` must not escape GRAPHS_DIR/REPOS_DIR.
  - eri-brain-mcp: the non-user-scoped layers (project registry, SiYuan wiki)
    run on the owner's global credentials, so they are owner-only; CRM and
    task tools must send the caller's own user_id (Monica and the task store
    are per person, SPEC §36.11).

The servers are imported for real (fastmcp is a CI dependency) and the tools,
which fastmcp 3 leaves as plain coroutines, are called directly with a fake
access token. HTTP goes through httpx.MockTransport: no network.
"""
import asyncio
import importlib.util
import os
import sys
from types import SimpleNamespace

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "shared"))

import brain_auth  # noqa: E402


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, rel))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def coding():
    return _load("coding_mcp_server", "eri-coding-mcp/server.py")


@pytest.fixture(scope="module")
def brain():
    return _load("brain_mcp_server", "eri-brain-mcp/server.py")


# Token shapes as BrainTokenVerifier builds them from what eri-brain-api's
# /v1/mcp-tokens/verify REALLY answers (registry-expanded scopes): `primary` is
# the installation owner on EVERY token, whoever the token belongs to (it used to be written
# here as the token's own person, which is why the owner gate looked sound).
# `writable_scopes` leaves out the `reader` grants.
CALLERS = {
    "alice": {"user_scope": "alice+family", "allowed_scopes": ["alice", "family"],
              "writable_scopes": ["alice", "family"], "primary": "alice"},
    "bob": {"user_scope": "bob+family", "allowed_scopes": ["bob", "family"],
            "writable_scopes": ["bob", "family"], "primary": "alice"},
    # a reader grant expands the readable set but never changes who the caller is or what they can write
    "bob_reader_of_alice": {"user_scope": "bob+family",
                            "allowed_scopes": ["bob", "family", "alice"],
                            "writable_scopes": ["bob", "family"], "primary": "alice"},
    "family": {"user_scope": "family", "allowed_scopes": ["family"],
               "writable_scopes": ["family"], "primary": "alice"},
    "all": {"user_scope": "all", "allowed_scopes": ["all"], "primary": "alice"},
    # OIDC JWT: no scope claims, identity resolved from the email
    "oidc_alice": {"email": "alice@example.org", "email_verified": True},
    "oidc_bob": {"email": "bob@example.org", "email_verified": True},
}
OIDC = {"alice@example.org": ["alice", "family"], "bob@example.org": ["bob", "family"]}


@pytest.fixture
def as_caller(monkeypatch, coding, brain):
    def _set(who):
        tok = None if who is None else SimpleNamespace(claims=dict(CALLERS[who]))
        fake = lambda: tok  # noqa: E731
        monkeypatch.setattr(brain_auth, "get_access_token", fake)
        monkeypatch.setattr(coding, "get_access_token", fake)
        monkeypatch.setattr(brain, "get_access_token", fake)
        monkeypatch.setattr(brain_auth, "_email_scopes", lambda e: list(OIDC.get(e, [])))
        monkeypatch.setattr(brain_auth, "_email_lookup",
                            lambda e: (list(OIDC.get(e, [])), list(OIDC.get(e, []))))
    return _set


@pytest.fixture
def http(monkeypatch):
    """Record every outgoing request; answer 200 with a generic body."""
    seen = []

    def handler(request):
        seen.append(request)
        path = request.url.path
        if path.endswith("/v1/crm/contacts"):
            return httpx.Response(200, json={"contacts": [{"id": 1, "name": "Marco"}]})
        if "/v1/crm/contacts/" in path:
            return httpx.Response(200, json={"contact": {"id": 1, "complete_name": "Marco"}})
        if path.endswith("/v1/projects/"):
            return httpx.Response(200, json={"results": [{"slug": "x", "name": "X"}]})
        if "/v1/tasks" in path:
            return httpx.Response(200, json={"configured": True, "tasks": [], "lists": []}
                                  if request.method == "GET" else {"id": "abc123", "title": "t"})
        if "/v1/knowledge" in path:
            return httpx.Response(200, json={"data": {"blocks": []}, "status": "ok"})
        return httpx.Response(200, json={"results": [], "status": "ok", "data": "x"})

    real = httpx.AsyncClient

    def client(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real(*a, **kw)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    return seen


def run(coro):
    return asyncio.run(coro)


# ── eri-coding-mcp ───────────────────────────────────────────────────────────

CODING_TOOLS = [
    ("how_this_works", {}),
    ("list_repos", {}),
    ("query_graph", {"repo": "r", "question": "q"}),
    ("explain_node", {"repo": "r", "node": "n"}),
    ("path_between", {"repo": "r", "node_a": "a", "node_b": "b"}),
    ("affected_by", {"repo": "r", "node": "n"}),
    ("get_graph_report", {"repo": "r"}),
    ("architecture_diagram", {"repo": "r"}),
    ("log_coding_session", {"project": "p", "summary": "s"}),
    ("recall_coding_sessions", {}),
    ("search_coding_sessions", {"query": "q"}),
    ("get_project_doc", {"repo": "r"}),
    ("save_project_doc", {"repo": "r", "markdown": "m"}),
    # SPEC §67: work tickets, only with a token bound to a work space
    ("work_context", {}),
    ("list_tickets", {}),
    ("get_ticket", {"key": "ACME-1"}),
    ("create_ticket", {"project": "p", "title": "t"}),
    ("comment_ticket", {"key": "ACME-1", "body": "b"}),
    ("claim_ticket", {"key": "ACME-1"}),
    ("transition_ticket", {"key": "ACME-1", "status": "done"}),
    ("update_ticket", {"key": "ACME-1", "title": "t"}),
    ("link_ticket", {"key": "ACME-1", "kind": "pr", "ref": "x"}),
    ("wait_approval", {"approval_id": "a1"}),
    # agent ledger: the owner and the project come from the token
    ("ledger_preflight", {"project": "p", "subject": "file:a.py"}),
    ("ledger_record", {"project": "p", "subject": "file:a.py", "outcome": "failed", "approach": "a", "evidence": ["commit:abc1234"]}),
    ("ledger_search", {"project": "p", "query": "q"}),
    ("ledger_feedback", {"project": "p", "entry": 1, "helped": True}),
    ("ledger_claim", {"project": "p", "subject": "file:a.py"}),
    ("ledger_release", {"project": "p", "claim": 1}),
    ("ledger_claims", {"project": "p"}),
]


def test_every_coding_tool_is_listed_here(coding):
    """A new tool must be added to CODING_TOOLS, so the gate is tested on it."""
    import ast
    tree = ast.parse(open(os.path.join(ROOT, "eri-coding-mcp/server.py")).read())
    tools = {n.name for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
             and any(ast.unparse(d).startswith("tool(") for d in n.decorator_list)}
    assert tools == {t for t, _ in CODING_TOOLS}


@pytest.mark.parametrize("who", ["bob", "bob_reader_of_alice", "family",
                                 "oidc_bob", None])
@pytest.mark.parametrize("tool,kwargs", CODING_TOOLS)
def test_coding_tools_refuse_non_owners(coding, as_caller, http, who, tool, kwargs):
    as_caller(who)
    with pytest.raises(PermissionError):
        run(getattr(coding, tool)(**kwargs))
    assert http == []          # refused before any I/O


@pytest.mark.parametrize("who", ["alice", "oidc_alice", "all"])
def test_coding_tools_allow_owner_and_service(coding, as_caller, http, who):
    as_caller(who)
    assert "ERI Coding MCP" in run(coding.how_this_works())
    out = run(coding.recall_coding_sessions(project="p"))
    assert out.startswith("No sessions logged yet")
    assert http and http[-1].url.params["user_id"] == "alice"


def test_coding_owners_env(monkeypatch, coding, as_caller):
    monkeypatch.setattr(coding, "CODING_OWNERS", {"bob"})
    as_caller("bob")
    coding._require_owner()
    as_caller("alice")
    with pytest.raises(PermissionError):
        coding._require_owner()


@pytest.mark.parametrize("bad", ["../etc", "a/b", "..", ".hidden", "", "a\\b",
                                 "x/../../y", "/abs", "a" * 200, "re po", "repo\nx"])
def test_repo_slug_is_validated(coding, as_caller, http, bad):
    as_caller("alice")
    for tool, kw in [("query_graph", {"question": "q"}), ("explain_node", {"node": "n"}),
                     ("get_graph_report", {}), ("get_project_doc", {}),
                     ("architecture_diagram", {}),
                     ("save_project_doc", {"markdown": "m"})]:
        with pytest.raises(ValueError):
            run(getattr(coding, tool)(repo=bad, **kw))
    assert http == []


@pytest.mark.parametrize("good", ["second-brain", "my_repo.v2", "Repo1"])
def test_repo_slug_accepts_plain_slugs(coding, good):
    assert coding._safe_repo(good) == good


# ── eri-brain-mcp: owner-only global tools ───────────────────────────────────────

BRAIN_OWNER_TOOLS = [
    ("list_projects", {}),
    ("create_project", {"slug": "s", "name": "n"}),
    ("search_knowledge", {"query": "q"}),
    ("save_note", {"path": "/p", "markdown": "m"}),
    ("append_note", {"doc_id": "d", "markdown": "m"}),
]


@pytest.mark.parametrize("who", ["bob", "bob_reader_of_alice", "family",
                                 "oidc_bob", None])
@pytest.mark.parametrize("tool,kwargs", BRAIN_OWNER_TOOLS)
def test_brain_global_tools_refuse_non_owners(brain, as_caller, http, who, tool, kwargs):
    as_caller(who)
    with pytest.raises(PermissionError):
        run(getattr(brain, tool)(**kwargs))
    assert http == []


@pytest.mark.parametrize("who", ["alice", "oidc_alice", "all"])
@pytest.mark.parametrize("tool,kwargs", BRAIN_OWNER_TOOLS)
def test_brain_global_tools_allow_owner(brain, as_caller, http, who, tool, kwargs):
    as_caller(who)
    run(getattr(brain, tool)(**kwargs))
    assert len(http) == 1


# ── eri-brain-mcp: CRM sends the caller's identity ───────────────────────────────

def _uid(req):
    if req.method == "GET":
        return req.url.params.get("user_id")
    import json
    return json.loads(req.content).get("user_id")


CRM_TOOLS = [
    ("list_contacts", {}),
    ("get_contact", {"contact_id": 1}),
    ("log_interaction", {"contact_id": 1, "summary": "s"}),
    ("add_contact_note", {"contact_id": 1, "body": "b"}),
    ("create_reminder", {"contact_id": 1, "title": "t", "initial_date": "2026-10-11"}),
]


@pytest.mark.parametrize("tool,kwargs", CRM_TOOLS)
@pytest.mark.parametrize("who,requested,expected", [
    ("bob", "", "bob"),
    ("bob", "alice", "bob"),            # clamped, never the owner's CRM
    ("oidc_bob", "alice", "bob"),
    ("alice", "", "alice"),
    ("all", "", "alice"),                      # service token: default user
    ("all", "bob", "bob"),                # admin/service may target a user
])
def test_crm_tools_send_caller_identity(brain, as_caller, http, tool, kwargs,
                                        who, requested, expected):
    as_caller(who)
    run(getattr(brain, tool)(user_id=requested, **kwargs))
    assert len(http) == 1
    assert _uid(http[0]) == expected


def test_crm_tools_fail_closed_without_auth(brain, as_caller, http):
    as_caller(None)
    with pytest.raises(RuntimeError):
        run(brain.add_contact_note(contact_id=1, body="b"))
    assert http == []


# ── eri-brain-mcp: tasks are the caller's own store (SPEC §36.11) ────────────────

TASK_TOOLS = [
    ("list_task_projects", {}),
    ("list_tasks", {}),
    ("create_task", {"title": "t"}),
    ("update_task", {"task_id": "abc123", "done": True}),
]


@pytest.mark.parametrize("tool,kwargs", TASK_TOOLS)
@pytest.mark.parametrize("who,requested,expected", [
    ("bob", "", "bob"),
    ("bob", "alice", "bob"),            # clamped to herself, never the owner's tasks
    ("oidc_bob", "", "bob"),
    ("alice", "", "alice"),
    ("all", "", "alice"),               # service token: default user
    ("all", "bob", "bob"),
])
def test_task_tools_use_the_callers_own_store(brain, as_caller, http, tool, kwargs,
                                              who, requested, expected):
    as_caller(who)
    run(getattr(brain, tool)(user_id=requested, **kwargs))
    assert len(http) == 1 and "/v1/tasks" in http[0].url.path
    assert _uid(http[0]) == expected


@pytest.mark.parametrize("tool,kwargs", TASK_TOOLS)
def test_task_tools_a_reader_grant_is_not_enough(brain, as_caller, http, tool, kwargs):
    as_caller("bob_reader_of_alice")
    with pytest.raises(PermissionError):
        run(getattr(brain, tool)(user_id="alice", **kwargs))
    assert http == []


def test_task_tools_not_linked_is_an_answer(brain, as_caller, monkeypatch):
    def handler(request):
        return httpx.Response(503, json={"detail": "no task store"},
                              headers={"X-Error-Code": "tasks.not_configured"})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    as_caller("bob")
    assert "No task store is linked" in run(brain.list_tasks())


# ── the verifier: what a token carries comes from the server's verdict ───────

def _verdict(monkeypatch, data, **kw):
    """BrainTokenVerifier.verify_token on a mocked /v1/mcp-tokens/verify answer."""
    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return data

    class _C:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return _R()
    monkeypatch.setattr(brain_auth.httpx, "AsyncClient", _C)
    return run(brain_auth.BrainTokenVerifier(["mcp"], **kw).verify_token("sbmcp_x"))


def test_a_deactivated_person_keeps_no_token_here(monkeypatch):
    """H1: eri-brain-api used to answer valid:true with allowed_scopes [] (or just the shared group) for a person
    deactivated after the token was issued. No consumer may turn that into the declared scope."""
    for allowed in ([], None):
        d = {"valid": True, "name": "app-bob", "user_scope": "bob+family", "primary": "alice"}
        if allowed is not None:
            d["allowed_scopes"] = allowed
        assert _verdict(monkeypatch, d) is None, allowed


def test_token_scopes_never_falls_back_to_the_declared_scope(monkeypatch):
    tok = SimpleNamespace(claims={"user_scope": "bob+family", "allowed_scopes": [], "primary": "alice"})
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    assert brain_auth.token_scopes() is None
    with pytest.raises(RuntimeError):
        brain_auth.effective_user("bob")


def test_the_verifier_carries_writable_scopes_and_the_person(monkeypatch):
    d = {"valid": True, "name": "app-bob", "user_scope": "bob+family", "primary": "alice",
         "allowed_scopes": ["bob", "family", "alice"], "writable_scopes": ["bob", "family"]}
    claims = _verdict(monkeypatch, d).claims
    assert claims["writable_scopes"] == ["bob", "family"]
    tok = SimpleNamespace(claims=claims)
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    assert brain_auth.caller_person() == "bob"          # never claims["primary"]
    assert brain_auth.effective_writer("") == "bob"
    assert brain_auth.effective_writer("family") == "family"
    with pytest.raises(PermissionError):
        brain_auth.effective_writer("alice")           # readable through a grant, not writable


# ── eri-brain-mcp: writes follow the WRITABLE scopes (C2) ─────────────────────────

WRITE_TOOLS = [
    ("add_memory", {"content": "c"}),
    ("add_journal_entry", {"text": "t"}),
    ("add_journal_audio", {"audio_b64": "AAAA"}),
    ("log_interaction", {"contact_id": 1, "summary": "s"}),
    ("add_contact_note", {"contact_id": 1, "body": "b"}),
    ("create_reminder", {"contact_id": 1, "title": "t", "initial_date": "2026-10-11"}),
]


@pytest.mark.parametrize("tool,kwargs", WRITE_TOOLS)
def test_a_reader_grant_cannot_write_the_grantors_data(brain, as_caller, http, tool, kwargs):
    as_caller("bob_reader_of_alice")
    with pytest.raises(PermissionError):
        run(getattr(brain, tool)(user_id="alice", **kwargs))
    assert http == []


@pytest.mark.parametrize("tool,kwargs", WRITE_TOOLS)
@pytest.mark.parametrize("who,requested,expected", [
    ("bob", "", "bob"),
    ("bob_reader_of_alice", "", "bob"),
    ("bob_reader_of_alice", "family", "family"),    # a member writes the shared scope
    ("bob", "someone-else", "bob"),                # unknown target: clamped to the person, as before
    ("alice", "family", "family"),
    ("all", "bob", "bob"),
    ("oidc_bob", "", "bob"),
])
def test_writes_land_in_a_writable_scope(brain, as_caller, http, tool, kwargs, who, requested, expected):
    as_caller(who)
    run(getattr(brain, tool)(user_id=requested, **kwargs))
    assert len(http) == 1 and _uid(http[0]) == expected


@pytest.fixture
def memhttp(monkeypatch):
    """GET /v1/memories/<id> answers the owner recorded in OWNERS; other calls record and answer 200."""
    seen, owners = [], {"m-alice": "alice", "m-family": "family", "m-bob": "bob"}

    def handler(request):
        seen.append(request)
        path = request.url.path
        if request.method == "GET" and path.startswith("/v1/memories/"):
            mid = path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"user_id": owners[mid]}) if mid in owners else httpx.Response(404)
        return httpx.Response(200, json={"status": "ok"})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    return seen


def _mutations(seen):
    return [r for r in seen if r.method in ("PATCH", "DELETE")]


@pytest.mark.parametrize("who,mid,allowed", [
    ("bob", "m-bob", True),
    ("bob", "m-family", True),                  # a member of the group edits the group
    ("bob_reader_of_alice", "m-alice", False),  # reader grant: read only
    ("bob", "m-alice", False),
    ("all", "m-alice", True),
    ("alice", "m-alice", True),
])
@pytest.mark.parametrize("op", ["update", "delete"])
def test_memory_edits_follow_write_rights(brain, as_caller, memhttp, who, mid, allowed, op):
    as_caller(who)
    out = run(brain.update_memory(mid, "x") if op == "update" else brain.delete_memory(mid))
    assert bool(_mutations(memhttp)) is allowed, out


def test_a_non_member_does_not_own_the_shared_scope(brain, memhttp, monkeypatch):
    """C2: `owner == SHARED_SCOPE` was true for everybody. A token of a person outside the group can edit nothing in it."""
    tok = SimpleNamespace(claims={"user_scope": "dave", "allowed_scopes": ["dave"],
                                  "writable_scopes": ["dave"], "primary": "alice"})
    for mod in (brain_auth, brain):
        monkeypatch.setattr(mod, "get_access_token", lambda: tok)
    run(brain.delete_memory("m-family"))
    assert _mutations(memhttp) == []


def test_merged_scopes_never_exceed_the_token(brain, as_caller, monkeypatch):
    """C2: the registry's memberships of the requested person were queried with the service token. With a reader
    grant on alice, bob reached the groups alice belongs to and he does not."""
    as_caller("bob_reader_of_alice")
    queried = []

    def handler(request):
        if request.url.path == "/v1/users/":
            return httpx.Response(200, json={"results": [
                {"user_id": "alice", "memberships": ["family", "household"], "kind": "human"},
                {"user_id": "bob", "memberships": ["family"], "kind": "human"}]})
        if request.url.path.endswith("/memories/search/"):
            import json as _j
            queried.append(_j.loads(request.content)["user_id"])
        return httpx.Response(200, json={"results": []})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    brain._reg_cache["exp"] = 0
    run(brain.search_memories("q", user_id="alice"))
    assert "household" not in queried and set(queried) <= {"alice", "family"}


# ── V5: path parameters, live services, graphify argv, kiwix (audit 2026-12) ─

TRAVERSAL = ["../../v1/users/", "..", "a/../b", "x?y=1", "a b", "", "a\nb", "%2e%2e/x"]


@pytest.mark.parametrize("bad", TRAVERSAL)
@pytest.mark.parametrize("who", ["all", "alice", "bob"])
def test_ids_never_reach_a_url_unvalidated(brain, as_caller, http, who, bad):
    """An id from the model must not steer the service-token call to another eri-brain-api route."""
    as_caller(who)
    for call in (lambda: brain.update_memory(bad, "x"), lambda: brain.delete_memory(bad),
                 lambda: brain.update_task(bad, done=True)):
        with pytest.raises(ValueError):
            run(call())
    assert http == []


@pytest.mark.parametrize("name", ["../../v1/admin", "a/b", "..", "x?y"])
def test_entity_name_is_one_path_segment(brain, as_caller, http, name):
    as_caller("alice")
    try:
        run(brain.explore_entity(name))
    except ValueError:
        assert http == []
        return
    assert len(http) == 1
    raw = http[0].url.raw_path.decode().split("?")[0]
    assert raw.startswith("/v1/graph/entity/") and raw.count("/") == 4, raw


def test_a_task_ref_in_brackets_still_works(brain, as_caller, http):
    as_caller("bob")
    run(brain.update_task("[abc123]", done=True))
    assert http[0].url.path.endswith("/v1/tasks/abc123")


LIVE_TOOLS = [
    ("where_am_i", {}),
    ("where_was_i", {}),
    ("list_contacts", {}),
    ("get_contact", {"contact_id": 1}),
]


@pytest.mark.parametrize("tool,kwargs", LIVE_TOOLS)
def test_a_reader_grant_never_opens_live_position_or_contacts(brain, as_caller, http, tool, kwargs):
    as_caller("bob_reader_of_alice")
    with pytest.raises(PermissionError):
        run(getattr(brain, tool)(user_id="alice", **kwargs))
    assert http == []


@pytest.mark.parametrize("tool,kwargs", LIVE_TOOLS)
@pytest.mark.parametrize("who,requested,expected", [
    ("bob", "", "bob"), ("bob_reader_of_alice", "", "bob"), ("alice", "alice", "alice"),
    ("bob", "family", "family"), ("all", "bob", "bob"), ("oidc_bob", "", "bob"),
])
def test_live_services_for_the_callers_own_scopes(brain, as_caller, http, tool, kwargs, who, requested, expected):
    as_caller(who)
    try:
        run(getattr(brain, tool)(user_id=requested, **kwargs))
    except Exception as e:      # the canned reply is not a GPS payload: only the request matters here
        assert not isinstance(e, PermissionError)
    assert http and _uid(http[0]) == expected


def test_upstream_error_text_is_not_reflected(brain, as_caller, monkeypatch):
    def handler(request):
        return httpx.Response(500, text="SECRET-INTERNAL-DETAIL")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **{**kw, "transport": httpx.MockTransport(handler)}))
    as_caller("all")
    assert "SECRET" not in run(brain.update_memory("m1", "x"))
    assert "SECRET" not in run(brain.delete_memory("m1"))


@pytest.fixture
def space_agent(monkeypatch, coding):
    tok = SimpleNamespace(token="sbmcp_agent", claims={"user_scope": "w-x", "allowed_scopes": ["w-x"],
                          "space_id": "ws_1", "created_by": "alice", "primary": "alice"})
    monkeypatch.setattr(coding, "get_access_token", lambda: tok)
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)


AGENT_ID_TOOLS = [
    ("get_ticket", {"key": "../../v1/x"}), ("comment_ticket", {"key": "a/b", "body": "b"}),
    ("claim_ticket", {"key": ".."}), ("transition_ticket", {"key": "../x", "status": "done"}),
    ("update_ticket", {"key": "x?y", "title": "t"}), ("link_ticket", {"key": "a/../b", "kind": "pr", "ref": "r"}),
    ("wait_approval", {"approval_id": "../../v1/me"}),
]


@pytest.mark.parametrize("tool,kwargs", AGENT_ID_TOOLS)
def test_ticket_ids_cannot_steer_the_agent_bearer(coding, space_agent, http, tool, kwargs):
    with pytest.raises(ValueError):
        run(getattr(coding, tool)(**kwargs))
    assert http == []


def test_a_real_ticket_key_still_goes_through(coding, space_agent, http):
    run(coding.get_ticket("ACME-12"))
    assert http[0].url.path == "/v1/work/agent/tickets/ACME-12"


@pytest.mark.parametrize("tool,kwargs", [
    ("query_graph", {"question": "--graph /etc/passwd"}),
    ("explain_node", {"node": "--help"}),
    ("path_between", {"node_a": "ok", "node_b": " -x"}),
    ("affected_by", {"node": "--depth"}),
])
def test_graphify_positionals_cannot_be_options(coding, as_caller, monkeypatch, tmp_path, tool, kwargs):
    as_caller("alice")
    g = tmp_path / "r.json"
    g.write_text("{}")
    monkeypatch.setattr(coding, "_graph_path", lambda repo: str(g))
    ran = []
    monkeypatch.setattr(coding.subprocess, "run", lambda *a, **k: ran.append(a) or SimpleNamespace(
        stdout="ok", stderr="", returncode=0))
    with pytest.raises(ValueError):
        run(getattr(coding, tool)(repo="r", **kwargs))
    assert ran == []
    # an ordinary label still runs
    run(coding.explain_node(repo="r", node="Server.handle"))
    assert ran


# ── eri-brain-mcp: the source of a write is the verified token, not what the client says ─────────────────

@pytest.mark.parametrize("tool,kwargs", [("add_memory", {"content": "c"}), ("add_journal_entry", {"text": "t"})])
def test_source_ui_is_pinned_to_the_token_name(monkeypatch, brain, http, tool, kwargs):
    import json as _json
    tok = SimpleNamespace(client_id="Nova Laptop", claims=dict(CALLERS["alice"]))
    monkeypatch.setattr(brain_auth, "get_access_token", lambda: tok)
    monkeypatch.setattr(brain, "get_access_token", lambda: tok, raising=False)
    run(getattr(brain, tool)(source_ui="app", **kwargs))
    body = _json.loads(http[0].content)
    sent = body.get("source_ui") or (body.get("metadata") or {}).get("source_ui")
    assert sent == "mcp:nova-laptop"
