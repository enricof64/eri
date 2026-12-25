#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Generate CHANGELOG.md from the release tags and the Conventional Commit subjects (squash-merged PRs).

    python3 scripts/changelog.py [--since v1.1.0] [--out CHANGELOG.md]

One section per stable `vX.Y.Z` tag (newest first), plus "Unreleased". Under each, "Apps and installers" lists the
per-app (`<app>-vX.Y.N`), `desktop-v*`, `ios-<app>-v*` and `install-v*` releases made in that period.
Only `feat` and `fix` (and `perf`, `security`) subjects are listed: the rest is in `git log`. The tags must
exist locally (`git fetch --tags`). Standard library only; reads git, writes one file.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

import json
from pathlib import Path

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
# Per-app Android tags `<prefix>-vX.Y.N`, mapped to the app id in .github/android-apps.json.
APP_PREFIX = {"brain": "second-brain", "chat": "eri-chat", "note": "eri-note", "task": "eri-task",
              "phone": "eri-phone", "messaggi": "eri-messaggi", "files": "eri-files", "finance": "eri-finance",
              "mail": "eri-mail", "archive": "eri-archive"}
FAMILY = re.compile(r"^(?:(?P<app>" + "|".join(APP_PREFIX) + r")|(?P<desktop>desktop)|ios-(?P<ios>[a-z0-9]+)"
                    r"|(?P<install>install))-v(?P<v>\d+\.\d+\.\d+)$")
KEEP = re.compile(r"^(feat|fix|perf|security)(\([^)]*\))?!?:\s*(.+)$")
REPO = "https://github.com/enricof64/eri"
HEAD = ("# Changelog\n\n"
        "What changed in each release, generated from the tags and the commit subjects of the merged pull requests "
        "(`scripts/changelog.py`). Only features, fixes, performance and security changes are listed; the full "
        "history is `git log`. The sections are the stable releases of the whole stack (`vX.Y.Z`). Under each one, "
        "\"Apps and installers\" lists the releases made in that period: the Android apps are released one by one "
        "(`<app>-vX.Y.N`, with the changes that touched that app since its previous release), the desktop app "
        "(`desktop-vX.Y.Z`), the iOS apps (`ios-<app>-vX.Y.Z`) and the install bundles (`install-vX.Y.Z`) with tag, "
        "date and release link. Moving tags (`install-dev`, `desktop-latest`, `pr/*`) are not releases and are left out.\n")


def git(*a: str) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


def classify(tag: str) -> tuple[str, str, tuple[int, ...]] | None:
    """-> (family, name, version) or None when the tag is not a release tag.

    family: stable | app | desktop | ios | install; name is the app/ios app (else "").
    """
    m = TAG.match(tag)
    if m:
        return "stable", "", tuple(int(x) for x in m.groups())
    m = FAMILY.match(tag)
    if not m:
        return None
    v = tuple(int(x) for x in m["v"].split("."))
    if m["app"]:
        return "app", m["app"], v
    if m["desktop"]:
        return "desktop", "", v
    if m["ios"]:
        return "ios", m["ios"], v
    return "install", "", v


def tags() -> list[str]:
    ts = [t for t in git("tag").split() if (c := classify(t)) and c[0] == "stable"]
    return sorted(ts, key=lambda t: classify(t)[2])


def app_paths() -> dict[str, list[str]]:
    cfg = Path(__file__).resolve().parent.parent / ".github" / "android-apps.json"
    try:
        return {a["app"]: a["paths"] for a in json.loads(cfg.read_text(encoding="utf-8"))}
    except (OSError, ValueError, KeyError):
        return {}


def subjects(rev_range: str, paths: list[str] | None = None) -> list[tuple[str, str]]:
    out = []
    extra = ["--", *paths] if paths else []
    for line in git("log", "--first-parent", "--format=%h\t%s", rev_range, *extra).splitlines():
        h, _, s = line.partition("\t")
        m = KEEP.match(s)
        if m:
            kind, scope, text = m.group(1), (m.group(2) or "").strip("()"), m.group(3)
            out.append((h, f"**{kind}{'(' + scope + ')' if scope else ''}:** {text}"))
    return out


def section_of(tag: str, stable: list[str]) -> str | None:
    """The first stable tag that contains this release (None: it is after the last one)."""
    containing = set(git("tag", "--contains", f"refs/tags/{tag}").split())
    for s in stable:
        if s in containing:
            return s
    return None


def app_releases(stable: list[str]) -> dict[str | None, list[str]]:
    """Release tags that are not plain `vX.Y.Z`, grouped by the stable section they fall in."""
    grouped: dict[str | None, list[str]] = {}
    for t in git("tag").split():
        c = classify(t)
        if c and c[0] != "stable":
            grouped.setdefault(section_of(t, stable), []).append(t)
    return grouped


def render_apps(rels: list[str], prev_of: dict[str, str | None] | None = None,
                paths: dict[str, list[str]] | None = None) -> list[str]:
    """Lines of the "Apps and installers" subsection for the given release tags (newest first)."""
    prev_of = prev_of if prev_of is not None else {}
    paths = paths or {}
    rows = sorted(((git("log", "-1", "--format=%as", f"refs/tags/{t}").strip(), t) for t in rels),
                  key=lambda r: (r[0], classify(r[1])[2], r[1]), reverse=True)
    lines = ["\n### Apps and installers\n"]
    for date, t in rows:
        lines.append(f"- [`{t}`]({REPO}/releases/tag/{t}) ({date})")
        fam, name, _ = classify(t)
        prev = prev_of.get(t)
        if fam == "app" and prev and paths.get(APP_PREFIX[name]):
            lines += [f"  - {s} ({h})" for h, s in subjects(f"refs/tags/{prev}..refs/tags/{t}", paths[APP_PREFIX[name]])]
    return lines


def previous_of(rels_all: list[str]) -> dict[str, str | None]:
    """For each per-app tag, the previous tag of the same app (None for the first)."""
    by_app: dict[str, list[str]] = {}
    for t in rels_all:
        c = classify(t)
        if c and c[0] == "app":
            by_app.setdefault(c[1], []).append(t)
    prev: dict[str, str | None] = {}
    for ts in by_app.values():
        ts.sort(key=lambda t: classify(t)[2])
        for i, t in enumerate(ts):
            prev[t] = ts[i - 1] if i else None
    return prev


def build(since: str) -> list[str] | None:
    ts = tags()
    if since not in ts:
        return None
    ts = ts[ts.index(since):]
    grouped = app_releases(ts)
    prev_of = previous_of([t for g in grouped.values() for t in g])
    paths = app_paths()
    lines = [HEAD]
    pending = subjects(f"{ts[-1]}..HEAD")
    if pending or grouped.get(None):
        lines.append("\n## Unreleased\n")
        lines += [f"- {s} ({h})" for h, s in pending]
        if grouped.get(None):
            lines += render_apps(grouped[None], prev_of, paths)
    for i in range(len(ts) - 1, 0, -1):
        date = git("log", "-1", "--format=%as", ts[i]).strip()
        items = subjects(f"{ts[i - 1]}..{ts[i]}")
        rels = grouped.get(ts[i], [])
        if not items and not rels:
            continue  # a tag with no feature/fix subjects and no app releases has nothing to say
        lines.append(f"\n## {ts[i]} ({date})\n")
        lines += [f"- {s} ({h})" for h, s in items]
        if rels:
            lines += render_apps(rels, prev_of, paths)
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="v1.1.0", help="oldest tag to list (older history stays in git log)")
    ap.add_argument("--out", default="CHANGELOG.md")
    a = ap.parse_args()
    lines = build(a.since)
    if lines is None:
        print(f"unknown tag {a.since}", file=sys.stderr)
        return 2
    open(a.out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    n = sum(1 for line in lines if line.startswith("\n## "))
    print(f"{a.out}: {n} sections")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
