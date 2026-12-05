#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Which Android apps (and Gradle modules) does a change affect?

Design: docs/design/2026-12-05-per-app-releases.md, section 2.

Static analysis only: no JVM, no Gradle, Python standard library. It reads every
`build.gradle.kts` under apps/brain-android, extracts the `project(":x")` edges,
builds the reverse closure and maps changed files to modules by directory.

    android-affected.py --base origin/main [--head HEAD]   # git diff --name-only base...head
    git diff --name-only A B | android-affected.py -       # file list on stdin
    android-affected.py --verify                           # compare with ./gradlew (needs a JVM)

Output (stdout, JSON, exit code 0 even when it falls back):
    {"all": bool, "reason": str, "apps": [app keys of .github/android-apps.json],
     "modules": [":core:model", ...], "files": N}

Rules (the safe side is always "build everything"):
  * Markdown is ignored.
  * Global inputs (build-logic, gradle/, gradle.properties, settings, root build file,
    version catalog, .github/gradle/, build and release scripts, the catalog itself)
    select ALL.
  * A file in a module directory selects that module and every module that
    transitively depends on it. Extra inputs outside a module directory come from the
    optional `inputs` of the catalog: a list (inputs of that app's own module) or a
    {module: [paths]} map.
  * ANY unknown file under apps/brain-android/, a parse error, or a `project(` the
    parser did not match (typesafe accessors, string templates...) selects ALL.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANDROID = "apps/brain-android"
CATALOG = ".github/android-apps.json"

# Files that change how everything is built (prefix match when the entry ends with "/").
GLOBAL_INPUTS = (
    f"{ANDROID}/build-logic/",
    f"{ANDROID}/gradle/",
    f"{ANDROID}/gradle.properties",
    f"{ANDROID}/settings.gradle.kts",
    f"{ANDROID}/build.gradle.kts",
    f"{ANDROID}/gradlew",
    f"{ANDROID}/gradlew.bat",
    ".github/gradle/",
    ".github/scripts/android-",  # android-gradle.sh and this script
    ".github/scripts/build-una-volta.sh",
    CATALOG,
)

INCLUDE_RE = re.compile(r'include\(\s*"(:[^"]+)"\s*\)')
PROJECT_RE = re.compile(r'\bproject\(\s*"(:[^"]+)"\s*\)')
ANY_PROJECT_RE = re.compile(r'\bproject\s*\(|\bprojects\.')


class Fallback(Exception):
    """The analysis cannot be trusted: build everything."""


def strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(?m)//.*$", "", text)


def module_dir(module: str) -> str:
    return f"{ANDROID}/{module.lstrip(':').replace(':', '/')}"


def parse_modules(settings_text: str) -> list[str]:
    mods = INCLUDE_RE.findall(strip_comments(settings_text))
    if not mods:
        raise Fallback("no include(...) found in settings.gradle.kts")
    return mods


def parse_edges(module: str, gradle_text: str, known: set[str]) -> set[str]:
    """Direct project dependencies of one module; Fallback on anything unmatched."""
    text = strip_comments(gradle_text)
    found = PROJECT_RE.findall(text)
    total = len(ANY_PROJECT_RE.findall(text))
    if total != len(found):
        raise Fallback(f"{module}: {total - len(found)} project reference(s) the parser did not match")
    unknown = [p for p in found if p not in known]
    if unknown:
        raise Fallback(f"{module}: dependency on a module not in settings: {unknown[0]}")
    return set(found)


def load_graph(root: Path) -> tuple[list[str], dict[str, set[str]]]:
    try:
        modules = parse_modules((root / ANDROID / "settings.gradle.kts").read_text())
        known = set(modules)
        graph: dict[str, set[str]] = {}
        for m in modules:
            f = root / module_dir(m) / "build.gradle.kts"
            graph[m] = parse_edges(m, f.read_text(), known) if f.is_file() else set()
            if not f.is_file():
                raise Fallback(f"{m}: build.gradle.kts missing")
    except OSError as e:
        raise Fallback(f"cannot read the Gradle files: {e}") from e
    return modules, graph


def closure(graph: dict[str, set[str]], start: str) -> set[str]:
    seen: set[str] = set()
    todo = [start]
    while todo:
        for d in graph.get(todo.pop(), ()):
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen


def reverse_closure(graph: dict[str, set[str]], seeds: set[str]) -> set[str]:
    out = set(seeds)
    changed = True
    while changed:
        changed = False
        for m, deps in graph.items():
            if m not in out and deps & out:
                out.add(m)
                changed = True
    return out


def load_catalog(root: Path) -> list[dict]:
    try:
        cat = json.loads((root / CATALOG).read_text())
        assert isinstance(cat, list) and all("app" in a and "module" in a for a in cat)
    except (OSError, ValueError, AssertionError) as e:
        raise Fallback(f"cannot read {CATALOG}: {e}") from e
    return cat


def app_module(entry: dict) -> str:
    return ":" + entry["module"].lstrip(":")


def extra_inputs(catalog: list[dict]) -> list[tuple[str, str]]:
    """(path, module) pairs from the optional `inputs` of the catalog."""
    out: list[tuple[str, str]] = []
    for a in catalog:
        inp = a.get("inputs")
        if not inp:
            continue
        if isinstance(inp, list):
            inp = {app_module(a): inp}
        if not isinstance(inp, dict):
            raise Fallback(f"{a['app']}: `inputs` must be a list or a map")
        for mod, paths in inp.items():
            for p in paths:
                out.append((p.rstrip("/"), ":" + mod.lstrip(":")))
    return out


def is_global(f: str) -> bool:
    return any(f == g or f.startswith(g) for g in GLOBAL_INPUTS)


def compute(files: list[str], modules: list[str], graph: dict[str, set[str]], catalog: list[dict]) -> dict:
    """Pure decision logic. Raises Fallback for anything that must build all."""
    dirs = sorted(((module_dir(m), m) for m in modules), key=lambda t: -len(t[0]))
    extras = extra_inputs(catalog)
    seeds: set[str] = set()
    considered = 0
    for f in files:
        f = f.strip()
        if not f or f.lower().endswith((".md", ".markdown")):
            continue
        if is_global(f):
            raise Fallback(f"global input changed: {f}")
        hit = [m for p, m in extras if f == p or f.startswith(p + "/")]
        if hit:
            seeds.update(hit)
            considered += 1
            continue
        if not f.startswith(ANDROID + "/"):
            continue
        for d, m in dirs:
            if f.startswith(d + "/"):
                seeds.add(m)
                considered += 1
                break
        else:
            raise Fallback(f"unknown file under {ANDROID}/: {f}")
    affected = reverse_closure(graph, seeds)
    apps = [a["app"] for a in catalog if app_module(a) in affected]
    return {
        "all": False,
        "reason": "module graph" if affected else "no Android input changed",
        "apps": apps,
        "modules": sorted(affected),
        "files": considered,
    }


def build_all(reason: str, modules: list[str], catalog: list[dict], nfiles: int) -> dict:
    return {"all": True, "reason": reason, "apps": [a["app"] for a in catalog],
            "modules": sorted(modules), "files": nfiles}


def analyse(files: list[str], root: Path = ROOT) -> dict:
    modules: list[str] = []
    catalog: list[dict] = []
    try:
        catalog = load_catalog(root)
        modules, graph = load_graph(root)
        return compute(files, modules, graph, catalog)
    except Fallback as e:
        return build_all(str(e), modules, catalog, len(files))


# ---- --verify: static graph against ./gradlew :<module>:dependencies -------------

GRADLE_PROJECT_RE = re.compile(r"project (:[A-Za-z0-9_:-]+)")


def gradle_projects(dependencies_output: str) -> set[str]:
    """Every `project :x` in the text of `gradlew :m:dependencies` (all configurations)."""
    return set(GRADLE_PROJECT_RE.findall(dependencies_output))


def compare_graphs(module: str, graph: dict[str, set[str]], gradle_out: str) -> tuple[list[str], list[str]]:
    """(missing, extra): `missing` = in Gradle but not in the static closure (a bug: it
    would leave an app stale, fails the check); `extra` = static only (reported, not a
    failure: Gradle's Android view omits source sets such as iosMain)."""
    real = gradle_projects(gradle_out) - {module}
    static = closure(graph, module)
    return sorted(real - static), sorted(static - real)


def verify(root: Path = ROOT) -> int:
    gradlew = root / ANDROID / "gradlew"
    if not gradlew.is_file():
        print("verify: ./gradlew not available, nothing to compare", file=sys.stderr)
        return 0
    try:
        catalog = load_catalog(root)
        _, graph = load_graph(root)
    except Fallback as e:
        print(f"verify: cannot build the static graph: {e}", file=sys.stderr)
        return 1
    bad = 0
    for a in catalog:
        m = app_module(a)
        p = subprocess.run([str(gradlew), "-q", f"{m}:dependencies"], cwd=root / ANDROID,
                           capture_output=True, text=True)
        if p.returncode != 0:
            print(f"verify: {m}: gradle failed\n{p.stderr[-800:]}", file=sys.stderr)
            bad += 1
            continue
        missing, extra = compare_graphs(m, graph, p.stdout)
        if extra:
            print(f"verify: {m}: static-only (info): {', '.join(extra)}", file=sys.stderr)
        if missing:
            print(f"verify: {m}: MISSING from the static graph: {', '.join(missing)}", file=sys.stderr)
            bad += 1
    return 1 if bad else 0


def git_changed(base: str, head: str, root: Path = ROOT) -> list[str]:
    p = subprocess.run(["git", "diff", "--name-only", f"{base}...{head}"], cwd=root,
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise Fallback(f"git diff failed: {p.stderr.strip()[:200]}")
    return p.stdout.splitlines()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("stdin", nargs="?", choices=["-"], help="read the changed file list from stdin")
    ap.add_argument("--base", help="git base ref (diff base...head)")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--verify", action="store_true", help="compare the static graph with ./gradlew")
    a = ap.parse_args(argv)
    if a.verify:
        return verify()
    try:
        if a.stdin == "-":
            files = sys.stdin.read().splitlines()
        elif a.base:
            files = git_changed(a.base, a.head)
        else:
            ap.error("give --base, `-` (stdin) or --verify")
    except Fallback as e:
        print(json.dumps(build_all(str(e), [], [], 0), indent=2))
        return 0
    print(json.dumps(analyse(files), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
