#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Which iOS apps does this run build, and at which version? (ios-testflight.yml, job `plan`)

Owner rule (2026-12-16): never release every app every time. The judgement is the shared planner `.github/scripts/release-plan.py
--platform ios` (per app: last iOS tag `ios-<app>-vX.Y.Z`, files changed since THAT commit, does one of them reach the app's `paths`
in `.github/ios-apps.json` or a global path, next version). This script only calls it with the real flags and turns its answer into the
build matrix, plus one iOS-specific rule: ALIGNMENT with Android.

    ios-release-select.py --event push|workflow_dispatch --ref-name NAME --apps auto|all|chat,note --version X.Y.Z [--root DIR]

  tag push ios-<app>-vX.Y.Z   that app at that version (explicit human decision; planner not asked, but the version must be higher
                              than any other iOS tag of the app: App Store Connect never accepts a lower one)
  apps=auto (default)         planner mode auto: only the affected apps (first release = no iOS tag yet = affected)
  apps=all | a list           those apps, whether changed or not
  version (optional)          passed as the planner's --tag: this version for every released app (must beat each app's last iOS tag)

ALIGNMENT: the iOS version of an app is max(planner's next iOS version, the highest Android per-app tag `<app>-vX.Y.Z` of the SAME app),
so an app released on both platforms in the same moment carries the same number (the first iOS Chat build went out as 0.1.0 and the planner
alone would continue from 1.0.0). It is never lower than the planner's, so the monotonic App Store rule holds. Nothing to release = `any=false`.

Outputs (GITHUB_OUTPUT): matrix=[{"app","version"}...], any=true|false. The summary shows the planner's table and the alignment.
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
APPS = ["brain", "chat", "note", "task", "files", "finance"]
# Signing targets per app = the profiles the build job needs (secret IOS_PROFILE_<APP>_<TARGET>_BASE64 in the `testflight-build`
# environment). = EXTRAS of apps/brain-ios/scripts/testflight.sh plus IOS, the host (tests/test_ios_version.py compares). files has the
# share and the File Provider extensions (no push); finance has no extension targets (push false, App Group off in testflight.sh).
TARGETS = {"brain": ["IOS", "NSE"], "chat": ["IOS", "SHARE", "WIDGETS", "NSE"], "note": ["IOS", "SHARE", "WIDGETS", "NSE"],
           "task": ["IOS", "SHARE", "WIDGETS", "NSE"], "files": ["IOS", "SHARE", "PROVIDER"], "finance": ["IOS"]}
SEMVER = re.compile(r"\d+\.\d+\.\d+")
TAG = re.compile(r"ios-(" + "|".join(APPS) + r")-v(\d+\.\d+\.\d+)")
TAG_SCHEME = "ios-{prefix}-v{version}"
CATALOG = ".github/ios-apps.json"
GLOBAL_PATHS = ["apps/brain-ios/Shared", "apps/brain-ios/ShareExtension", "apps/brain-ios/NotificationService", "apps/brain-ios/Widgets",
                "apps/brain-ios/scripts", "apps/brain-ios/generate-xcodeproj.rb", "apps/brain-ios/VERSION",
                "apps/brain-android/build-logic", "apps/brain-android/gradle", "apps/brain-android/build.gradle.kts",
                "apps/brain-android/settings.gradle.kts", "apps/brain-android/gradle.properties"]  # = GLOBAL of ios-catalog.py (a test compares)


def vt(v: str) -> tuple[int, int, int]:
    return tuple(int(x) for x in v.split("."))  # type: ignore[return-value]


def tags(root: Path) -> list[str]:
    return subprocess.run(["git", "tag", "-l"], cwd=root, capture_output=True, text=True, check=True).stdout.split()


def android_version(all_tags: list[str], app: str) -> str | None:
    best = None
    for t in all_tags:
        m = re.fullmatch(rf"{app}-v(\d+\.\d+\.\d+)", t)
        if m and (best is None or vt(m.group(1)) > vt(best)):
            best = m.group(1)
    return best


def secret_names(app: str) -> list[str]:
    return [f"IOS_PROFILE_{app.upper()}_{t}_BASE64" for t in TARGETS[app]]


def parse_apps(raw: str) -> str:
    raw = raw.replace(" ", "").lower() or "auto"
    if raw in ("auto", "all"):
        return raw
    bad = [a for a in raw.split(",") if a not in APPS]
    if bad:  # a typo must not silently build fewer apps
        raise SystemExit(f"unknown app(s) {bad} (" + ",".join(APPS) + ", all or auto)")
    return raw


def run_planner(root: Path, apps: str, version: str, summary: Path | None) -> dict:
    cmd = [sys.executable, str(root / ".github/scripts/release-plan.py"), "--platform", "ios", "--apps-json", str(root / CATALOG),
           "--apps", apps, "--tag-scheme", TAG_SCHEME, "--root", str(root)]
    for g in GLOBAL_PATHS:
        cmd += ["--global-path", g]
    if version:
        cmd += ["--tag", version]
    if summary:
        cmd += ["--summary", str(summary)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise SystemExit((p.stderr.strip() or p.stdout.strip() or "release-plan.py failed").replace("::error::", ""))
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise SystemExit("release-plan.py printed no JSON")


def select(root: Path, event: str, ref_name: str, apps_in: str, version: str, summary: Path | None = None) -> tuple[list[dict], str]:
    if version and not SEMVER.fullmatch(version):
        raise SystemExit(f"version '{version}' must look like 1.2.3")
    if event == "push":
        m = TAG.fullmatch(ref_name)
        if not m:
            raise SystemExit(f"tag '{ref_name}' must be ios-<" + "|".join(APPS) + ">-vX.Y.Z")
        app, ver = m.group(1), m.group(2)
        higher = [t for t in tags(root) if (x := TAG.fullmatch(t)) and x.group(1) == app and vt(x.group(2)) > vt(ver)]
        if higher:
            raise SystemExit(f"{ref_name} is lower than the existing {higher[0]}: App Store Connect never accepts a lower version")
        return [{"app": app, "version": ver, "reason": "tag"}], f"tag {ref_name}"
    if event != "workflow_dispatch":
        raise SystemExit(f"event '{event}' may not build a store release")
    mode = parse_apps(apps_in)
    plan = run_planner(root, mode, version, summary)
    all_tags = tags(root)
    out = []
    for a in plan["release"]:
        app, ver, why = a["app"], a["version"], a["reason"]
        av = android_version(all_tags, app)
        if av and not version and vt(av) > vt(ver):
            why += f"; aligned with Android {app}-v{av} (planner alone: {ver})"
            ver = av
        out.append({"app": app, "version": ver, "reason": why})
    out.sort(key=lambda c: APPS.index(c["app"]))
    return out, f"apps={mode} (shared planner, platform ios)"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--event", required=True)
    ap.add_argument("--ref-name", default="")
    ap.add_argument("--apps", default="auto")
    ap.add_argument("--version", default="")
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args()
    table = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "ios-release-plan.md"
    try:
        chosen, why = select(Path(a.root), a.event, a.ref_name, a.apps, a.version.strip(), table)
    except (SystemExit, subprocess.CalledProcessError) as e:
        print(f"::error::{e}")
        return 1
    matrix = [{"app": c["app"], "version": c["version"]} for c in chosen]
    lines = [f"### iOS release plan: {why}"] + [f"- {c['app']} {c['version']}: {c.get('reason') or ''}" for c in chosen]
    if not chosen:
        lines.append("- nothing to release: no iOS app changed since its last iOS release. No approval, no macOS job.")
    if table.exists():
        lines += ["", table.read_text()]
    if matrix:
        lines += ["", "Signing secrets the build job needs in the `testflight-build` environment (it fails in its first step, naming the missing ones):"]
        lines += [f"- {c['app']}: " + ", ".join(secret_names(c["app"])) for c in chosen]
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
