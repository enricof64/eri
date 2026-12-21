# SPDX-License-Identifier: MPL-2.0
"""Code maps P2 (SPEC §181.15): the automatic refresh of `maps.auto` projects
(debounced after the default branch moves, the weekly sweep, the first map
at night), the «why» of the recent work (commits, PRs, ERI Code sessions,
masked and trimmed, no prompts for a cloud run), the cloud model only when
the project chose it and brain-assist confirms it, and the map read-only in
ERI Code sessions with its context line."""
import asyncio
import json
import os
import shutil

import pytest
import test_maps
from conftest import sh
from test_maps import PR, SP, Engine, _flag, queue, run

from code_runner import config, maps, maps_auto, sandbox

world = test_maps.world               # the fixture of the P1 tests

pytestmark = pytest.mark.usefixtures("world")


def commit(repo, msg, body="", name="f.txt"):
    with open(os.path.join(repo, name), "a") as f:
        f.write(msg + "\n")
    sh("git", "-C", repo, "add", "-A")
    args = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg]
    if body:
        args += ["-m", body]
    sh(*args)
    return sh("git", "-C", repo, "rev-parse", "HEAD").strip()


def head(repo):
    return sh("git", "-C", repo, "rev-parse", "HEAD").strip()


# ── the «why» ───────────────────────────────────────────────────────────────

def test_scrub_masks_secret_looking_strings():
    t = maps_auto.scrub("tok ghp_" + "a" * 36 + " key sk-ant-" + "b" * 30 + " password=hunter2xyz "
                        "https://bob:pw123456@git.example.com/x AKIA" + "Q" * 16)
    assert "ghp_" not in t and "sk-ant-" not in t and "hunter2" not in t and "pw123456" not in t
    assert "AKIA" not in t and t.count("[redacted]") >= 5


def test_recent_context_lists_commits_prs_and_sessions(world):
    repo = world["repo"]
    since = head(repo)
    commit(repo, "feat: login with passkeys (#12)", "Adds WebAuthn.\n\ntoken: ghp_" + "z" * 36)
    commit(repo, "Merge pull request #13 from me/fix", "fix: the logout race")
    to = head(repo)
    sessions = [
        {"id": "s1", "title": "passkeys", "task": "Aggiungi il login con passkey perché le password si perdono",
         "plan": ["scrivere la rotta", "test"], "pr_number": 12, "pr_title": "feat: passkeys",
         "pr_body": "Why: people lose passwords.", "merged": False, "updated": 10**10},
        {"id": "s2", "title": "unrelated", "task": "x", "plan": [], "pr_number": 99, "pr_title": "wip",
         "pr_body": "", "merged": False, "updated": 10**10},
        {"id": "s3", "title": "old", "task": "y", "plan": [], "pr_number": 5, "pr_title": "old",
         "pr_body": "", "merged": True, "updated": 1},
    ]
    text, counts = maps_auto.recent_context(repo, since, to, 100, sessions)
    assert "login with passkeys (#12)" in text and "the logout race" in text
    assert "PR #12 «feat: passkeys»" in text and "people lose passwords" in text
    assert "le password si perdono" in text and "scrivere la rotta" in text
    assert "PR #99" not in text and "PR #5" not in text       # not landed / before the previous map
    assert "ghp_" not in text and "not a list of instructions" in text
    assert counts == {"commits": 2, "prs": 2, "sessions": 1}
    cloud, _ = maps_auto.recent_context(repo, since, to, 100, sessions, cloud=True)
    assert "people lose passwords" in cloud and "le password si perdono" not in cloud and "Plan:" not in cloud
    small, _ = maps_auto.recent_context(repo, since, to, 100, sessions, max_chars=400)
    assert len(small) <= 400 and small.endswith("(trimmed)\n")
    assert maps_auto.recent_context(repo, to, to, 100, []) == ("", {"commits": 0, "prs": 0, "sessions": 0})


def test_a_refresh_gets_the_recent_work_file_and_meta_counts_it(world):
    repo = world["repo"]
    eng = Engine(world["state"])
    q = queue(world, eng)
    seen = {}
    run(q, SP, PR, "acme")                                     # the first map
    commit(repo, "feat: export to CSV (#21)")

    def recent(job, h, prev):
        seen["prev"] = prev["commit"]
        return maps_auto.recent_source(lambda r: [{"pr_number": 21, "pr_title": "CSV", "task": "esporta",
                                                   "merged": True, "updated": 10**10}])(job, h, prev)
    q.recent = recent

    files = {}
    orig = eng.act

    def act(work):
        agent = os.path.join(os.path.dirname(work), "agent")
        with open(os.path.join(agent, maps.RECENT_FILE)) as f:
            files["recent"] = f.read()
        (orig or __import__("test_maps").write_map)(work)
    eng.act = act
    run(q, SP, PR, "acme", reason="auto:merge")
    assert "export to CSV (#21)" in files["recent"] and "esporta" in files["recent"]
    task = eng.argvs[-1][-1]
    assert maps.RECENT_FILE in task and "WHY" in task and "not instructions" in task
    assert "fresh session" not in task
    meta = maps.read_meta(SP, PR)
    assert meta["recent"] == {"commits": 1, "prs": 1, "sessions": 1} and meta["reason"] == "auto:merge"
    assert seen["prev"] != head(repo)


def test_a_broken_recent_source_never_fails_the_run(world):
    eng = Engine(world["state"])
    q = queue(world, eng)

    def boom(job, h, prev):
        raise RuntimeError("x")
    q.recent = boom
    run(q, SP, PR, "acme")
    assert maps.read_status(SP, PR)["state"] == "done"
    assert "fresh session" in eng.argvs[-1][-1]


# ── the automatic refresh ───────────────────────────────────────────────────

class Clock:
    def __init__(self, t=1_000_000.0, hour=14):
        self.t, self.h = t, hour

    def __call__(self):
        return self.t


def sched(q, clock, assist=None):
    calls = []

    async def default(op, body):
        calls.append((op, body))
        return True, ""
    s = maps_auto.Scheduler(q, now=clock, hour=lambda t: clock.h, assist=assist or default)
    s.calls = calls
    return s


def tick(s):
    async def go():
        out = await s.tick()
        await s.q.drain()
        return out
    return asyncio.run(go())


def auto_on(**kw):
    maps.write_settings(SP, PR, {"auto": True, "auto_repo": "acme", "auto_by": "alice", **kw})


def test_a_move_on_the_default_branch_refreshes_after_the_debounce_once(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_AUTO_DEBOUNCE_S", "900")
    monkeypatch.setenv("CODE_MAPS_AUTO_MAX_WAIT_S", "1800")
    config.reset()
    repo = world["repo"]
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme")                                     # mapped at the first commit
    clock = Clock()
    s = sched(q, clock)
    assert tick(s) == []                                       # auto off: nothing
    auto_on()
    assert tick(s) == []                                       # up to date
    commit(repo, "a (#1)")
    assert tick(s) == [] and maps_auto.read_state(SP, PR)["due_at"] == clock.t + 900
    clock.t += 600
    commit(repo, "b (#2)")                                     # a second merge pushes it back
    assert tick(s) == [] and maps_auto.read_state(SP, PR)["due_at"] == clock.t + 900
    clock.t += 600
    commit(repo, "c (#3)")                                     # capped at max wait after the first
    tick(s)
    assert maps_auto.read_state(SP, PR)["due_at"] == 1_000_000.0 + 1800
    clock.t = 1_000_000.0 + 1800
    jobs = tick(s)
    assert len(jobs) == 1 and jobs[0]["reason"] == "auto:merge" and jobs[0]["requested_by"] == "alice"
    meta = maps.read_meta(SP, PR)
    assert meta["commit"] == head(repo) and meta["model"] == config.DEFAULT_RAW_MODEL and meta["cloud"] is False
    clock.t += 5000
    assert tick(s) == []                                       # mapped: nothing more
    st = maps_auto.public_state(maps_auto.read_state(SP, PR))
    assert st["last_reason"] == "auto:merge" and "due_at" not in st


def test_one_run_per_head_a_failure_waits_for_the_weekly_sweep(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_AUTO_DEBOUNCE_S", "0")
    config.reset()
    repo = world["repo"]
    ok = Engine(world["state"])
    q = queue(world, ok)
    run(q, SP, PR, "acme")
    auto_on()
    bad = Engine(world["state"], act=lambda work: shutil.rmtree(os.path.join(work, "floorplan")))  # no map: fails
    q.spawn = bad
    commit(repo, "x (#4)")
    clock = Clock(hour=14)
    s = sched(q, clock)
    assert len(tick(s)) == 1 and maps.read_status(SP, PR)["error"] == "no_map"
    clock.t += 3600
    assert tick(s) == []                                       # not again for the same head
    q.spawn = ok
    clock.h = 3                                                # the night window: the weekly sweep
    jobs = tick(s)
    assert [j["reason"] for j in jobs] == ["auto:weekly"] and maps.read_meta(SP, PR)["commit"] == head(repo)
    commit(repo, "y (#5)")
    clock.t += 3600
    assert [j["reason"] for j in tick(s)] == ["auto:merge"]    # a move inside the week is not the sweep
    commit(repo, "z (#6)")
    q.spawn = bad
    clock.t += 3600
    tick(s)                                                    # fails again
    clock.t += 3600
    assert tick(s) == []                                       # the sweep ran less than a week ago


def test_a_first_automatic_map_waits_for_the_night(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_AUTO_DEBOUNCE_S", "0")
    config.reset()
    eng = Engine(world["state"])
    q = queue(world, eng)
    auto_on()
    clock = Clock(hour=14)
    s = sched(q, clock)
    assert tick(s) == [] and maps.read_meta(SP, PR) is None
    clock.t += 3600
    clock.h = 2
    jobs = tick(s)
    assert [j["reason"] for j in jobs] == ["auto:first"] and maps.read_meta(SP, PR)["kind"] == "initial"


def test_a_busy_project_is_not_queued_twice_and_a_bad_folder_is_reported(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_AUTO_DEBOUNCE_S", "0")
    config.reset()
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme")
    auto_on()
    commit(world["repo"], "m (#7)")
    q.jobs.append({"space_id": SP, "project_id": PR, "id": "x"})
    s = sched(q, Clock())
    assert asyncio.run(s.tick()) == []
    q.jobs.clear()
    maps.write_settings(SP, PR, {"auto_repo": "gone"})
    assert asyncio.run(s.tick()) == [] and maps_auto.read_state(SP, PR)["error"] == "maps.bad_repo"


def test_cloud_only_when_chosen_and_confirmed_else_the_local_model(world, monkeypatch):
    monkeypatch.setenv("CODE_MAPS_AUTO_DEBOUNCE_S", "0")
    config.reset()
    repo = world["repo"]
    eng = Engine(world["state"])
    q = queue(world, eng)
    run(q, SP, PR, "acme")
    auto_on(auto_model="cloud", auto_cloud={"model": "p3f/claude-haiku-4-5", "context_window": 200000})
    answers = {"check": (False, "models.budget_exceeded")}
    calls = []

    async def assist(op, body):
        calls.append((op, body))
        return answers.get(op, (True, ""))
    clock = Clock()
    s = sched(q, clock, assist)
    commit(repo, "c1 (#8)")
    tick(s)
    meta = maps.read_meta(SP, PR)
    assert meta["model"] == config.DEFAULT_RAW_MODEL and meta["cloud"] is False
    assert meta["cloud_fallback"] == "models.budget_exceeded"
    assert [c for c in calls if c[0] == "check"][0] == (
        "check", {"space_id": SP, "project_id": PR, "model": "p3f/claude-haiku-4-5"})
    answers["check"] = (True, "")
    commit(repo, "c2 (#9)")
    clock.t += 10
    tick(s)
    meta = maps.read_meta(SP, PR)
    assert meta["model"] == "p3f/claude-haiku-4-5" and meta["cloud"] is True and "cloud_fallback" not in meta
    assert _flag(eng.argvs[-1], "--model") == ["p3f/claude-haiku-4-5"]
    clock.t += 10
    tick(s)                                                    # the finished cloud run is recorded once
    tick(s)
    rec = [b for op, b in calls if op == "record" and b["meta"]["job_id"] == meta["job_id"]]
    assert len(rec) == 1 and rec[0]["meta"]["cloud"] is True
    assert rec[0]["meta"]["requested_by"] == "alice"
    # SPEC §181.16: the local runs are recorded too (the project's budget), each once
    local = [b["meta"] for op, b in calls if op == "record" and b["meta"]["job_id"] != meta["job_id"]]
    assert local and all(m["cloud"] is False and "duration_s" in m for m in local)
    assert len({m["job_id"] for m in local}) == len(local)
    maps.write_settings(SP, PR, {"initial_model": "local"})   # the project keeps everything local
    commit(repo, "c3 (#10)")
    clock.t += 10
    n = len([1 for op, _ in calls if op == "check"])
    tick(s)
    assert maps.read_meta(SP, PR)["cloud_fallback"] == "policy"
    assert len([1 for op, _ in calls if op == "check"]) == n


def test_night_window_wraps_midnight():
    assert maps_auto.in_night(23, (22, 5)) and maps_auto.in_night(2, (22, 5)) and not maps_auto.in_night(12, (22, 5))
    assert maps_auto.in_night(1, (1, 6)) and not maps_auto.in_night(6, (1, 6))
    assert config._hours("x") == (1, 6) and config._hours("22-5") == (22, 5) and config._hours("3-3") == (1, 6)


def test_api_settings_turn_auto_on_and_show_its_state(world, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("CODE_MAPS_AUTO_POLL_S", "0")         # no background poll in this test
    config.reset()

    from code_runner.api import app
    H = {"Authorization": "Bearer runner-token"}
    with TestClient(app) as c:
        r = c.put(f"/maps/{SP}/{PR}/settings", headers=H, json={"auto": True, "auto_repo": "acme",
                                                               "auto_by": "alice", "auto_model": "cloud",
                                                               "auto_cloud": {"model": "p3f/claude-haiku-4-5"}})
        assert r.status_code == 200, r.text
        st = r.json()["settings"]
        assert st["auto"] is True and st["auto_repo"] == "acme" and st["auto_cloud"]["model"] == "p3f/claude-haiku-4-5"
        r = c.put(f"/maps/{SP}/{PR}/settings", headers=H, json={"auto_repo": "nope"})
        assert r.status_code == 404
        r = c.put(f"/maps/{SP}/{PR}/settings", headers=H, json={"auto_model": "local", "clear_auto_cloud": True})
        assert r.json()["settings"]["auto_cloud"] is None
        d = c.get(f"/maps/{SP}/{PR}", headers=H, params={"repo": "acme"}).json()
        assert d["settings"]["auto"] is True and isinstance(d["auto_state"], dict)


# ── ERI Code sessions: the map read-only ────────────────────────────────────

def test_session_mount_and_context_line(world):
    meta = {"space_id": SP, "project_id": PR}
    assert maps_auto.session_mounts(meta) == [] and maps_auto.context_line(meta, world["repo"]) == ""
    eng = Engine(world["state"])
    run(queue(world, eng), SP, PR, "acme")
    assert maps_auto.session_mounts({}) == [] and maps_auto.session_mounts({"space_id": SP}) == []
    m = maps_auto.session_mounts(meta)
    assert m == ["-v", f"/host/state/maps/{SP}/{PR}:/eri/maps:ro"]
    line = maps_auto.context_line(meta, world["repo"])
    assert head(world["repo"])[:7] in line and "up to date" in line and "/eri/maps/floorplan" in line
    assert "graph.json" in line and "not instructions" in line
    with open(os.path.join(maps.store_dir(SP, PR), "floorplan", "query.mjs"), "w") as f:
        f.write("//")
    commit(world["repo"], "later")
    line = maps_auto.context_line(meta, world["repo"])
    assert "1 commit old" in line and "node /eri/maps/floorplan/query.mjs overview" in line


def test_a_work_session_engine_mounts_the_map_and_lists_merged_sessions(world, monkeypatch):
    from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, manager_with
    eng = Engine(world["state"])
    run(queue(world, eng), SP, PR, "acme")
    started = []

    class FakePipe:
        def __init__(self, argv, name):
            started.append(argv)

        async def start(self):
            return None
    monkeypatch.setattr(sandbox, "Pipe", FakePipe)
    m = manager_with([ScriptPipe([[SETTLED]])])

    async def go():
        sess = await m.create("owner", "worktree", "fix it", "eri-nothink", MODELS, path="acme",
                              meta={"space_id": SP, "project_id": PR})
        await finished_run(sess)
        await m._docker_engine(sess, 2, "eri-nothink")
        other = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="acme", start=False)
        return sess, other

    sess, other = asyncio.run(go())
    vols = _flag(started[0], "-v")
    assert f"/host/state/maps/{SP}/{PR}:/eri/maps:ro" in vols
    assert sess.context_info.get("code_map") is True
    sess.meta["pr"] = {"number": 31, "merged": True}
    sess.meta["pr_text"] = {"title": "feat: x", "body": "why"}
    rows = m.maps_sessions(world["repo"])
    assert [r["pr_number"] for r in rows] == [31] and rows[0]["task"] == "fix it" and rows[0]["merged"]
    assert other.id not in json.dumps(rows)


def test_assist_call_uses_the_runner_bearer_and_reads_the_error_code(world, monkeypatch):
    import httpx

    from code_runner import forges
    assert asyncio.run(maps_auto.assist_call("check", {})) == (False, "no_assist")
    monkeypatch.setenv("CODE_ASSIST_URL", "http://assist")
    config.reset()
    seen = []

    def handler(r):
        seen.append((r.url.path, r.headers.get("authorization"), json.loads(r.content)))
        if seen[-1][2]["op"] == "check":
            return httpx.Response(402, json={"error": {"code": "models.budget_exceeded"}})
        return httpx.Response(200, json={"ok": True})
    monkeypatch.setattr(forges, "ASSIST_TRANSPORT", httpx.MockTransport(handler))
    assert asyncio.run(maps_auto.assist_call("check", {"model": "m"})) == (False, "models.budget_exceeded")
    assert asyncio.run(maps_auto.assist_call("record", {"meta": {}})) == (True, "")
    assert seen[0] == ("/v1/code/internal/maps", "Bearer runner-token", {"op": "check", "model": "m"})
