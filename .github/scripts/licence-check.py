#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Licence check for the dependencies this repository declares.

Two rules, both cheap:

1. Every declared dependency is listed in THIRD_PARTY_NOTICES.md: Python
   requirements, Go modules (wa-bridge/go.mod), Android libraries (the Gradle
   version catalog), the npm packages installed by Dockerfiles and the direct
   dependencies of the rust/ workspace (the transitive ones are checked by
   cargo-deny, rust/deny.toml). Adding a dependency without adding its notice
   fails, offline.
2. Python requirements are looked up on PyPI; a copyleft, source-available or
   non-commercial licence (GPL/AGPL, SSPL, BUSL, Elastic, PolyForm, *-NC)
   fails unless the package is in ACCEPTED below, with the reason and the
   matching row of THIRD_PARTY_NOTICES.md. LGPL is fine (dynamic linking).
   If PyPI cannot be reached, this part only warns.

    python3 .github/scripts/licence-check.py [--offline]
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"

# Copyleft packages that are known, documented and accepted for now. Each one
# is a decision recorded in THIRD_PARTY_NOTICES.md ("Licences that need a
# decision"); removing the dependency is the way to drop it from here.
#
# pymupdf (AGPL), ebooklib (AGPL) and extract-msg (GPL) were here until they
# were replaced by permissive extractors (eri-brain-ingest/extractors/, benchmark in
# docs/benchmarks/pdf-epub-msg.md). pymupdf and extract-msg survive only as
# opt-in build args of eri-brain-ingest (INGEST_EXTRAS), never in a requirements
# file, so they cannot come back into a published image unnoticed.
ACCEPTED = {
    "caldav": "GPL-3.0-or-later OR Apache-2.0: used under Apache-2.0",
    "radicale": "GPL-3.0-or-later: CI only (.github/requirements-providers.txt, workflow providers.yml), "
                "a test CardDAV/CalDAV server that is only talked to over the network; in no image",
}

BAD = re.compile(r"(?i)\bA?GPL\b|General Public License|SSPL|Server Side Public|BUSL|Business Source|"
                 r"Elastic|PolyForm|Non-?Commercial|\bNC\b|CC-BY-NC")
LESSER = re.compile(r"(?i)LGPL|Lesser General Public|Library or Lesser")


def tracked(pattern: str) -> list[Path]:
    out = subprocess.run(["git", "ls-files", pattern], cwd=ROOT, capture_output=True, text=True, check=True)
    return [ROOT / p for p in out.stdout.split()]


def python_deps() -> set[str]:
    names = set()
    for f in tracked("*requirements*.txt"):
        for line in f.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            m = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line)
            if m:
                names.add(re.sub(r"[-_.]+", "-", m.group().lower()))
    return names


def go_deps() -> set[str]:
    mods = set()
    for f in tracked("*go.mod"):
        for line in f.read_text().splitlines():
            m = re.match(r"\s*(?:require\s+)?([a-z0-9.-]+\.[a-z]+/[^\s]+)\s+v", line)
            if m:
                mods.add(m.group(1))
    return mods


def rust_deps() -> set[str]:
    """Direct third-party dependencies of the rust/ workspace: [workspace.dependencies] of rust/Cargo.toml plus
    any [dependencies] a member declares with a version instead of `workspace = true`. Path dependencies are
    members of the workspace, not third party."""
    import tomllib
    crates = set()
    for f in tracked("rust/*Cargo.toml"):
        doc = tomllib.loads(f.read_text())
        tables = [doc.get("workspace", {}).get("dependencies", {})]
        for key in ("dependencies", "dev-dependencies", "build-dependencies"):
            tables.append(doc.get(key, {}))
        for target in doc.get("target", {}).values():
            for key in ("dependencies", "dev-dependencies", "build-dependencies"):
                tables.append(target.get(key, {}))
        for table in tables:
            for name, spec in table.items():
                if isinstance(spec, dict) and ("path" in spec or spec.get("workspace")):
                    continue
                crates.add(spec.get("package", name) if isinstance(spec, dict) else name)
    return crates


def android_deps() -> set[str]:
    libs = set()
    for f in tracked("*libs.versions.toml"):
        for m in re.finditer(r'module\s*=\s*"([^":]+):([^"]+)"', f.read_text()):
            if not m.group(1).startswith(("com.android.tools", "org.jetbrains.kotlin")):
                libs.add(f"{m.group(1)}:{m.group(2)}")
    return libs


def npm_deps() -> set[str]:
    pkgs = set()
    for f in tracked("*Dockerfile"):
        for m in re.finditer(r"npm (?:install|i) -g ([^\n&\\]+)", f.read_text()):
            for tok in m.group(1).split():
                tok = tok.strip("\"'")
                if tok.startswith("-"):
                    continue
                pkgs.add(re.sub(r"(?<=.)@[^@/]*$", "", tok))
    # Tools installed with `npm ci` from a committed package.json + lock
    # (code-sandbox/tools, apps/eri-cli/): their direct dependencies. Packages of this
    # repository (an npm workspace member depending on another) are not third
    # party: they are left out.
    manifests = [json.loads(f.read_text()) for f in tracked("*package.json")]
    ours = {m.get("name") for m in manifests}
    for m in manifests:
        pkgs.update(n for n in m.get("dependencies", {}) if n not in ours)
    return pkgs


def pypi_licence(name: str) -> str | None:
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/json", timeout=20) as r:
            info = json.load(r)["info"]
    except Exception:
        return None
    cls = [c.split(" :: ")[-1] for c in info.get("classifiers") or [] if c.startswith("License")]
    return " | ".join(x for x in [info.get("license_expression") or (info.get("license") or "")[:120], *cls] if x)


def own_licence() -> list[str]:
    errors = []
    lic = (ROOT / "LICENSE").read_text()
    if not lic.lstrip().startswith("Mozilla Public License Version 2.0") or "Exhibit A - Source Code Form License Notice" not in lic:
        errors.append("LICENSE is not the Mozilla Public License 2.0 text")
    for f in tracked("*package.json"):
        m = json.loads(f.read_text())
        if m.get("name", "").startswith("@enricof64/") or m.get("name") == "eri-pi-workspace":
            if m.get("license") != "MPL-2.0":
                errors.append(f"{f.relative_to(ROOT)}: license must be MPL-2.0, found {m.get('license')!r}")
    for f in tracked("apps/*Cargo.toml") + [f for f in tracked("rust/*Cargo.toml") if "[package]" in f.read_text()]:
        # shipped crates (apps/ and every member of the rust/ workspace); docs/ spikes are not
        if 'license = "MPL-2.0"' not in f.read_text():
            errors.append(f"{f.relative_to(ROOT)}: missing license = \"MPL-2.0\"")
    return errors


def main() -> int:
    offline = "--offline" in sys.argv
    notices = NOTICES.read_text().lower() if NOTICES.exists() else ""
    errors: list[str] = own_licence()
    py = python_deps()
    declared = {"Python": py, "Go": go_deps(), "Android": android_deps(), "npm (Dockerfile)": npm_deps(),
                "Rust (rust/)": rust_deps()}
    for kind, names in declared.items():
        for n in sorted(names):
            if n.lower() not in notices:
                errors.append(f"{kind} dependency `{n}` is not listed in THIRD_PARTY_NOTICES.md")

    if not offline:
        unreachable = 0
        for n in sorted(py):
            lic = pypi_licence(n)
            if lic is None:
                unreachable += 1
                continue
            if BAD.search(lic) and not LESSER.search(lic) and n not in ACCEPTED:
                errors.append(f"Python dependency `{n}` has licence '{lic}': copyleft/non-commercial, "
                              "not accepted (see ACCEPTED in .github/scripts/licence-check.py)")
        if unreachable:
            print(f"warning: PyPI unreachable for {unreachable} package(s); licence lookup skipped for them")

    for e in errors:
        print(f"::error::{e}")
    total = sum(len(v) for v in declared.values())
    print(f"{total} declared dependencies checked, {len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
