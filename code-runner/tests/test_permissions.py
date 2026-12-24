# SPDX-License-Identifier: MPL-2.0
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


def test_full_auto_only_where_it_is_safe(env, monkeypatch):
    """Full-auto (the new name for 'bypass') is only available on personal worktrees/new repos.
    Host tools are now ON from the start in personal sessions (not gated by Full-auto availability)."""
    m = Manager()
    assert "disabled" in m.full_auto_problem(_probe("app"))
    assert m.permission_options(_probe("app")) == ["classic", "plan", "semi_auto"]
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    m = Manager()
    assert m.full_auto_problem(_probe("app")) == ""
    assert m.permission_options(_probe("app")) == ["classic", "plan", "semi_auto", "full_auto"]
    # Full-auto not available on a direct folder (edited in place, no branch)
    assert "direct folder" in m.full_auto_problem(_probe("notes", mode="direct"))
    # Full-auto is available in a work space too (SPEC §134): the phone approval gates it
    assert m.full_auto_problem(_probe("app", space="ws_1")) == ""
    assert "full_auto" in m.permission_options(_probe("app", space="ws_1"))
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
def test_switch_to_plan_read_only_then_back(env):
    """Switching to plan mode (read-only) auto-denies edit/write/exec commands."""
    pipe = ScriptPipe([
        [policy("q1", "edit", {"path": "/work/a.py"})],      # auto-denied: plan read-only
        [policy("q2", "bash", {"command": "cat a.py"})],      # read-only: allowed
        [policy("q3", "bash", {"command": "rm -f a.py"})],    # auto-denied: plan read-only
        [policy("q4", "read", {"path": "/work/a.py"})],       # read-only: allowed
        [text("plan: can only read"), SETTLED],
    ])
    pipe2 = ScriptPipe([[policy("q5", "edit", {"path": "/work/a.py"})], [text("done"), SETTLED]])
    m = manager_with([pipe, pipe2])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo")
        out = await m.set_mode(sess.id, "plan")
        # Switching to plan without OpenSpec uses the read-only flavour (session_mode stays "classic")
        assert out["code_mode"] == "plan" and out["from"] == "classic" and out["changed"]
        assert out["session_mode"] == "classic"
        await m.submit(sess.id, "refactor a.py", "prompt")
        await finished_run(sess)
        # back to Classic: allowed in any direction, no confirmation needed
        out = await m.set_mode(sess.id, "classic")
        assert out["code_mode"] == "classic" and out["from"] == "plan"
        await m.submit(sess.id, "go ahead", "prompt")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    # q1: edit denied (plan read-only), q2: cat allowed, q3: rm denied, q4: read allowed
    assert [a["allow"] for a in pipe.answers] == [False, True, False, True]
    assert "Plan mode: read-only" in pipe.answers[0]["reason"]
    assert [a["allow"] for a in pipe2.answers] == [True]
    prompts = [o["message"] for o in pipe.sent if o["type"] == "prompt"]
    assert prompts[0].startswith("[Mode: Plan")
    prompts2 = [o["message"] for o in pipe2.sent if o["type"] == "prompt"]
    assert prompts2[0].startswith("[Mode: Classic") and prompts2[0].endswith("go ahead")
    mode_events = [e for e in sess.events if e["type"] == "mode"]
    assert [(e["from"], e["to"]) for e in mode_events] == [("classic", "plan"), ("plan", "classic")]
    # persisted
    m2 = Manager()
    m2.load_all()
    assert m2.get(sess.id).public()["code_mode"] == "classic"


@pipeline
def test_semi_auto_needs_confirmation_to_enter(env):
    """Semi-auto requires confirmation to enter from classic mode."""
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "pip install requests"})],
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo")
        # entering semi_auto from classic requires confirmation
        with pytest.raises(ModeError) as e:
            await m.set_mode(sess.id, "semi_auto")
        assert e.value.code == "mode.confirm"
        # with confirmation, it succeeds
        await m.set_mode(sess.id, "semi_auto", confirmed=True)
        assert sess.public()["code_mode"] == "semi_auto"
        assert sess.public()["auto"]["caps"]["llm_calls"] == 0  # default: 0 = no cap for auto modes
        await m.submit(sess.id, "x", "prompt")
        await finished_run(sess)
        # any-direction switching is allowed
        await m.set_mode(sess.id, "plan")
        # entering full_auto needs approval_id and availability check
        with pytest.raises(ModeError) as e:
            await m.set_mode(sess.id, "full_auto")
        assert e.value.code == "mode.full_auto" and e.value.status == 409
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [True]


@pipeline
@pytest.mark.admin_default
def test_full_auto_when_enabled_approves_every_sandbox_ask(env, monkeypatch):
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    pipe = ScriptPipe([
        [policy("q1", "bash", {"command": "git push origin main"})],
        [policy("q2", "bash", {"command": "docker ps"})],                  # deny list: still denied
        [text("ok"), SETTLED],
    ])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", code_mode="full_auto",
                              full_auto_approval="ap1")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert [a["allow"] for a in pipe.answers] == [True, False]
    assert sess.public()["code_modes"] == ["classic", "plan", "semi_auto", "full_auto"]
    config.reset()


@pipeline
def test_full_auto_refused_on_direct_folder(env, monkeypatch):
    """Full-auto is not available on a direct folder (edited in place, no branch to track)."""
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")
    config.reset()
    m = manager_with([])

    async def go():
        with pytest.raises(ModeError) as e:
            # Create a direct folder by using mode="direct"
            await m.create("alice", "direct", "x", "eri-nothink", MODELS, path="/tmp/direct-folder",
                           code_mode="full_auto", full_auto_approval="ap1")
        return e.value

    err = asyncio.run(go())
    assert err.code == "mode.full_auto" and "direct folder" in str(err)
    config.reset()


@pipeline
def test_legacy_auto_session_mode_migrates_to_semi_auto(env):
    """Old session_mode='auto' (pre-#42) migrates to code_mode='semi_auto'."""
    m = manager_with([])

    async def go():
        sess = await m.create("alice", "new", "", "eri-nothink", MODELS, slug="demo", session_mode="auto")
        # public() provides backward-compat field `permission_mode`
        assert sess.public()["permission_mode"] == "auto"
        assert sess.public()["code_mode"] == "semi_auto"
        # switching via legacy API
        out = await m.set_legacy_mode(sess.id, permission_mode="ask")
        assert out["code_mode"] == "classic"
        return sess

    sess = asyncio.run(go())
    assert sess.code_mode == "classic" and sess.session_mode == "classic"
    mode_events = [e for e in sess.events if e["type"] == "mode"]
    assert [(e["from"], e["to"]) for e in mode_events] == [("semi_auto", "classic")]


# ── host tools ─────────────────────────────────────────────────────────────
def _server_sess(code_mode="classic"):
    """Create a test session with the given code_mode."""
    return pytypes.SimpleNamespace(pending={}, pending_info={}, status="running", id="s1",
                                   meta={"approval_policy": {"overrides": {}, "admin": True}}, owner="alice",
                                   code_mode=code_mode, session_mode="classic",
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


@pytest.mark.parametrize("code_mode", ["classic", "semi_auto", "plan"])
def test_host_read_only_exec_runs_without_the_phone(env, host, code_mode):  # noqa: F811
    (host / "etc" / "caddy").mkdir()
    (host / "etc" / "caddy" / "Caddyfile").write_text("wealth.example.test {\n}\n")
    (host / "etc" / "caddy" / ".env").write_text("wealth=SECRET\n")
    m, events = _recording_manager()
    sess = _server_sess(code_mode)
    cmd = f'grep -ri "wealth" {host}/etc/caddy/ 2>/dev/null | head -50'
    res = asyncio.run(m._host(sess, {"req": {"op": "exec", "command": cmd}}))
    assert res["ok"], res
    assert "Caddyfile" in res["output"] and "SECRET" not in res["output"]
    assert not [e for e in events if e["type"] == "approval_pending"]
    step = [e["step"] for e in events if e["type"] == "step"][0]
    assert step["kind"] == "auto_approved" and step["readonly"] and step["note"] == "secrets excluded"
    assert step["args"].startswith('grep -ri "wealth"')


@pytest.mark.parametrize("code_mode", ["classic", "semi_auto"])
def test_host_writing_exec_asks_in_every_mode_but_plan_refuses(env, host, code_mode):  # noqa: F811
    m, events = _recording_manager()
    sess = _server_sess(code_mode)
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
    sess = _server_sess("semi_auto")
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
    ok = _h({"action": "execute", "req": {"op": "exec", "command": "cat /etc/hosts"},
                       "meta": {"approval": "auto:readonly:1"}})
    assert ok["ok"] and "localhost" in ok["output"]
    bad = _h({"action": "execute", "req": {"op": "exec", "command": "rm -f /etc/hosts"},
                        "meta": {"approval": "auto:readonly:1"}})
    assert not bad["ok"] and "not a read-only command" in bad["error"]
    assert (host / "etc" / "hosts").exists()
    # an auto approval never lifts the read denylist
    sec = _h({"action": "execute", "req": {"op": "read", "path": "/srv/appdata/litellm/.env"},
                        "meta": {"approval": "auto:readonly:1"}})
    assert not sec["ok"]
    # a real approval id does
    sec = _h({"action": "execute", "req": {"op": "read", "path": "/srv/appdata/litellm/.env"},
                        "meta": {"approval": "r1"}})
    assert sec["ok"] and "sk-fake" in sec["output"]


def test_broker_accepts_the_runner_rewrite(host):  # noqa: F811
    from code_runner import readonly
    v = readonly.classify("grep -r x /etc", host=True, untrusted=("/srv/projects",))
    assert v.readonly and v.command != "grep -r x /etc"
    assert readonly.classify(v.command, host=True).readonly        # what the broker re-checks
    assert hostops.deny_reason("/etc") == ""


def _h(msg):
    """hostd.handle as the runner would call it: the approval carries the runner's signature."""
    return hostd.handle({**msg, "meta": hostd.sign(msg["req"], msg.get("meta") or {})})
