#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Rescue the SPEC sections of a branch started before the one-file-per-section split.

An old branch appended a section (or edited one) in the monolithic
docs/brain-assist/SPEC.md; after the split that file is a short entry point
and the merge conflicts. Recovery, blindly:

  1. git fetch origin && git merge origin/main
     (conflict in docs/brain-assist/SPEC.md: take main's, never the old one:
      git checkout origin/main -- docs/brain-assist/SPEC.md; git add it; commit)
  2. python3 scripts/spec-rescue.py          # add --dry-run to look first
  3. python3 scripts/spec-sections.py && git add docs/brain-assist && git commit

    spec-rescue.py [REF]            REF = the branch tip before the merge
                                    (default: MERGE_HEAD state -> HEAD, a merge
                                    commit -> HEAD^1, else HEAD)
    spec-rescue.py --diff FILE      sections ADDED in a saved patch of the old SPEC.md
                                    (git diff origin/main...branch -- docs/brain-assist/SPEC.md)

It splits the old monolith at the merge-base and at REF with the same parser
as spec-split.py and compares section by section:
  * a section the branch ADDED -> new file, keeping its number if free, else
    the next free number (references added by the branch are rewritten);
  * a section the branch EDITED -> 3-way merged into main's current file
    (`git merge-file`); conflict markers are left in the file, CI stays red
    until they are resolved.
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _spec as S  # noqa: E402
from importlib import util as _u  # noqa: E402

_spec_r = _u.spec_from_file_location("spec_renumber", Path(__file__).with_name("spec-renumber.py"))
R = _u.module_from_spec(_spec_r)
_spec_r.loader.exec_module(R)


def show(root, ref, path=S.SPEC_REL):
    r = S.git(root, "show", f"{ref}:{path}")
    return r.stdout if r.returncode == 0 else None


def sections_from_diff(patch: str):
    """Sections made only of added lines in a unified diff of the old SPEC.md."""
    secs, cur = [], None
    fence = False
    for line in patch.splitlines(keepends=True):
        if line.startswith("@@"):
            cur = None
            continue
        if not line.startswith("+") or line.startswith("+++"):
            if line.startswith(" ") or line.startswith("-"):
                cur = None
            continue
        body = line[1:]
        m = S.TOP.match(body.rstrip("\r\n"))
        if m and not fence:
            cur = S.Section(m.group(1), m.group(2), "")
            secs.append(cur)
        if S.is_fence(body):
            fence = not fence
        if cur is not None:
            cur.text += body
    return secs


def detect_ref(root):
    gd = Path(S.git(root, "rev-parse", "--git-dir").stdout.strip())
    gd = gd if gd.is_absolute() else root / gd
    if (gd / "MERGE_HEAD").exists():
        return "HEAD"
    parents = S.git(root, "rev-list", "--parents", "-n1", "HEAD").stdout.split()
    return "HEAD^1" if len(parents) > 2 else "HEAD"


def merge_file(current: str, base: str, theirs: str):
    with tempfile.TemporaryDirectory() as td:
        paths = []
        for name, content in (("cur", current), ("base", base), ("theirs", theirs)):
            p = Path(td) / name
            p.write_bytes(content.encode("utf-8"))
            paths.append(str(p))
        r = subprocess.run(["git", "merge-file", "-p", "-L", "main", "-L", "base", "-L",
                            "branch", *paths], capture_output=True)
        return r.stdout.decode("utf-8"), r.returncode


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ref", nargs="?")
    ap.add_argument("--diff")
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root)

    new_secs, edited = [], []   # edited: (Section tip, Section base)
    mb = ref = None
    if args.diff:
        new_secs = sections_from_diff(Path(args.diff).read_text(encoding="utf-8"))
    else:
        ref = args.ref or detect_ref(root)
        mb = S.git(root, "merge-base", args.base, ref).stdout.strip()
        if not mb:
            sys.exit(f"no merge-base between {args.base} and {ref}")
        old_base, old_tip = show(root, mb), show(root, ref)
        if old_tip is None:
            sys.exit(f"{S.SPEC_REL} not found on {ref}")
        _, tip = S.split_monolith(old_tip)
        if not tip:
            sys.exit(f"{ref} has no numbered sections in {S.SPEC_REL}: nothing to rescue "
                     f"(wrong ref? after the merge use HEAD^1, the branch tip before it)")
        _, base = S.split_monolith(old_base or "")
        if not base and S.git(root, "ls-tree", "--name-only", mb, S.DIR_REL + "/").stdout.strip():
            sys.exit("the merge-base already has the folder layout: nothing to rescue")
        bmap = {s.num: s for s in base}
        for s in tip:
            b = bmap.get(s.num)
            if b is None:
                new_secs.append(s)
            elif b.text != s.text:
                edited.append((s, b))
    if not new_secs and not edited:
        print("nothing to rescue: the branch did not touch SPEC sections")
        return 0

    taken = S.used_numbers(root, args.base)
    renames = {}
    cur_files = dict(S.list_files(root))
    for s in new_secs:
        num = s.num
        if num in taken or num in renames.values():
            num = str(S.next_free(root, args.base, extra=set(renames.values())))
            renames[s.num] = num
        taken.add(num)
        text = S.renumber_headings(s.text, s.num, num) if num != s.num else s.text
        name = f"{S.num_token(num)}-{S.slugify(s.title)}.md"
        print(f"new section §{s.num}" + (f" -> §{num} (taken on main)" if num != s.num else "")
              + f": {name}")
        if not args.dry_run:
            S.spec_dir(root).mkdir(parents=True, exist_ok=True)
            (S.spec_dir(root) / name).write_bytes(S.shift_links(text, +1).encode("utf-8"))
            if num != s.num:
                # references inside the new file itself
                p = S.spec_dir(root) / name
                p.write_text(S.rewrite_refs(p.read_text("utf-8"), s.num, num)[0], "utf-8")
    for s, b in edited:
        p = cur_files.get(s.num)
        if p is None:
            print(f"edited section §{s.num} no longer exists on main: not restored "
                  f"(the branch's version is in git history); handle by hand")
            continue
        merged, rc = merge_file(p.read_text(encoding="utf-8"), S.shift_links(b.text, +1),
                                S.shift_links(s.text, +1))
        print(f"edited section §{s.num}: {p.name} " +
              ("merged" if rc == 0 else f"CONFLICT ({rc}): markers left in the file, resolve them"))
        if not args.dry_run:
            p.write_text(merged, encoding="utf-8")
    # references written by the branch to renumbered sections
    if renames and not args.dry_run and mb:
        for old, new in renames.items():
            for f, lines in S.added_lines(root, mb, ref).items():
                p = root / f
                if not p.is_file() or f == S.SPEC_REL or f.startswith(S.DIR_REL + "/"):
                    continue
                try:
                    body, k = S.rewrite_refs(p.read_text(encoding="utf-8"), old, new, only=lines)
                except UnicodeDecodeError:
                    continue
                if k:
                    p.write_text(body, encoding="utf-8")
                    print(f"  §{old} -> §{new}: {k} reference line(s) in {f}")
    if args.dry_run:
        print("dry run: nothing written")
    else:
        print("done: python3 scripts/spec-sections.py, then git add docs/brain-assist")
    return 0


if __name__ == "__main__":
    sys.exit(main())
