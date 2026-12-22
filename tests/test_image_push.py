# SPDX-License-Identifier: MPL-2.0
"""image-push.sh: GHCR refusals (`unknown blob`, 429, 5xx) are retried, real errors are not."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/image-push.sh"
BUILD = (ROOT / ".github/scripts/images-build.sh").read_text()
DIGEST = "sha256:" + "b" * 64


def run(tmp_path: Path, failures: int, message: str = "unknown blob", **env):
    """Fake docker: `push` fails `failures` times with `message`, then succeeds."""
    count = tmp_path / "count"
    count.write_text("0")
    fake = tmp_path / "docker"
    fake.write_text(f"""#!/bin/sh
if [ "$1" = push ]; then
  n=$(cat {count}); echo $((n + 1)) > {count}
  if [ "$n" -lt {failures} ]; then echo "{message}" >&2; exit 1; fi
  exit 0
fi
echo '{{"digest":"{DIGEST}"}}'
""")
    fake.chmod(0o755)
    e = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "PUSH_RETRY_SLEEP": "0", **env}
    r = subprocess.run(["bash", str(SCRIPT), "ghcr.io/o/r/x:pr-1", "ghcr.io/o/r/x:sha-1"], env=e, capture_output=True, text=True)
    return r, int(count.read_text())


def test_clean_push_prints_digest(tmp_path):
    r, n = run(tmp_path, 0)
    assert r.returncode == 0 and r.stdout.strip() == DIGEST and n == 2


def test_unknown_blob_then_ok(tmp_path):
    r, n = run(tmp_path, 1)
    assert r.returncode == 0 and r.stdout.strip() == DIGEST
    assert n == 3  # 1 refused + the 2 tags of the second attempt


def test_persistent_unknown_blob_fails_with_count(tmp_path):
    r, _ = run(tmp_path, 99)
    assert r.returncode == 1
    assert r.stderr.strip().splitlines()[-1] == "push failed: unknown blob (retried 3 times)"


def test_base_of_retries_is_added(tmp_path):
    r, _ = run(tmp_path, 99, PUSH_ATTEMPTS="1", PUSH_RETRIED_BASE="1")
    assert r.stderr.strip().splitlines()[-1] == "push failed: unknown blob (retried 1 times)"


def test_denied_is_not_retried(tmp_path):
    r, n = run(tmp_path, 99, "denied: permission_denied")
    assert r.returncode == 1 and n == 1 and "(not retried)" in r.stderr


def test_5xx_and_429_are_retried(tmp_path):
    for msg in ("received unexpected HTTP status: 502 Bad Gateway", "429 toomanyrequests"):
        r, _ = run(tmp_path, 1, msg)
        assert r.returncode == 0, msg


def test_build_script_wiring():
    assert "image-push.sh" in BUILD and "PUSH_RETRIED_BASE" in BUILD
    assert ".github/scripts/image-push.sh" in (ROOT / ".github/workflows/images.yml").read_text()
