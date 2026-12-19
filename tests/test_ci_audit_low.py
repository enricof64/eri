# SPDX-License-Identifier: MPL-2.0
"""Audit leftovers: gitleaks uses the base policy on PRs, the lock refresh may only commit lock files,
and testflight.sh never puts the .p12 password on a command line."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"
TF = ROOT / "apps/brain-ios/scripts/testflight.sh"


def test_gitleaks_policy_comes_from_the_base_on_pr():
    text = (WF / "checks.yml").read_text()
    assert 'git show "$PR_BASE:.gitleaks.toml"' in text and "--config" in text


def test_lock_refresh_commits_only_lock_files():
    text = (WF / "renovate.yml").read_text()
    assert "git commit -qam" not in text
    assert "requirements[^/]*" in text


def test_testflight_password_not_in_argv():
    text = TF.read_text()
    assert '-P "$(cat "$ERI_DIST_P12_PASS_FILE")"' not in text
    assert '-passin "file:$ERI_DIST_P12_PASS_FILE"' in text
    assert subprocess.run(["bash", "-n", str(TF)]).returncode == 0


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl missing")
def test_rewrap_roundtrip_with_password_files():
    """The exact openssl pipeline of testflight.sh: read with -passin file:, re-wrap with -passout file:."""
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        run = lambda *a: subprocess.run(a, cwd=d, check=True, capture_output=True)
        run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "k.pem", "-out", "c.pem", "-subj", "/CN=t", "-days", "1")
        (d / "pw").write_text("secretpw")
        (d / "wp").write_text("onetime")
        run("openssl", "pkcs12", "-export", "-inkey", "k.pem", "-in", "c.pem", "-passout", "file:pw", "-out", "t.p12")
        run("openssl", "pkcs12", "-in", "t.p12", "-passin", "file:pw", "-nodes", "-out", "tmp.pem")
        run("openssl", "pkcs12", "-export", "-in", "tmp.pem", "-passout", "file:wp", "-out", "w.p12")
        run("openssl", "pkcs12", "-in", "w.p12", "-passin", "file:wp", "-noout")
