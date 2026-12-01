# SPDX-License-Identifier: AGPL-3.0-only
"""Local forks (SPEC §86): detection, states (squash-merged included) and the
safety rules of the cleanup. Real git in a tmpdir, no network, fictional
project «Acme Care»."""
import json
import os
import time

import pytest
from conftest import requires_git, sh
from fastapi.testclient import TestClient

from code_runner import api, config, forks, paths
from code_runner.sessions import Manager
from code_runner.workspace import Workspace

pytestmark = requires_git

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t"]


def g(path, *args, env=None):
    import subprocess
    e = dict(os.environ)
    e.update(env or {})
    return subprocess.run(["git", "-C", str(path), *GIT_ID, *args], check=True, capture_output=True,
                          text=True, env=e).stdout.strip()


def commit(path, name, content, msg, env=None):
    with open(os.path.join(path, name), "w") as f:
        f.write(content)
    g(path, "add", "-A")
    g(path, "commit", "-qm", msg, env=env)


@pytest.fixture
def world(env, tmp_path, monkeypatch):
    """origin (bare, outside the root) <- acme-care (main checkout) with
    worktrees in the root and a second clone of the same remote."""
    monkeypatch.setenv("CODE_FORKS_GRACE_H", "0")
    config.reset()
    forks.reset_cache()
    root = env["root"]
    origin = tmp_path / "origin.git"
    sh("git", "init", "-q", "--bare", "-b", "main", str(origin))
    main = root / "acme-care"
    sh("git", "clone", "-q", str(origin), str(main))
    g(main, "checkout", "-q", "-b", "main")
    commit(main, "README.md", "Acme Care\n", "init")
    g(main, "push", "-q", "-u", "origin", "main")
    g(main, "remote", "set-head", "origin", "main")

    def worktree(name, branch):
        g(main, "worktree", "add", "-q", "-b", branch, str(root / name), "main")
        return root / name

    # merged with a merge commit (ancestry)
    wt = worktree("wt-merged", "feat/merged")
    commit(wt, "a.txt", "a\n", "feat a")
    g(wt, "push", "-q", "origin", "feat/merged")
    g(main, "merge", "-q", "--no-ff", "feat/merged", "-m", "Merge feat/merged")
    # squash-merged: one commit on main with the same diff, the branch never merged
    wt = worktree("wt-squash", "feat/squash")
    commit(wt, "s1.txt", "one\n", "squash part 1")
    commit(wt, "s2.txt", "two\n", "squash part 2")
    g(main, "merge", "-q", "--squash", "feat/squash")
    g(main, "commit", "-qm", "Squash feat/squash (#7)")
    # active: commits nobody merged
    wt = worktree("wt-active", "feat/active")
    commit(wt, "x.txt", "x\n", "work in progress")
    # merged but dirty (an untracked file)
    wt = worktree("wt-dirty", "feat/dirty")
    commit(wt, "d.txt", "d\n", "dirty feat")
    g(main, "merge", "-q", "--no-ff", "feat/dirty", "-m", "Merge feat/dirty")
    with open(wt / "notes.txt", "w") as f:
        f.write("not committed\n")
    # abandoned: an old commit, never merged, no PR
    wt = worktree("wt-old", "feat/old")
    old = {"GIT_AUTHOR_DATE": "2025-01-01T10:00:00", "GIT_COMMITTER_DATE": "2025-01-01T10:00:00"}
    commit(wt, "o.txt", "o\n", "old idea", env=old)
    g(main, "push", "-q", "origin", "main")
    g(main, "fetch", "-q", "origin")
    # a second clone of the same remote, on a branch merged into main
    clone = root / "acme-care-copy"
    sh("git", "clone", "-q", str(origin), str(clone))
    g(clone, "checkout", "-q", "-b", "fix/copy", "origin/main~1")
    # a plain folder and an unrelated repo stay as they are
    (root / "notes").mkdir()
    other = root / "other"
    sh("git", "init", "-q", "-b", "main", str(other))
    commit(other, "x", "x", "x")
    yield {"root": root, "main": main, "origin": origin, "clone": clone}
    forks.reset_cache()


def by_name(rows):
    return {r["name"]: r for r in rows}


def test_remote_key_forms():
    k = "forge.test/acme/acme-care"
    for u in ("https://forge.test/acme/acme-care.git", "https://user:secret@forge.test/acme/acme-care",
              "git@forge.test:acme/acme-care.git", "ssh://git@forge.test:2222/acme/acme-care.git",
              "HTTPS://Forge.test/Acme/Acme-Care/"):
        assert forks.remote_key(u) == k
    assert forks.remote_key("https://www.github.com/acme/x") == "github.com/acme/x"
    assert forks.owner_repo("git@forge.test:acme/acme-care.git") == ("acme", "acme-care")
    assert forks.remote_key("") == ""


def test_picker_shows_main_projects_with_a_fork_count(world):
    rows = {r["path"]: r for r in paths.listing(False, False)}
    assert "acme-care" in rows and rows["acme-care"]["forks"] == 6       # 5 worktrees + 1 clone
    assert "acme-care-copy" not in rows                                  # the clone is a fork
    assert not any(p.startswith("wt-") for p in rows)
    assert rows["other"]["forks"] == 0 and rows["notes"]["git"] is False
    # the old view stays available
    old = {r["path"] for r in paths.listing(False, False, group_forks=False)}
    assert "acme-care-copy" in old
    every = {r["path"] for r in paths.listing(True, False)}
    assert "wt-merged" in every


def test_detection_and_states(world):
    out = forks.scan("acme-care")
    assert len(out["projects"]) == 1
    proj = out["projects"][0]
    assert proj["path"] == "acme-care" and proj["default_branch"] == "main"
    rows = by_name(proj["forks"])
    assert set(rows) == {"wt-merged", "wt-squash", "wt-active", "wt-dirty", "wt-old", "acme-care-copy"}
    assert rows["wt-merged"]["kind"] == "worktree" and rows["acme-care-copy"]["kind"] == "clone"
    assert rows["wt-merged"]["state"] == "merged" and rows["wt-merged"]["merged_by"] == "ancestry"
    assert rows["wt-squash"]["state"] == "merged" and rows["wt-squash"]["merged_by"] == "squash"
    assert rows["wt-squash"]["ahead"] == 2                                # squash: not an ancestor
    assert rows["wt-active"]["state"] == "active" and rows["wt-active"]["ahead"] == 1
    assert rows["wt-active"]["unpushed"] == 1
    assert rows["wt-old"]["state"] == "abandoned" and not rows["wt-old"]["cleanable"]
    assert rows["wt-dirty"]["state"] == "merged" and rows["wt-dirty"]["dirty"] is True
    assert rows["wt-dirty"]["cleanable"] is False and "dirty" in rows["wt-dirty"]["blocked"]
    assert rows["acme-care-copy"]["state"] == "merged" and rows["acme-care-copy"]["cleanable"]
    c = proj["counts"]
    assert (c["merged"], c["active"], c["abandoned"], c["merged_dirty"]) == (4, 1, 1, 1)
    assert c["cleanable"] == 3
    # the same project by its remote key
    key = proj["key"]
    assert forks.scan(key=key)["projects"][0]["path"] == "acme-care"


def test_pr_merged_counts_only_for_the_exact_tip(world):
    tip = g(world["root"] / "wt-active", "rev-parse", "HEAD")
    key = forks.scan("acme-care")["projects"][0]["key"]
    prs = {key: {"feat/active": {"number": 9, "url": "https://forge.test/acme/acme-care/pull/9",
                                 "state": "merged", "merged": True, "head_sha": tip}}}
    row = by_name(forks.scan("acme-care", prs=prs)["projects"][0]["forks"])["wt-active"]
    assert row["state"] == "merged" and row["merged_by"] == "pr" and row["pr"]["number"] == 9
    # a commit after the merged PR: not merged any more
    prs[key]["feat/active"]["head_sha"] = "0" * 40
    row = by_name(forks.scan("acme-care", prs=prs, fresh=True)["projects"][0]["forks"])["wt-active"]
    assert row["state"] == "active"


def test_open_pr_is_never_abandoned(world):
    key = forks.scan("acme-care")["projects"][0]["key"]
    prs = {key: {"feat/old": {"number": 3, "state": "open"}}}
    row = by_name(forks.scan("acme-care", prs=prs, fresh=True)["projects"][0]["forks"])["wt-old"]
    assert row["state"] == "active"


def test_grace_period_keeps_a_fresh_worktree_active(world, monkeypatch):
    monkeypatch.setenv("CODE_FORKS_GRACE_H", "6")
    config.reset()
    forks.reset_cache()
    rows = by_name(forks.scan("acme-care")["projects"][0]["forks"])
    assert rows["wt-merged"]["state"] == "active" and rows["wt-merged"].get("grace")


def test_cleanup_removes_only_merged_and_clean(world):
    root, main = world["root"], world["main"]
    res = forks.cleanup("acme-care", who="alice")
    removed = {r["path"] for r in res["removed"]}
    assert removed == {"wt-merged", "wt-squash", "acme-care-copy"}
    skipped = {r["path"]: r["reasons"] for r in res["skipped"]}
    assert "dirty" in skipped["wt-dirty"]
    assert "not_merged" in skipped["wt-active"] and "not_merged" in skipped["wt-old"]
    # worktrees gone, branches deleted (the squash one needed -D), the rest intact
    assert not (root / "wt-merged").exists() and not (root / "wt-squash").exists()
    branches = g(main, "branch", "--format=%(refname:short)").split()
    assert "feat/merged" not in branches and "feat/squash" not in branches
    assert {"feat/active", "feat/dirty", "feat/old", "main"} <= set(branches)
    assert (root / "wt-dirty" / "notes.txt").exists() and (root / "wt-active").exists()
    assert (main / ".git").is_dir()
    # the clone is moved to the trash, not deleted
    assert not world["clone"].exists()
    trashed = os.listdir(root / ".trash" / "forks")
    assert len(trashed) == 1 and trashed[0].endswith("-acme-care-copy")
    # every step logged, no secrets
    log = forks.history()
    assert {e["path"] for e in log} == removed and all(e["who"] == "alice" for e in log)
    assert all(e["ok"] for e in log)
    assert "worktree prune" in json.dumps(log)


def test_cleanup_never_removes_the_main_checkout_or_unknown_paths(world):
    res = forks.cleanup("acme-care", paths=["acme-care", "wt-active", "../etc", "notes"])
    assert res["removed"] == []
    reasons = {r["path"]: r["reasons"] for r in res["skipped"]}
    assert reasons["acme-care"] == ["not_a_fork"] and reasons["notes"] == ["not_a_fork"]
    assert "not_merged" in reasons["wt-active"]
    assert world["main"].is_dir() and (world["main"] / ".git").is_dir()


def test_cleanup_skips_unpushed_commits_after_a_merge(world):
    wt = world["root"] / "wt-merged"
    commit(wt, "later.txt", "later\n", "a commit after the merge")
    forks.reset_cache()
    res = forks.cleanup("acme-care", paths=["wt-merged"])
    assert res["removed"] == [] and "not_merged" in res["skipped"][0]["reasons"]
    assert wt.exists()


def test_cleanup_skips_a_running_session(world):
    wt = os.path.realpath(world["root"] / "wt-merged")
    res = forks.cleanup("acme-care", paths=["wt-merged"], sessions={wt: "a" * 32})
    assert res["removed"] == [] and "session" in res["skipped"][0]["reasons"]
    assert os.path.isdir(wt)


def test_dry_run_changes_nothing(world):
    res = forks.cleanup("acme-care", dry_run=True)
    assert {r["path"] for r in res["removed"]} == {"wt-merged", "wt-squash", "acme-care-copy"}
    assert (world["root"] / "wt-merged").exists() and world["clone"].exists()
    assert forks.history() == []


def test_clone_with_unpushed_branch_is_kept(world):
    clone = world["clone"]
    g(clone, "checkout", "-q", "-b", "side")
    commit(clone, "side.txt", "s\n", "side work")
    g(clone, "checkout", "-q", "fix/copy")
    forks.reset_cache()
    row = by_name(forks.scan("acme-care")["projects"][0]["forks"])["acme-care-copy"]
    assert row["cleanable"] is False and "unpushed_branches" in row["blocked"]


def test_trash_purge_after_retention(world):
    forks.cleanup("acme-care", paths=["acme-care-copy"])
    t = world["root"] / ".trash" / "forks"
    (name,) = os.listdir(t)
    assert forks.purge_trash() == []
    old = time.time() - 31 * 86400
    os.utime(t / name, (old, old))
    assert forks.purge_trash() == [name] and os.listdir(t) == []


def test_unreachable_worktree_is_listed_but_untouched(world, tmp_path):
    # a worktree whose main repo is not mounted here: counted, never cleaned
    ext = tmp_path / "elsewhere"
    sh("git", "clone", "-q", str(world["origin"]), str(ext))
    g(ext, "worktree", "add", "-q", "-b", "feat/ext", str(world["root"] / "wt-ext"), "origin/main")
    real = ext / ".git"
    os.rename(real, tmp_path / "hidden-git")
    try:
        d = forks.discover()
        assert any(w.path.endswith("wt-ext") for w in d["unreachable"])
        assert forks.scan()["unreachable"] == 1
    finally:
        os.rename(tmp_path / "hidden-git", real)


def test_extra_repo_worktrees_join_the_main_project(world, tmp_path, monkeypatch):
    ext = tmp_path / "deploy-checkout"
    sh("git", "clone", "-q", str(world["origin"]), str(ext))
    g(ext, "worktree", "add", "-q", "-b", "feat/from-ext", str(world["root"] / "wt-ext"), "origin/main")
    monkeypatch.setenv("CODE_FORKS_EXTRA_REPOS", str(ext))
    config.reset()
    forks.reset_cache()
    proj = forks.scan("acme-care")["projects"][0]
    row = by_name(proj["forks"])["wt-ext"]
    assert row["main"] == str(os.path.realpath(ext))
    # the extra checkout is never a fork itself
    assert all(r["name"] != "deploy-checkout" for r in proj["forks"])


def test_manager_protects_unfinished_sessions(env):
    m = Manager(engine_factory=lambda *a: None)
    from code_runner.sessions import Session
    ws = Workspace(mode="worktree", path=str(env["root"] / "wt-code-x"), sid="b" * 32,
                   repo=str(env["root"] / "acme-care"))
    m.sessions["b" * 32] = Session(id="b" * 32, owner="alice", task="", ws=ws, model="m", models=[],
                                   status="idle")
    prot = m.fork_sessions()
    assert prot[os.path.realpath(ws.path)] == "b" * 32
    m.sessions["b" * 32].status = "finished"
    assert m.fork_sessions() == {}


def test_api_scan_and_cleanup(world):
    c = TestClient(api.app)
    api.MANAGER = Manager(engine_factory=lambda *a: None)
    h = {"Authorization": "Bearer runner-token"}
    assert c.post("/forks/scan", json={"project": "acme-care"}).status_code == 401
    r = c.post("/forks/scan", json={"project": "acme-care"}, headers=h)
    assert r.status_code == 200
    body = r.json()
    assert body["projects"][0]["counts"]["cleanable"] == 3 and body["autoclean"]["enabled"] is False
    assert c.post("/forks/scan", json={"project": "../x"}, headers=h).status_code == 422
    assert c.post("/forks/cleanup", json={}, headers=h).status_code == 422
    r = c.post("/forks/cleanup", json={"project": "acme-care", "paths": ["wt-merged"], "who": "alice"}, headers=h)
    assert r.status_code == 200 and [x["path"] for x in r.json()["removed"]] == ["wt-merged"]
    assert c.get("/forks/log", headers=h).json()["results"][0]["path"] == "wt-merged"
    bad = {"project": "acme-care", "prs": {"k": {"b": {"head_sha": "not-hex!"}}}}
    assert c.post("/forks/scan", json=bad, headers=h).status_code == 422
    api.MANAGER = None


def test_autoclean_is_off_by_default_and_safe_when_on(world, monkeypatch):
    import asyncio
    assert config.settings().forks_autoclean is False
    monkeypatch.setenv("CODE_FORKS_AUTOCLEAN", "1")
    config.reset()
    m = Manager(engine_factory=lambda *a: None)
    res = asyncio.run(m.forks_autoclean())
    assert {r["path"] for r in res["removed"]} == {"wt-merged", "wt-squash", "acme-care-copy"}
    assert m.maint["last_forks_result"]["errors"] == 0
    assert (world["root"] / "wt-dirty").exists() and (world["root"] / "wt-active").exists()
