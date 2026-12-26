#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Find (and optionally fix) references to pull requests of the old numbering.

The public history restarted PR numbering on 2026-12-15, but the earlier squash commits keep their
old `(#NNN)` suffix in their subject. A three- or four-digit `#NNN` written in a document or a code
comment is therefore one of:

  resolvable  exactly one commit on HEAD has the subject suffix `(#NNN)` AND that commit is an ancestor of
              the commit that wrote the reference (`git blame`), which is not the initial squash. The
              reference can be replaced by the commit's short hash (stable, resolvable with `git show`);
  ambiguous   several commits carry the same suffix; or the number is at or below OLD_REPO_MAX (it also
              exists in the previous repository's numbering); or the reference was written before that
              PR existed, or by the initial squash that carries references to the previous repository:
              needs a human;
  unknown     no commit carries it (an issue, a closed PR, a number never merged): needs a human.

    python3 scripts/pr-ref-check.py            # report; exit 1 when anything is found
    python3 scripts/pr-ref-check.py --fix      # rewrite the resolvable ones in place
    python3 scripts/pr-ref-check.py --list     # one line per finding: file:line: #NNN -> hash|ambiguous|unknown

A reference is NOT dead when the line was last written after the numbering restarted (a commit with a real
timestamp on or after 2026-12-15; the older, squashed history carries synthetic 12:00:00 UTC times): it names
a pull request of the current numbering, which `gh pr view` resolves. Those are reported as `live` and skipped.

Not CI-enforced (a new PR writes its own `#NNN` for a live PR, which is fine). Only numbers of 3-4
digits below the first renumbered PR are checked. Standard library only.

Skipped on purpose: the CHANGELOG and docs/history (they quote subjects verbatim), tests/fixtures, vendored and
minified assets, SQL migrations (their text is checksummed), CSS/HTML colour codes (`#222`, `#fff`), and
workflow files (kept out of this pass).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT_SUFFIX = {".md", ".py", ".kt", ".sh", ".conf", ".ts", ".mjs", ".txt", ".toml"}
SKIP_PREFIX = ("CHANGELOG", "docs/history/", ".github/workflows/", "node_modules/", "packages/brain_core/db/migrations/")
SKIP_PARTS = ("/static/", "/vendor/", ".min.", "/fixtures/", "/node_modules/")
REF = re.compile(r"(?:(?<![\w&#/;.\-*\"'=:(])|(?<=\d/)|(?<=\d-))((?:PR|issue|bug|SPEC)\s+)?#([0-9]{3,4})\b(?![\w;\-])|(?<=\()#([0-9]{3,4})(?=\))")
COLOUR_LINE = re.compile(r"color|background|fill|stroke|border|rgba?\(|#[0-9a-fA-F]{6}\b|font", re.I)


# The previous repository numbered its PRs up to about #384 (the highest reference to it found in the tree).
# A number at or below this also exists in the current history (Oct-Nov 2026) and cannot be told apart by
# looking at the text, so only larger numbers are ever resolved automatically.
OLD_REPO_MAX = 400


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout


def commit_map() -> dict[int, list[str]]:
    out: dict[int, list[str]] = defaultdict(list)
    for line in git("log", "--format=%h %s", "HEAD").splitlines():
        m = re.match(r"([0-9a-f]+) .*\(#([0-9]+)\)$", line)
        if m:
            out[int(m.group(2))].append(m.group(1))
    return out


def candidates() -> list[str]:
    files = [p for p in git("ls-files", "-z").split("\0") if p]
    return [f for f in files
            if Path(f).suffix in TEXT_SUFFIX and not f.startswith(SKIP_PREFIX)
            and not any(s in "/" + f for s in SKIP_PARTS) and (ROOT / f).is_file()]


def blame_shas(f: str) -> list[str]:
    """Full hash of the commit that last wrote each line of `f` (index = line number - 1)."""
    out = subprocess.run(["git", "blame", "-w", "--porcelain", "HEAD", "--", f], cwd=ROOT,
                         capture_output=True, text=True, check=False).stdout
    shas: list[str] = []
    for line in out.splitlines():
        m = re.match(r"^([0-9a-f]{40}) \d+ (\d+)", line)
        if m:
            shas.append(m.group(1))
    return shas


_anc: dict[tuple[str, str], bool] = {}


def is_ancestor(target: str, blamed: str) -> bool:
    key = (target, blamed)
    if key not in _anc:
        _anc[key] = subprocess.run(["git", "merge-base", "--is-ancestor", target, blamed], cwd=ROOT).returncode == 0
    return _anc[key]


RENUMBER_TS = 1797292800          # 2026-12-15T00:00:00Z: the public numbering restarts here
_ctime: dict[str, int] = {}


def is_live(sha: str) -> bool:
    """The line was written after the restart, by a real (non-synthetic) commit: it cites the current numbering."""
    if sha not in _ctime:
        _ctime[sha] = int(git("show", "-s", "--format=%ct", sha).strip() or 0)
    t = _ctime[sha]
    return t >= RENUMBER_TS and t % 86400 != 12 * 3600


def root_commit() -> str:
    return git("rev-list", "--max-parents=0", "HEAD").split()[0]


def scan(cmap: dict[int, list[str]]):
    """Yield (file, line_no, number, status, hash_or_None, line_text)."""
    for f in candidates():
        try:
            lines = (ROOT / f).read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
        blamed: list[str] | None = None
        for i, line in enumerate(lines, 1):
            if "#" not in line or COLOUR_LINE.search(line):
                continue
            for m in REF.finditer(line):
                n = int(m.group(2) or m.group(3))
                hashes = cmap.get(n, [])
                if blamed is None:
                    blamed = blame_shas(f)
                wsha = blamed[i - 1] if i - 1 < len(blamed) else root_commit()
                if wsha != root_commit() and is_live(wsha):
                    continue
                if len(hashes) == 1 and n <= OLD_REPO_MAX:
                    yield f, i, n, "ambiguous", None, line
                elif len(hashes) == 1:
                    if blamed is None:
                        blamed = blame_shas(f)
                    w = blamed[i - 1] if i - 1 < len(blamed) else root_commit()
                    ok = w != root_commit() and is_ancestor(hashes[0], w)
                    yield f, i, n, ("resolvable" if ok else "ambiguous"), (hashes[0] if ok else None), line
                elif len(hashes) > 1:
                    yield f, i, n, "ambiguous", None, line
                else:
                    yield f, i, n, "unknown", None, line


def fix(findings) -> int:
    by_file: dict[str, dict[int, str]] = defaultdict(dict)
    for f, _i, n, status, h, _line in findings:
        if status == "resolvable":
            by_file[f][n] = h
    changed = 0
    for f, nums in by_file.items():
        p = ROOT / f
        text = p.read_text(encoding="utf-8")
        new = text.splitlines(keepends=True)
        out = []
        for line in new:
            if "#" in line and not COLOUR_LINE.search(line):
                def sub(m: re.Match) -> str:
                    n = int(m.group(2) or m.group(3))
                    if n not in nums:
                        return m.group(0)
                    h = nums[n]
                    return (m.group(1) or "") + (f"`{h}`" if f.endswith(".md") else h)
                line = REF.sub(sub, line)
            out.append(line)
        res = "".join(out)
        if res != text:
            p.write_text(res, encoding="utf-8")
            changed += 1
    return changed


def unlink(findings) -> int:
    by_file: dict[str, set[tuple[int, int]]] = defaultdict(set)     # (line, number): live refs on other lines stay
    for f, i, n, status, _h, _line in findings:
        if status in ("ambiguous", "unknown") and f.endswith(".md"):
            by_file[f].add((i, n))
    changed = 0
    for f, nums in by_file.items():
        p = ROOT / f
        text = p.read_text(encoding="utf-8")
        out = []
        for ln, line in enumerate(text.splitlines(keepends=True), 1):
            if "#" in line and not COLOUR_LINE.search(line):
                def sub(m: re.Match, ln: int = ln) -> str:
                    n = int(m.group(2) or m.group(3))
                    if (ln, n) not in nums:
                        return m.group(0)
                    lead = (m.group(1) or "")
                    old = "" if line[:m.start()].lower().endswith("old ") else "old "
                    return (old + lead.strip() + " " if lead.strip().upper() == "PR" else old + "PR " if not lead else lead) + str(n)
                line = REF.sub(sub, line)
            out.append(line)
        res = "".join(out)
        if res != text:
            p.write_text(res, encoding="utf-8")
            changed += 1
    return changed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--unlink", action="store_true",
                    help="in Markdown files, write the unresolved ones as `old PR N` (no `#`: GitHub would link them to an "
                         "unrelated pull request of the current numbering); source files are left alone, a comment is not rendered")
    a = ap.parse_args()
    findings = list(scan(commit_map()))
    if a.unlink:
        print(f"pr-ref-check: unlinked in {unlink(findings)} file(s)")
        findings = list(scan(commit_map()))
    if a.fix:
        print(f"pr-ref-check: rewrote {fix(findings)} file(s)")
        findings = list(scan(commit_map()))
    count = defaultdict(int)
    for f, i, n, status, h, _ in findings:
        count[status] += 1
        if a.list:
            print(f"{f}:{i}: #{n} -> {h or status}")
    print("pr-ref-check: " + ", ".join(f"{k} {v}" for k, v in sorted(count.items())) if count else "pr-ref-check: ok")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
