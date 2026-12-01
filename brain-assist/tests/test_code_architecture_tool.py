# SPDX-License-Identifier: AGPL-3.0-only
"""code_architecture tool tests: draw project architecture as Mermaid.

Tests the code_architecture tool with monkeypatched graph.call, work.projects
and a conversation context for artifact creation.
"""
import asyncio
import json

import pytest

from conftest import bearer

from assist.auth import Principal
from assist.tools import ToolContext, REGISTRY

H = bearer("sbmcp_alice")


def run(c):
    """Run an async function."""
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _setup_graph_env(monkeypatch):
    """Set up CODE_GRAPH_MCP_URL so graph.cfg()['url'] is truthy."""
    monkeypatch.setenv("CODE_GRAPH_MCP_URL", "http://graph.example/mcp")
    monkeypatch.setenv("CODE_GRAPH_MCP_TOKEN_FILE", "/dev/null")


def test_tool_is_registered():
    """The code_architecture tool is registered."""
    assert "code_architecture" in REGISTRY
    tool = REGISTRY["code_architecture"]
    assert tool.name == "code_architecture"
    assert "architecture" in tool.description.lower()
    assert "project" in tool.parameters["properties"]
    assert tool.timeout_s == 30


def test_workspace_with_known_project(monkeypatch):
    """In a work space, resolve a project and call graph with the right args."""
    from assist.code import graph, work
    from assist import spaces

    # Fake work.projects
    async def fake_projects(p):
        return [
            {
                "id": "pr_x", "name": "Acme Shop", "slug": "acme-shop",
                "primary": {"repo": "shop"},
                "code_paths": [],
                "graph_repo": ""
            }
        ]
    monkeypatch.setattr(work, "projects", fake_projects)

    # Fake graph.call
    async def fake_call(tool, args, timeout=None, max_chars=None):
        assert tool == "architecture_diagram"
        assert args["repo"] == "shop"
        assert args["level"] == "services"
        assert args["format"] == "json"
        assert "scope" not in args
        return json.dumps({
            "available": True, "repo": "shop", "level": "services",
            "mermaid": "flowchart LR\n  s_web[\"web\"]\n  s_api[\"api\"]\n  s_web --> s_api\n",
            "details": {
                "s_api": {
                    "kind": "service", "label": "api",
                    "drill": {"level": "modules", "scope": "api"}
                }
            },
            "stats": {"nodes": 2, "truncated": False}
        })
    monkeypatch.setattr(graph, "call", fake_call)

    # Create a principal with a work space
    space = spaces.SpaceContext(
        id="ws_test", scope_id="sp_test", agent_scope="", name="TestSpace",
        code=True
    )
    principal = Principal(
        user_id="testuser", scopes=("testspace",), token_name="t",
        declared_scope="testspace", space=space
    )

    ctx = ToolContext(
        principal=principal,
        user_text="",
        conversation={"id": "conv_test", "owner": "testuser"}
    )

    tool = REGISTRY["code_architecture"]
    result = run(tool.handler(ctx, {"project": "Acme Shop", "level": "services"}))

    assert "Artifact" in result and "created (mermaid" in result
    assert "api: level=modules scope=api" in result
    assert len(ctx.artifacts) == 1
    art = ctx.artifacts[0]
    assert art["type"] == "mermaid"
    assert "Acme Shop" in art["title"]


def test_workspace_project_slug_matching(monkeypatch):
    """Projects are matched by name, slug, graph_repo, or repo (substring then exact)."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [
            {"id": "pr_a", "name": "Web UI", "slug": "web-ui", "primary": {"repo": "ui"},
             "code_paths": [], "graph_repo": ""},
            {"id": "pr_b", "name": "API Server", "slug": "api-server", "primary": {"repo": "api"},
             "code_paths": [], "graph_repo": ""},
        ]
    monkeypatch.setattr(work, "projects", fake_projects)

    call_args = []
    async def fake_call(tool, args, timeout=None, max_chars=None):
        call_args.append(args)
        return json.dumps({
            "available": True, "mermaid": "", "details": {}, "stats": {"nodes": 0}
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws_test", scope_id="sp_test", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)

    tool = REGISTRY["code_architecture"]

    # Match by slug (exact)
    call_args.clear()
    run(tool.handler(ctx, {"project": "api-server"}))
    assert call_args[0]["repo"] == "api"

    # Match by substring
    call_args.clear()
    run(tool.handler(ctx, {"project": "web"}))
    assert call_args[0]["repo"] == "ui"


def test_workspace_unknown_project_lists_available(monkeypatch):
    """Unknown project returns a list of available projects."""
    from assist.code import work
    from assist import spaces

    async def fake_projects(p):
        return [
            {"id": "pr_a", "name": "Project A", "slug": "proj-a",
             "primary": {}, "code_paths": [], "graph_repo": ""},
        ]
    monkeypatch.setattr(work, "projects", fake_projects)

    space = spaces.SpaceContext(
        id="ws_test", scope_id="sp_test", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "NonExistent"}))

    assert "not found" in result.lower() or "available" in result.lower()
    assert "Project A" in result


def _space_principal(code=True):
    from assist import spaces
    sp = spaces.SpaceContext(id="ws_acme", scope_id="work:acme", agent_scope="agent:acme", code=code)
    return Principal(user_id="alice", scopes=("work:acme",), token_name="t",
                     declared_scope="work:acme", space=sp)


def test_offered_only_in_a_work_space_with_eri_code():
    """Like the ticket tools: never in the personal block, never to a closed
    channel profile, and only where the person may use ERI Code."""
    from assist.tools import code_arch
    personal = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    assert code_arch.offer(personal, None) == []
    assert code_arch.offer(_space_principal(code=False), None) == []
    assert code_arch.offer(_space_principal(), ["ask_brain"]) == []
    assert code_arch.offer(_space_principal(), None) == ["code_architecture"]


def test_personal_space_is_refused(monkeypatch):
    """Called without a work space (not offered there anyway): refused."""
    personal = Principal(user_id="alice", scopes=("alice",), token_name="t", declared_scope="alice")
    result = run(REGISTRY["code_architecture"].handler(ToolContext(principal=personal), {"project": "repo"}))
    assert "work space" in result


def test_graph_not_configured(monkeypatch):
    """If graph is not configured, return a message."""
    from assist.code import work

    async def fake_projects(p):
        return [{"id": "pr_x", "name": "Acme Shop", "slug": "acme-shop", "primary": {"repo": "shop"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)
    monkeypatch.setenv("CODE_GRAPH_MCP_URL", "")
    ctx = ToolContext(principal=_space_principal())
    result = run(REGISTRY["code_architecture"].handler(ctx, {"project": "acme shop"}))
    assert "not configured" in result.lower()


def test_graph_unavailable(monkeypatch):
    """If graph.call fails, return a soft error."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        raise graph.GraphError("timeout")
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))
    assert "did not answer" in result.lower()


def test_diagram_not_available_with_reason(monkeypatch):
    """When available=false, show the reason."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        return json.dumps({"available": False, "reason": "no_compose"})
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))
    assert "docker-compose" in result.lower() or "modules" in result.lower()


def test_scope_parameter_passed_to_graph(monkeypatch):
    """The scope parameter is passed to graph.call for modules/files."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    call_args = []
    async def fake_call(tool, args, timeout=None, max_chars=None):
        call_args.append(args)
        return json.dumps({
            "available": True, "mermaid": "", "details": {}, "stats": {"nodes": 0}
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    # With scope
    call_args.clear()
    run(tool.handler(ctx, {"project": "P", "level": "modules", "scope": "api"}))
    assert call_args[0]["scope"] == "api"
    assert call_args[0]["level"] == "modules"

    # Without scope for services (level="services" → scope not passed)
    call_args.clear()
    run(tool.handler(ctx, {"project": "P", "level": "services"}))
    assert "scope" not in call_args[0]


def test_bad_scope_rejected(monkeypatch):
    """Scopes with ".." or "." are rejected without calling graph."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    call_count = [0]
    async def fake_call(tool, args, timeout=None, max_chars=None):
        call_count[0] += 1
        return json.dumps({"available": True, "mermaid": "", "details": {}, "stats": {}})
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    # Bad scope should be rejected
    result = run(tool.handler(ctx, {"project": "P", "level": "modules", "scope": ".."}))
    assert call_count[0] == 0
    assert "invalid" in result.lower() or "scope" in result.lower()


def test_no_conversation_returns_fenced_mermaid(monkeypatch):
    """Without a conversation, the mermaid is returned in a fenced block."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        return json.dumps({
            "available": True, "mermaid": "flowchart LR\n  A --> B\n",
            "details": {}, "stats": {"nodes": 2}
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    # No conversation
    ctx = ToolContext(principal=principal)
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))

    assert "```mermaid" in result
    assert "A --> B" in result
    assert "```" in result
    assert len(ctx.artifacts) == 0  # No artifact created


def test_drillable_nodes_listed(monkeypatch):
    """Nodes with drill info are listed in the result."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        return json.dumps({
            "available": True, "mermaid": "flowchart LR\n  A --> B\n", "stats": {"nodes": 3},
            "details": {
                "s_api": {
                    "label": "API", "kind": "service",
                    "drill": {"level": "modules", "scope": "api"}
                },
                "s_web": {"label": "Web", "kind": "service"},
                "m_auth": {
                    "label": "Auth module", "kind": "module",
                    "drill": {"level": "files", "scope": "api/auth"}
                }
            }
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal, conversation={"id": "c", "owner": "u"})
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))

    assert "Openable nodes:" in result
    assert "API: level=modules scope=api" in result
    assert "Auth module: level=files scope=api/auth" in result


def test_truncated_diagram_noted(monkeypatch):
    """If truncated=true in stats, a note is added."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        return json.dumps({
            "available": True, "mermaid": "flowchart LR\n  A --> B\n", "details": {}, "stats": {
                "nodes": 50, "total_nodes": 150, "truncated": True
            }
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal, conversation={"id": "c", "owner": "u"})
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))

    assert "truncated" in result.lower()
    assert "50" in result and "150" in result


def test_fallback_to_code_graph_noted(monkeypatch):
    """When fallback=code_graph, a note explains the diagram is from code modules."""
    from assist.code import graph, work
    from assist import spaces

    async def fake_projects(p):
        return [{"id": "pr", "name": "P", "slug": "p", "primary": {"repo": "r"},
                 "code_paths": [], "graph_repo": ""}]
    monkeypatch.setattr(work, "projects", fake_projects)

    async def fake_call(tool, args, timeout=None, max_chars=None):
        return json.dumps({
            "available": True, "mermaid": "flowchart LR\n  m_api[\"api\"]\n  m_web[\"web\"]\n",
            "details": {
                "m_api": {"kind": "module", "label": "api", "path": "api"},
                "m_web": {"kind": "module", "label": "web", "path": "web"}
            },
            "stats": {"nodes": 2},
            "fallback": "code_graph"
        })
    monkeypatch.setattr(graph, "call", fake_call)

    space = spaces.SpaceContext(
        id="ws", scope_id="sp", agent_scope="", code=True
    )
    principal = Principal(
        user_id="u", scopes=("s",), token_name="t", declared_scope="s", space=space
    )
    ctx = ToolContext(principal=principal, conversation={"id": "c", "owner": "u"})
    tool = REGISTRY["code_architecture"]

    result = run(tool.handler(ctx, {"project": "P"}))

    assert "docker-compose" in result.lower()
    assert "code modules" in result.lower()
