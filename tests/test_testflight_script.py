# SPDX-License-Identifier: MPL-2.0
"""apps/brain-ios/scripts/testflight.sh: the parts that can run without a Mac (build selection, stale lock, failed generator)."""
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "apps/brain-ios/scripts/testflight.sh"


def run(tmp_path, action, app="brain", extra_path=None):
    env = {
        "PATH": (str(extra_path) + ":" if extra_path else "") + os.environ["PATH"],
        "HOME": str(tmp_path / "home"),
        "ERI_APPLE_TEAM": "ABCDE12345",
        "ERI_TF_ENV": str(tmp_path / "none.env"),
        "ERI_TF_OUT": str(tmp_path / "out"),
        "ERI_LOCK_DIR": str(tmp_path / "lock"),
        "ERI_TF_WORK_DIR": str(tmp_path / "work"),
    }
    return subprocess.run(["bash", str(SCRIPT), app, action], env=env, capture_output=True, text=True, timeout=60)


def test_script_parses():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_later_steps_skip_a_build_whose_archive_failed(tmp_path):
    base = tmp_path / "out/ERIBrain"
    (base / "100/ERIBrain.xcarchive").mkdir(parents=True)
    (base / "200").mkdir()  # a failed archive: numbered folder, no .xcarchive
    r = run(tmp_path, "check")
    assert "/ERIBrain/100/" in r.stdout and "/ERIBrain/200/" not in r.stdout


def test_stale_lock_is_taken_over_and_a_failed_generator_stops_the_run(tmp_path):
    (tmp_path / "lock/.heavy.lock").mkdir(parents=True)
    (tmp_path / "lock/.heavy.lock/pid").write_text("999999\n")  # no such process
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ruby").write_text("#!/bin/sh\nexit 1\n")
    (fake / "ruby").chmod(0o755)
    r = run(tmp_path, "archive", extra_path=fake)
    assert "heavy lock" not in r.stderr
    assert "PROJECT GENERATION FAILED" in r.stderr
    assert not (tmp_path / "lock/.heavy.lock").exists()  # released on exit


def test_the_profile_entitlement_check_is_wired_into_signing():
    s = SCRIPT.read_text()
    assert s.index("require_entitlements \"$bid\" \"$ent\"") < s.index('codesign --force --sign "$2"')
