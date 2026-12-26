#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Builds/checks .github/ios-apps.json, the catalog release-plan.py (--platform ios) reads.

    ios-catalog.py --write     # regenerate .github/ios-apps.json
    ios-catalog.py --check     # fail when the committed file is not what the sources say (tests/test_ios_release_select.py runs it)

How the `paths` of an app are chosen (nothing is typed by hand, so the list cannot rot):
  1. its Swift host: apps/brain-ios/<ERIApp> (+ ERIChat.xcodeproj for chat, the only committed project) and its icon
     design/icons/options/png/B-orb-<app>-dark.png (the generator bakes it into the app);
  2. its Kotlin framework module apps/brain-android/app-ios-<app>;
  3. every Gradle module that framework depends on, TRANSITIVELY, read from `project(":core:x")` in the build.gradle.kts files
     (the same dependency the Kotlin/Native link follows), plus the `inputs` of the Android catalog for those modules.
GLOBAL paths (a change releases every iOS app) are in GLOBAL below: the Swift code every host links (Shared, ShareExtension,
NotificationService, Widgets), the iOS scripts and generator, VERSION, and the Gradle build logic/version catalog.
Docs, server, recipes, specs, CI workflows and the Android-only modules match nothing, so such a change releases no iOS app.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANDROID = "apps/brain-android"
CATALOG = ROOT / ".github/ios-apps.json"
APPS = {"chat": "ERI Chat", "brain": "ERI Brain", "note": "ERI Note", "task": "ERI Task"}
HOST = {"chat": "ERIChat", "brain": "ERIBrain", "note": "ERINote", "task": "ERITask"}
# Apps that are built and affected-checked like the others but NOT released yet: the entry carries `"github_release": false`, which the shared
# planner (release-plan.py `entries_for`) skips, so no tag, no TestFlight attempt and no store upload can come from it. Not in APPS on purpose:
# ios-release-select.py, the tag regex and the release tests only know the released four. To release one, move it to APPS in its own PR.
UNRELEASED = {"finance": ("ERI Finance", "ERIFinance")}
GLOBAL = ["apps/brain-ios/Shared", "apps/brain-ios/ShareExtension", "apps/brain-ios/NotificationService", "apps/brain-ios/Widgets",
          "apps/brain-ios/scripts", "apps/brain-ios/generate-xcodeproj.rb", "apps/brain-ios/VERSION",
          f"{ANDROID}/build-logic", f"{ANDROID}/gradle", f"{ANDROID}/build.gradle.kts", f"{ANDROID}/settings.gradle.kts",
          f"{ANDROID}/gradle.properties"]
DEP = re.compile(r'project\(\s*"(:[\w:.-]+)"\s*\)')


def mod_dir(mod: str) -> str:
    return f"{ANDROID}/" + mod.strip(":").replace(":", "/")


def closure(root: Path, app: str) -> list[str]:
    seen: list[str] = []
    todo = [f"app-ios-{app}"]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.append(m)
        d = root / (f"{ANDROID}/{m}" if not m.startswith(":") else mod_dir(m))
        f = d / "build.gradle.kts"
        if not f.exists():
            raise SystemExit(f"module {m}: {f.relative_to(root)} not found")
        todo += DEP.findall(f.read_text())
    return seen


def build(root: Path = ROOT) -> list[dict]:
    android = json.loads((root / ".github/android-apps.json").read_text())
    extra: dict[str, list[str]] = {}
    for a in android:
        for mod, paths in (a.get("inputs") or {}).items():
            extra.setdefault(mod, [])
            extra[mod] += [p for p in paths if p not in extra[mod]]
    out = []
    for app, name in APPS.items():
        paths = [f"apps/brain-ios/{HOST[app]}", f"design/icons/options/png/B-orb-{app}-dark.png"]
        if app == "chat":
            paths.append("apps/brain-ios/ERIChat.xcodeproj")
        mods = closure(root, app)
        for m in mods:
            paths.append(f"{ANDROID}/{m}" if not m.startswith(":") else mod_dir(m))
            paths += [p for p in extra.get(m, []) if p not in paths]
        out.append({"app": app, "public": app, "tag_prefix": app, "name": name, "paths": paths})
    for app, (name, host) in UNRELEASED.items():
        paths = [f"apps/brain-ios/{host}"]
        icon = f"design/icons/options/png/B-orb-{app}-dark.png"
        if (root / icon).exists():  # the generator bakes it into the app when it exists
            paths.append(icon)
        for m in closure(root, app):
            paths.append(f"{ANDROID}/{m}" if not m.startswith(":") else mod_dir(m))
            paths += [p for p in extra.get(m, []) if p not in paths]
        out.append({"app": app, "public": app, "tag_prefix": app, "name": name, "paths": paths, "github_release": False})
    return out


def main(argv: list[str]) -> int:
    text = json.dumps(build(), indent=2) + "\n"
    if argv[1:] == ["--write"]:
        CATALOG.write_text(text)
        print(f"wrote {CATALOG.relative_to(ROOT)}")
        return 0
    if argv[1:] == ["--check"]:
        if not CATALOG.exists() or CATALOG.read_text() != text:
            print(f"::error::.github/ios-apps.json is out of date: run python3 .github/scripts/ios-catalog.py --write")
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
