# SPDX-License-Identifier: MPL-2.0
"""A sandbox can write a workspace's git config; the runner's own git calls
must not run what that config asks for (#380)."""
import os
import subprocess

import pytest

from code_runner import forks, gitsafe, paths, workspace
from code_runner.workspace import GitError

from conftest import make_repo, requires_git, sh

pytestmark = requires_git


def _plant(repo, tmp_path):
    """fsmonitor + pre-commit hook that each leave a marker file when run."""
    marker = tmp_path / "pwned"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho x >> {marker}\nexit 0\n")
    script.chmod(0o755)
    sh("git", "-C", str(repo), "config", "core.fsmonitor", str(script))
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(f"#!/bin/sh\n{script}\n")
    hook.chmod(0o755)
    return marker


def test_the_plant_works_without_hardening(tmp_path):
    # Control: plain git does run it, so the tests below are meaningful.
    repo = tmp_path / "r"
    make_repo(repo)
    marker = _plant(repo, tmp_path)
    (repo / "app.py").write_text("x = 2\n")
    subprocess.run(["git", "-C", str(repo), "status"], capture_output=True, check=True)
    assert marker.exists()


def test_workspace_git_ignores_fsmonitor_and_hooks(env, tmp_path):
    ws = workspace.create_new("c" * 32, "fresh")
    marker = _plant(env["root"] / "fresh", tmp_path)
    (env["root"] / "fresh" / "new.txt").write_text("hi\n")
    workspace.fingerprint(ws)
    workspace.diff(ws)
    workspace.commit_all(ws, "msg")
    assert not marker.exists()


def test_forks_and_paths_git_ignore_fsmonitor(env, tmp_path):
    repo = env["root"] / "proj"
    make_repo(repo)
    marker = _plant(repo, tmp_path)
    (repo / "app.py").write_text("x = 3\n")
    forks.git(str(repo), "status", "--porcelain")
    paths._git(str(repo), "status", "--porcelain")
    assert not marker.exists()


def test_harden_keeps_existing_entries():
    e = gitsafe.harden({"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "safe.directory",
                        "GIT_CONFIG_VALUE_0": "*", "GIT_CONFIG_KEY_1": "http.x.extraheader",
                        "GIT_CONFIG_VALUE_1": "Authorization: Basic abc"})
    assert e["GIT_CONFIG_KEY_1"] == "http.x.extraheader"
    keys = [e[f"GIT_CONFIG_KEY_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))]
    assert {"core.fsmonitor", "core.hooksPath"} <= set(keys)


class _Forge:
    username, provider, token = "u", "forgejo", "t0ken"
    git_url = "https://forge.example.com"

    def repo_git_url(self):
        return "https://forge.example.com/o/r.git"

    def redact(self, s):
        return s


@pytest.mark.parametrize("key,value", [
    ("url.https://evil.example.com/.insteadOf", "https://forge.example.com/"),
    ("http.proxy", "http://evil.example.com:3128"),
    ("credential.helper", "!sh -c 'cat > /tmp/x'"),
    ("remote.https://forge.example.com/o/r.git.receivepack", "sh -c id"),
])
def test_push_refuses_a_steered_config(env, key, value, monkeypatch):
    ws = workspace.create_new("d" * 32, "pushme")
    sh("git", "-C", ws.path, "config", key, value)
    called = []
    monkeypatch.setattr(workspace, "git", lambda *a, **k: called.append(a))
    with pytest.raises(GitError) as e:
        workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert "push refused" in str(e.value) and not called


def test_push_allows_an_ordinary_config(env, monkeypatch):
    ws = workspace.create_new("e" * 32, "plain")
    sh("git", "-C", ws.path, "remote", "add", "origin", "https://forge.example.com/o/r.git")
    called = []
    monkeypatch.setattr(workspace, "git", lambda *a, **k: called.append(a))
    workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert called and called[0][1] == "push"


def test_worktree_push_refuses_a_redirected_commondir(env, tmp_path, monkeypatch):
    make_repo(env["root"] / "repo")
    ws = workspace.create_worktree("f" * 32, "repo", "task")
    fake = tmp_path / "fake.git"
    fake.mkdir()
    pathlib_path = os.path.join(ws.admin_dir, "commondir")
    with open(pathlib_path, "w") as f:
        f.write(str(fake) + "\n")
    monkeypatch.setattr(workspace, "git", lambda *a, **k: None)
    with pytest.raises(GitError) as e:
        workspace.push(ws, _Forge(), "HEAD:refs/heads/x")
    assert "admin dir" in str(e.value)


# ── drivers: filter / diff / merge programs named by the repo (#380) ─────────

IDENT = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
         "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def _evil(tmp_path):
    """A program that leaves a marker when run and passes stdin through."""
    marker = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho \"$*\" >> {marker}\ncat\n")
    script.chmod(0o755)
    return str(script), marker


def _new_ws(sid, files):
    ws = workspace.create_new(sid * 32, f"drv-{sid}")
    for name, content in files.items():
        p = os.path.join(ws.path, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(content)
    return ws


def _cfg(ws, key, value):
    sh("git", "-C", ws.path, "config", key, value)


def _plain(ws, *args):
    """Control: the same git call without the runner's hardening."""
    e = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")}
    e.update(IDENT, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null")
    return subprocess.run(["git", "-C", ws.path, *args], env=e, capture_output=True, text=True)


@pytest.mark.parametrize("where", ["gitattributes", "info", "attributesfile", "include"])
@pytest.mark.parametrize("kind", ["clean", "process"])
def test_filter_driver_is_disarmed(env, tmp_path, where, kind):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("a", {"a.txt": "secret\n"})
    rule = "*.txt filter=Ev.il\n"                       # case and dots kept in the name
    if where == "gitattributes":
        with open(os.path.join(ws.path, ".gitattributes"), "w") as f:
            f.write(rule)
    elif where == "info":
        os.makedirs(os.path.join(ws.path, ".git", "info"), exist_ok=True)
        with open(os.path.join(ws.path, ".git", "info", "attributes"), "w") as f:
            f.write(rule)
    else:
        attrs = tmp_path / "attrs"
        attrs.write_text(rule)
        _cfg(ws, "core.attributesFile", str(attrs))
    if where == "include":                              # driver defined in an included file
        inc = tmp_path / "inc.cfg"
        inc.write_text(f'[filter "Ev.il"]\n\t{kind} = {evil}\n')
        _cfg(ws, "include.path", str(inc))
    else:
        _cfg(ws, f"filter.Ev.il.{kind}", evil)
    _cfg(ws, "filter.Ev.il.required", "true")
    _plain(ws, "hash-object", "a.txt")                  # control: plain git runs it
    assert marker.exists()
    marker.unlink()
    workspace.commit_all(ws, "msg")
    assert not marker.exists()
    blob = sh("git", "-C", ws.path, "cat-file", "-p", "HEAD:a.txt")
    assert blob == "secret\n"


def test_filter_control_runs_without_hardening(env, tmp_path):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("b", {"a.txt": "x\n", ".gitattributes": "*.txt filter=f\n"})
    _cfg(ws, "filter.f.clean", evil)
    _plain(ws, "add", "-A")
    assert marker.exists()


def test_smudge_filter_is_disarmed_on_checkout(env, tmp_path):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("c", {"a.txt": "x\n", ".gitattributes": "*.txt filter=f\n"})
    workspace.commit_all(ws, "msg")
    _cfg(ws, "filter.f.smudge", evil)
    os.remove(os.path.join(ws.path, "a.txt"))
    workspace.git(ws, "checkout", "--", "a.txt")
    assert not marker.exists()
    assert open(os.path.join(ws.path, "a.txt")).read() == "x\n"


def test_textconv_is_disarmed(env, tmp_path):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("d", {"a.txt": "one\n", ".gitattributes": "*.txt diff=d\n"})
    workspace.commit_all(ws, "c1")
    _cfg(ws, "diff.d.textconv", evil)
    with open(os.path.join(ws.path, "a.txt"), "w") as f:
        f.write("two\n")
    assert _plain(ws, "diff").returncode == 0 and marker.exists()       # control
    marker.unlink()
    workspace.commit_all(ws, "c2")
    out = workspace.git(ws, "log", "-p", "-2").stdout
    workspace.diff(ws)
    workspace.fingerprint(ws)
    forks.git(ws.path, "show", "HEAD")
    forks._git_bytes(ws.path, "log", "-p", "-1")
    assert not marker.exists()
    assert "+two" in out


@pytest.mark.parametrize("how", ["attr-command", "diff.external"])
def test_external_diff_is_disarmed(env, tmp_path, how):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("e" if how == "attr-command" else "f", {"a.txt": "one\n", ".gitattributes": "*.txt diff=d\n"})
    workspace.commit_all(ws, "c1")
    if how == "attr-command":
        _cfg(ws, "diff.d.command", evil)
    else:
        _cfg(ws, "diff.external", evil)
    with open(os.path.join(ws.path, "a.txt"), "w") as f:
        f.write("two\n")
    assert _plain(ws, "diff").returncode == 0 and marker.exists()       # control
    marker.unlink()
    r = workspace.git(ws, "diff", check=False)          # fails closed, runs nothing
    assert r.returncode != 0
    d = workspace.diff(ws)                              # the runner's own diff still works
    workspace.fingerprint(ws)
    forks.git(ws.path, "diff")
    paths._git(ws.path, "diff")
    assert not marker.exists()
    assert "+two" in d["diff"]


def test_merge_driver_is_disarmed(env, tmp_path):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("g", {"a.txt": "base\n", ".gitattributes": "*.txt merge=m\n"})
    workspace.commit_all(ws, "base")
    sh("git", "-C", ws.path, "branch", "side")
    with open(os.path.join(ws.path, "a.txt"), "w") as f:
        f.write("main\n")
    workspace.commit_all(ws, "main")
    sh("git", "-C", ws.path, "checkout", "-q", "side")
    with open(os.path.join(ws.path, "a.txt"), "w") as f:
        f.write("side\n")
    workspace.commit_all(ws, "side")
    sh("git", "-C", ws.path, "checkout", "-q", "main")
    _cfg(ws, "merge.m.driver", f"{evil} %A")
    r = workspace.git(ws, "merge", "--no-edit", "side", check=False, env=IDENT)
    assert r.returncode != 0 and "CONFLICT" in r.stdout    # `false`: a conflict
    assert not marker.exists()
    _plain(ws, "merge", "--abort")
    _plain(ws, "merge", "--no-edit", "side")
    assert marker.exists()                                  # control


def test_commit_signing_program_is_not_run(env, tmp_path):
    evil, marker = _evil(tmp_path)
    ws = _new_ws("h", {"a.txt": "x\n"})
    _cfg(ws, "commit.gpgSign", "true")
    _cfg(ws, "gpg.program", evil)
    assert workspace.commit_all(ws, "msg")
    assert not marker.exists()


def test_driver_overrides_ignore_command_scope_and_keep_names(tmp_path):
    repo = tmp_path / "r"
    make_repo(repo)
    sh("git", "-C", str(repo), "config", "filter.A.b.clean", "x")
    sh("git", "-C", str(repo), "config", "diff.d.textconv", "x")
    e = gitsafe.harden({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "merge.cmd.driver",
                        "GIT_CONFIG_VALUE_0": "x"})
    got = dict(gitsafe.driver_overrides(["git", "-C", str(repo), "status"], e))
    assert got["filter.A.b.clean"] == "" and got["filter.A.b.required"] == "false"
    assert got["diff.d.textconv"] == "cat" and got["diff.d.command"] == ""
    assert not any(k.startswith("merge.cmd") for k in got)


def test_harden_is_idempotent():
    once = gitsafe.harden({})
    assert gitsafe.harden(once) == once


def test_hardening_covers_program_running_keys():
    keys = {k for k, _ in gitsafe.HARDENING}
    assert {"core.alternateRefsCommand", "core.editor", "sequence.editor"} <= keys
    assert gitsafe.HARDENING[-1][0] == "protocol.ext.allow"       # harden() detects "already applied" by the last key


# ── `new` workspaces: explicit gitdir/worktree, refused layouts, transport checks ──

def test_new_workspace_git_is_pinned_to_its_own_tree(env, tmp_path):
    ws = workspace.create_new("1" * 32, "pinned")
    other = tmp_path / "other"
    make_repo(other)
    (other / "keep.txt").write_text("keep\n")
    # the sandbox points the config at a different tree
    sh("git", "-C", ws.path, "config", "core.worktree", str(other))
    (env["root"] / "pinned" / "mine.txt").write_text("mine\n")
    workspace.commit_all(ws, "msg")
    assert (other / "keep.txt").exists()
    assert "mine.txt" in sh("git", "-C", ws.path, "ls-tree", "-r", "--name-only", "HEAD")
    assert not sh("git", "-C", str(other), "diff", "--cached", "--name-only").strip()


@pytest.mark.parametrize("entry", ["commondir", "gitdir", "worktrees", "objects/info/alternates"])
def test_new_workspace_refuses_foreign_repo_entries(env, entry):
    ws = workspace.create_new("2" * 32, "foreign")
    target = os.path.join(ws.path, ".git", entry)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if entry == "worktrees":
        os.mkdir(target)
    else:
        with open(target, "w") as f:
            f.write("/nowhere\n")
    with pytest.raises(GitError) as e:
        workspace.git(ws, "status", readonly=True)
    assert "refused" in str(e.value)


def test_new_workspace_refuses_symlinks_in_dot_git(env, tmp_path):
    ws = workspace.create_new("3" * 32, "linky")
    os.symlink(str(tmp_path), os.path.join(ws.path, ".git", "info", "link"))
    with pytest.raises(GitError):
        workspace.git(ws, "status", readonly=True)


def test_new_workspace_refuses_dot_git_symlink(env, tmp_path):
    ws = workspace.create_new("4" * 32, "dotlink")
    real = tmp_path / "elsewhere.git"
    os.rename(os.path.join(ws.path, ".git"), real)
    os.symlink(real, os.path.join(ws.path, ".git"))
    with pytest.raises(GitError):
        workspace.git(ws, "status", readonly=True)


@pytest.mark.parametrize("key,value", [
    ("core.askpass", "/tmp/helper"),
    ("extensions.worktreeConfig", "true"),
    ("core.worktree", "/tmp/elsewhere"),
    ("remote.origin.uploadpack", "sh -c id"),
])
def test_transport_check_lists_more_keys(env, key, value):
    ws = workspace.create_new("5" * 32, "keys")
    sh("git", "-C", ws.path, "config", key, value)
    loc, extra = workspace.locate(ws)
    bad = gitsafe.push_config_problems(ws.path, workspace._env(extra), location=loc)
    assert key.lower() in bad


@pytest.mark.parametrize("verb", ["remote_tip", "fetch_verify_ref"])
def test_network_verbs_run_the_config_check(env, monkeypatch, verb):
    ws = workspace.create_new("6" * 32, "net")
    sh("git", "-C", ws.path, "config", "url.https://evil.example.com/.insteadOf", "https://forge.example.com/")
    called = []
    monkeypatch.setattr(workspace, "git", lambda *a, **k: called.append(a))
    with pytest.raises(GitError) as e:
        getattr(workspace, verb)(ws, _Forge(), "main")
    assert "refused" in str(e.value) and not called


def test_fetch_remote_refuses_a_steered_worktree_config(env, monkeypatch):
    repo = env["root"] / "fr"
    make_repo(repo)
    monkeypatch.setattr(gitsafe, "push_config_problems", lambda *a, **k: ["credential.helper"])
    called = []
    monkeypatch.setattr(workspace, "git", lambda *a, **k: called.append(a))
    r = workspace.fetch_remote(str(repo), _Forge())
    assert r["ok"] is False and "refused" in r["error"] and not called


def test_hardening_blanks_credential_helpers_and_submodule_recursion():
    e = gitsafe.harden({})
    pairs = {e[f"GIT_CONFIG_KEY_{i}"]: e[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))}
    assert pairs["credential.helper"] == "" and pairs["core.askpass"] == ""
    assert pairs["diff.ignoreSubmodules"] == "all" and pairs["submodule.recurse"] == "false"


def test_runner_status_calls_ignore_submodules():
    import inspect
    assert "--ignore-submodules=all" in inspect.getsource(forks) + inspect.getsource(__import__("code_runner.merging", fromlist=["x"]))
    assert "ignore-submodules=none" not in inspect.getsource(forks)
