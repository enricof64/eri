#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Convert the monolithic docs/brain-assist/SPEC.md into one file per section.

    python3 scripts/spec-split.py                  # SPEC.md in the working tree (the old monolith)
    python3 scripts/spec-split.py --ref origin/main   # the monolith as it is on a git ref
    python3 scripts/spec-split.py --source old.md     # any file
    python3 scripts/spec-split.py --check             # report + round-trip, write nothing

Deterministic and re-runnable: the folder docs/brain-assist/spec/ is rebuilt
from scratch every time (numbered files only), and SPEC.md is replaced by the
short entry point. It verifies the round trip (the files, in the ORIGINAL
order, give back the original text from the first section on, byte for byte,
after undoing the only transform: one more `../` in relative links) and exits
non-zero when it does not, or when a section number is used twice.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _spec as S  # noqa: E402

ENTRY = """\
# Brain Assist — contract between the apps and the server

This is the **source of truth** for whoever works on the server (`brain-assist/`)
and on the clients (`apps/`, `mem0-dashboard/`): if one side needs to change
the contract, it changes it here, in the same commit, and says so. Where the
product guidelines and this contract diverge, this contract wins.

## How it is organised

The SPEC is **one file per numbered section** in [`spec/`](spec/), named
`NNNN-slug.md` (zero-padded number, `NNNNb-` for a «-bis» section). The `§`
numbers are stable and never reused: `SPEC §180`, `§54.5` or «see §0» all
resolve to the file `spec/0180-*.md` (`spec/0054-*.md`, `spec/0000-*.md`).
Find one with `python3 scripts/spec-sections.py --find 180`. Sub-sections
(`### 54.5`) live inside their section's file. Sections are in no particular
topical order; the folder listing on GitHub, sorted by number, is the table of
contents, and `python3 scripts/spec-sections.py --index` writes a readable one
to `spec/INDEX.md` (generated, git-ignored, never committed).

A superseded decision stays where it is, with a note «Superseded by §X».

## Adding a section

```
python3 scripts/spec-new.py "short-slug"      # next free number, file from a template
$EDITOR docs/brain-assist/spec/NNNN-short-slug.md
python3 scripts/spec-sections.py              # the CI check, locally
```

Never edit this file or any index to add a section: two PRs that each add a
new file never conflict. If two PRs picked the same number, CI reports a
**duplicate number**; the later one renumbers with
`python3 scripts/spec-renumber.py <number>` (it renames the file, fixes the
heading and the references added by your branch).

A branch that was started before the split and appended a section to the old
monolithic file: `python3 scripts/spec-rescue.py` (see CONTRIBUTING.md).
"""


def read_source(args, root):
    if args.source:
        return Path(args.source).read_text(encoding="utf-8"), args.source
    if args.ref:
        r = S.git(root, "show", f"{args.ref}:{S.SPEC_REL}")
        if r.returncode:
            sys.exit(f"cannot read {S.SPEC_REL} on {args.ref}: {r.stderr.strip()}")
        return r.stdout, f"{args.ref}:{S.SPEC_REL}"
    p = root / S.SPEC_REL
    return p.read_text(encoding="utf-8"), str(p)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--source")
    ap.add_argument("--ref")
    ap.add_argument("--check", action="store_true", help="report and verify only")
    ap.add_argument("--no-entry", action="store_true", help="leave SPEC.md alone")
    args = ap.parse_args(argv)
    root = Path(args.root)

    text, origin = read_source(args, root)
    pre, secs = S.split_monolith(text)
    if not secs:
        print(f"nothing to split: {origin} has no numbered `## N.` sections "
              f"(already converted?). Use --ref origin/main to read the monolith "
              f"from git.", file=sys.stderr)
        return 2

    # --- report ---
    errors = []
    by_num = {}
    for s in secs:
        by_num.setdefault(s.num, []).append(s)
    dups = {n: v for n, v in by_num.items() if len(v) > 1}
    for n, v in sorted(dups.items(), key=lambda kv: S.key(kv[0])):
        errors.append(f"§{n} appears {len(v)} times: " + " | ".join(s.title[:40] for s in v))
    inversions = [(a.num, b.num) for a, b in zip(secs, secs[1:]) if S.key(b.num) < S.key(a.num)]
    unnumbered = S.unnumbered_h2(text)
    nums = sorted({S.key(n)[0] for n in by_num})
    gaps = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums)) if nums else []
    print(f"source: {origin}")
    print(f"preamble: {len(pre.splitlines())} lines (replaced by the entry point)")
    print(f"sections: {len(secs)} (§{secs[0].num} .. highest §{nums[-1]}), "
          f"{sum(s.text.count(chr(10)) for s in secs)} lines")
    print(f"out of order (file order): {inversions or 'none'}")
    print(f"gaps in numbering: {gaps or 'none'}")
    print(f"unnumbered `## ` headings (kept inside the previous section): "
          f"{[l for _, l in unnumbered] or 'none'}")
    for e in errors:
        print(f"ERROR: {e}")
    if errors:
        print("duplicate numbers must be fixed in the source before splitting "
              "(give the later one a free number and fix its references)")
        return 1

    # --- build files ---
    files = [(S.filename(s.num, s.title), S.shift_links(s.text, +1)) for s in secs]

    # --- round trip, in the ORIGINAL order ---
    back = "".join(S.shift_links(t, -1) for _, t in files)
    if pre + back != text:
        print("ERROR: round trip failed (concatenated sections differ from the source)")
        return 1
    print("round trip: ok (the sections, in original order, give back the source "
          "byte for byte from the first section on)")

    if args.check:
        print(f"check only: would write {len(files)} files")
        return 0

    d = S.spec_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    for old in d.glob("[0-9]*.md"):
        old.unlink()
    for name, body in files:
        (d / name).write_bytes(body.encode("utf-8"))
    # verify what is really on disk, not only in memory
    on_disk = {n: p for n, p in S.list_files(root)}
    disk_back = "".join(S.shift_links(on_disk[s.num].read_bytes().decode("utf-8"), -1)
                        for s in secs)
    if pre + disk_back != text:
        print("ERROR: round trip of the files on disk failed")
        return 1
    print(f"wrote {len(files)} files in {S.DIR_REL}/")
    if not args.no_entry:
        (root / S.SPEC_REL).write_text(ENTRY, encoding="utf-8")
        print(f"wrote {S.SPEC_REL} (entry point, {len(ENTRY.splitlines())} lines)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
