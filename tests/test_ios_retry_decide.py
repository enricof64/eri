# SPDX-License-Identifier: MPL-2.0
"""Offline tests of .github/scripts/ios-retry-decide.py: which attempt outcomes are retried.

The jobs/annotations below have the shape of `gh api actions/runs/<id>/jobs` and
`check-runs/<job id>/annotations`. A macOS runner failure cannot be provoked on demand, so the
"not acquired" case is a recorded-shape fixture, not a live run.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github/scripts/ios-retry-decide.py"
spec = importlib.util.spec_from_file_location("ios_retry_decide", SCRIPT)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

NOT_ACQ = [{"message": "The job was not acquired by Runner of type hosted even after multiple attempts",
            "annotation_level": "failure", "title": ""}]


def job(n, conclusion, runner="", steps=(), jid=None):
    return {"id": jid or 1000 + n, "name": f"attempt{n} / ERI Chat, archive to TestFlight",
            "status": "completed", "conclusion": conclusion, "runner_name": runner or None,
            "steps": [{"name": s, "conclusion": c} for s, c in steps]}


def run(jobs, n, ann=None, mx=5):
    return mod.decide(jobs, n, mx, ann if ann is not None else {})


def test_not_acquired_is_retried():
    for conc in ("cancelled", "failure"):
        r = run([job(1, conc)], 1, {"1001": NOT_ACQ})
        assert r["retry"] and r["category"] == "not_acquired"


def test_skipped_steps_do_not_count_as_started():
    j = job(1, "cancelled", steps=[("Checkout", "skipped"), ("Archive", None)])
    assert run([j], 1, {"1001": NOT_ACQ})["retry"]


def test_build_failure_is_final():
    j = job(1, "failure", runner="GitHub Actions 7", steps=[("Checkout", "success"), ("Archive", "failure")])
    r = run([j], 1, {"1001": NOT_ACQ})
    assert not r["retry"] and r["category"] == "step_failed"


def test_signing_or_upload_failure_is_final():
    for step in ("Decode signing secrets", "Validate with App Store Connect", "Upload to TestFlight"):
        j = job(2, "failure", runner="r", steps=[(step, "failure")])
        assert run([j], 2)["category"] == "step_failed"


def test_runner_assigned_but_no_step_is_final():
    r = run([job(1, "cancelled", runner="GitHub Actions 3")], 1, {"1001": NOT_ACQ})
    assert not r["retry"] and r["category"] == "runner_assigned"


def test_no_runner_without_the_annotation_is_final():
    other = [{"message": "Environment protection rule failed", "title": ""}]
    assert run([job(1, "failure")], 1, {"1001": other})["category"] == "no_runner_other"
    assert not run([job(1, "failure")], 1, {})["retry"]  # annotations unreadable: do not retry


def test_success_is_not_retried():
    r = run([job(1, "success", runner="r", steps=[("Archive", "success")])], 1)
    assert not r["retry"] and r["category"] == "succeeded"


def test_fifth_not_acquired_exhausts():
    r = run([job(5, "cancelled")], 5, {"1005": NOT_ACQ})
    assert not r["retry"] and r["exhausted"]


def test_only_the_named_attempt_is_looked_at():
    jobs = [job(1, "cancelled"), job(2, "failure", runner="r", steps=[("Archive", "failure")])]
    assert run(jobs, 1, {"1001": NOT_ACQ})["retry"]
    assert not run(jobs, 2)["retry"]
    assert not run(jobs, 3)["retry"]  # no such job: not retried


def test_cli_offline_and_outputs(tmp_path):
    f = tmp_path / "run.json"
    f.write_text(json.dumps({"jobs": [job(1, "cancelled")], "annotations": {"1001": NOT_ACQ}}))
    out, summ = tmp_path / "out", tmp_path / "summary"
    env = {**os.environ, "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summ)}
    p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--attempt", "1", "--jobs", str(f)], env=env,
                       capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert "retry=true" in out.read_text() and "retrying" in summ.read_text()
    f.write_text(json.dumps({"jobs": [job(5, "cancelled")], "annotations": {"1005": NOT_ACQ}}))
    p = subprocess.run([sys.executable, "-I", str(SCRIPT), "--attempt", "5", "--jobs", str(f)], env=env,
                       capture_output=True, text=True)
    assert p.returncode == 1


def test_workflow_shape():
    wf = yaml.safe_load((ROOT / ".github/workflows/ios-testflight-chat.yml").read_text())
    jobs = wf["jobs"]
    assert jobs["gate"]["environment"] == "testflight"
    assert wf["concurrency"] == {"group": "testflight-chat", "cancel-in-progress": False}
    for n in range(1, 6):
        a = jobs[f"attempt{n}"]
        assert a["uses"] == "./.github/workflows/ios-testflight-chat-build.yml"
        assert a["needs"] == ("gate" if n == 1 else f"decide-{n-1}")
        assert jobs[f"decide-{n}"]["needs"] == f"attempt{n}"
        assert f"--attempt {n} " in jobs[f"decide-{n}"]["steps"][1]["run"]
    assert "pull_request" not in (wf.get("on") or wf.get(True))
    b = yaml.safe_load((ROOT / ".github/workflows/ios-testflight-chat-build.yml").read_text())
    assert b["jobs"]["build"]["environment"] == "testflight-build"
    assert set(b.get("on") or b.get(True)) == {"workflow_call"}
    assert "concurrency" not in b
