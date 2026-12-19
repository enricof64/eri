# SPDX-License-Identifier: MPL-2.0
"""desktop-release.yml: every job that reads APPLE_* / TAURI_SIGNING_* runs in the `release` environment
(one approval per run covers all matrix legs); the job without those secrets does not."""
import re
from pathlib import Path

import yaml

WF = Path(__file__).resolve().parents[1] / ".github/workflows/desktop-release.yml"


def test_signing_jobs_use_release_environment():
    jobs = yaml.safe_load(WF.read_text())["jobs"]
    pat = re.compile(r"secrets\.(APPLE_|TAURI_SIGNING_)")
    needing = [n for n, j in jobs.items() if pat.search(yaml.safe_dump(j))]
    assert needing == ["build"]
    for n in needing:
        assert jobs[n].get("environment") == "release", n
    assert "environment" not in jobs["release"]


def test_no_todo_left():
    assert "go-public-release-env" not in WF.read_text()
