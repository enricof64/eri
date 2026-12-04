# SPDX-License-Identifier: AGPL-3.0-only
"""Test infrastructure: a temporary projects root and state dir, settings
from the environment, real `git` (no Docker, no network)."""
import os
import shutil
import subprocess
import sys

import pytest

os.environ.setdefault("CODE_HOSTD_KEY", "ab" * 32)   # signed host approvals (audit 2026-12-04, N3)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code_runner import config, hostops, hostplatform, readonly  # noqa: E402

EGRESS_KEY = "k" * 40


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "projects"
    state = tmp_path / "state"
    root.mkdir()
    state.mkdir()
    uid, gid = os.getuid(), os.getgid()
    for k, v in {"CODE_ROOT": str(root), "CODE_HOST_ROOT": "/host/projects",
                 "CODE_STATE_DIR": str(state), "CODE_HOST_STATE_DIR": "/host/state",
                 "CODE_FILE_UID": str(uid), "CODE_FILE_GID": str(gid),
                 "CODE_RUNNER_TOKEN": "runner-token", "CODE_EGRESS_KEY": EGRESS_KEY,
                 "CODE_SANDBOX_IMAGE": "code-sandbox:test",
                 "DOCKER_HOST": "unix:///run/docker-proxy/docker.sock", "CODE_DOCKER_DIRECT": "", "CODE_POLICY_FILE": "",
                 "CODE_WALL_S": "60", "CODE_STALL_S": "30", "CODE_APPROVAL_TIMEOUT_S": "5",
                 "CODE_MIN_FREE_GB": "0", "CODE_MIN_FREE_PCT": "0", "CODE_RECONCILE_S": "0"}.items():
        monkeypatch.setenv(k, v)
    config.reset()
    yield {"root": root, "state": state}
    config.reset()


@pytest.fixture
def use_platform(monkeypatch):
    """Switch the host platform profile (ERI_HOST_PLATFORM) for one test:
    the rules are module constants computed at import."""
    def _use(name):
        prof = hostplatform.resolve(name)
        monkeypatch.setattr(hostplatform, "PROFILE", prof)
        monkeypatch.setattr(hostops, "DENY_TREES", prof.read_deny_trees)
        monkeypatch.setattr(readonly, "BROAD_ROOTS_RX", readonly.broad_roots_rx(prof))
        monkeypatch.setattr(readonly, "SHARE_VIEWS", readonly.share_views(prof))
        return prof
    return _use


@pytest.fixture(autouse=True)
def _generic_platform(use_platform):
    """Tests do not depend on the ERI_HOST_PLATFORM of whoever runs them."""
    use_platform("generic")


def sh(*args, cwd=None):
    return subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(path, files=None):
    """A git repo with one commit on `main`."""
    os.makedirs(path, exist_ok=True)
    sh("git", "init", "-q", "-b", "main", str(path))
    for name, content in (files or {"README.md": "hello\n", "app.py": "x = 1\n"}).items():
        p = os.path.join(path, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(content)
    sh("git", "-C", str(path), "add", "-A")
    sh("git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return str(path)


requires_git = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
