# SPDX-License-Identifier: MPL-2.0
"""Publish keeps a sha tag for every main commit: queue per commit, carry unchanged images,
and the deploy helper script that finds the best existing tag."""
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github/workflows"


def test_publish_group_is_per_commit_and_never_cancels():
    c = yaml.safe_load((WF / "publish.yml").read_text())["concurrency"]
    assert c["cancel-in-progress"] is False
    assert "github.sha" in c["group"]  # one pending run per group: a per-ref group drops queued commits


def test_images_do_not_wait_for_green_tests_on_main():
    s = (WF / "publish.yml").read_text()
    assert "needs.tests.result != 'cancelled'" in s
    assert "refs/tags/" in s  # release tags still need green gates and tests


def test_images_plan_carries_unchanged_services():
    s = (WF / "images.yml").read_text()
    assert "scripts/image-for-commit.sh" in s and "--retag" in s


def test_smoke_workflow_is_not_a_pr_check():
    on = yaml.safe_load((WF / "smoke-files.yml").read_text())
    on = on.get("on") or on.get(True)
    assert "pull_request" not in on
    assert "paths" in on["push"] and on["push"]["branches"] == ["main"]


def test_helper_usage_and_bash_syntax():
    p = ROOT / "scripts/image-for-commit.sh"
    assert subprocess.run(["bash", "-n", str(p)]).returncode == 0
    r = subprocess.run([str(p)], capture_output=True, text=True)
    assert r.returncode == 64
    r = subprocess.run([str(p), "no-such-service", "HEAD"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 64
