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


def build_run(tmp_path: Path, failures: int, message: str = "unknown blob"):
    """images-build.sh end to end with a fake docker: build ok, smoke ok, push refused `failures` times."""
    import shutil
    scripts = tmp_path / ".github/scripts"
    scripts.mkdir(parents=True)
    for n in ("images-build.sh", "image-push.sh"):
        shutil.copy(ROOT / ".github/scripts" / n, scripts / n)
    (scripts / "image-smoke.sh").write_text("#!/bin/sh\nexit 0\n")
    (scripts / "image-smoke.sh").chmod(0o755)
    (tmp_path / ".github/images.json").write_text('[{"name":"x"}]')
    (tmp_path / "x").mkdir()
    (tmp_path / "x/Dockerfile").write_text("FROM scratch\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    count = tmp_path / "count"
    count.write_text("0")
    (bin_ / "docker").write_text(f"""#!/bin/sh
if [ "$1" = push ]; then
  n=$(cat {count}); echo $((n + 1)) > {count}
  if [ "$n" -lt {failures} ]; then echo "{message}" >&2; exit 1; fi
  exit 0
fi
if [ "$2" = imagetools ]; then echo '{{"digest":"{DIGEST}"}}'; fi
exit 0
""")
    (bin_ / "docker").chmod(0o755)
    summary, out = tmp_path / "summary.md", tmp_path / "output"
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "PREFIX": "ghcr.io/o/r", "TAGS": "@@img@@:pr-1",
           "PUBBLICA": "true", "PUSH_RETRY_SLEEP": "0", "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(out)}
    r = subprocess.run(["bash", str(scripts / "images-build.sh"), "x"], cwd=tmp_path, env=env, capture_output=True, text=True)
    return r, summary.read_text(), out.read_text() if out.exists() else ""


def test_build_persistent_refusal_is_visible_and_not_attested(tmp_path):
    r, summary, out = build_run(tmp_path, 99)
    assert r.returncode == 1
    assert "push failed: unknown blob (retried 3 times)" in summary
    assert "INFRA-PUSH-REFUSED" in r.stdout
    assert DIGEST not in out


def test_build_refused_once_then_published_and_attested(tmp_path):
    r, summary, out = build_run(tmp_path, 1)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "published" in summary and "INFRA-PUSH-REFUSED" not in r.stdout
    assert out.startswith("attest=") and DIGEST in out


def test_build_denied_is_not_marked_infrastructure(tmp_path):
    r, summary, _ = build_run(tmp_path, 99, "denied: permission_denied")
    assert r.returncode == 1 and "INFRA-PUSH-REFUSED" not in r.stdout and "denied" in summary
