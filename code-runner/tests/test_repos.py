# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §28: clone sessions, fetch before the worktree, the sandbox's code
graph tools (runner side, MCP answered by a mock transport)."""
import asyncio
import json
import os

import httpx
import pytest

from code_runner import config, graph, modes, workspace
from code_runner.engine import PI_TOOLS, PiEngine
from code_runner.forges import Forge
from code_runner.paths import PathError

from conftest import make_repo, requires_git, sh
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, llm_end, manager_with, text

pytestmark = requires_git


def bare_remote(tmp_path, owner="acme", repo="demo-repo"):
    """A bare repo at <tmp>/forge/<owner>/<repo>.git with one commit on main."""
    src = make_repo(str(tmp_path / "src"))
    dst = tmp_path / "forge" / owner / f"{repo}.git"
    os.makedirs(dst.parent, exist_ok=True)
    sh("git", "clone", "-q", "--bare", src, str(dst))
    return str(tmp_path / "forge"), src, str(dst)


def forge_dict(base, owner="acme", repo="demo-repo", token="x" * 20):
    return {"provider": "forgejo", "api_url": "http://forgejo.invalid/api/v1", "git_url": f"file://{base}",
            "public_url": "https://forgejo.example.org", "token": token, "username": "alice",
            "owner": owner, "repo": repo}


# ── workspace: clone / fetch ────────────────────────────────────────────────

def test_clone_repo_sets_public_origin_and_no_token(env, tmp_path):
    base, _src, _ = bare_remote(tmp_path)
    f = Forge(**forge_dict(base))
    path = workspace.clone_repo("demo-repo", f)
    assert os.path.isdir(os.path.join(path, ".git"))
    assert os.path.isfile(os.path.join(path, "README.md"))
    url = sh("git", "-C", path, "remote", "get-url", "origin").strip()
    assert url == "https://forgejo.example.org/acme/demo-repo.git"
    cfg = open(os.path.join(path, ".git", "config")).read()
    assert "credential-placeholder" not in cfg and "extraheader" not in cfg.lower()


def test_clone_refuses_existing_and_bad_names(env, tmp_path):
    base, _src, _ = bare_remote(tmp_path)
    f = Forge(**forge_dict(base))
    os.mkdir(env["root"] / "demo-repo")
    with pytest.raises(PathError) as e:
        workspace.clone_repo("demo-repo", f)
    assert e.value.code == "workspace.exists"
    for bad in ("../x", ".hidden", "wt-code-x", "x.git", ""):
        with pytest.raises(PathError):
            workspace.clone_repo(bad, f)


def test_clone_failure_leaves_nothing_and_redacts(env, tmp_path):
    f = Forge(**forge_dict(str(tmp_path / "nowhere")))
    with pytest.raises(workspace.GitError) as e:
        workspace.clone_repo("demo-repo", f)
    assert "credential-placeholder" not in str(e.value)
    assert not os.path.exists(env["root"] / "demo-repo")


def test_fetch_remote_updates_tracking_refs(env, tmp_path):
    base, src, bare = bare_remote(tmp_path)
    local = str(env["root"] / "demo-repo")
    sh("git", "clone", "-q", bare, local)
    # a new commit lands on the forge after the local clone
    with open(os.path.join(src, "new.txt"), "w") as fh:
        fh.write("new\n")
    sh("git", "-C", src, "add", "-A")
    sh("git", "-C", src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "new")
    sh("git", "-C", src, "push", "-q", bare, "main")
    head = sh("git", "-C", src, "rev-parse", "HEAD").strip()
    out = workspace.fetch_remote(local, Forge(**forge_dict(base)))
    assert out == {"ok": True}
    assert sh("git", "-C", local, "rev-parse", "origin/main").strip() == head
    assert workspace.remote_branch(local, "main") == "origin/main"
    assert workspace.remote_branch(local, "nope") is None


def test_fetch_remote_without_forge_uses_origin_and_never_raises(env, tmp_path):
    _base, _src, bare = bare_remote(tmp_path)
    local = str(env["root"] / "demo-repo")
    sh("git", "clone", "-q", bare, local)
    assert workspace.fetch_remote(local)["ok"] is True
    make_repo(str(env["root"] / "noremote"))
    assert workspace.fetch_remote(str(env["root"] / "noremote")) == {"ok": False, "error": "no origin remote"}


# ── sessions: clone mode, fetch, graph_repo ─────────────────────────────────

def _one_turn():
    return ScriptPipe([[text("fatto"), llm_end(), SETTLED]])


def test_clone_session_becomes_worktree(env, tmp_path):
    base, _src, _ = bare_remote(tmp_path)

    async def go():
        m = manager_with([_one_turn()])
        sess = await m.create("alice", "clone", "aggiungi un test", "eri-nothink", MODELS,
                              clone={"name": "demo-repo", "forge": forge_dict(base)})
        await finished_run(sess)
        return m, sess
    m, sess = asyncio.run(go())
    assert sess.ws.mode == "worktree"
    assert sess.ws.repo.endswith("/demo-repo")
    assert os.path.isdir(sess.ws.path) and os.path.basename(sess.ws.path).startswith("wt-code-demo-repo-")
    pub = sess.public()
    assert pub["cloned"] == {"repo": "acme/demo-repo", "provider": "forgejo", "path": "demo-repo"}
    assert pub["graph_repo"] == "demo-repo"
    assert pub["remotes"] == [{"name": "origin", "url": "https://forgejo.example.org/acme/demo-repo.git"}]
    ev = [e for e in sess.events if e["type"] == "clone"]
    assert ev and "token" not in json.dumps(sess.events)
    for dirpath, _d, files in os.walk(m._dir(sess.id)):
        for fn in files:
            with open(os.path.join(dirpath, fn), errors="ignore") as fh:
                assert "credential-placeholder" not in fh.read()


def test_clone_needs_owner_and_repo(env):
    async def go():
        m = manager_with([])
        await m.create("alice", "clone", "x", "eri-nothink", MODELS, clone={"name": "x"})
    with pytest.raises(ValueError):
        asyncio.run(go())


def test_worktree_with_fetch_starts_from_origin(env, tmp_path):
    base, src, bare = bare_remote(tmp_path)
    local = str(env["root"] / "demo-repo")
    sh("git", "clone", "-q", bare, local)
    with open(os.path.join(src, "fresh.txt"), "w") as fh:
        fh.write("fresh\n")
    sh("git", "-C", src, "add", "-A")
    sh("git", "-C", src, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "fresh")
    sh("git", "-C", src, "push", "-q", bare, "main")
    head = sh("git", "-C", src, "rev-parse", "HEAD").strip()

    async def go():
        m = manager_with([_one_turn()])
        sess = await m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="demo-repo",
                              fetch=True, fetch_forge=forge_dict(base), graph_repo="Demo-Repo")
        await finished_run(sess)
        return sess
    sess = asyncio.run(go())
    assert sess.ws.base == head
    assert os.path.isfile(os.path.join(sess.ws.path, "fresh.txt"))
    assert sess.public()["fetch"] == {"ok": True}
    assert sess.public()["graph_repo"] == "demo-repo"
    assert [e for e in sess.events if e["type"] == "fetch"][0]["ok"] is True


def test_worktree_fetch_failure_is_not_fatal(env, tmp_path):
    make_repo(str(env["root"] / "demo"))

    async def go():
        m = manager_with([_one_turn()])
        sess = await m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="demo", fetch=True)
        await finished_run(sess)
        return sess
    sess = asyncio.run(go())
    assert sess.public()["fetch"]["ok"] is False
    assert sess.last_outcome == "ok"


# ── graph tools ─────────────────────────────────────────────────────────────

def mcp_transport(calls, answer="graph says hi", status=200, sse=False, error=False):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append({"method": body.get("method"), "params": body.get("params"),
                      "auth": request.headers.get("authorization"), "sid": request.headers.get("mcp-session-id")})
        if status != 200:
            return httpx.Response(status)
        if body.get("method") == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {
                "protocolVersion": graph.PROTOCOL_VERSION, "capabilities": {}}}, headers={"mcp-session-id": "S1"})
        if "id" not in body:
            return httpx.Response(202)
        res = {"content": [{"type": "text", "text": answer}], "isError": error}
        msg = {"jsonrpc": "2.0", "id": body["id"], "result": res}
        if sse:
            return httpx.Response(200, text=f"event: message\ndata: {json.dumps(msg)}\n\n",
                                  headers={"content-type": "text/event-stream"})
        return httpx.Response(200, json=msg)
    return httpx.MockTransport(handler)


@pytest.fixture
def graph_env(env, tmp_path, monkeypatch):
    tok = tmp_path / "graph-token"
    tok.write_text("g" * 24 + "\n")
    monkeypatch.setenv("CODE_GRAPH_MCP_URL", "http://eri-coding-mcp:8766/mcp")
    monkeypatch.setenv("CODE_GRAPH_MCP_TOKEN_FILE", str(tok))
    config.reset()
    graph._SESSION.update(id=None, at=0.0, url="")
    yield env
    graph._SESSION.update(id=None, at=0.0, url="")


def test_build_call_maps_ops_and_defaults():
    assert graph.build_call({"op": "query", "question": "auth?"}, "demo-app", "alice") == (
        "query_graph", {"repo": "demo-app", "question": "auth?", "budget": 1500})
    assert graph.build_call({"op": "affected", "node": "x", "depth": 9}, "r", "alice")[1]["depth"] == 4
    assert graph.build_call({"op": "sessions"}, "r", "alice") == (
        "recall_coding_sessions", {"project": "r", "user_id": "alice", "limit": 5})
    assert graph.build_call({"op": "sessions", "query": "bug"}, "r", "alice")[0] == "search_coding_sessions"
    assert graph.build_call({"op": "repos"}, "", "alice") == ("list_repos", {})
    for bad in ({"op": "save_project_doc"}, {"op": "query"}, {"op": "query", "question": "q", "repo": "../x"}):
        with pytest.raises(graph.GraphError):
            graph.build_call(bad, "r", "alice")


def test_execute_calls_mcp_with_file_token(graph_env):
    calls = []
    out = asyncio.run(graph.execute({"op": "query", "question": "come funziona l'auth?"}, "demo-app",
                                    "alice", transport=mcp_transport(calls, sse=True)))
    assert out == {"ok": True, "output": "graph says hi"}
    assert [c["method"] for c in calls] == ["initialize", "notifications/initialized", "tools/call"]
    assert all(c["auth"] == "Bearer " + "g" * 24 for c in calls)
    assert calls[2]["sid"] == "S1"
    assert calls[2]["params"]["name"] == "query_graph"
    assert calls[2]["params"]["arguments"]["repo"] == "demo-app"


def test_execute_errors_are_answers(graph_env):
    out = asyncio.run(graph.execute({"op": "query", "question": "q"}, "r", "alice",
                                    transport=mcp_transport([], status=401)))
    assert out["ok"] is False and "token" in out["error"]
    out = asyncio.run(graph.execute({"op": "report"}, "r", "alice",
                                    transport=mcp_transport([], answer="boom", error=True)))
    assert out == {"ok": False, "error": "boom"}


def test_execute_not_configured(env):
    out = asyncio.run(graph.execute({"op": "repos"}, "", "alice"))
    assert out["ok"] is False and "CODE_GRAPH_MCP_URL" in out["error"]


def test_graph_token_not_in_settings_repr(graph_env):
    assert "g" * 24 not in repr(config.settings())


def test_engine_normalizes_graph_requests():
    eng = PiEngine(None)
    ev = {"type": "extension_ui_request", "id": "q1", "method": "input", "title": "eri.graph",
          "placeholder": json.dumps({"op": "query", "question": "x"})}
    assert eng.normalize(ev) == [{"kind": "graph_request", "id": "q1", "req": {"op": "query", "question": "x"}}]
    for t in ("graph_query", "graph_affected", "coding_sessions"):
        assert t in PI_TOOLS.split(",")


def test_plan_mode_allows_graph_tools():
    assert modes.plan_decide("graph_query", {"question": "x"}, "c") == (True, "")
    assert modes.plan_decide("coding_sessions", {}, "c") == (True, "")


def test_session_answers_graph_request(graph_env, monkeypatch):
    make_repo(str(graph_env["root"] / "demo-app"))
    seen = {}

    async def fake_execute(req, default_repo, owner, s=None, transport=None, session_id=None, turn_id=None):
        seen["sid"], seen["turn"] = session_id, turn_id
        seen.update(req=req, repo=default_repo, owner=owner)
        return {"ok": True, "output": "nodi: auth.py"}
    monkeypatch.setattr(graph, "execute", fake_execute)
    greq = {"type": "extension_ui_request", "id": "g1", "method": "input", "title": "eri.graph",
            "placeholder": json.dumps({"op": "query", "question": "auth?"})}
    pipe = ScriptPipe([[greq], [text("ok"), llm_end(), SETTLED]])

    async def go():
        m = manager_with([pipe])
        sess = await m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="demo-app")
        await finished_run(sess)
        return sess
    asyncio.run(go())
    assert {k: seen[k] for k in ("req", "repo", "owner")} == {"req": {"op": "query", "question": "auth?"}, "repo": "demo-app", "owner": "alice"}
    assert seen["sid"] and seen["turn"]          # SPEC 781.3: the docs budget follows the ERI Code session and prompt run
    assert pipe.answers[0] == {"ok": True, "output": "nodi: auth.py"}


def test_build_call_architecture():
    """ticket #10: graph_architecture → architecture_diagram as Mermaid text."""
    assert graph.build_call({"op": "architecture"}, "shop", "alice") == (
        "architecture_diagram", {"repo": "shop", "level": "services", "format": "mermaid"})
    assert graph.build_call({"op": "architecture", "level": "files", "scope": "/web/app/"}, "shop", "alice") == (
        "architecture_diagram", {"repo": "shop", "level": "files", "format": "mermaid", "scope": "web/app"})
    assert "scope" not in graph.build_call({"op": "architecture", "scope": "web"}, "shop", "alice")[1]
    for bad in ({"level": "everything"}, {"level": "files", "scope": "../etc"}, {"level": "modules", "scope": "a b"}):
        with pytest.raises(graph.GraphError):
            graph.build_call({"op": "architecture", **bad}, "shop", "alice")


def test_build_call_docs_search():
    """Offline docs search (Kiwix): query required, source and limit optional."""
    assert graph.build_call({"op": "docs_search", "query": "docker basics"}, "", "alice") == (
        "search_offline_docs", {"query": "docker basics", "limit": 3})
    assert graph.build_call({"op": "docs_search", "query": "auth", "limit": 4}, "", "alice")[1]["limit"] == 4
    assert graph.build_call({"op": "docs_search", "query": "q", "limit": 99}, "", "alice")[1]["limit"] == 4  # clamped (SPEC 781.3)
    assert graph.build_call({"op": "docs_search", "query": "q", "limit": 0}, "", "alice")[1]["limit"] == 1  # clamped
    assert graph.build_call({"op": "docs_search", "query": "q", "source": "python"}, "", "alice")[1] == {
        "query": "q", "source": "python", "limit": 3}
    assert graph.build_call({"op": "docs_search", "query": "q", "lang": "kotlin", "kind": "qa"}, "", "alice")[1] == {
        "query": "q", "limit": 3, "lang": "kotlin", "kind": "qa"}
    assert "source" not in graph.build_call({"op": "docs_search", "query": "q", "source": ""}, "", "alice")[1]
    for bad in ({"op": "docs_search"}, {"op": "docs_search", "query": ""}):
        with pytest.raises(graph.GraphError):
            graph.build_call(bad, "", "alice")


def test_build_call_docs_open():
    """Local docs index (SPEC 781): id required, part optional, max_chars clamped to 500-4000."""
    assert graph.build_call({"op": "docs_open", "id": "so:69097765"}, "", "alice") == (
        "docs_open", {"id": "so:69097765", "max_chars": 2000})
    assert graph.build_call({"op": "docs_open", "id": "x", "part": "next", "max_chars": 99999}, "", "alice")[1] == {
        "id": "x", "part": "next", "max_chars": 4000}
    assert graph.build_call({"op": "docs_open", "id": "x", "max_chars": 3}, "", "alice")[1]["max_chars"] == 500
    with pytest.raises(graph.GraphError):
        graph.build_call({"op": "docs_open"}, "", "alice")


def test_build_call_docs_read():
    """Offline docs read (Kiwix): path required, max_chars optional, path validation."""
    assert graph.build_call({"op": "docs_read", "path": "docs/index.html"}, "", "alice") == (
        "read_offline_doc", {"path": "docs/index.html", "max_chars": 8000})
    assert graph.build_call({"op": "docs_read", "path": "x", "max_chars": 12000}, "", "alice")[1]["max_chars"] == 12000
    assert graph.build_call({"op": "docs_read", "path": "x", "max_chars": 50000}, "", "alice")[1]["max_chars"] == 12000  # clamped
    assert graph.build_call({"op": "docs_read", "path": "x", "max_chars": 200}, "", "alice")[1]["max_chars"] == 500  # clamped
    with pytest.raises(graph.GraphError) as exc:
        graph.build_call({"op": "docs_read", "path": "../etc/passwd"}, "", "alice")
    assert "invalid docs path" in str(exc.value)
    for bad in ({"op": "docs_read"}, {"op": "docs_read", "path": ""}):
        with pytest.raises(graph.GraphError):
            graph.build_call(bad, "", "alice")


def test_execute_docs_search_not_enabled(graph_env):
    """When the MCP doesn't have KIWIX_URL, docs_search returns a friendly error."""
    out = asyncio.run(graph.execute({"op": "docs_search", "query": "python"}, "", "alice",
                                    transport=mcp_transport([], answer="Unknown tool: search_offline_docs", error=True)))
    # error answer with tool name or "unknown tool" → "not enabled"
    assert out["ok"] is False and "offline docs are not enabled" in out["error"]


def test_plan_mode_allows_docs_tools():
    """Docs search and read are read-only, so allowed in Plan mode."""
    assert modes.plan_decide("docs_search", {"query": "x"}, "c") == (True, "")
    assert modes.plan_decide("docs_read", {"path": "x"}, "c") == (True, "")
    assert modes.plan_decide("docs_open", {"id": "so:1"}, "c") == (True, "")


def test_call_tool_sends_session_and_turn_headers(graph_env):
    """The MCP session is shared by every sandbox; the docs budget keys come in headers (SPEC 781.3)."""
    seen = []

    def handler(req):
        seen.append({k.lower(): v for k, v in req.headers.items()})
        body = json.loads(req.content or b"{}")
        if body.get("method") == "tools/call":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {"content": [{"type": "text", "text": "ok"}]}},
                                  headers={"mcp-session-id": "shared"})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {}}, headers={"mcp-session-id": "shared"})
    out = asyncio.run(graph.execute({"op": "docs_search", "query": "x"}, "", "alice", session_id="sess-A", turn_id="t1",
                                    transport=httpx.MockTransport(handler)))
    assert out == {"ok": True, "output": "ok"}
    call = [h for h in seen if h.get("x-eri-session")][-1]
    assert call["x-eri-session"] == "sess-A" and call["x-eri-turn"] == "t1" and call["mcp-session-id"] == "shared"


def test_runner_appends_the_docs_sources_footer(graph_env):
    """SPEC 781.7 end to end through the pump: a docs tool result in the run -> `Sources:` after the last text."""
    from code_runner.docs_sources import DocsLedger  # noqa: F401  (module must import)
    hit = ("docs_search \"cancel\" -> 1 result [mode: hybrid; budget: 1/4 searches]\n"
           "1. id=so:5  Stack Overflow, qa, answer, accepted, +87, 2021, CC BY-SA 4.0, by Ann  [copy: ask (<=6 lines of code, say where it comes from)]\n"
           "   https://stackoverflow.com/questions/5\n   Call ensureActive().")
    make_repo(str(graph_env["root"] / "demo-app"))
    pipe = ScriptPipe([[{"type": "tool_execution_start", "toolCallId": "c1", "toolName": "docs_search", "args": {"query": "cancel"}},
                        {"type": "tool_execution_end", "toolCallId": "c1", "toolName": "docs_search",
                         "result": {"content": [{"type": "text", "text": hit}]}, "isError": False},
                        text("Use job.cancel()."), llm_end(), SETTLED]])

    async def go():
        m = manager_with([pipe])
        sess = await m.create("alice", "worktree", "x", "eri-nothink", MODELS, path="demo-app")
        await finished_run(sess)
        return sess
    sess = asyncio.run(go())
    assert sess.last_text.startswith("Use job.cancel().")
    assert "\n\nSources:\n- Stack Overflow, qa, answer, accepted, +87, 2021, CC BY-SA 4.0, by Ann (https://stackoverflow.com/questions/5)" in sess.last_text
