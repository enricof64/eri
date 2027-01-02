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


ROOT = Path(__file__).resolve().parents[1]


def test_files_signs_the_provider_with_the_shared_group():
    s = SCRIPT.read_text()
    line = next(l for l in s.splitlines() if l.lstrip().startswith("files)"))
    assert 'EXTRAS="share provider"' in line
    assert "ERI_APP_GROUP=0" not in line
    # finance stays without the group
    assert "ERI_APP_GROUP=0" in next(l for l in s.splitlines() if l.lstrip().startswith("finance)"))
    # the provider takes the shared keychain group, like the notification extension
    assert "*.ios.nse|*.ios.provider)" in s
    # and its profile must carry the App Group
    ent = s[s.index("expected_entitlements() {"):s.index("require_entitlements() {")]
    assert "*.ios.share|*.ios.widgets|*.ios.provider)" in ent
    assert "com.apple.security.application-groups" in ent


def _decode_step_script():
    import yaml

    wf = yaml.safe_load((ROOT / ".github/workflows/ios-testflight-build.yml").read_text())
    for job in wf["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == "Decode signing secrets":
                return step
    raise AssertionError("no 'Decode signing secrets' step")


FILES_PROFILES = ["IOS_PROFILE_FILES_IOS_BASE64", "IOS_PROFILE_FILES_SHARE_BASE64", "IOS_PROFILE_FILES_PROVIDER_BASE64"]


def _run_decode(tmp_path, present):
    step = _decode_step_script()
    for v in FILES_PROFILES:
        assert f"secrets.{v}" in step["env"][v], v  # each profile secret is wired into the step
    env = {"PATH": os.environ["PATH"], "APP": "files", "RUNNER_TEMP": str(tmp_path / "rt"), "HOME": str(tmp_path / "home"),
           "GITHUB_ENV": str(tmp_path / "genv"), "IOS_ASC_KEY_ID": "KEYID12345"}
    for v in ("IOS_DIST_P12_BASE64", "IOS_DIST_P12_PASSWORD", "APPLE_TEAM_ID", "IOS_ASC_KEY_ISSUER", "IOS_ASC_KEY_P8_BASE64", *FILES_PROFILES):
        env[v] = "aGVsbG8=" if (v in present or v not in FILES_PROFILES) else ""
    return subprocess.run(["bash", "-c", step["run"]], env=env, capture_output=True, text=True, timeout=60)


def test_files_pipeline_names_each_missing_profile_secret(tmp_path):
    for missing in FILES_PROFILES:
        r = _run_decode(tmp_path, [v for v in FILES_PROFILES if v != missing])
        assert r.returncode != 0
        assert "Missing secret(s)" in r.stdout and missing in r.stdout
        assert all(v not in r.stdout for v in FILES_PROFILES if v != missing)


def test_files_pipeline_decodes_when_all_three_profiles_are_present(tmp_path):
    r = _run_decode(tmp_path, FILES_PROFILES)
    assert r.returncode == 0, r.stdout + r.stderr
    assert len(list((tmp_path / "rt/tf-secrets/profiles").iterdir())) == 3
