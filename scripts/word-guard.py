#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Guard: the project's former name must not come back into the repository.

    python3 scripts/word-guard.py             # check (CI: checks.yml, scripts/precheck.py)
    python3 scripts/word-guard.py --update    # write the current counts into the baseline
    python3 scripts/word-guard.py --strict    # also fail on the "shrinking" section (final clean-up)
    python3 scripts/word-guard.py --list      # every remaining occurrence, one line each
    python3 scripts/word-guard.py --base origin/main   # also: no [shrinking] file above its count at the base

The word is searched case-insensitively in the content of every tracked text file and
in tracked file names. Allowed with no limit: `docs/history/rename.md` (the one page that
tells what the project used to be called) and `docs/operate/rename-rag-table.md` (the
operator's checklist of the table rename, which must name the table). Everything else is counted per path in
`scripts/word-guard-baseline.txt` (`path:count`, lines that contain the word; a file
name that contains it adds 1):

* a path that is not in the baseline, or that has MORE lines than its entry, fails:
  the word cannot spread;
* a path with FEWER lines than its entry passes with a notice: run `--update` to lower
  the ceiling (the baseline only shrinks; nobody has to touch it in a PR that merely
  removes occurrences, so concurrent PRs do not conflict on it);
* with `--base REF` a file of the `[shrinking]` section also fails if it has more lines
  than at REF: a file taken to 0 by one PR cannot be brought back to its old ceiling by
  another (the base is not fetched in a shallow checkout: the rule is then skipped with a
  notice);
* section `[permanent]` lists the places where the old name is the point: migrations
  already released (their SQL and checksum cannot change), the migration that renames
  the table, and the tests of those. Section `[shrinking]` is what is still to be
  renamed; `--strict` fails while it is not empty.

The script spells the word in two halves so that it does not trip itself.
Standard library plus `git`.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "scripts" / "word-guard-baseline.txt"
WORD = "jar" + "vis"
ALLOWED = frozenset({"docs/history/rename.md", "docs/operate/rename-rag-table.md"})
SECTIONS = ("permanent", "shrinking")


def git(*args: str) -> str:
    p = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if p.returncode not in (0, 1):
        sys.exit(f"word-guard: git {' '.join(args)}: {p.stderr.strip()}")
    return p.stdout


def current() -> dict[str, int]:
    counts: dict[str, int] = {}
    for line in git("grep", "-Iic", "-e", WORD, "--", ".").splitlines():
        path, _, n = line.rpartition(":")
        if path and n.isdigit() and path not in ALLOWED:
            counts[path] = int(n)
    for path in git("ls-files").splitlines():
        if WORD in path.lower() and path not in ALLOWED:
            counts[path] = counts.get(path, 0) + 1
    return counts


def at_base(ref: str) -> dict[str, int] | None:
    """Counts as of `ref`, or None when the ref is not available (shallow clone)."""
    if subprocess.run(["git", "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], cwd=ROOT,
                      capture_output=True).returncode != 0:
        return None
    counts: dict[str, int] = {}
    for line in git("grep", "-Iic", "-e", WORD, ref, "--", ".").splitlines():
        path, _, n = line.rpartition(":")
        path = path.removeprefix(ref + ":")
        if path and n.isdigit():
            counts[path] = int(n)
    for path in git("ls-tree", "-r", "--name-only", ref).splitlines():
        if WORD in path.lower():
            counts[path] = counts.get(path, 0) + 1
    # A file that was only MOVED since `ref` (a folder rename, SPEC 947) keeps its count under its
    # new path: otherwise a [shrinking] entry would look as if it had grown from 0.
    for row in git("diff", "-M", "--name-status", "--diff-filter=R", ref, "--").splitlines():
        _, _, rest = row.partition("\t")
        old, _, new = rest.partition("\t")
        if old in counts and new:
            counts[new] = counts.pop(old)
    return counts


def read_baseline() -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {s: {} for s in SECTIONS}
    section = "shrinking"
    if not BASELINE.is_file():
        return out
    for n, raw in enumerate(BASELINE.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"\[(\w+)\]", line)
        if m:
            if m.group(1) not in SECTIONS:
                sys.exit(f"word-guard: {BASELINE.name}:{n}: unknown section {line}")
            section = m.group(1)
            continue
        path, sep, num = line.rpartition(":")
        if not sep or not num.isdigit():
            sys.exit(f"word-guard: {BASELINE.name}:{n}: expected path:count")
        out[section][path] = int(num)
    return out


def ceilings(base: dict[str, dict[str, int]]) -> dict[str, int]:
    return {**base["shrinking"], **base["permanent"]}


def write_baseline(base: dict[str, dict[str, int]], now: dict[str, int]) -> None:
    old = BASELINE.read_text(encoding="utf-8").splitlines() if BASELINE.is_file() else []
    lines = []
    for raw in old:                      # keep the explanatory comment block at the top
        if raw.startswith("["):
            break
        lines.append(raw)
    for section in SECTIONS:
        lines.append(f"[{section}]")
        for path in sorted(p for p in base[section] if p in now):
            lines.append(f"{path}:{min(now[path], base[section][path])}")
        lines.append("")
    BASELINE.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--update", action="store_true", help="lower the baseline to the current counts")
    ap.add_argument("--strict", action="store_true", help="fail while the [shrinking] section has entries")
    ap.add_argument("--base", metavar="REF", help="also compare the [shrinking] files with their count at REF")
    ap.add_argument("--list", action="store_true", help="print every occurrence")
    a = ap.parse_args()

    now = current()
    if a.list:
        for line in git("grep", "-Iin", "-e", WORD, "--", ".").splitlines():
            if line.split(":", 1)[0] not in ALLOWED:
                print(line[:200])
        return 0

    base = read_baseline()
    ceil = ceilings(base)
    bad = [(p, n, ceil.get(p, 0)) for p, n in sorted(now.items()) if n > ceil.get(p, 0)]
    if a.update:
        if bad:
            print("word-guard: refusing to raise a ceiling:", file=sys.stderr)
            for p, n, c in bad:
                print(f"  {p}: {n} > {c}", file=sys.stderr)
            return 1
        write_baseline(base, now)
        print(f"word-guard: baseline written ({sum(now.values())} lines in {len(now)} files)")
        return 0

    if a.base and not bad:
        then = at_base(a.base)
        if then is None:
            print(f"word-guard: {a.base} is not available here, base comparison skipped")
        else:
            bad = [(p, now.get(p, 0), then.get(p, 0)) for p in sorted(base["shrinking"])
                   if now.get(p, 0) > then.get(p, 0)]
    slack = [(p, c, now.get(p, 0)) for p, c in sorted(ceil.items()) if now.get(p, 0) < c]
    if bad:
        print("word-guard: the project's former name is back (it must not spread):")
        for p, n, c in bad:
            print(f"  {p}: {n} line(s), allowed {c}")
        print("Use the project's name (ERI) or a neutral word. The pages that may name the old one "
              "are docs/history/rename.md and docs/operate/rename-rag-table.md.")
        return 1
    if a.strict and base["shrinking"]:
        print("word-guard --strict: still to rename:")
        for p, c in sorted(base["shrinking"].items()):
            print(f"  {p}: {now.get(p, 0)}")
        return 1
    if slack:
        print(f"word-guard: ok; {len(slack)} file(s) are below their ceiling, "
              "run `python3 scripts/word-guard.py --update` to lower it")
    else:
        print(f"word-guard: ok ({sum(now.values())} line(s) in {len(now)} file(s), all within the baseline)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
