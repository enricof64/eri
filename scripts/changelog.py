#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Generate CHANGELOG.md from the release tags and the Conventional Commit subjects (squash-merged PRs).

    python3 scripts/changelog.py [--since v1.1.0] [--out CHANGELOG.md]

One section per `vX.Y.Z` tag (newest first), plus "Unreleased" for what is on the branch after the last tag.
Only `feat` and `fix` (and `perf`, `security`) subjects are listed: the rest is in `git log`. The tags must
exist locally (`git fetch --tags`). Standard library only; reads git, writes one file.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
KEEP = re.compile(r"^(feat|fix|perf|security)(\([^)]*\))?!?:\s*(.+)$")
HEAD = ("# Changelog\n\n"
        "What changed in each release, generated from the tags and the commit subjects of the merged pull requests "
        "(`scripts/changelog.py`). Only features, fixes, performance and security changes are listed; the full "
        "history is `git log`. The Android and desktop apps are released with the same tags (`vX.Y.Z`).\n")


def git(*a: str) -> str:
    return subprocess.run(["git", *a], capture_output=True, text=True, check=True).stdout


def tags() -> list[str]:
    ts = [t for t in git("tag").split() if TAG.match(t)]
    return sorted(ts, key=lambda t: tuple(int(x) for x in TAG.match(t).groups()))


def subjects(rev_range: str) -> list[tuple[str, str]]:
    out = []
    for line in git("log", "--first-parent", "--format=%h\t%s", rev_range).splitlines():
        h, _, s = line.partition("\t")
        m = KEEP.match(s)
        if m:
            kind, scope, text = m.group(1), (m.group(2) or "").strip("()"), m.group(3)
            out.append((h, f"**{kind}{'(' + scope + ')' if scope else ''}:** {text}"))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="v1.1.0", help="oldest tag to list (older history stays in git log)")
    ap.add_argument("--out", default="CHANGELOG.md")
    a = ap.parse_args()
    ts = tags()
    if a.since not in ts:
        print(f"unknown tag {a.since}", file=sys.stderr)
        return 2
    ts = ts[ts.index(a.since):]
    lines = [HEAD]
    pending = subjects(f"{ts[-1]}..HEAD")
    if pending:
        lines.append("\n## Unreleased\n")
        lines += [f"- {s} ({h})" for h, s in pending]
    for i in range(len(ts) - 1, 0, -1):
        date = git("log", "-1", "--format=%as", ts[i]).strip()
        items = subjects(f"{ts[i - 1]}..{ts[i]}")
        if not items:
            continue  # a tag with no feature/fix subjects has nothing to say
        lines.append(f"\n## {ts[i]} ({date})\n")
        lines += [f"- {s} ({h})" for h, s in items]
    open(a.out, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    print(f"{a.out}: {len(ts) - 1} releases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
