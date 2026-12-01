# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests of .github/scripts/pin-check.py (docs/dev/pinning.md)."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github/scripts/pin-check.py"
spec = importlib.util.spec_from_file_location("pin_check", SCRIPT)
pc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pc)

DIG = "@sha256:" + "a" * 64


@pytest.mark.parametrize("ref,need_digest,ok", [
    ("python:3.11.17-slim-bookworm" + DIG, True, True),
    ("python:3.11-slim", True, False),             # no digest
    ("python:3.11.17-slim", True, False),          # version but no digest
    ("node" + DIG, True, False),                   # digest without a readable version
    ("node:22-slim", False, False),                # tag that moves
    ("pgvector/pgvector:pg16", False, False),
    ("redis:8-alpine", False, False),
    ("michaelf34/infinity:latest", False, False),
    ("ghcr.io/x/y", False, False),                 # no tag = latest
    ("pgvector/pgvector:0.8.2-pg16-bookworm", False, True),
    ("ghcr.io/o/r/svc:sha-81d79fb", False, True),
    ("scratch", True, True),
])
def test_image_refs(ref, need_digest, ok):
    assert (pc.image_problem(ref, need_digest) is None) is ok


def rules(cmd, env=None):
    return sorted(f.rule for f in pc.install_findings("Dockerfile", 1, cmd, env or {}))


def test_pip():
    assert rules("pip install --no-cache-dir --require-hashes -r requirements.lock") == []
    assert rules("pip install -r requirements.txt") == ["pip-requirements"]
    assert rules("apk add gettext && pip install --no-cache-dir vdirsyncer") == ["pip-unpinned"]
    assert rules('pip install "pytest>=8" "ruff==0.14.2"') == ["pip-unpinned"]
    assert rules("pip install uvicorn[standard]==0.54.0") == []
    assert rules("pip install $EXTRAS") == ["pip-variable"]


def test_npm():
    assert rules("npm install -g @colbymchenry/codegraph") == ["npm-unpinned"]
    assert rules("npm install -g @colbymchenry/codegraph@latest") == ["npm-unpinned"]
    assert rules('npm install -g "@x/y@${V}"', {"V": "1.6.2"}) == []
    assert rules("npm install") == ["npm-no-lock"]
    assert rules("cd /opt/t && npm ci --omit=dev") == []


def test_installers():
    assert rules("curl -fsSL https://get.example/i.sh | sh") == ["curl-pipe-sh"]
    assert rules("go install example.com/x@latest") == ["go-install-latest"]
    assert rules("git clone https://example.com/r.git") == ["git-clone-branch"]
    assert rules("git clone --branch v1.2.3 https://example.com/r.git") == []


def test_dockerfile_stages_and_args(tmp_path, monkeypatch):
    monkeypatch.setattr(pc, "ROOT", tmp_path)
    (tmp_path / "Dockerfile").write_text(
        "ARG V=1.2.3\n"
        f"FROM golang:1.27.2-alpine3.24{DIG} AS build\n"
        "FROM build AS test\n"
        f"FROM example/tool:${{V}}{DIG}\n"
        "FROM alpine:3.22\n"
    )
    found = pc.check_dockerfile("Dockerfile")
    assert [(f.line, f.rule) for f in found] == [(5, "from-unpinned")]


def test_workflow(tmp_path, monkeypatch):
    monkeypatch.setattr(pc, "ROOT", tmp_path)
    (tmp_path / "w.yml").write_text(
        "jobs:\n  a:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: actions/checkout@v4\n"
        "      - uses: actions/checkout@" + "b" * 40 + " # v4.4.0\n"
        "      - uses: ./.github/actions/local\n"
        "      - run: pip install -r .github/requirements-ci.txt\n"
        "      - run: echo \"pip install ruff\"\n"
    )
    assert sorted(f.rule for f in pc.check_workflow("w.yml")) == ["action-unpinned", "pip-requirements", "runner-latest"]


def test_lock_consistency(tmp_path, monkeypatch):
    monkeypatch.setattr(pc, "ROOT", tmp_path)
    monkeypatch.setattr(pc, "LOCK_SCRIPT", tmp_path / "lock.sh")
    monkeypatch.setattr(pc, "tracked", lambda *p: [])
    (tmp_path / "svc").mkdir()
    (tmp_path / "lock.sh").write_text('TARGETS=(\n  "svc/requirements.lock 3.11.17 gnu svc/requirements.txt"\n)\n')
    (tmp_path / "svc/requirements.txt").write_text("httpx>=0.27\nfastapi>=0.111,<1  # api\n")
    h = " \\\n    --hash=sha256:" + "c" * 64 + "\n"
    (tmp_path / "svc/requirements.lock").write_text("fastapi==0.143.0" + h + "httpx==0.28.1" + h)
    assert pc.check_locks() == []
    (tmp_path / "svc/requirements.txt").write_text("httpx>=0.29\nrich\n")
    msgs = [f.msg for f in pc.check_locks()]
    assert any("rich" in m for m in msgs)
    if pc.Requirement is not None:
        assert any("httpx==0.28.1" in m for m in msgs)
    (tmp_path / "svc/requirements.lock").write_text("httpx==0.28.1\n")
    (tmp_path / "svc/requirements.txt").write_text("httpx\n")
    assert [f.rule for f in pc.check_locks()] == ["lock-unhashed"]


def test_repository_is_clean():
    """The real repository passes (with its allow-list): what CI runs."""
    import subprocess
    import sys
    import shutil
    root = SCRIPT.parents[2]
    if not shutil.which("git") or subprocess.run(["git", "rev-parse"], cwd=root, capture_output=True).returncode != 0:
        pytest.skip("not a git checkout")
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, cwd=root)
    assert r.returncode == 0, r.stdout + r.stderr
