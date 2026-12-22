# SPDX-License-Identifier: MPL-2.0
"""CI noise: the gate does not run on a cancelled run, retries are targeted."""
import os
import subprocess
import textwrap
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WF = ROOT / ".github/workflows"
SC = ROOT / ".github/scripts"


def test_gate_does_not_run_on_cancelled_run():
    gate = yaml.safe_load((WF / "pr.yml").read_text())["jobs"]["gate"]
    assert gate["if"].replace(" ", "").startswith("${{!cancelled()")
    assert "always()" not in gate["if"]
    assert set(gate["needs"]) >= {"modo", "checks", "tests", "images", "android"}


def test_no_continue_on_error_on_gates_or_tests():
    for name in ("pr.yml", "checks.yml", "tests.yml"):
        assert "continue-on-error" not in (WF / name).read_text(), name


def test_every_workflow_with_a_trigger_of_its_own_has_concurrency():
    for f in WF.glob("*.yml"):
        doc = yaml.safe_load(f.read_text())
        on = doc.get("on", doc.get(True))
        if isinstance(on, dict) and "workflow_call" in on and len(on) == 1:
            continue  # reusable: inherits the caller's group
        assert "concurrency" in doc, f.name


def _run(script, args, env_extra, cwd):
    env = {**os.environ, **env_extra}
    return subprocess.run([str(script), *args], cwd=cwd, env=env, capture_output=True, text=True)


def test_retry_net_retries_only_transient(tmp_path):
    cnt = tmp_path / "n"
    cmd = tmp_path / "c.sh"
    cmd.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        n=$(cat {cnt} 2>/dev/null || echo 0); echo $((n+1)) > {cnt}
        echo "$MSG"; [ "$n" -ge 1 ] && exit 0; exit 1
    """))
    cmd.chmod(0o755)
    env = {"RETRY_NET_SLEEP": "0", "RUNNER_TEMP": str(tmp_path)}
    r = _run(SC / "retry-net.sh", [str(cmd)], {**env, "MSG": "Temporary failure in name resolution"}, tmp_path)
    assert r.returncode == 0 and cnt.read_text().strip() == "2"
    cnt.unlink()
    r = _run(SC / "retry-net.sh", [str(cmd)], {**env, "MSG": "AssertionError: real bug"}, tmp_path)
    assert r.returncode == 1 and cnt.read_text().strip() == "1"


def _fake_gradle(tmp_path, line):
    cnt = tmp_path / "n"
    g = tmp_path / "gradlew"
    g.write_text(textwrap.dedent(f"""\
        #!/bin/sh
        n=$(cat {cnt} 2>/dev/null || echo 0); echo $((n+1)) > {cnt}
        [ "$n" -ge 1 ] && exit 0
        echo "{line}"; exit 1
    """))
    g.chmod(0o755)
    return cnt


def test_gradle_retries_known_flaky_test_once(tmp_path):
    cnt = _fake_gradle(tmp_path, "KeypadSpeedTest > aKeyPressSearchIsFast FAILED")
    r = _run(SC / "android-gradle.sh", ["test"], {"RUNNER_TEMP": str(tmp_path)}, tmp_path)
    assert r.returncode == 0 and cnt.read_text().strip() == "2"


def test_gradle_does_not_retry_real_test_failure(tmp_path):
    cnt = _fake_gradle(tmp_path, "OtherTest > breaks FAILED")
    r = _run(SC / "android-gradle.sh", ["test"], {"RUNNER_TEMP": str(tmp_path)}, tmp_path)
    assert r.returncode == 1 and cnt.read_text().strip() == "1"


def test_gradle_flaky_retry_that_fails_again_stays_red(tmp_path):
    g = tmp_path / "gradlew"
    g.write_text("#!/bin/sh\necho 'KeypadSpeedTest > aKeyPressSearchIsFast FAILED'; exit 1\n")
    g.chmod(0o755)
    r = _run(SC / "android-gradle.sh", ["test"], {"RUNNER_TEMP": str(tmp_path)}, tmp_path)
    assert r.returncode == 1
