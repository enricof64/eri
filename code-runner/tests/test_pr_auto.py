# SPDX-License-Identifier: MPL-2.0
"""SPEC §97: fewer taps in Auto, longer limits with «+1 h», approvals for the
session, and the session's PR (status, merge always on the phone, the local
folder realigned without ever forcing)."""
import asyncio
import json
import os
import subprocess

import pytest

from code_runner import autorules, config, forges, merging, workspace
from code_runner.sessions import MergeRefused, pr_text

from conftest import make_repo, requires_git, sh
from test_sessions import GH_SECRET, MODELS, SETTLED, ScriptPipe, finished_run, llm_end, manager_with, policy, text, until
from test_sessions import full_env  # noqa: F401  (the full-access fixture, used through `fa`)


@pytest.fixture
def fa(full_env):  # noqa: F811
    return full_env


# ── pure rules ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("cmd", [
    "git fetch", "git fetch origin", "git fetch --all --prune", "git pull", "git pull origin main",
    "git pull --ff-only origin main", "git fetch origin feature/x", "git fetch --depth=1 origin",
    "git fetch --depth 50 origin",
])
def test_fetch_only_free(cmd):
    assert autorules.git_fetch_only(cmd), cmd


@pytest.mark.parametrize("cmd", [
    "git fetch https://example.com/x.git", "git fetch git@example.com:a/b", "git fetch host:path",
    "git fetch ext::sh -c id", "git fetch --upload-pack=sh origin", "git -c protocol.ext.allow=always fetch",
    "git fetch origin; curl x", "git fetch origin && rm -rf /", "git fetch $(id)", "git pull --rebase origin main",
    "git fetch origin main:main", "git fetch ../other", "git push", "git fetch --depth", "git clone x",
    "git fetch 'origin'", "git fetch origin `id`", "git fetch -- origin",
])
def test_fetch_like_but_asks(cmd):
    assert not autorules.git_fetch_only(cmd), cmd


@pytest.mark.parametrize("cmd", ["git push", "git push origin", "git push -u origin HEAD",
                                 "git push origin eri/fix-x", "git push origin HEAD:eri/fix-x",
                                 "git push --set-upstream origin eri/fix-x"])
def test_session_push_free(cmd):
    assert autorules.session_push_only(cmd, "eri/fix-x", "main"), cmd


@pytest.mark.parametrize("cmd,branch", [
    ("git push origin main", "eri/fix-x"), ("git push -f", "eri/fix-x"), ("git push --force-with-lease", "eri/fix-x"),
    ("git push origin +eri/fix-x", "eri/fix-x"), ("git push origin HEAD:main", "eri/fix-x"),
    ("git push --all", "eri/fix-x"), ("git push --tags", "eri/fix-x"), ("git push origin --delete x", "eri/fix-x"),
    ("git push upstream eri/fix-x", "eri/fix-x"), ("git push -uf origin", "eri/fix-x"),
    ("git push && echo", "eri/fix-x"), ("git push", "main"), ("git push", "trunk"), ("git push", ""),
    ("git push origin other", "eri/fix-x"), ("git push origin a b", "eri/fix-x"),
])
def test_session_push_asks(cmd, branch):
    assert not autorules.session_push_only(cmd, branch, "trunk" if branch == "trunk" else "main"), cmd


def test_auto_sandbox_reasons():
    assert autorules.auto_sandbox_ok("inline interpreter code", False)
    assert not autorules.auto_sandbox_ok("package install", False)
    assert autorules.auto_sandbox_ok("package install", True)
    for r in ("network tool", "git remote operation", "forge CLI", "package publish", "one-shot package runner"):
        assert not autorules.auto_sandbox_ok(r, True), r


# ── the runner's decisions (full access: the strict regime) ────────────────

def _gh_repo(root):
    make_repo(root / "repo")
    subprocess.run(["git", "-C", str(root / "repo"), "remote", "add", "origin", "https://github.com/acme/app.git"],
                   check=True)


@requires_git
@pytest.mark.admin_default
def test_auto_full_access_fewer_taps(fa, monkeypatch):
    monkeypatch.setenv("CODE_AUTO_REGISTRY_EGRESS", "1")
    config.reset()
    pushed = []
    monkeypatch.setattr(workspace, "push_to", lambda ws, f, branch, force=False: pushed.append(branch)
                        or {"branch": branch, "force": force})
    _gh_repo(fa["root"])
    pipe = ScriptPipe([[policy("q1", "bash", {"command": "pip install requests"})],
                       [policy("q2", "bash", {"command": "python3 -c 'print(1)'"})],
                       [policy("q3", "bash", {"command": "git fetch origin"})],
                       [policy("q4", "bash", {"command": "git push -u origin HEAD"})],
                       [policy("q5", "bash", {"command": "git push origin main"})],
                       [policy("q6", "bash", {"command": "curl https://example.com"})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])
    asked = []

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", permission_mode="auto")
        for _ in range(1):
            ev = None
            for _i in range(500):
                pend = [e for e in sess.events if e["type"] == "approval_pending"
                        and e["request_id"] not in asked]
                if pend:
                    ev = pend[0]
                    break
                await asyncio.sleep(0.01)
            assert ev is not None
            asked.append(ev["request_id"])
            await m.resolve_approval(sess.id, ev["request_id"], False)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    # Semi-auto (the old `permission_mode: auto`, SPEC §25.22): only the push to main asks
    reasons = [e["reason"] for e in sess.events if e["type"] == "approval_pending"]
    assert reasons == ["git push (performed by the runner)"]
    assert [a["allow"] for a in pipe.answers] == [True, True, True, False, False, True]
    assert "Done by the runner" in pipe.answers[3]["reason"] and pushed == [sess.ws.branch]
    autos = [e["reason"] for e in sess.events if e["type"] == "approval_resolved" and e.get("auto")]
    assert autos == ["package install", "inline interpreter code", "git fetch/pull",
                     "git push (performed by the runner)", "network tool"]
    config.reset()


@requires_git
@pytest.mark.admin_default
def test_after_a_private_read_semi_auto_asks_only_unknown_destinations(fa):
    """Semi-auto (SPEC §25.22): installs run (registries are known
    destinations); after a private read inline code (destination unknown)
    asks; a plain fetch keeps its normal (free) decision."""
    _gh_repo(fa["root"])
    pipe = ScriptPipe([[policy("q1", "bash", {"command": "pip install requests"})],
                       [policy("q2", "eri-brain_search_memories", {"query": "x"})],
                       [policy("q3", "bash", {"command": "python3 -c 'print(1)'"})],
                       [policy("q4", "bash", {"command": "git fetch origin"})],
                       [policy("q5", "bash", {"command": "pip install requests"})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", permission_mode="auto")
        p = await until(sess, "approval_pending")
        await m.resolve_approval(sess.id, p["request_id"], False)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    reasons = [e["reason"] for e in sess.events if e["type"] == "approval_pending"]
    assert len(reasons) == 1 and "inline interpreter code" in reasons[0] and "exfiltration guard" in reasons[0]
    assert [a["allow"] for a in pipe.answers] == [True, True, False, True, True]


# ── «approva per questa sessione» ──────────────────────────────────────────

@requires_git
def test_remember_approves_the_same_rule_for_the_session(fa):
    _gh_repo(fa["root"])
    pipe = ScriptPipe([[policy("q1", "bash", {"command": "curl https://example.com/a"})],
                       [policy("q2", "bash", {"command": "curl https://example.com/b"})],
                       [policy("q3", "bash", {"command": "git push origin main"})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        p = await until(sess, "approval_pending")
        assert p["remember"] is True and p["reason"] == "network tool"
        await m.resolve_approval(sess.id, p["request_id"], True, remember=True)
        # the push is never «for the session»
        for _ in range(500):
            pend = [e for e in sess.events if e["type"] == "approval_pending"]
            if len(pend) == 2:
                break
            await asyncio.sleep(0.01)
        assert len(pend) == 2 and "remember" not in pend[1]
        await m.resolve_approval(sess.id, pend[1]["request_id"], True, remember=True)
        await finished_run(sess)
        return sess

    import code_runner.workspace as W
    W_push = W.push_to
    W.push_to = lambda ws, f, branch, force=False: {"branch": branch, "force": force}
    try:
        sess = asyncio.run(go())
    finally:
        W.push_to = W_push
    assert [a["allow"] for a in pipe.answers][:2] == [True, True]
    res = [e for e in sess.events if e["type"] == "approval_resolved" and not e.get("auto")]
    assert res[0].get("remembered") is True and not res[1].get("remembered")
    steps = [e["step"] for e in sess.events if e["type"] == "step" and e["step"].get("kind") == "auto_approved"]
    assert steps[0]["note"] == "approved for this session"
    assert sess.public()["session_rules"] == [{"tool": "bash", "reason": "network tool", "path": ""}]


def test_rule_keys():
    from code_runner.sessions import Manager
    m = Manager.__new__(Manager)
    assert m._rule_key("host_write", "write a file", "/srv/app/") == {"tool": "host_write", "reason": "write a file",
                                                                      "path": "/srv/app"}
    assert m._rule_key("bash", "delete outside the workspace", "") is None
    assert m._rule_key("bash", "forge CLI", "") is None
    assert m._rule_key("bash", "git history/destructive", "") is None
    assert m._rule_key("eri-brain_add_memory", "MCP write: add_memory", "")["reason"] == "MCP write: add_memory"
    assert m._rule_key("host_write", "write a file", "") is None


# ── limits: new defaults, «+1 h», early warning ────────────────────────────

def test_new_default_limits(monkeypatch):
    for k in ("CODE_WALL_S", "CODE_MAX_LLM_CALLS", "CODE_AUTO_MAX_WALL_S", "CODE_AUTO_MAX_LLM_CALLS"):
        monkeypatch.delenv(k, raising=False)
    config.reset()
    s = config.settings()
    # SPEC §25.22: no session caps, a 24 h safety net per prompt
    assert (s.wall_s, s.max_llm_calls, s.auto_max_wall_s, s.auto_max_llm_calls) == (86400, 100000, 0, 0)
    assert (s.extend_s, s.extend_llm_calls, s.warn_s, s.warn_llm_calls, s.merge_method) == (3600, 150, 300, 10,
                                                                                           "squash")
    config.reset()


@requires_git
def test_extend_and_warning(env, monkeypatch):
    monkeypatch.setenv("CODE_AUTO_MAX_LLM_CALLS", "30")
    monkeypatch.setenv("CODE_AUTO_MAX_WALL_S", "10800")      # an operator's caps
    monkeypatch.setenv("CODE_WARN_LLM_CALLS", "10")
    config.reset()
    pipe = ScriptPipe([[llm_end()] * 21 + [text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("alice", "new", "x", "eri-nothink", MODELS, slug="demo", permission_mode="auto")
        await finished_run(sess)
        warn = [e for e in sess.events if e["type"] == "budget_warning"]
        assert warn == [{**warn[0], "limit": "auto_calls", "remaining": 10, "unit": "calls"}]
        out = await m.extend(sess.id, "alice")
        assert out["auto"]["caps"]["llm_calls"] == 180 and out["extended_s"] == 3600
        assert sess.auto["caps"]["wall_s"] == config.settings().auto_max_wall_s + 3600
        assert sess.meta["budget_warned"] == []
        m._reset_prompt_limits(sess)
        assert sess.budget_limits["wall_s"] == config.settings().wall_s + 3600
        assert [e for e in sess.events if e["type"] == "extended"][0]["by"] == "alice"
        sess.status = "finished"
        with pytest.raises(RuntimeError):
            await m.extend(sess.id, "alice")

    asyncio.run(go())
    config.reset()


# ── the PR: status, merge (always the phone), realign ──────────────────────

def _st(ready=True, draft=False, blockers=None, sha="a" * 40):
    return {"available": True, "pr": {"number": 7, "url": "https://github.com/acme/app/pull/7", "title": "Fix",
                                      "state": "open", "merged": False, "draft": draft, "head": "eri/x",
                                      "base": "main", "head_sha": sha, "mergeable": True,
                                      "mergeable_state": "draft" if draft else "clean", "changed_files": 2,
                                      "additions": 3, "deletions": 1, "node_id": "PR_n"},
            "ci": {"state": "success", "total": 3, "passed": 3, "failed": 0, "pending": 0, "failed_checks": []},
            "merge_ready": ready, "blockers": blockers or [], "checked_at": 1.0}


def test_pr_text():
    assert "ready to merge" in pr_text(_st())
    t = pr_text({**_st(False, blockers=["ci_failed"]),
                 "ci": {"state": "failure", "total": 2, "passed": 1, "failed": 1, "pending": 0,
                        "failed_checks": [{"name": "tests", "summary": "2 failed", "url": "https://x"}]}})
    assert "FAILED tests: 2 failed" in t and "not ready: ci_failed" in t
    assert "No pull request" in pr_text({"available": False, "reason": "no_pr"})


def _forge_req(i, req):
    return {"type": "extension_ui_request", "id": i, "method": "input", "title": "eri.forge",
            "placeholder": json.dumps(req)}


@requires_git
@pytest.mark.parametrize("perm", ["auto", "ask"])
def test_merge_pr_into_main_asks_the_phone(fa, monkeypatch, perm):
    """Classic and Semi-auto ask a merge into the default branch (SPEC
    §25.22); Full-auto merges by itself: test_code_modes_matrix.py."""
    _gh_repo(fa["root"])
    calls = []

    async def fake_status(f, branch, number=None, client=None):
        calls.append(("status", branch))
        return _st()

    async def fake_method(f, preferred="squash", client=None):
        return preferred

    async def fake_merge(f, number, method, sha, client=None):
        calls.append(("merge", number, method, sha))
        return {"merged": True, "sha": "b" * 40}

    async def fake_delete(f, branch, client=None):
        calls.append(("delete", branch))
        return True
    monkeypatch.setattr(forges, "pr_status", fake_status)
    monkeypatch.setattr(forges, "merge_method", fake_method)
    monkeypatch.setattr(forges, "merge_pr", fake_merge)
    monkeypatch.setattr(forges, "delete_branch", fake_delete)
    monkeypatch.setattr(merging, "realign", lambda ws, f, b: {"state": "up_to_date"})
    pipe = ScriptPipe([[_forge_req("f1", {"op": "status"})], [_forge_req("f2", {"op": "merge"})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", permission_mode=perm)
        p = await until(sess, "approval_pending")
        assert p["tool"] == "merge_pr" and "PR #7: Fix" in p["args"] and "checks 3/3" in p["args"]
        assert "remember" not in p
        await m.resolve_approval(sess.id, p["request_id"], True, remember=True)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert pipe.answers[0]["ok"] is True and "ready to merge" in pipe.answers[0]["output"]
    assert pipe.answers[1]["ok"] is True and "Merged PR #7 (squash)" in pipe.answers[1]["output"]
    assert ("merge", 7, "squash", "a" * 40) in calls and ("delete", sess.ws.branch) in calls
    merged = [e for e in sess.events if e["type"] == "merged"][0]
    assert merged["worktree"]["removed"] is False and sess.status != "finished"   # still open
    assert sess.public()["pr"]["merged"] is True
    log = (fa["state"] / "merges.log").read_text().splitlines()
    assert json.loads(log[-1])["pr"] == 7 and GH_SECRET not in log[-1]
    config.reset()


@requires_git
def test_merge_refused_when_not_ready_or_moved(fa, monkeypatch):
    _gh_repo(fa["root"])
    state = {"st": _st(False, blockers=["ci_pending"])}

    async def fake_status(f, branch, number=None, client=None):
        return state["st"]
    monkeypatch.setattr(forges, "pr_status", fake_status)
    m = manager_with([])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False)
        with pytest.raises(MergeRefused) as e:
            await m.merge(sess.id, "", "a" * 40, "owner")
        assert e.value.code == "merge.not_ready" and "ci_pending" in e.value.message
        state["st"] = _st()
        with pytest.raises(MergeRefused) as e:
            await m.merge(sess.id, "", "c" * 40, "owner")
        assert "changed after the approval" in e.value.message

    asyncio.run(go())


@requires_git
def test_merge_from_the_app_closes_and_cleans(fa, monkeypatch):
    """«Mergia» (brain-assist after the phone): merged, the session finished,
    its worktree removed with the §86 rules, the local folder fast-forwarded."""
    _gh_repo(fa["root"])
    m = manager_with([])
    seen = {}

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False)
        tip = sh("git", "-C", sess.ws.path, "rev-parse", "HEAD").strip()

        async def fake_status(f, branch, number=None, client=None):
            return _st(sha=tip)

        async def fake_merge(f, number, method, sha, client=None):
            seen["merge"] = (number, method, sha)
            return {"merged": True, "sha": "d" * 40}

        async def fake_method(f, preferred="squash", client=None):
            return "merge" if preferred == "squash" else preferred

        async def fake_delete(f, branch, client=None):
            return True
        monkeypatch.setattr(forges, "pr_status", fake_status)
        monkeypatch.setattr(forges, "merge_pr", fake_merge)
        monkeypatch.setattr(forges, "merge_method", fake_method)
        monkeypatch.setattr(forges, "delete_branch", fake_delete)
        monkeypatch.setattr(merging, "realign", lambda ws, f, b: {"state": "fast_forward"})
        out = await m.merge(sess.id, "", tip, "owner", "ap-1")
        return sess, out

    sess, out = asyncio.run(go())
    assert seen["merge"][1] == "merge"                    # the repo allows no squash
    assert out["merged"] and out["local"]["state"] == "fast_forward" and out["branch_deleted"] is True
    assert sess.status == "finished"
    assert out["worktree"]["removed"] is True and not os.path.isdir(sess.ws.path)


# ── realign the local folder (real git) ────────────────────────────────────

class _F:
    """A forge double for a local bare repository (what `git_auth_env` reads)."""
    token = "-".join(["fake", "tok"])
    provider = "github"
    username = "x-access-token"

    def __init__(self, url):
        self.url = self.git_url = url

    def repo_git_url(self):
        return self.url

    def redact(self, t):
        return t


def _merged_upstream(tmp_path):
    """origin (bare) with main + one merged commit; a local clone still on the old main."""
    up = tmp_path / "up.git"
    sh("git", "init", "-q", "--bare", "-b", "main", str(up))
    work = make_repo(tmp_path / "seed", {"app.py": "x = 1\n"})
    sh("git", "-C", work, "remote", "add", "origin", str(up))
    sh("git", "-C", work, "push", "-q", "origin", "main")
    local = tmp_path / "local"
    sh("git", "clone", "-q", str(up), str(local))
    with open(os.path.join(work, "app.py"), "w") as f:
        f.write("x = 2\n")
    with open(os.path.join(work, "new.py"), "w") as f:
        f.write("y = 1\n")
    sh("git", "-C", work, "add", "-A")
    sh("git", "-C", work, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "merged")
    sh("git", "-C", work, "push", "-q", "origin", "main")
    ws = workspace.Workspace(mode="worktree", path=str(tmp_path / "wt"), sid="t1", repo=str(local), branch="eri/x",
                             base="main")
    return ws, _F(str(up)), str(local)


@requires_git
def test_realign_clean_fast_forward(env, tmp_path):
    ws, f, local = _merged_upstream(tmp_path)
    assert merging.realign(ws, f, "main") == {"state": "fast_forward"}
    assert open(os.path.join(local, "app.py")).read() == "x = 2\n"
    assert merging.realign(ws, f, "main") == {"state": "up_to_date"}


@requires_git
def test_realign_identical_local_changes_are_cleaned(env, tmp_path):
    ws, f, local = _merged_upstream(tmp_path)
    with open(os.path.join(local, "app.py"), "w") as fh:
        fh.write("x = 2\n")
    with open(os.path.join(local, "new.py"), "w") as fh:
        fh.write("y = 1\n")
    sh("git", "-C", local, "add", "app.py")                     # staged + untracked, same as merged
    assert merging.realign(ws, f, "main") == {"state": "cleaned_fast_forward"}
    assert sh("git", "-C", local, "status", "--porcelain") == ""
    assert sh("git", "-C", local, "stash", "list") == ""


@requires_git
def test_realign_different_changes_are_never_touched(env, tmp_path):
    ws, f, local = _merged_upstream(tmp_path)
    with open(os.path.join(local, "app.py"), "w") as fh:
        fh.write("x = 99\n")
    before = sh("git", "-C", local, "rev-parse", "HEAD")
    out = merging.realign(ws, f, "main")
    assert out["state"] == "not_touched" and "differ" in out["reason"]
    assert open(os.path.join(local, "app.py")).read() == "x = 99\n"
    assert sh("git", "-C", local, "rev-parse", "HEAD") == before


@requires_git
def test_realign_local_commits_are_never_touched(env, tmp_path):
    ws, f, local = _merged_upstream(tmp_path)
    with open(os.path.join(local, "other.py"), "w") as fh:
        fh.write("z = 1\n")
    sh("git", "-C", local, "add", "-A")
    sh("git", "-C", local, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "local only")
    out = merging.realign(ws, f, "main")
    assert out["state"] == "not_touched" and "commits" in out["reason"]


@requires_git
def test_realign_branch_not_checked_out_moves_the_ref_only(env, tmp_path):
    ws, f, local = _merged_upstream(tmp_path)
    sh("git", "-C", local, "checkout", "-qb", "topic")
    with open(os.path.join(local, "wip.txt"), "w") as fh:
        fh.write("dirty\n")
    out = merging.realign(ws, f, "main")
    assert out["state"] == "fast_forward"
    assert sh("git", "-C", local, "rev-parse", "main") == sh("git", "-C", local, "rev-parse", "origin/main")
    assert open(os.path.join(local, "wip.txt")).read() == "dirty\n"


# ── Forgejo support ────────────────────────────────────────────────────────────


def _fj_repo(root):
    make_repo(root / "repo")
    subprocess.run(["git", "-C", str(root / "repo"), "remote", "add", "origin", "https://forge.example/acme/app.git"],
                   check=True)


def _fj_forge(calls):
    """Async fake for forges.forge_token that appends session_id and remotes to calls."""
    async def fake_forge_token(assist_url, runner_token, session_id, remotes):
        calls.append((session_id, remotes))
        return {"provider": "forgejo", "api_url": "https://forge.example/api/v1", "git_url": "https://forge.example",
                "token": "-".join(["fake", "forgejo", "tok"]), "username": "alice", "owner": "acme", "repo": "app"}
    return fake_forge_token


@requires_git
def test_forgejo_merge_from_the_app_closes_and_cleans(fa, monkeypatch):
    """Forgejo PR merge: merged, session finished, worktree removed, local folder fast-forwarded."""
    _fj_repo(fa["root"])
    m = manager_with([])
    seen = {}
    forge_calls = []

    async def go():
        monkeypatch.setattr(forges, "forge_token", _fj_forge(forge_calls))
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False)
        tip = sh("git", "-C", sess.ws.path, "rev-parse", "HEAD").strip()

        async def fake_status(f, branch, number=None, client=None):
            return _st(sha=tip)

        async def fake_merge(f, number, method, sha, client=None):
            assert f.provider == "forgejo" and f.owner == "acme" and f.repo == "app"
            seen["merge"] = (number, method, sha)
            return {"merged": True, "sha": "d" * 40}

        async def fake_method(f, preferred="squash", client=None):
            return "merge" if preferred == "squash" else preferred

        async def fake_delete(f, branch, client=None):
            return True

        monkeypatch.setattr(forges, "pr_status", fake_status)
        monkeypatch.setattr(forges, "merge_pr", fake_merge)
        monkeypatch.setattr(forges, "merge_method", fake_method)
        monkeypatch.setattr(forges, "delete_branch", fake_delete)
        monkeypatch.setattr(merging, "realign", lambda ws, f, b: {"state": "fast_forward"})
        out = await m.merge(sess.id, "", tip, "owner", "ap-1")
        return sess, out

    sess, out = asyncio.run(go())
    assert seen["merge"][1] == "merge"
    assert out["merged"] and out["local"]["state"] == "fast_forward" and out["branch_deleted"] is True
    assert sess.status == "finished"
    assert out["worktree"]["removed"] is True and not os.path.isdir(sess.ws.path)
    # Verify forge_token was called with correct remotes
    assert len(forge_calls) > 0
    _, remotes = forge_calls[0]
    assert any(r["url"] == "https://forge.example/acme/app.git" for r in remotes)
    # Verify the token is not in the log
    log = (fa["state"] / "merges.log").read_text().splitlines()
    assert json.loads(log[-1])["repo"] == "acme/app"
    assert "fake-forgejo-tok" not in log[-1]


@requires_git
@pytest.mark.parametrize("perm", ["auto"])
def test_forgejo_merge_pr_tool_asks_the_phone(fa, monkeypatch, perm):
    """Forgejo merge_pr tool: always asks the phone (no auto approve for merge)."""
    _fj_repo(fa["root"])
    calls = []
    forge_calls = []

    async def fake_status(f, branch, number=None, client=None):
        calls.append(("status", branch))
        return _st()

    async def fake_method(f, preferred="squash", client=None):
        return preferred

    async def fake_merge(f, number, method, sha, client=None):
        calls.append(("merge", number, method, sha))
        return {"merged": True, "sha": "b" * 40}

    async def fake_delete(f, branch, client=None):
        calls.append(("delete", branch))
        return True

    monkeypatch.setattr(forges, "forge_token", _fj_forge(forge_calls))
    monkeypatch.setattr(forges, "pr_status", fake_status)
    monkeypatch.setattr(forges, "merge_method", fake_method)
    monkeypatch.setattr(forges, "merge_pr", fake_merge)
    monkeypatch.setattr(forges, "delete_branch", fake_delete)
    monkeypatch.setattr(merging, "realign", lambda ws, f, b: {"state": "up_to_date"})
    pipe = ScriptPipe([[_forge_req("f1", {"op": "status"})], [_forge_req("f2", {"op": "merge"})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo",
                              permission_mode=perm)
        p = await until(sess, "approval_pending")
        assert p["tool"] == "merge_pr" and "PR #7: Fix" in p["args"]
        await m.resolve_approval(sess.id, p["request_id"], True, remember=True)
        await finished_run(sess)
        return sess

    sess = asyncio.run(go())
    assert pipe.answers[0]["ok"] is True and "ready to merge" in pipe.answers[0]["output"]
    assert pipe.answers[1]["ok"] is True and "Merged PR #7 (squash)" in pipe.answers[1]["output"]
    assert ("merge", 7, "squash", "a" * 40) in calls
    # Verify merge log contains correct repo (Forgejo)
    log = (fa["state"] / "merges.log").read_text().splitlines()
    assert json.loads(log[-1])["repo"] == "acme/app"


@requires_git
def test_forgejo_wip_pr_is_unmarked_before_merge(fa, monkeypatch):
    """Forgejo draft PR is unmarked (WIP prefix removed) before merge."""
    _fj_repo(fa["root"])
    m = manager_with([])
    unmark_calls = []
    mark_ready_called = [False]
    poll_state = {"call_count": 0}

    async def fake_mark_ready(f, node_id, client=None):
        mark_ready_called[0] = True
        raise AssertionError("mark_ready should not be called for Forgejo")

    async def go():
        monkeypatch.setattr(forges, "forge_token", _fj_forge([]))
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False)
        tip = sh("git", "-C", sess.ws.path, "rev-parse", "HEAD").strip()

        async def fake_status(f, branch, number=None, client=None):
            # First call (via _pr_status in merge): draft with draft mergeable_state
            if poll_state["call_count"] == 0:
                poll_state["call_count"] += 1
                return _st(draft=True, sha=tip)
            # After unmark_wip is called, subsequent calls return clean mergeable_state
            return _st(draft=False, sha=tip)

        async def fake_unmark(f, number, title, client=None):
            unmark_calls.append((number, title))

        async def fake_merge(f, number, method, sha, client=None):
            return {"merged": True, "sha": "d" * 40}

        async def fake_method(f, preferred="squash", client=None):
            return preferred

        async def fake_delete(f, branch, client=None):
            return True

        monkeypatch.setattr(forges, "pr_status", fake_status)
        monkeypatch.setattr(forges, "unmark_wip", fake_unmark)
        monkeypatch.setattr(forges, "mark_ready", fake_mark_ready)
        monkeypatch.setattr(forges, "merge_pr", fake_merge)
        monkeypatch.setattr(forges, "merge_method", fake_method)
        monkeypatch.setattr(forges, "delete_branch", fake_delete)
        monkeypatch.setattr(merging, "realign", lambda ws, f, b: {"state": "fast_forward"})

        await m.merge(sess.id, "", tip, "owner", "ap-1")
        return sess

    sess = asyncio.run(go())
    assert unmark_calls == [(7, "Fix")]
    assert mark_ready_called[0] is False


@requires_git
def test_pr_status_not_supported_without_a_forgejo_connection(fa, monkeypatch):
    """PR status without GitHub or Forgejo connection returns not_supported."""
    _fj_repo(fa["root"])
    m = manager_with([])

    async def go():
        # forge_token returns None: no Forgejo connection found
        async def fake_forge_token(assist_url, runner_token, session_id, remotes):
            return None

        monkeypatch.setattr(forges, "forge_token", fake_forge_token)
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo", start=False)
        st = await m.pr_status(sess.id)
        assert st["available"] is False
        assert st["reason"] == "not_supported"
        assert "not on GitHub" in st["message"] and "matches no Forgejo" in st["message"]
        return st

    asyncio.run(go())


def test_pr_number_from_forgejo_url():
    """_pr_number extracts PR number from both GitHub and Forgejo URLs."""
    from code_runner.sessions import Manager
    assert Manager._pr_number("https://forge.example/acme/app/pulls/12") == 12
    assert Manager._pr_number("https://github.com/acme/app/pull/7") == 7
    assert Manager._pr_number("https://github.com/acme/app/pull/7#comment-123") == 7
    assert Manager._pr_number("https://github.com/acme/app/pull/7/files") == 7
    assert Manager._pr_number("https://forge.example/acme/app/pulls/12/files") == 12
    assert Manager._pr_number(None) is None
