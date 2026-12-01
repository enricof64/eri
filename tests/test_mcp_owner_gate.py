# SPDX-License-Identifier: AGPL-3.0-only
"""MCP servers: owner-only tools and per-caller CRM identity.

Multi-user audit 2026-10-11, findings 6 and 7:
  - eri-coding-mcp: every tool is the owner's (repo graphs, coding-session
    journal, SiYuan "Projects" docs). A family member with a valid token or
    OIDC login must be refused; `repo` must not escape GRAPHS_DIR/REPOS_DIR.
  - mem0-mcp: the non-user-scoped layers (project registry, SiYuan wiki)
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
    return _load("brain_mcp_server", "mem0-mcp/server.py")


# Token shapes as BrainTokenVerifier builds them (registry-expanded scopes).
CALLERS = {
    "alice": {"user_scope": "alice", "allowed_scopes": ["alice", "family"], "primary": "alice"},
    "bob": {"user_scope": "bob", "allowed_scopes": ["bob", "family"], "primary": "bob"},
    # a reader grant expands the set but never changes who the caller is
    "bob_reader_of_alice": {"user_scope": "bob",
                                "allowed_scopes": ["bob", "family", "alice"],
                                "primary": "bob"},
    "family": {"user_scope": "family", "allowed_scopes": ["family"], "primary": "family"},
    "all": {"user_scope": "all", "allowed_scopes": [], "primary": ""},
    # OIDC JWT: no scope claims, identity resolved from the email
    "oidc_alice": {"email": "alice@example.org"},
    "oidc_bob": {"email": "bob@example.org"},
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
]


def test_every_coding_tool_is_listed_here(coding):
    """A new tool must be added to CODING_TOOLS, so the gate is tested on it."""
    import ast
    tree = ast.parse(open(os.path.join(ROOT, "eri-coding-mcp/server.py")).read())
    tools = {n.name for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
             and any(ast.unparse(d) == "mcp.tool()" for d in n.decorator_list)}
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


# ── mem0-mcp: owner-only global tools ───────────────────────────────────────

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


# ── mem0-mcp: CRM sends the caller's identity ───────────────────────────────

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


# ── mem0-mcp: tasks are the caller's own store (SPEC §36.11) ────────────────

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
