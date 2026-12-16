#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""One iOS version for every app: apps/brain-ios/VERSION (X.Y.Z) is the source.

    ios-version-check.py                  # fail if the committed ERIChat.xcodeproj or the generator disagree with VERSION
    ios-version-check.py --set X.Y.Z      # write VERSION and the committed project (what a release run does; also usable by hand)

The other three projects (Brain, Note, Task) are generated at build time from VERSION, so only ERIChat.xcodeproj is committed
and needs to follow. The generator must not contain a version literal (it reads VERSION or ERI_MARKETING_VERSION).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
IOS = ROOT / "apps/brain-ios"
VERSION_FILE = IOS / "VERSION"
PBXPROJ = IOS / "ERIChat.xcodeproj/project.pbxproj"
GENERATOR = IOS / "generate-xcodeproj.rb"
SEMVER = re.compile(r"\d+\.\d+\.\d+")
SETTING = re.compile(r"MARKETING_VERSION = ([^;\s]+);")


def read_version() -> str:
    v = VERSION_FILE.read_text().strip()
    if not SEMVER.fullmatch(v):
        raise SystemExit(f"{VERSION_FILE.relative_to(ROOT)}: '{v}' is not X.Y.Z")
    return v


def problems() -> list[str]:
    out: list[str] = []
    try:
        v = read_version()
    except SystemExit as e:
        return [str(e)]
    found = SETTING.findall(PBXPROJ.read_text())
    if not found:
        out.append("ERIChat.xcodeproj has no MARKETING_VERSION at all")
    for f in sorted(set(found)):
        if f != v:
            out.append(f"ERIChat.xcodeproj has MARKETING_VERSION {f}, VERSION says {v} (run: {Path(__file__).name} --set {v})")
    if re.search(r"MARKETING_VERSION'\]\s*=\s*['\"]", GENERATOR.read_text()):
        out.append("generate-xcodeproj.rb hardcodes a MARKETING_VERSION literal: it must use VERSION")
    return out


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[1] == "--set":
        v = argv[2]
        if not SEMVER.fullmatch(v):
            print(f"'{v}' is not X.Y.Z", file=sys.stderr)
            return 2
        VERSION_FILE.write_text(v + "\n")
        PBXPROJ.write_text(SETTING.sub(f"MARKETING_VERSION = {v};", PBXPROJ.read_text()))
    elif len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    p = problems()
    for line in p:
        print(f"::error::{line}")
    if not p:
        print(f"iOS version {read_version()}: VERSION, ERIChat.xcodeproj and the generator agree")
    return 1 if p else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
