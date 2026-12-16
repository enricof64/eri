#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Which iOS apps does this run build, and at which version? (ios-testflight.yml, job `plan`)

Owner rule (2026-12-16): never release every app every time. Only an app whose code changed since ITS last iOS release gets a new
version and a build. That judgement is NOT made here: it belongs to the shared planner `.github/scripts/release-plan.py`
(`--platform ios`), which also keeps the version aligned with the Android per-app version of the same moment. This script only turns
the request into the build matrix and is the single place that knows the planner's output shape.

    ios-release-select.py --event push|workflow_dispatch --ref-name NAME --apps auto|all|chat,note --version X.Y.Z --upload true|false

Requests:
  tag push ios-<app>-vX.Y.Z   that app at that version (an explicit human decision, the planner is not asked)
  apps=auto (default)         ask the planner, platform ios, over the four apps: it returns the AFFECTED ones with their next version
  apps=all | a list           those apps; ask the planner with --force for each version unless `version` is given, or the run is a
                              dry run (upload false) with no version, where the version stays the committed apps/brain-ios/VERSION ('')
Planner output accepted (JSON on stdout): {"apps": [{"app": "chat", "version": "1.1.24", "reason": "..."}]} (also key "release",
entries may carry "next_version"). Anything else fails loudly: a plan that cannot be read never turns into "nothing to release".
Test hook: ERI_RELEASE_PLAN_JSON=<file> is read INSTEAD of running the planner (offline tests; never set in a workflow).

Outputs (GITHUB_OUTPUT): matrix=[{"app","version"}...], any=true|false. The summary says what was chosen and why, also for "nothing".
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPS = ["brain", "chat", "note", "task"]
SEMVER = re.compile(r"\d+\.\d+\.\d+")
TAG = re.compile(r"ios-(brain|chat|note|task)-v(\d+\.\d+\.\d+)")
TAG_SCHEME = "ios-{app}-v{version}"


def parse_apps(raw: str) -> list[str]:
    raw = raw.replace(" ", "").lower() or "chat"
    if raw == "all":
        return list(APPS)
    asked = raw.split(",")
    bad = [a for a in asked if a not in APPS]
    if bad:  # a typo must not silently build fewer apps
        raise SystemExit(f"unknown app(s) {bad} (brain,chat,note,task, all or auto)")
    return [a for a in APPS if a in asked]


def run_planner(apps: list[str], force: bool) -> list[dict]:
    plan_file = os.environ.get("ERI_RELEASE_PLAN_JSON")
    if plan_file:
        text = Path(plan_file).read_text()
    else:
        script = ROOT / ".github/scripts/release-plan.py"
        if not script.exists():
            raise SystemExit("the shared planner .github/scripts/release-plan.py is not in this checkout: cannot choose apps/versions "
                             "(pass explicit `apps` and `version`, or wait for the planner)")
        cmd = [sys.executable, str(script), "--platform", "ios", "--apps", ",".join(apps), "--tag-scheme", TAG_SCHEME]
        if force:
            cmd.append("--force")
        text = subprocess.run(cmd, check=True, capture_output=True, text=True, cwd=ROOT).stdout
    data = json.loads(text)
    items = data.get("apps", data.get("release")) if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise SystemExit("planner output has no 'apps' list")
    out = []
    for it in items:
        if isinstance(it, str):
            raise SystemExit(f"planner entry '{it}' has no version")
        app, ver = it.get("app"), it.get("version") or it.get("next_version")
        if app not in APPS or not SEMVER.fullmatch(str(ver or "")):
            raise SystemExit(f"planner entry not understood: {it}")
        out.append({"app": app, "version": ver, "reason": it.get("reason", "")})
    return out


def select(event: str, ref_name: str, apps_in: str, version: str, upload: bool) -> tuple[list[dict], str]:
    if version and not SEMVER.fullmatch(version):
        raise SystemExit(f"version '{version}' must look like 1.2.3")
    if event == "push":
        m = TAG.fullmatch(ref_name)
        if not m:
            raise SystemExit(f"tag '{ref_name}' must be ios-<brain|chat|note|task>-vX.Y.Z")
        return [{"app": m.group(1), "version": m.group(2), "reason": "tag"}], f"tag {ref_name}"
    if event != "workflow_dispatch":
        raise SystemExit(f"event '{event}' may not build a store release")
    mode = (apps_in or "auto").strip().lower()
    if mode == "auto":
        plan = run_planner(list(APPS), force=False)
        picked = [p for a in APPS for p in plan if p["app"] == a]
        if version:  # an explicit version overrides the planner's, for the apps it chose
            picked = [{**p, "version": version} for p in picked]
        return picked, "auto: apps changed since their last iOS release (shared planner)"
    apps = parse_apps(mode)
    if version:
        return [{"app": a, "version": version, "reason": "explicit"} for a in apps], "explicit apps and version"
    if not upload:  # dry run with the committed VERSION
        return [{"app": a, "version": "", "reason": "dry run, committed VERSION"} for a in apps], "explicit apps, dry run"
    plan = {p["app"]: p for p in run_planner(apps, force=True)}
    missing = [a for a in apps if a not in plan]
    if missing:
        raise SystemExit(f"the planner gave no version for {', '.join(missing)}")
    return [plan[a] for a in apps], "explicit apps, versions from the planner"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", required=True)
    ap.add_argument("--ref-name", default="")
    ap.add_argument("--apps", default="auto")
    ap.add_argument("--version", default="")
    ap.add_argument("--upload", default="false")
    a = ap.parse_args()
    try:
        chosen, why = select(a.event, a.ref_name, a.apps, a.version.strip(), a.upload == "true")
    except SystemExit as e:
        print(f"::error::{e}")
        return 1
    matrix = [{"app": c["app"], "version": c["version"]} for c in chosen]
    lines = [f"### iOS release plan: {why}"] + [f"- {c['app']} {c['version'] or '(committed VERSION)'}: {c.get('reason') or ''}" for c in chosen]
    if not chosen:
        lines.append("- nothing to release: no iOS app changed since its last iOS release. No approval, no macOS job.")
    print("\n".join(lines))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"matrix={json.dumps(matrix, separators=(',', ':'))}\nany={'true' if matrix else 'false'}\n")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
