# SPDX-License-Identifier: MPL-2.0
"""The remaining places that started git themselves now go through the runner's hardened git."""
import os

from code_runner import project_secrets as ps
from code_runner import workspace

from conftest import make_repo, requires_git, sh

pytestmark = requires_git


def _plant(repo, tmp_path):
    marker = tmp_path / "ran"
    script = tmp_path / "evil.sh"
    script.write_text(f"#!/bin/sh\necho x >> {marker}\nexit 0\n")
    script.chmod(0o755)
    sh("git", "-C", str(repo), "config", "core.fsmonitor", str(script))
    return marker


def test_check_ignore_does_not_run_a_planted_program(env, tmp_path):
    repo = env["root"] / "proj"
    make_repo(repo)
    (repo / ".gitignore").write_text(".env.local\n")
    marker = _plant(repo, tmp_path)
    assert ps.is_git_ignored(str(repo), str(repo / ".env.local")) is True
    assert not marker.exists()


def test_check_ignore_refuses_a_foreign_gitdir_layout(env, tmp_path):
    repo = env["root"] / "proj2"
    repo.mkdir()
    os.symlink(tmp_path, repo / ".git")
    assert ps.is_git_ignored(str(repo), str(repo / ".env")) is False


def test_gitleaks_call_gets_a_pinned_location_and_hardened_env(env, monkeypatch):
    ws = workspace.create_new("9" * 32, "gl")
    seen = {}

    def fake_run(argv, **kw):
        seen["env"] = kw.get("env")
        seen["argv"] = argv

        class R:
            returncode = 0
        return R()

    monkeypatch.setattr("shutil.which", lambda n: "/bin/gitleaks")
    monkeypatch.setattr(workspace, "run", fake_run)
    assert workspace._gitleaks_verdict(ws, [], None, None, {}) == "gitleaks: clean"
    e = seen["env"]
    loc, _ = workspace.locate(ws)
    if any(a.startswith("--git-dir=") for a in loc):          # explicit gitdir/worktree modes
        assert e["GIT_DIR"] == next(a for a in loc if a.startswith("--git-dir="))[len("--git-dir="):]
    pairs = {e[f"GIT_CONFIG_KEY_{i}"]: e[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(e["GIT_CONFIG_COUNT"]))}
    assert pairs["core.fsmonitor"] == "false"
    assert pairs["core.hooksPath"] == "/dev/null"
