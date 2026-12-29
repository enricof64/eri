# SPDX-License-Identifier: MPL-2.0
"""The three workspace modes, diffs, fingerprints, finish, ownership."""
import os
import subprocess

import pytest

from code_runner import workspace
from code_runner.paths import PathError

from conftest import make_repo, requires_git, sh

pytestmark = requires_git


def _wt(env, sid="a" * 32, task="Fix the bug", base=None):
    make_repo(env["root"] / "repo")
    return workspace.create_worktree(sid, "repo", task, base)


# ── worktree mode ───────────────────────────────────────────────────────────

def test_worktree_create(env):
    ws = _wt(env)
    assert ws.mode == "worktree" and ws.created
    assert os.path.dirname(ws.path) == os.path.realpath(env["root"])
    assert os.path.basename(ws.path) == "wt-code-repo-aaaaaaaa"
    assert ws.branch == "eri/code/fix-the-bug-aaaaaaaa"
    assert os.path.isfile(os.path.join(ws.path, ".git"))
    assert ws.admin_dir.startswith(os.path.realpath(env["root"] / "repo" / ".git" / "worktrees"))
    head = sh("git", "-C", str(env["root"] / "repo"), "rev-parse", "HEAD").strip()
    assert ws.base == head
    branches = sh("git", "-C", str(env["root"] / "repo"), "branch", "--list")
    assert "eri/code/fix-the-bug-aaaaaaaa" in branches


def test_worktree_needs_git(env):
    (env["root"] / "plain").mkdir()
    with pytest.raises(PathError) as e:
        workspace.create_worktree("b" * 32, "plain", "x")
    assert e.value.code == "workspace.not_git"


def test_worktree_bad_base(env):
    make_repo(env["root"] / "repo")
    for bad in ("--upload-pack=x", "nope", "a b"):
        with pytest.raises(PathError):
            workspace.create_worktree("c" * 32, "repo", "x", bad)


def test_diff_and_fingerprint(env):
    ws = _wt(env)
    f0 = workspace.fingerprint(ws)
    assert workspace.diff(ws)["files"] == []
    with open(os.path.join(ws.path, "app.py"), "w") as f:
        f.write("x = 2\ny = 3\n")
    f1 = workspace.fingerprint(ws)
    assert f1 != f0
    with open(os.path.join(ws.path, "new_test.py"), "w") as f:
        f.write("def test_x():\n    assert True\n")
    f2 = workspace.fingerprint(ws)
    assert f2 != f1
    assert workspace.fingerprint(ws) == f2                       # stable when nothing changes
    d = workspace.diff(ws)
    files = {x["path"]: x for x in d["files"]}
    assert files["app.py"]["added"] == 2 and files["app.py"]["removed"] == 1
    assert files["new_test.py"]["status"] == "added" and files["new_test.py"]["added"] == 2
    assert "+y = 3" in d["diff"] and "+def test_x" in d["diff"]
    assert workspace.numstat_path(ws, "app.py")["added"] == 2
    # read-only inspection did not stage anything
    assert sh("git", "-C", ws.path, "diff", "--cached", "--name-only").strip() == ""


def test_changed_blob_ids_follow_the_content_of_each_changed_file(env):
    ws = _wt(env)
    assert workspace.changed_blob_ids(ws) == []
    p = os.path.join(ws.path, "app.py")
    with open(p, "w") as f:
        f.write("x = 2\ny = 3\n")
    a = workspace.changed_blob_ids(ws)
    assert [x["path"] for x in a] == ["app.py"] and len(a[0]["fp"]) == 16
    assert a[0]["fp"] == sh("git", "-C", ws.path, "hash-object", "app.py").strip()[:16]
    assert workspace.changed_blob_ids(ws) == a                       # same content, same fingerprint
    with open(p, "w") as f:
        f.write("x = 2\ny = 4\n")
    assert workspace.changed_blob_ids(ws)[0]["fp"] != a[0]["fp"]     # new content, new fingerprint
    for i in range(6):
        with open(os.path.join(ws.path, f"n{i}.py"), "w") as f:
            f.write(f"v = {i}\n")
    assert len(workspace.changed_blob_ids(ws, limit=3)) == 3         # capped
    assert sh("git", "-C", ws.path, "diff", "--cached", "--name-only").strip() == ""


def test_keep_commits_on_branch_and_removes_worktree(env):
    ws = _wt(env)
    with open(os.path.join(ws.path, "app.py"), "w") as f:
        f.write("x = 42\n")
    sha = workspace.commit_all(ws, "ERI Code: change x")
    assert sha
    workspace.remove_worktree(ws, delete_branch=False)
    assert not os.path.exists(ws.path)
    repo = str(env["root"] / "repo")
    assert sh("git", "-C", repo, "show", f"{ws.branch}:app.py") == "x = 42\n"
    assert sh("git", "-C", repo, "log", "-1", "--format=%an", ws.branch).strip() == "ERI Code"


def test_commit_all_clean_is_none(env):
    ws = _wt(env)
    assert workspace.commit_all(ws, "nothing") is None


def test_discard_worktree_deletes_branch(env):
    ws = _wt(env)
    workspace.discard(ws)
    assert not os.path.exists(ws.path)
    assert ws.branch not in sh("git", "-C", str(env["root"] / "repo"), "branch", "--list")


def test_worktree_exists_conflict(env):
    make_repo(env["root"] / "repo")
    (env["root"] / "wt-code-repo-dddddddd").mkdir()
    with pytest.raises(PathError) as e:
        workspace.create_worktree("d" * 32, "repo", "x")
    assert e.value.code == "workspace.exists"


def test_github_repo_parse(env):
    ws = _wt(env)
    repo = str(env["root"] / "repo")
    assert workspace.github_repo(ws) is None
    sh("git", "-C", repo, "remote", "add", "origin", "https://github.com/acme/widget.git")
    assert workspace.github_repo(ws) == ("acme", "widget")
    sh("git", "-C", repo, "remote", "set-url", "origin", "git@github.com:acme/widget.git")
    assert workspace.github_repo(ws) == ("acme", "widget")
    sh("git", "-C", repo, "remote", "set-url", "origin", "https://evil.example/acme/widget.git")
    assert workspace.github_repo(ws) is None


# ── new mode ────────────────────────────────────────────────────────────────

def test_new_project(env):
    ws = workspace.create_new("e" * 32, "my-app")
    assert ws.path == os.path.realpath(env["root"] / "my-app") and ws.created
    assert sh("git", "-C", ws.path, "log", "--format=%s").strip() == "Initial commit"
    assert sh("git", "-C", ws.path, "branch", "--show-current").strip() == "main"
    with open(os.path.join(ws.path, "main.py"), "w") as f:
        f.write("print('hi')\n")
    assert [x["path"] for x in workspace.diff(ws)["files"]] == ["main.py"]
    assert workspace.commit_all(ws, "first")
    workspace.discard(ws)
    assert not os.path.exists(ws.path)


def test_new_project_refuses_existing_and_bad_slug(env):
    (env["root"] / "taken").mkdir()
    with pytest.raises(PathError) as e:
        workspace.create_new("f" * 32, "taken")
    assert e.value.code == "workspace.exists"
    with pytest.raises(PathError):
        workspace.create_new("f" * 32, "../escape")
    assert not os.path.exists(env["root"].parent / "escape")


# ── direct mode ─────────────────────────────────────────────────────────────

def test_direct_snapshot_diff_and_revert(env):
    folder = env["root"] / "notes"
    folder.mkdir()
    (folder / "a.txt").write_text("one\n")
    (folder / "b.txt").write_text("keep\n")
    ws = workspace.create_direct("9" * 32, "notes")
    assert ws.shadow.startswith(str(env["state"]))
    assert not (folder / ".git").exists()                      # shadow is outside the folder
    (folder / "a.txt").write_text("two\n")
    (folder / "b.txt").unlink()
    (folder / "c.txt").write_text("new\n")
    files = {x["path"]: x for x in workspace.diff(ws)["files"]}
    assert {k: v["status"] for k, v in files.items()} == {"a.txt": "modified", "b.txt": "deleted",
                                                         "c.txt": "added"}
    assert workspace.commit_all(ws, "x") is None               # direct: changes stay in place
    workspace.discard(ws)
    assert (folder / "a.txt").read_text() == "one\n"
    assert (folder / "b.txt").read_text() == "keep\n"
    assert not (folder / "c.txt").exists()


def test_direct_refuses_git_and_worktrees(env):
    make_repo(env["root"] / "repo")
    with pytest.raises(PathError) as e:
        workspace.create_direct("8" * 32, "repo")
    assert e.value.code == "workspace.is_git"
    (env["root"] / "wt-code-x").mkdir()
    with pytest.raises(PathError):
        workspace.create_direct("8" * 32, "wt-code-x")


def test_direct_size_cap(env, monkeypatch):
    monkeypatch.setenv("CODE_DIRECT_MAX_MB", "1")
    from code_runner import config
    config.reset()
    folder = env["root"] / "big"
    folder.mkdir()
    (folder / "blob.bin").write_bytes(b"\0" * (2 * 1024 * 1024))
    with pytest.raises(PathError) as e:
        workspace.create_direct("7" * 32, "big")
    assert e.value.code == "workspace.too_big"


# ── ownership ───────────────────────────────────────────────────────────────

def test_run_switches_user_only_as_root(monkeypatch):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(workspace.subprocess, "run", fake_run)
    monkeypatch.setattr(workspace.os, "geteuid", lambda: 0)
    workspace.run(["true"], uid=99, gid=100)
    assert seen["user"] == 99 and seen["group"] == 100 and seen["umask"] == 0o002
    seen.clear()
    workspace.run(["true"], uid=0, gid=0)
    assert "user" not in seen
    monkeypatch.setattr(workspace.os, "geteuid", lambda: 1000)
    workspace.run(["true"], uid=99, gid=100)
    assert "user" not in seen


@pytest.mark.skipif(os.geteuid() != 0, reason="chown needs root")
def test_created_files_get_share_uid_gid(env, monkeypatch):
    p = env["root"]
    while str(p) != "/":                      # pytest's tmp dirs are 0700: let uid 99 traverse
        os.chmod(p, os.stat(p).st_mode | 0o755)
        p = p.parent
    monkeypatch.setenv("CODE_FILE_UID", "99")
    monkeypatch.setenv("CODE_FILE_GID", "100")
    from code_runner import config
    config.reset()
    ws = workspace.create_new("6" * 32, "owned")
    for dirpath, dirnames, filenames in os.walk(ws.path):
        for n in [dirpath] + [os.path.join(dirpath, x) for x in filenames]:
            st = os.lstat(n)
            assert (st.st_uid, st.st_gid) == (99, 100), n
    make_repo(env["root"] / "repo")
    wt = workspace.create_worktree("5" * 32, "repo", "t")
    st = os.stat(os.path.join(wt.path, "app.py"))
    assert (st.st_uid, st.st_gid) == (99, 100)
    st = os.stat(wt.admin_dir)
    assert (st.st_uid, st.st_gid) == (99, 100)
