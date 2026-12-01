# SPDX-License-Identifier: AGPL-3.0-only
"""P3 hardening: project context, budget display, error codes, queue
fairness, restart reconciliation, stale-worktree cleanup, disk guard."""
import asyncio
import json
import os
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from code_runner import api, sandbox, workspace
from code_runner.sessions import Manager

from conftest import make_repo, requires_git, sh
from test_sessions import SETTLED, ScriptPipe, finished_run, llm_end, manager_with, policy, text, \
    tool_end, tool_start, until

pytestmark = requires_git

MODELS = [{"id": "eri-nothink"}, {"id": "eri-high"}]
H = {"Authorization": "Bearer runner-token"}


def test_context_goes_into_the_first_prompt_only(env):
    p1 = ScriptPipe([[text("a"), llm_end(), SETTLED]])
    p2 = ScriptPipe([[text("b"), llm_end(), SETTLED]])
    m = manager_with([p1, p2])

    async def go():
        sess = await m.create("alice", "new", "Add a clamp helper", "eri-nothink", MODELS, slug="demo",
                              context="## Past sessions\n- added dates.py", context_info={"sessions": 1,
                                                                                         "graph": False})
        await finished_run(sess)
        await m.submit(sess.id, "now add tests")
        await until(sess, "done", status="ok")
        await sess.task_handle
        return sess

    sess = asyncio.run(go())
    first = [x for x in p1.sent if x["type"] == "prompt"][0]["message"]
    assert first.startswith("[Project context") and "added dates.py" in first
    assert first.endswith("Task:\nAdd a clamp helper")
    assert [x for x in p2.sent if x["type"] == "prompt"][0]["message"] == "now add tests"
    users = [e["text"] for e in sess.events if e["type"] == "user_message"]
    assert users == ["Add a clamp helper", "now add tests"]           # the context is never shown
    ctx = [e for e in sess.events if e["type"] == "context"][0]
    assert ctx["sessions"] == 1 and ctx["chars"] > 10
    assert sess.public()["memory"]["sessions"] == 1


def test_context_is_capped(env, monkeypatch):
    monkeypatch.setenv("CODE_CONTEXT_CHARS", "50")
    from code_runner import config
    config.reset()
    m = manager_with([])

    async def go():
        return await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="cap", start=False,
                              context="x" * 500)

    sess = asyncio.run(go())
    with open(os.path.join(m._dir(sess.id), "context.md")) as f:
        assert len(f.read()) == 50


def test_usage_carries_budget_and_per_model_split(env):
    pipe = ScriptPipe([[llm_end(), llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="u")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    u = [e for e in sess.events if e["type"] == "usage"][-1]
    assert u["prompt_llm_calls"] == 2 and u["budget"] == {"wall_s": 60.0, "max_llm_calls": 100000}
    assert "prompt_elapsed_s" in u
    assert sess.usage_by_model == {"eri-nothink": {"llm_calls": 2, "input": 20, "output": 10, "cache_read": 6}}
    pub = sess.public()
    assert pub["budget"]["max_llm_calls"] == 100000 and pub["budget"]["prompt_llm_calls"] == 2
    assert pub["error"] is None and pub["resumable"] is False


def test_engine_exit_has_an_error_code(env):
    class DeadPipe(ScriptPipe):
        async def readline(self):
            return None

    m = manager_with([DeadPipe([[]])])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="dead")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == "error" and done["error_code"] == "engine.exit"
    pub = sess.public()
    assert pub["error"]["code"] == "engine.exit" and pub["resumable"] is True


def test_model_error_without_answer_fails_the_prompt(env):
    bad = {"type": "message_end", "message": {"role": "assistant", "usage": {}, "errorMessage": "429 quota"}}
    m = manager_with([ScriptPipe([[bad, SETTLED]])])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="q")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == "error" and done["error_code"] == "model.error" and "429" in done["error"]


def test_budget_outcome_code(env, monkeypatch):
    monkeypatch.setenv("CODE_MAX_LLM_CALLS", "1")
    from code_runner import config
    config.reset()
    m = manager_with([ScriptPipe([[llm_end(), text("x")]])])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="b")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == "budget" and done["error_code"] == "budget.calls"


def test_disk_guard_refuses_create_and_run(env, monkeypatch):
    m = manager_with([])
    monkeypatch.setattr(workspace, "disk", lambda s=None: {"ok": False, "free_gb": 1, "min_free_gb": 10})
    with pytest.raises(workspace.DiskLow):
        asyncio.run(m.create("alice", "new", "t", "eri-nothink", MODELS, slug="full"))
    assert not os.path.exists(env["root"] / "full")


def test_disk_low_at_run_time(env, monkeypatch):
    m = manager_with([ScriptPipe([[SETTLED]])])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="later", start=False)
        monkeypatch.setattr(workspace, "disk", lambda s=None: {"ok": False, "free_gb": 1, "min_free_gb": 10})
        await m.submit(sess.id, "go")
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    done = [e for e in sess.events if e["type"] == "done"][0]
    assert done["status"] == "error" and done["error_code"] == "disk.low"
    assert m.made == []                                 # no sandbox started


def test_restart_marks_interrupted_and_resumable(env):
    m = manager_with([])

    async def go():
        sess = await m.create("alice", "new", "t", "eri-nothink", MODELS, slug="r", start=False)
        sess.status = "running"
        m.save(sess)
        return sess.id

    sid = asyncio.run(go())
    m2 = Manager()
    assert m2.load_all() == 1
    s2 = m2.get(sid)
    assert s2.status == "idle" and s2.last_outcome == "interrupted"
    pub = s2.public()
    assert pub["resumable"] is True and pub["error"]["code"] == "runner.restart"
    done = [e for e in s2.events if e["type"] == "done"][-1]
    assert done["error_code"] == "runner.restart" and s2.events[-1] == {**s2.events[-1], "type": "status"}


def test_restart_detects_a_missing_workspace(env):
    m = manager_with([])
    sess = asyncio.run(m.create("alice", "new", "t", "eri-nothink", MODELS, slug="gone", start=False))
    sh("rm", "-rf", str(env["root"] / "gone"))
    m2 = Manager()
    m2.load_all()
    assert m2.get(sess.id).public()["error"]["code"] == "workspace.missing"


def test_queue_positions_and_fair_follow_ups(env):
    """A follow-up queued while A waits for an approval does not jump the
    queue: B (waiting for the slot) runs first, then A's follow-up."""
    pa1 = ScriptPipe([[policy("q1", "bash", {"command": "npm publish"})],
                      [tool_start("c1", "bash", {"command": "npm publish"}),
                       tool_end("c1", "bash"), llm_end(), text("a1"), SETTLED]])
    pb = ScriptPipe([[text("b"), llm_end(), SETTLED]])
    pa2 = ScriptPipe([[text("a2"), llm_end(), SETTLED]])
    m = manager_with([pa1, pb, pa2])

    async def go():
        a = await m.create("alice", "new", "A", "eri-nothink", MODELS, slug="a")
        pend = await until(a, "approval_pending")
        b = await m.create("alice", "new", "B", "eri-nothink", MODELS, slug="b")
        q = await until(b, "status", status="queued")
        assert q["position"] == 1 and q["length"] == 1
        assert b.public()["queue"] == {"position": 1, "length": 1}
        out = await m.submit(a.id, "and also this")
        assert out == {"queued": True}
        await m.resolve_approval(a.id, pend["request_id"], True)
        d = await until(a, "done")
        assert d["status"] == "ok" and d.get("more") is True
        await until(b, "done")
        await until(a, "done", status="ok", text="a2")
        await a.task_handle
        return a, b

    a, b = asyncio.run(go())
    assert [p for _, _, p in m.made] == [pa1, pb, pa2]
    assert [x["message"] for x in pa2.sent if x["type"] == "prompt"] == ["and also this"]
    queued = [e for e in b.events if e["type"] == "status" and e["status"] == "queued"]
    assert len(queued) == 1                                   # no duplicate position events


# ── stale worktrees ─────────────────────────────────────────────────────────

def _idle_worktree(m, env, task="t"):
    async def go():
        sess = await m.create("alice", "worktree", task, "eri-nothink", MODELS, path="repo")
        await finished_run(sess)
        sess.updated = time.time() - 30 * 86400
        return sess
    return asyncio.run(go())


def _branch_exists(repo, branch):
    return subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "-q", f"refs/heads/{branch}"],
                          capture_output=True).returncode == 0


def test_gc_policy(env):
    repo = make_repo(env["root"] / "repo")
    m = manager_with([ScriptPipe([[SETTLED]]) for _ in range(4)])
    clean = _idle_worktree(m, env, "clean one")
    work = _idle_worktree(m, env, "with commit")
    sh("git", "-C", work.ws.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
       "--allow-empty", "-m", "work")
    dirty = _idle_worktree(m, env, "dirty one")
    with open(os.path.join(dirty.ws.path, "new.txt"), "w") as f:
        f.write("x")
    fresh = asyncio.run(m.create("alice", "worktree", "fresh", "eri-nothink", MODELS, path="repo"))
    asyncio.run(finished_run(fresh))
    for s_ in (clean, work, dirty):
        s_.updated = time.time() - 30 * 86400

    rows = {r["id"]: r for r in m.stale()}
    assert set(rows) == {clean.id, work.id, dirty.id}            # `fresh` is recent
    assert rows[clean.id]["action"] == "delete"
    assert rows[work.id]["action"] == "park" and rows[work.id]["unpushed"] == 1
    assert rows[dirty.id]["action"] == "skip_dirty" and rows[dirty.id]["dirty"]

    dry = asyncio.run(m.gc(dry_run=True))
    assert os.path.isdir(clean.ws.path) and dry["deleted"] == [clean.id]

    res = asyncio.run(m.gc())
    assert res["deleted"] == [clean.id] and res["parked"] == [work.id]
    assert res["skipped"] == [{"id": dirty.id, "reason": "skip_dirty"}]
    assert not os.path.exists(clean.ws.path) and not _branch_exists(repo, clean.ws.branch)
    assert clean.status == "discarded"
    assert not os.path.exists(work.ws.path) and _branch_exists(repo, work.ws.branch)   # branch kept
    assert work.public()["parked"] is True
    assert os.path.exists(os.path.join(dirty.ws.path, "new.txt"))                     # never touched
    assert m.maint["last_gc_result"] == {"parked": 1, "deleted": 1, "skipped": 1}


def test_gc_deletes_unpushed_branch_only_when_approved(env):
    repo = make_repo(env["root"] / "repo")
    m = manager_with([ScriptPipe([[SETTLED]])])
    work = _idle_worktree(m, env)
    sh("git", "-C", work.ws.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
       "--allow-empty", "-m", "work")
    work.updated = time.time() - 30 * 86400
    res = asyncio.run(m.gc(delete_branches=[work.id]))
    assert res["deleted"] == [work.id] and not _branch_exists(repo, work.ws.branch)


def test_parked_branch_needs_approval_to_be_deleted(env):
    repo = make_repo(env["root"] / "repo")
    m = manager_with([ScriptPipe([[SETTLED]])])
    work = _idle_worktree(m, env)
    sh("git", "-C", work.ws.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
       "--allow-empty", "-m", "work")
    work.updated = time.time() - 30 * 86400
    assert asyncio.run(m.gc())["parked"] == [work.id]
    work.updated = time.time() - 30 * 86400
    row = m.stale()[0]
    assert row["action"] == "needs_approval" and row["parked"] and row["unpushed"] == 1
    res = asyncio.run(m.gc())                                   # automatic run: untouched
    assert res["skipped"] == [{"id": work.id, "reason": "needs_approval"}]
    assert _branch_exists(repo, work.ws.branch)
    res = asyncio.run(m.gc(delete_branches=[work.id]))          # approved on the phone
    assert res["deleted"] == [work.id] and not _branch_exists(repo, work.ws.branch)
    assert work.status == "discarded"


def test_parked_worktree_is_restored_on_the_next_message(env):
    make_repo(env["root"] / "repo")
    p2 = ScriptPipe([[text("back"), llm_end(), SETTLED]])
    m = manager_with([ScriptPipe([[SETTLED]]), p2])
    work = _idle_worktree(m, env)
    sh("git", "-C", work.ws.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
       "--allow-empty", "-m", "work")
    work.updated = time.time() - 30 * 86400
    asyncio.run(m.gc())
    assert not os.path.exists(work.ws.path)

    async def go():
        await m.submit(work.id, "continue")
        await until(work, "done", status="ok", text="back")
        await work.task_handle

    asyncio.run(go())
    assert os.path.isdir(work.ws.path) and work.public()["parked"] is False
    assert [e["state"] for e in work.events if e["type"] == "workspace"] == ["parked", "restored"]
    head = sh("git", "-C", work.ws.path, "log", "-1", "--format=%s").strip()
    assert head == "work"


# ── orphan reconciliation ───────────────────────────────────────────────────

def test_reconcile_kills_only_unowned_sandboxes(env, monkeypatch):
    m = manager_with([])
    sess = asyncio.run(m.create("alice", "new", "t", "eri-nothink", MODELS, slug="o", start=False))
    killed = []

    async def listing(s=None):
        return [{"id": "c1", "session": sess.id, "name": "eri-code-a-1"},
                {"id": "c2", "session": "f" * 32, "name": "eri-code-b-1"},
                {"id": "c3", "session": "selftest", "name": "eri-code-selftest-1"}]

    async def kill(name, s=None):
        killed.append(name)

    monkeypatch.setattr(sandbox, "list_labelled", listing)
    monkeypatch.setattr(sandbox, "kill", kill)
    sess.checking = True                                  # a check in flight owns c1
    m.selftest_running = True
    assert asyncio.run(m.reconcile_orphans()) == 1 and killed == ["c2"]
    sess.checking = False
    m.selftest_running = False
    killed.clear()
    assert asyncio.run(m.reconcile_orphans()) == 3


def test_reconcile_never_guesses_when_docker_is_down(env, monkeypatch):
    m = manager_with([])

    async def listing(s=None):
        return None

    monkeypatch.setattr(sandbox, "list_labelled", listing)
    assert asyncio.run(m.reconcile_orphans()) == 0


def test_list_labelled_parses_docker_ps(env, monkeypatch):
    async def fake(argv, timeout=60.0):
        assert "label=eri.code.session" in argv
        return {"rc": 0, "out": "abc\t" + "1" * 32 + "\teri-code-1\n\n", "err": ""}

    monkeypatch.setattr(sandbox, "exec_cmd", fake)
    assert asyncio.run(sandbox.list_labelled()) == [{"id": "abc", "session": "1" * 32, "name": "eri-code-1"}]


# ── API ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def client(env):
    m = Manager()
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c
    api.MANAGER = None


def test_api_maintenance_and_disk(client, env, monkeypatch):
    r = client.get("/maintenance", headers=H).json()
    assert r["disk"]["ok"] is True and r["gc"]["days"] == 14 and r["stale"] == []
    assert client.post("/maintenance/gc", headers=H, json={"dry_run": True}).json()["dry_run"] is True
    assert "disk" in client.get("/health").json()
    monkeypatch.setattr(workspace, "disk", lambda s=None: {"ok": False, "free_gb": 1, "min_free_gb": 10})
    r = client.post("/sessions", headers=H, json={"owner": "alice", "mode": "new", "slug": "x", "task": "t",
                                                 "model": "eri-nothink", "models": [{"id": "eri-nothink"}],
                                                 "start": False})
    assert r.status_code == 507 and r.json()["error"]["code"] == "disk.low"
    assert client.get("/health").json()["status"] == "degraded"


def test_api_create_accepts_context(client, env):
    r = client.post("/sessions", headers=H, json={"owner": "alice", "mode": "new", "slug": "c", "task": "t",
                                                 "model": "eri-nothink", "models": [{"id": "eri-nothink"}],
                                                 "start": False, "context": "## Lessons\n- x",
                                                 "context_info": {"lessons": 1}})
    assert r.status_code == 200
    assert r.json()["memory"] == {"lessons": 1, "chars": len("## Lessons\n- x")}
    ev = client.get(f"/sessions/{r.json()['id']}/events?wait=0", headers=H).json()["events"]
    assert [e for e in ev if e["type"] == "context"][0]["lessons"] == 1
    assert json.dumps(ev).count("## Lessons") == 0        # the block itself is never in the stream
