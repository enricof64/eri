"""Permission modes (SPEC §25.17) and the read-only auto-approval (§27.8).

The run loop with a fake engine (no Docker), and the host tools against a
fake server root (no code-hostd)."""
import asyncio
import types as pytypes

import pytest

from code_runner import config, hostd, hostops, modes
from code_runner.sessions import Manager, ModeError

from conftest import requires_git
from test_hostops import host  # noqa: F401  (fixture)
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with, policy, text, until

pipeline = requires_git


# ── pure ───────────────────────────────────────────────────────────────────
def test_perm_of_and_the_older_auto_spelling():
    ns = pytypes.SimpleNamespace
    assert modes.perm_of(ns()) == "ask"
    assert modes.perm_of(ns(session_mode="auto", permission_mode="")) == "auto"
    assert modes.perm_of(ns(session_mode="classic", permission_mode="plan")) == "plan"
    assert modes.perm_of(ns(session_mode="plan", permission_mode="bogus")) == "ask"


def _probe(project, mode="worktree", space=None):
    return pytypes.SimpleNamespace(ws=pytypes.SimpleNamespace(mode=mode, repo=None, path=f"/projects/{project}"),
                                   meta={"space_id": space} if space else {})


def test_bypass_only_where_it_is_safe(env, monkeypatch):
    m = Manager()
    assert "disabled" in m.bypass_problem(_probe("app"))
    assert m.permission_options(_probe("app")) == ["ask", "auto", "plan"]
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    m = Manager()
    assert m.bypass_problem(_probe("app")) == ""
    assert m.permission_options(_probe("app")) == ["ask", "auto", "plan", "bypass"]
    assert "server tools" in m.bypass_problem(_probe("server"))        # CODE_HOST_PROJECTS default
    assert "direct" in m.bypass_problem(_probe("notes", mode="direct"))
    assert "work space" in m.bypass_problem(_probe("app", space="ws_1"))
    config.reset()


# ── the run loop ───────────────────────────────────────────────────────────
@pipeline
def test_ask_mode_read_only_commands_skip_the_phone(env):
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git remote -v"})],          # an `ask` rule, but read-only
        [policy("q2", "bash", {"command": "grep -rn curl . | head"})],  # ditto ("network tool")
        [policy("q3", "bash", {"command": "git push origin main"})],
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo")
        pend = await until(sess, "approval_pending")
        assert pend["reason"] == "git remote operation"
        await m.resolve_approval(sess.id, pend["request_id"], False)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [True, True, False]
    ro = [e["step"] for e in sess.events if e["type"] == "step" and e["step"].get("kind") == "auto_approved"]
    assert [(s["args"], s["text"], s.get("readonly")) for s in ro] == [
        ("git remote -v", "read-only", True), ("grep -rn curl . | head", "read-only", True)]
    assert sess.public()["permission_mode"] == "ask" and "auto" not in sess.public()


@pipeline
def test_switch_to_plan_mid_session_then_back(env):
    pipe = ScriptPipe([
        [policy("q1", "edit", {"path": "/work/a.py"})],
        [policy("q2", "bash", {"command": "cat a.py"})],
        [policy("q3", "bash", {"command": "rm -f a.py"})],
        [policy("q4", "read", {"path": "/work/a.py"})],
        [text("plan: change a.py"), SETTLED],
    ])
    pipe2 = ScriptPipe([[policy("q5", "edit", {"path": "/work/a.py"})], [text("done"), SETTLED]])
    m = manager_with([pipe, pipe2])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo")
        out = await m.set_permission(sess.id, "plan")
        assert out == {"permission_mode": "plan", "from": "ask", "changed": True,
                       "permission_modes": ["ask", "auto", "plan"]}
        await m.submit(sess.id, "refactor a.py", "prompt")
        await finished_run(sess)
        # back to Ask: stricter → looser but not Auto: no confirmation needed
        await m.set_permission(sess.id, "ask")
        await m.submit(sess.id, "go ahead", "prompt")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [False, True, False, True]
    assert "Plan mode: read-only" in pipe.answers[0]["reason"]
    assert [a["allow"] for a in pipe2.answers] == [True]
    prompts = [o["message"] for o in pipe.sent if o["type"] == "prompt"]
    assert prompts[0].startswith("[Permission mode: Plan")
    prompts2 = [o["message"] for o in pipe2.sent if o["type"] == "prompt"]
    assert prompts2[0].startswith("[Permission mode: Ask") and prompts2[0].endswith("go ahead")
    pm = [e for e in sess.events if e["type"] == "permission_mode"]
    assert [(e["from"], e["to"]) for e in pm] == [("ask", "plan"), ("plan", "ask")]
    steps = [e["step"] for e in sess.events if e["type"] == "step" and e["step"]["kind"] == "permission_mode"]
    assert [s["text"] for s in steps] == ["Plan", "Ask"]
    # persisted
    m2 = Manager()
    m2.load_all()
    assert m2.get(sess.id).public()["permission_mode"] == "ask"


@pipeline
def test_auto_needs_confirmation_and_still_asks_for_destructive(env):
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "pip install requests"})],
        [policy("q2", "bash", {"command": "git reset --hard HEAD"})],
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo")
        with pytest.raises(ModeError) as e:
            await m.set_permission(sess.id, "auto")
        assert e.value.code == "permission.confirm"
        await m.set_permission(sess.id, "auto", confirmed=True)
        assert sess.public()["auto"]["caps"]["llm_calls"] == 200
        await m.submit(sess.id, "x", "prompt")
        pend = await until(sess, "approval_pending")
        assert pend["reason"] == "git history/destructive"
        await m.resolve_approval(sess.id, pend["request_id"], True)
        await finished_run(sess)
        # stricter needs no confirmation
        await m.set_permission(sess.id, "plan")
        with pytest.raises(ModeError) as e:
            await m.set_permission(sess.id, "bypass", confirmed=True)
        assert e.value.code == "permission.bypass" and e.value.status == 409
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [True, True]


@pipeline
def test_bypass_when_enabled_approves_every_sandbox_ask(env, monkeypatch):
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git push origin main"})],
        [policy("q2", "bash", {"command": "docker ps"})],                  # deny list: still denied
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", permission_mode="bypass")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [True, False]
    assert sess.public()["permission_modes"] == ["ask", "auto", "plan", "bypass"]
    config.reset()


@pipeline
def test_bypass_refused_at_creation_on_the_server_project(env, monkeypatch):
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    m = manager_with([])

    async def go():
        with pytest.raises(ModeError) as e:
            await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="server", permission_mode="bypass")
        return e.value

    err = asyncio.run(go())
    assert err.code == "permission.bypass" and not (env["root"] / "server").exists()
    config.reset()


@pipeline
def test_older_auto_session_mode_becomes_classic_plus_permission(env):
    m = manager_with([])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo", session_mode="auto")
        assert sess.public()["permission_mode"] == "auto"
        await m.set_permission(sess.id, "ask")
        return sess

    sess = asyncio.run(go())
    assert sess.session_mode == "classic" and sess.permission_mode == "ask"
    assert [(e["from"], e["to"]) for e in sess.events if e["type"] == "mode"] == [("auto", "classic")]


# ── host tools ─────────────────────────────────────────────────────────────
def _server_sess(perm=""):
    return pytypes.SimpleNamespace(pending={}, pending_info={}, status="running", id="s1", meta={},
                                   permission_mode=perm, session_mode="classic",
                                   ws=pytypes.SimpleNamespace(path="/projects/server", repo=None, mode="direct"))


def _recording_manager():
    m = Manager()
    events = []

    async def emit(sess, ev):
        events.append(ev)

    async def set_status(sess, status, **extra):
        sess.status = status

    m.emit, m.set_status = emit, set_status
    return m, events


async def _answer(sess, approve, coro):
    t = asyncio.create_task(coro)
    for _ in range(300):
        if sess.pending or t.done():
            break
        await asyncio.sleep(0.01)
    if sess.pending:
        _rid, fut = next(iter(sess.pending.items()))
        fut.set_result({"approved": approve})
    return await t


@pytest.mark.parametrize("perm", ["ask", "auto", "plan"])
def test_host_read_only_exec_runs_without_the_phone(env, host, perm):  # noqa: F811
    (host / "etc" / "caddy").mkdir()
    (host / "etc" / "caddy" / "Caddyfile").write_text("wealth.example.test {\n}\n")
    (host / "etc" / "caddy" / ".env").write_text("wealth=SECRET\n")
    m, events = _recording_manager()
    sess = _server_sess(perm)
    cmd = f'grep -ri "wealth" {host}/etc/caddy/ 2>/dev/null | head -50'   # legacy mode: runs in this process
    res = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": cmd}}))
    assert res["ok"], res
    assert "Caddyfile" in res["output"] and "SECRET" not in res["output"]
    assert not [e for e in events if e["type"] == "approval_pending"]
    step = [e["step"] for e in events if e["type"] == "step"][0]
    assert step["kind"] == "auto_approved" and step["readonly"] and step["note"] == "secrets excluded"
    assert step["args"].startswith('grep -ri "wealth"')           # the timeline shows what the agent wrote


@pytest.mark.parametrize("perm", ["ask", "auto"])
def test_host_writing_exec_asks_in_every_mode_but_plan_refuses(env, host, perm):  # noqa: F811
    m, events = _recording_manager()
    sess = _server_sess(perm)
    res = asyncio.run(_answer(sess, False, m._host(sess, {"req": {"op": "exec", "command": "rm -f /etc/x"}})))
    assert not res["ok"] and "Not approved" in res["error"]
    assert [e for e in events if e["type"] == "approval_pending"]


def test_host_plan_refuses_writes_and_writing_commands(env, host):  # noqa: F811
    m, events = _recording_manager()
    sess = _server_sess("plan")
    for req in ({"op": "exec", "command": "docker restart caddy"},
                {"op": "write", "path": "/etc/app.conf", "content": "x"}):
        res = asyncio.run(m._host(sess, {"req": req}))
        assert not res["ok"] and "Plan mode" in res["error"]
    assert not [e for e in events if e["type"] == "approval_pending"]
    assert not (host / "etc" / "app.conf").exists()


@pytest.mark.parametrize("approve", [True, False])
def test_host_read_of_a_secret_asks_then_reads(env, host, approve):  # noqa: F811
    m, events = _recording_manager()
    sess = _server_sess("auto")
    res = asyncio.run(_answer(sess, approve, m._host(sess, {"req": {
        "op": "read", "path": "/srv/appdata/litellm/.env"}})))
    pend = [e for e in events if e["type"] == "approval_pending"][0]
    assert pend["tool"] == "host_read" and pend["reason"].startswith("read a protected file on the server")
    assert "sk-fake" not in pend["args"]                       # the card never shows the content
    if approve:
        assert res["ok"] and "sk-fake" in res["output"]
    else:
        assert not res["ok"] and "sk-fake" not in str(res)


# ── code-hostd: an `auto:` approval is checked again by the broker ─────────
def test_broker_rechecks_auto_approvals(host):  # noqa: F811
    ok = hostd.handle({"action": "execute", "req": {"op": "exec", "command": "cat /etc/hosts"},
                       "meta": {"approval": "auto:readonly:1"}})
    assert ok["ok"] and "localhost" in ok["output"]
    bad = hostd.handle({"action": "execute", "req": {"op": "exec", "command": "rm -f /etc/hosts"},
                        "meta": {"approval": "auto:readonly:1"}})
    assert not bad["ok"] and "not a read-only command" in bad["error"]
    assert (host / "etc" / "hosts").exists()
    # an auto approval never lifts the read denylist
    sec = hostd.handle({"action": "execute", "req": {"op": "read", "path": "/srv/appdata/litellm/.env"},
                        "meta": {"approval": "auto:readonly:1"}})
    assert not sec["ok"]
    # a real approval id does
    sec = hostd.handle({"action": "execute", "req": {"op": "read", "path": "/srv/appdata/litellm/.env"},
                        "meta": {"approval": "r1"}})
    assert sec["ok"] and "sk-fake" in sec["output"]


def test_broker_accepts_the_runner_rewrite(host):  # noqa: F811
    from code_runner import readonly
    v = readonly.classify("grep -r x /etc", host=True, untrusted=("/srv/projects",))
    assert v.readonly and v.command != "grep -r x /etc"
    assert readonly.classify(v.command, host=True).readonly        # what the broker re-checks
    assert hostops.deny_reason("/etc") == ""
