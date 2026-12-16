#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Which apps of a platform need a release, and with which version? (shared by Android and iOS)

Owner rule (2026-12-16): only the apps that were actually updated get a new version and a
release. Design: docs/design/2026-12-05-per-app-releases.md.

    release-plan.py --platform android --apps-json .github/android-apps.json \\
        [--apps auto|all|chat,note] [--bump patch|minor|major] [--tag v1.2.3] \\
        [--head HEAD] [--tag-scheme '{prefix}-v{version}'] [--summary FILE]

For every app: the last release tag `<prefix>-vX.Y.Z` (highest version, matched by the
scheme) and the commit it points to, the files changed between THAT commit and `--head`,
whether one of them reaches the app, and the next version.

  apps=auto   release an app only if the change reaches it (default). android: the Gradle
              module graph of android-affected.py (shared `core/*` modules count for every
              dependent, docs/server/specs/CI/recipes/other apps do not; anything the
              analysis cannot place means build all). ios: the app's `paths` in the catalog
              (a changed file under any of them) or any `--global-path`.
  apps=all    every app of the catalog.   apps=chat,note   exactly those.
  An app with no previous tag is always released (first release).
  Version: the last version with the patch bumped (`--bump`), a first release starts from
  the highest version of any app of the scheme, or 1.0.0. `--tag vX.Y.Z` (manual only) sets
  that version for every released app and must be higher than each app's last version.

stdout is JSON:
  {"platform","mode","head","any": bool,
   "apps":    [per app: app, public, prefix, module, name, title, last_tag, last_version,
               base_commit, changed_files, relevant_files, affected, release, reason,
               version, tag],
   "release": [the apps with release=true, same objects],
   "build":   [{"public","module","name","tag_prefix","title","version","tag"}]   # workflow shape
   "carry":   [{"public"}],  "warnings": [...]}
Exit code 1 (message `::error::` on stderr) for bad input. Tests: tests/test_release_plan.py.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DEFAULT_SCHEME = "{prefix}-v{version}"
VER = r"(\d+)\.(\d+)\.(\d+)"


class PlanError(Exception):
    pass


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def git(root: Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise PlanError(f"git {' '.join(args)} failed: {p.stderr.strip()[:300]}")
    return p.stdout.strip() if p.returncode == 0 else ""


def tag_regex(scheme: str, prefix: str) -> re.Pattern:
    if "{version}" not in scheme:
        raise PlanError("--tag-scheme must contain {version}")
    sub = {"{prefix}": re.escape(prefix), "{version}": VER}
    out = "".join(sub.get(part, re.escape(part)) for part in re.split(r"(\{prefix\}|\{version\})", scheme))
    return re.compile("^" + out + "$")


def make_tag(scheme: str, prefix: str, version: str) -> str:
    return scheme.replace("{prefix}", prefix).replace("{version}", version)


def parse_version(s: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?" + VER, s.strip())
    if not m:
        raise PlanError(f"'{s}' is not a version X.Y.Z (optionally with a leading v)")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def fmt(v: tuple[int, int, int]) -> str:
    return ".".join(map(str, v))


def bump(v: tuple[int, int, int], how: str) -> tuple[int, int, int]:
    if how == "major":
        return (v[0] + 1, 0, 0)
    if how == "minor":
        return (v[0], v[1] + 1, 0)
    if how == "patch":
        return (v[0], v[1], v[2] + 1)
    raise PlanError(f"bump must be patch, minor or major, not '{how}'")


def last_tag(root: Path, scheme: str, prefix: str, tags: list[str]):
    rx = tag_regex(scheme, prefix)
    best = None
    for t in tags:
        m = rx.match(t)
        if m:
            v = tuple(int(x) for x in m.groups())
            if best is None or v > best[0]:
                best = (v, t)
    return best  # (version tuple, tag) or None


# ---- catalog -> entries -----------------------------------------------------------------

def entries_for(platform: str, catalog: list[dict]) -> list[dict]:
    out = []
    for a in catalog:
        if not a.get("github_release", True):
            continue
        key = a["app"]
        if platform == "android":
            public = "eri-brain" if key == "second-brain" else key
        else:
            public = a.get("public", key)
        out.append({"app": key, "public": public, "prefix": a.get("tag_prefix") or public.removeprefix("eri-"),
                    "module": a.get("module", ""), "name": a.get("name", public), "paths": a.get("paths", [])})
    if not out:
        raise PlanError("the catalog lists no app")
    return out


def pick(entries: list[dict], apps_input: str) -> tuple[str, list[dict]]:
    raw = (apps_input or "auto").strip().lower()
    if raw in ("auto", "all"):
        return raw, entries
    chosen = []
    for tok in (t.strip() for t in raw.split(",")):
        if not tok:
            continue
        hit = [e for e in entries if tok in (e["prefix"], e["public"], e["app"])]
        if not hit:
            short = sorted(e["prefix"] for e in entries)
            raise PlanError(f"unknown app '{tok}': use a comma list of {', '.join(short)}, 'all' or 'auto'")
        if hit[0] not in chosen:
            chosen.append(hit[0])
    if not chosen:
        raise PlanError("apps lists no app: use a comma list, 'all' or 'auto'")
    return "list", chosen


# ---- affected detection ---------------------------------------------------------------------

def _ignored(f: str) -> bool:
    return f.lower().endswith((".md", ".markdown"))


class AndroidAffected:
    """Per-file reasons from the module graph of android-affected.py (same rules, same fallbacks)."""

    def __init__(self, root: Path):
        self.aa = _load("android_affected", "android-affected.py")
        self.root = root
        self.fallback: str | None = None
        self.catalog, self.modules, self.graph = [], [], {}
        try:
            self.catalog = self.aa.load_catalog(root)
            self.modules, self.graph = self.aa.load_graph(root)
        except self.aa.Fallback as e:
            self.fallback = str(e)
        self.dirs = sorted(((self.aa.module_dir(m), m) for m in self.modules), key=lambda t: -len(t[0]))
        self.extras = self.aa.extra_inputs(self.catalog) if self.catalog else []

    def seed(self, f: str) -> str:
        for p, m in self.extras:
            if f == p or f.startswith(p + "/"):
                return m
        for d, m in self.dirs:
            if f.startswith(d + "/"):
                return m
        return "?"

    def explain(self, files: list[str], entry: dict) -> tuple[bool, str, int]:
        """(affected, reason, number of changed files that reach the app)"""
        if self.fallback:
            return True, f"build all: {self.fallback}", len(files)
        mod = self.aa.app_module({"module": entry["module"]})
        hits, first = 0, None
        for f in files:
            f = f.strip()
            if not f or _ignored(f):
                continue
            try:
                r = self.aa.compute([f], self.modules, self.graph, self.catalog)
            except self.aa.Fallback as e:
                hits += 1
                first = first or f"build all: {e}"
                continue
            if mod in r["modules"]:
                hits += 1
                if first is None:
                    s = self.seed(f)
                    first = f"{f} (module {s})" if s == mod else f"{f} (module {s}, which {mod} depends on)"
        if hits:
            return True, f"{first}" + (f" and {hits - 1} more" if hits > 1 else ""), hits
        return False, "no changed file reaches its modules or inputs", 0


class PathAffected:
    """Generic: a changed file under one of the app's `paths`, or under a global path."""

    def __init__(self, global_paths: list[str]):
        self.global_paths = [g.rstrip("/") for g in global_paths]

    @staticmethod
    def _under(f: str, p: str) -> bool:
        p = p.rstrip("/")
        return f == p or f.startswith(p + "/")

    def explain(self, files: list[str], entry: dict) -> tuple[bool, str, int]:
        hits, first = 0, None
        for f in files:
            f = f.strip()
            if not f or _ignored(f):
                continue
            by = next((p for p in self.global_paths if self._under(f, p)), None) or \
                next((p for p in entry["paths"] if not p.startswith(":") and self._under(f, p)), None)
            if by:
                hits += 1
                first = first or f"{f} (path {by})"
        if hits:
            return True, first + (f" and {hits - 1} more" if hits > 1 else ""), hits
        return False, "no changed file under its paths", 0


# ---- planning --------------------------------------------------------------------------------

def plan(platform: str, catalog: list[dict], apps_input: str = "auto", bump_how: str = "patch",
         tag_override: str = "", head: str = "HEAD", scheme: str = DEFAULT_SCHEME,
         root: Path = ROOT, global_paths: list[str] | None = None) -> dict:
    if platform not in ("android", "ios"):
        raise PlanError("platform must be android or ios")
    entries = entries_for(platform, catalog)
    mode, wanted = pick(entries, apps_input)
    bump(parse_version("0.0.0"), bump_how)  # validates the word
    override = fmt(parse_version(tag_override)) if tag_override.strip() else ""
    head_sha = git(root, "rev-parse", "--verify", head + "^{commit}")
    tags = git(root, "tag", "-l").splitlines()
    detector = AndroidAffected(root) if platform == "android" else PathAffected(global_paths or [])

    last = {e["app"]: last_tag(root, scheme, e["prefix"], tags) for e in entries}
    existing = [v for v in (x[0] for x in last.values() if x)]
    seed_version = max(existing) if existing else (1, 0, 0)
    warnings: list[str] = []
    out = []
    for e in entries:
        info = dict(e, last_tag=None, last_version=None, base_commit=None, changed_files=0,
                    relevant_files=0, affected=False, release=False, reason="", version=None, tag=None)
        info.pop("paths", None)
        lt = last[e["app"]]
        if lt is None:
            info.update(affected=True, reason=f"first release (no {make_tag(scheme, e['prefix'], 'X.Y.Z')} tag yet)")
            nxt = seed_version
        else:
            v, t = lt
            base = git(root, "rev-list", "-n1", t)
            files, diff_ok = [], True
            if base == head_sha:
                info.update(reason=f"{t} already points at this commit")
            else:
                d = subprocess.run(["git", "diff", "--name-only", base, head_sha], cwd=root, capture_output=True, text=True)
                if d.returncode != 0:
                    diff_ok = False
                    info.update(affected=True, reason=f"cannot diff {t} ({base[:7]}) against {head_sha[:7]}: building to be safe")
                else:
                    files = d.stdout.splitlines()
                    anc = subprocess.run(["git", "merge-base", "--is-ancestor", base, head_sha], cwd=root).returncode == 0
                    if not anc:
                        warnings.append(f"{e['prefix']}: {t} is not an ancestor of {head_sha[:7]} (release from another branch?)")
                    ok, why, n = detector.explain(files, e)
                    info.update(affected=ok, reason=why, relevant_files=n)
            info.update(last_tag=t, last_version=fmt(v), base_commit=base, changed_files=len(files))
            nxt = bump(v, bump_how)
        want = info["affected"] if mode == "auto" else e in wanted
        info["release"] = bool(want)
        if mode in ("all", "list") and want:
            info["reason"] = f"requested (apps={apps_input}); " + ("would release anyway: " if info["affected"] else "unchanged: ") + info["reason"]
        if want:
            if override:
                if lt is not None and parse_version(override) <= lt[0]:
                    raise PlanError(f"tag {override} must be higher than {e['prefix']}'s last version {fmt(lt[0])}")
                nxt = parse_version(override)
            info["version"] = fmt(nxt)
            info["tag"] = make_tag(scheme, e["prefix"], info["version"])
        out.append(info)
    rel = [a for a in out if a["release"]]
    return {
        "platform": platform, "mode": mode, "head": head_sha, "any": bool(rel), "apps": out, "release": rel,
        "build": [{"public": a["public"], "module": a["module"], "name": a["name"], "tag_prefix": a["prefix"],
                   "title": a["name"], "version": a["version"], "tag": a["tag"]} for a in rel],
        "carry": [{"public": a["public"]} for a in out if not a["release"]],
        "warnings": warnings,
    }


def summary_md(p: dict) -> str:
    lines = [f"### Release plan ({p['platform']}, apps={p['mode']}, commit `{p['head'][:7]}`)", ""]
    if not p["any"]:
        lines += ["**Nothing to release**: no app was updated since its last release. Nothing is built.", ""]
    lines += ["| App | Last tag | Changed files | Affected | Why | Next version |", "|---|---|---|---|---|---|"]
    for a in p["apps"]:
        nxt = f"`{a['version']}` (`{a['tag']}`)" if a["release"] else "not released"
        lines.append(f"| {a['name']} | {('`'+a['last_tag']+'`') if a['last_tag'] else 'none'} | {a['changed_files']} "
                     f"| {'yes' if a['affected'] else 'no'} | {a['reason'].replace('|', '/')} | {nxt} |")
    lines += [f"- warning: {w}" for w in p["warnings"]]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--platform", required=True, choices=["android", "ios"])
    ap.add_argument("--apps-json", required=True, help="the catalog (android: .github/android-apps.json)")
    ap.add_argument("--apps", default="auto")
    ap.add_argument("--bump", default="patch", choices=["patch", "minor", "major"])
    ap.add_argument("--tag", default="", help="manual override: this version for every released app")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--tag-scheme", default=DEFAULT_SCHEME, help="e.g. '{prefix}-v{version}' or 'ios-{prefix}-v{version}'")
    ap.add_argument("--global-path", action="append", default=[], help="(ios) a change here releases every app")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--summary", help="also write the Markdown table to this file")
    a = ap.parse_args(argv)
    try:
        res = plan(a.platform, json.loads(Path(a.apps_json).read_text()), a.apps, a.bump, a.tag, a.head,
                   a.tag_scheme, Path(a.root), a.global_path)
    except (PlanError, ValueError, OSError) as e:
        print(f"::error::{e}", file=sys.stderr)
        return 1
    if a.summary:
        Path(a.summary).write_text(summary_md(res))
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
