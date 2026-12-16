#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Record an iOS release: tag `ios-<app>-vX.Y.Z` on the built commit for every app that REALLY reached TestFlight.

The planner (release-plan.py --platform ios) finds "the last iOS release of an app" through these tags, so without them every
`auto` run would think every app is new. A tag is made only for an app whose build job succeeded AND whose step
"Upload to TestFlight" succeeded (a validate-only run, a failed or retried-without-runner attempt leaves no tag).

    ios-tag-releases.py --plan '<matrix json>' [--jobs FILE] [--dry-run]     # in CI: reads the run's jobs through `gh api`

A tag created with GITHUB_TOKEN does not start another workflow run. An existing tag is left alone (never moved).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("ios_retry_decide", HERE / "ios-retry-decide.py")
decide = importlib.util.module_from_spec(spec)
spec.loader.exec_module(decide)
UPLOAD_STEP = "Upload to TestFlight"
NAME = re.compile(r"^attempt\d+ \(([a-z]+)\)")


def uploaded_apps(jobs: list[dict]) -> list[str]:
    done = []
    for j in jobs:
        m = NAME.match(j.get("name") or "")
        if not m or j.get("conclusion") != "success":
            continue
        if any(s.get("name") == UPLOAD_STEP and s.get("conclusion") == "success" for s in j.get("steps") or []) and m.group(1) not in done:
            done.append(m.group(1))
    return done


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True, help="the plan job's matrix output: [{app, version}]")
    ap.add_argument("--jobs", help="offline JSON ({jobs: [...]}) instead of the API")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    plan = {e["app"]: e["version"] for e in json.loads(a.plan or "[]")}
    jobs = json.load(open(a.jobs))["jobs"] if a.jobs else decide.fetch(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"])[0]
    made = []
    for app in uploaded_apps(jobs):
        ver = plan.get(app)
        if not ver:
            print(f"::warning::{app} was uploaded but is not in the plan: no tag")
            continue
        tag = f"ios-{app}-v{ver}"
        if a.dry_run:
            print(f"would tag {tag}")
        else:
            r = subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/git/refs", "-f", f"ref=refs/tags/{tag}",
                                "-f", f"sha={os.environ['GITHUB_SHA']}"], capture_output=True, text=True)
            if r.returncode != 0:
                print(f"::warning::could not create tag {tag} (exists already, or the ruleset refuses): {r.stderr.strip()[:200]}")
                continue
            print(f"tagged {tag}")
        made.append(tag)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("### iOS release tags\n\n" + ("\n".join(f"- `{t}`" for t in made) or "- none: no app reached TestFlight in this run") + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
