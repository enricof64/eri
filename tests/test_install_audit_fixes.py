# SPDX-License-Identifier: MPL-2.0
"""Regression tests for install audit fixes: LAN identity default, backtick in warning, demo.sh in core topology."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_template_does_not_enable_lan_identity():
    """An active ASSIST_LAN_IDENTITY=1 made the installer's loopback-only branch unreachable."""
    lines = (ROOT / "install/minimal.env.example").read_text().splitlines()
    vals = [l.split("=", 1)[1].strip() for l in lines if l.startswith("ASSIST_LAN_IDENTITY=")]
    assert vals == [""]


def _run(script):
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, cwd=ROOT)


def test_installer_branch_turns_identity_on_only_when_loopback(tmp_path):
    """Template value is empty, so get_kv is empty and the install.sh condition `[ -z "$_li" ]` can be true."""
    env = tmp_path / ".env"
    env.write_text((ROOT / "install/minimal.env.example").read_text())
    r = _run(f'. install/lib.sh; v="$(get_kv "{env}" ASSIST_LAN_IDENTITY)"; [ -z "$v" ] && echo EMPTY')
    assert "EMPTY" in r.stdout, r.stderr


def test_no_backticks_in_docker0_warning():
    src = (ROOT / "install.sh").read_text()
    line = next(l for l in src.splitlines() if "docker0" in l and "warn" in l)
    assert "`" not in line
    assert subprocess.run(["bash", "-n", str(ROOT / "install.sh")]).returncode == 0


def test_demo_uses_svc_of_not_fixed_container():
    src = (ROOT / "install/demo.sh").read_text()
    assert not re.search(r"exec -T eri-brain-api", src)


def test_demo_execs_into_eri_core_in_core_topology(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ERI_TOPOLOGY=core\n")
    script = f"""
set -u
ROOT="{ROOT}"; ENV_FILE="{env}"
. install/lib.sh
. install/demo.sh
warn() {{ echo "WARN $*"; }}
compose() {{ echo "compose $*" >> "{tmp_path}/calls"; return 0; }}
demo_run status
"""
    r = _run(script)
    calls = (tmp_path / "calls").read_text()
    assert "exec -T eri-core true" in calls, calls + r.stderr
    assert "exec -T eri-core python" in calls
    assert "eri-brain-api" not in calls


def test_install_step_counter_is_consistent():
    """Steps were announced 1/6..6/6 and then 7/7."""
    text = (ROOT / "install.sh").read_text()
    assert not re.search(r'step "\d[b]?/6 ', text)
    assert 'step "7/7 ' in text


def test_help_documents_shell_only_variables():
    text = (ROOT / "install.sh").read_text()
    for name in ("ERI_HARDEN_WAIT", "ERI_SMOKE_DASHBOARD", "ERI_ALLOW_WEAK_SECRETS"):
        assert name in text.split("usage() {", 1)[1].split("\n}\n", 1)[0], name


def test_stale_header_comments_removed():
    assert "is today NOT in that table" not in (ROOT / "install/harden.sh").read_text()
    assert "everything: .env.full (generated" in (ROOT / ".env.essential").read_text()
