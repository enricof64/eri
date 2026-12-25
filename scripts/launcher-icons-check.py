#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Fail when an app listed in OWN_ICON shares its launcher icon with another Android app (ERI Files was wired to ERI Note's, Finance to Task's, Mail to Task's orb).

Compares the adaptive-icon layers (foreground, background, monochrome) of every apps/brain-android/app-*/ module
that has them, ignoring the generator header comment. Standard library only.
"""
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWN_ICON = {"app-files", "app-finance", "app-mail", "app-archive"}  # apps with their own artwork: none may share layers with any other app (Auto still uses Chat's)
LAYERS = ("ic_launcher_foreground.xml", "ic_launcher_background.xml", "ic_launcher_monochrome.xml")


def digest(path: Path) -> str:
    text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8"), flags=re.S)
    return hashlib.sha256(re.sub(r"\s+", " ", text).encode()).hexdigest()


def main() -> int:
    seen: dict[tuple, list[str]] = {}
    for res in sorted((ROOT / "apps/brain-android").glob("app-*/src/main/res/drawable")):
        files = [res / n for n in LAYERS]
        if all(f.exists() for f in files):
            seen.setdefault(tuple(digest(f) for f in files), []).append(res.parents[3].name)
    bad = [apps for apps in seen.values() if len(apps) > 1 and OWN_ICON & set(apps)]
    for apps in bad:
        print(f"launcher icon shared by {', '.join(apps)}: give each app its own artwork (design/icons)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
