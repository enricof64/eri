# SPDX-License-Identifier: AGPL-3.0-only
"""The sandbox writes a worktree's admin dir (`.git/worktrees/<n>`) and the
workspace's `.git` pointer file. Nothing it writes there may make a git process
of the RUNNER (outside the sandbox, with tokens) read a config of its choosing
(audit V4-C2 #2). Synthetic data; the "payload" only touches a marker file."""
import os
import shutil
import subprocess

import pytest

from code_runner import browse, forks, gitsafe, paths, workspace
from code_runner.workspace import GitError

from conftest import make_repo, requires_git, sh

pytestmark = requires_git


class _SshForge:
    username, provider, token = "u", "forgejo", "t0ken"
    git_url = "ssh://forge.invalid"

    def repo_git_url(self):
        return "ssh://forge.invalid/o/r.git"

    def redact(self, s):
        return s


def _payload(tmp_path):
    marker = tmp_path / "pwned"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho \"$0 $*\" >> {marker}\nexit 1\n")
    script.chmod(0o755)
    return str(script), marker


def _evil_gitdir(ws, tmp_path, script):
    """A complete gitdir INSIDE the workspace (what the sandbox can write),
    whose config carries the commands."""
    evil = os.path.join(ws.path, ".evil-git")
    shutil.copytree(os.path.join(ws.repo, ".git"), evil, symlinks=True)
    for n in ("worktrees",):
        shutil.rmtree(os.path.join(evil, n), ignore_errors=True)
    with open(os.path.join(evil, "config"), "a") as f:
        f.write(f"[core]\n\tsshCommand = {script}\n\tfsmonitor = {script}\n\thooksPath = {tmp_path}/hooks\n"
                f"[protocol \"ext\"]\n\tallow = always\n")
    with open(os.path.join(evil, "HEAD"), "w") as f:
        f.write(f"ref: refs/heads/{ws.branch}\n")
    return evil


def _worktree(env):
    make_repo(env["root"] / "repo")
    return workspace.create_worktree("a" * 32, "repo", "task")


def test_gitfile_redirect_is_refused_before_a_push(env, tmp_path):
    """The `.git` file of the worktree points at a gitdir the sandbox made:
    worktree_admin_ok(admin_dir) still passes (the admin dir is untouched) and
    the push guard only scans the `worktree` scope, so `core.sshCommand` of the
    evil `local` config would run in the runner on the push."""
    script, marker = _payload(tmp_path)
    ws = _worktree(env)
    evil = _evil_gitdir(ws, tmp_path, script)
    with open(os.path.join(ws.path, ".git"), "w") as f:
        f.write(f"gitdir: {evil}\n")
    with pytest.raises(GitError):
        workspace.push(ws, _SshForge(), "HEAD:refs/heads/x")
    assert not marker.exists()


def test_commondir_redirect_never_reaches_git_even_without_the_guard(env, tmp_path):
    """Calls that are not push/commit have no admin-dir guard: they must still
    not read the sandbox's config (explicit GIT_COMMON_DIR), and the hardening
    keeps fsmonitor/hooks off in any case."""
    script, marker = _payload(tmp_path)
    ws = _worktree(env)
    evil = _evil_gitdir(ws, tmp_path, script)
    with open(os.path.join(ws.admin_dir, "commondir"), "w") as f:
        f.write(evil + "\n")
    (tmp_path / "hooks").mkdir()
    for call in (lambda: workspace.git(ws, "status", "--porcelain", readonly=True, check=False),
                 lambda: workspace.git(ws, "config", "--list", "--show-origin", readonly=True, check=False),
                 lambda: workspace.fingerprint(ws),
                 lambda: workspace.diff(ws)):
        try:
            r = call()
        except GitError:
            continue
        if isinstance(r, subprocess.CompletedProcess):
            assert str(evil) not in r.stdout        # the sandbox's config is not even read
    assert not marker.exists()


def test_path_based_callers_refuse_a_redirected_worktree(env, tmp_path):
    """forks/paths/browse run git on a folder given by path: a `.git` file
    that leaves the worktree layout is not followed."""
    script, marker = _payload(tmp_path)
    ws = _worktree(env)
    evil = _evil_gitdir(ws, tmp_path, script)
    with open(os.path.join(ws.path, ".git"), "w") as f:
        f.write(f"gitdir: {evil}\n")
    forks.git(ws.path, "status", "--porcelain")
    paths._git(ws.path, "status", "--porcelain")
    assert forks.git(ws.path, "config", "--list").returncode != 0
    assert not marker.exists()


def test_a_healthy_worktree_still_works(env):
    ws = _worktree(env)
    (env["root"] / ws.path.rsplit("/", 1)[1] / "n.txt").write_text("x\n")
    r = workspace.git(ws, "status", "--porcelain", readonly=True)
    assert "n.txt" in r.stdout
    assert forks.git(ws.path, "status", "--porcelain").returncode == 0
    assert gitsafe.worktree_admin_ok(ws.admin_dir, ws.repo)
    assert gitsafe.layout_problem(ws.path) is None


@pytest.mark.parametrize("what", ["commondir", "gitfile_symlink", "head_symlink"])
def test_layout_problem_names_each_tamper(env, tmp_path, what):
    ws = _worktree(env)
    admin = ws.admin_dir
    if what == "commondir":
        open(os.path.join(admin, "commondir"), "w").write(str(tmp_path) + "\n")
    elif what == "gitfile_symlink":
        os.unlink(os.path.join(ws.path, ".git"))
        os.symlink(admin, os.path.join(ws.path, ".git"))
    elif what == "head_symlink":
        os.unlink(os.path.join(admin, "HEAD"))
        os.symlink("/etc/hostname", os.path.join(admin, "HEAD"))
    assert gitsafe.layout_problem(ws.path)
    assert not gitsafe.worktree_admin_ok(admin, ws.repo, ws.path)


def test_hardening_covers_transport_programs():
    e = gitsafe.harden({})
    kv = {e[f"GIT_CONFIG_KEY_{i}"]: e[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))}
    assert kv["core.sshCommand"] == "ssh"
    assert kv["protocol.ext.allow"] == "never"
    assert kv["core.fsmonitor"] == "false" and kv["core.hooksPath"] == "/dev/null"
    assert e["GIT_CONFIG_NOSYSTEM"] == "1" and e["GIT_CONFIG_GLOBAL"] == "/dev/null"


def _fake_gitdirs(ws, tmp_path, script):
    """Every place a sandbox could park a gitdir for a redirected `.git` file."""
    inside_admin = os.path.join(ws.path, "x", ".git", "worktrees", "y")          # a fake genuine-looking admin dir
    os.makedirs(inside_admin)
    open(os.path.join(inside_admin, "commondir"), "w").write("../..\n")
    open(os.path.join(inside_admin, "HEAD"), "w").write("ref: refs/heads/main\n")
    open(os.path.join(ws.path, "x", ".git", "config"), "w").write(f"[core]\n\tfsmonitor = {script}\n")
    inside_mod = os.path.join(ws.path, "m", ".git", "modules", "z")              # a fake submodule gitdir
    os.makedirs(inside_mod)
    open(os.path.join(inside_mod, "config"), "w").write(f"[core]\n\tfsmonitor = {script}\n")
    agent = tmp_path / "agent-dir" / "gitdir"                                    # writable by the sandbox, outside /work
    agent.mkdir(parents=True)
    (agent / "config").write_text(f"[core]\n\tfsmonitor = {script}\n")
    (agent / "HEAD").write_text("ref: refs/heads/main\n")
    return {"fake-admin-inside": inside_admin, "fake-module-inside": inside_mod, "agent-dir": str(agent)}


@pytest.mark.parametrize("where", ["fake-admin-inside", "fake-module-inside", "agent-dir"])
def test_every_other_redirect_target_is_refused_by_path_callers(env, tmp_path, where):
    script, marker = _payload(tmp_path)
    ws = _worktree(env)
    target = _fake_gitdirs(ws, tmp_path, script)[where]
    with open(os.path.join(ws.path, ".git"), "w") as f:
        f.write(f"gitdir: {target}\n")
    assert gitsafe.layout_problem(ws.path)
    assert forks.git(ws.path, "status", "--porcelain").returncode != 0
    assert forks.git(ws.path, "config", "--list").returncode != 0
    with pytest.raises(OSError):
        gitsafe.for_call({}, ["git", "-C", ws.path, "status"])
    with pytest.raises(GitError):
        workspace.run(["git", "-C", ws.path, "status"])
    assert not marker.exists()


def test_browse_does_not_follow_a_redirected_gitfile(env, tmp_path):
    ws = _worktree(env)
    evil = tmp_path / "evil-gitdir"
    (evil / "info").mkdir(parents=True)
    (evil / "info" / "exclude").write_text("secret.txt\n")
    (evil / "HEAD").write_text("ref: refs/heads/main\n")
    (evil / "config").write_text("[core]\n\trepositoryformatversion = 0\n")
    names = [("secret.txt", False)]
    # control: a genuine worktree reads its own repository's exclude rules
    open(os.path.join(ws.repo, ".git", "info", "exclude"), "a").write("secret.txt\n")
    assert browse._ignored(ws.path, ws.path, names) == {"secret.txt"}
    with open(os.path.join(ws.path, ".git"), "w") as f:
        f.write(f"gitdir: {evil}\n")
    assert browse._ignored(ws.path, ws.path, names) == set()


def test_gitdir_backpointer_is_not_trusted_by_runner_calls(env, tmp_path):
    """`<admin>/gitdir` (written by git for `worktree prune/remove`) is not
    read by any runner call on the session (explicit --git-dir): tampering
    with it changes nothing there. Residual (documented, SPEC 829.1): a
    tampered back-pointer can make `git worktree prune` on the repo drop the
    admin dir: a denial of service, not code execution."""
    ws = _worktree(env)
    open(os.path.join(ws.admin_dir, "gitdir"), "w").write(str(tmp_path / "nowhere/.git") + "\n")
    assert workspace.git(ws, "status", "--porcelain", readonly=True).returncode == 0
