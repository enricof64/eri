#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Renumber a SPEC section (typically after CI reported a DUPLICATE NUMBER).

    python3 scripts/spec-renumber.py 180            # to the next free number
    python3 scripts/spec-renumber.py 180 --to 183
    python3 scripts/spec-renumber.py 180 --dry-run

What it does, all inside YOUR branch:
  * `git mv` of the section file to the new number;
  * the heading `## 180.` and the sub-headings `### 180.M` of that file;
  * the references «§180», «§180.3», «SPEC 180» in that file and in the
    lines YOUR branch added anywhere else (computed against the merge-base
    with origin/main): lines you did not write keep naming the other §180.
When two files carry the number it renumbers the one your branch added.
Both already on main (a duplicate that merged green)? Use
`--base <commit before the second PR merged>`: the later file is then «not on
the base» and its lines are the ones rewritten.
Review `git diff` afterwards: a «§180.3» that pointed to an external document
would have been rewritten too.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _spec as S  # noqa: E402


def renumber(root, old, new, base="origin/main", ref=None, mb=None, dry=False, say=print):
    """Core, also used by spec-rescue. `ref`: the branch tip whose added lines
    are rewritten (None = the working tree)."""
    old_files = [p for n, p in S.list_files(root) if n == old]
    if not old_files:
        raise SystemExit(f"no section file for §{old}")
    if len(old_files) > 1:
        on_base = {Path(x).name for x in S.git(
            root, "ls-tree", "--name-only", base, S.DIR_REL + "/").stdout.splitlines()}
        mine = [p for p in old_files if p.name not in on_base]
        if len(mine) != 1:
            raise SystemExit(f"§{old} is used by {[p.name for p in old_files]}; cannot tell "
                             f"which one is yours: it is the one that is not on --base "
                             f"(default origin/main). If both are already on main, pass "
                             f"--base <commit before the second one merged>")
        old_files = mine
    src = old_files[0]
    m = S.FNAME.match(src.name)
    dst = src.with_name(f"{S.num_token(new)}-{m.group(3)}.md")
    if dst.exists():
        raise SystemExit(f"{dst.name} already exists")
    say(f"§{old} -> §{new}: {src.name} -> {dst.name}")
    if dry:
        return dst
    text = src.read_text(encoding="utf-8")
    text = S.renumber_headings(text, old, new)
    text, n = S.rewrite_refs(text, old, new)
    if S.git(root, "mv", str(src), str(dst)).returncode:
        src.rename(dst)
    dst.write_text(text, encoding="utf-8")
    say(f"  heading and {n} reference line(s) in the section itself")

    if mb is None:
        mb = S.git(root, "merge-base", base, "HEAD").stdout.strip()
    if mb:
        for f, lines in S.added_lines(root, mb, ref).items():
            p = root / f
            if p in (src, dst) or not p.is_file() or f == S.SPEC_REL:
                continue
            try:
                body = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            new_body, k = S.rewrite_refs(body, old, new, only=lines)
            if k:
                p.write_text(new_body, encoding="utf-8")
                say(f"  {k} reference line(s) in {f}")
    return dst


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("old", help="the number to change, e.g. 180 or 10-bis")
    ap.add_argument("--to", help="new number (default: next free)")
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root)
    old = args.old.lstrip("§")
    if not re.fullmatch(r"\d+(-bis)?", old):
        sys.exit("the number must look like 180 or 10-bis")
    new = args.to or str(S.next_free(root, args.base))
    if new in S.used_numbers(root, args.base):
        sys.exit(f"§{new} is already taken")
    renumber(root, old, new, base=args.base, dry=args.dry_run)
    print("done: review `git diff`, then run python3 scripts/spec-sections.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
