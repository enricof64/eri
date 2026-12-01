#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Check the SPEC folder (docs/brain-assist/spec/) and generate its index.

    python3 scripts/spec-sections.py            # check (CI)
    python3 scripts/spec-sections.py --index    # write spec/INDEX.md (generated, git-ignored)
    python3 scripts/spec-sections.py --find 54  # print the file of §54

Errors (CI fails):
  * DUPLICATE NUMBER: two files, or two numbered headings, with the same
    number (`§10` must name one place); fix: scripts/spec-renumber.py;
  * a file name that is not `NNNN-slug.md`, a first line that is not
    `## N. Title`, a file number that differs from the heading number, a second
    top-level `## `;
  * conflict markers; SPEC.md growing back into a monolith (an old branch
    resolved its conflict by taking the old file: scripts/spec-rescue.py);
  * a relative link that does not resolve.
Gaps in the numbering are fine. Standard library only.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _spec as S  # noqa: E402

ENTRY_MAX_LINES = 200
MARKER = re.compile(r"^(<{7}|>{7})( |$)")
LINK = re.compile(r"\]\(([^)\s]+)\)")


def scan(lines):
    """(line_no, line) of every line outside code fences."""
    fence = False
    for i, line in enumerate(lines, 1):
        if S.is_fence(line):
            fence = not fence
            continue
        if not fence:
            yield i, line


def check(root: Path):
    errors, warnings = [], []
    rel = S.DIR_REL

    def err(f, line, msg):
        errors.append(f"::error file={f},line={line}::{msg}")

    def warn(f, line, msg):
        warnings.append(f"::warning file={f},line={line}::{msg}")

    d = S.spec_dir(root)
    if not d.is_dir():
        err(rel, 1, "docs/brain-assist/spec/ is missing")
        return errors, warnings, 0

    # entry point
    entry = root / S.SPEC_REL
    if entry.exists():
        etext = entry.read_text(encoding="utf-8").splitlines()
        if any(S.TOP.match(l) for _, l in scan(etext)) or len(etext) > ENTRY_MAX_LINES:
            err(S.SPEC_REL, 1, "SPEC.md must stay a short entry point (no numbered sections): "
                "sections live in docs/brain-assist/spec/. A branch started before the split "
                "must not take the old file back: run python3 scripts/spec-rescue.py "
                "(steps in CONTRIBUTING.md)")
    else:
        err(S.SPEC_REL, 1, "SPEC.md (the entry point) is missing")

    files = {}   # number -> [paths]
    allnums = {}  # numbered heading -> [(file, line)]
    for p in sorted(d.iterdir()):
        if p.name == "INDEX.md" or not p.is_file():
            continue
        f = f"{rel}/{p.name}"
        m = S.FNAME.match(p.name)
        if not m:
            err(f, 1, "file name must be NNNN-slug.md (4-digit number, 'b' after it for -bis, "
                "lowercase slug)")
            continue
        fnum = S.token_num(m.group(1) + m.group(2))
        files.setdefault(fnum, []).append(p)
        lines = p.read_text(encoding="utf-8").splitlines()

        first = next(((i, l) for i, l in enumerate(lines, 1) if l.strip()), None)
        top = S.TOP.match(first[1]) if first else None
        if not top:
            err(f, first[0] if first else 1,
                "the first line must be the heading `## N. Title (date, branch ...)`")
        elif top.group(1) != fnum:
            err(f, first[0], f"file number §{fnum} differs from the heading number "
                f"§{top.group(1)}: rename the file or the heading (scripts/spec-renumber.py)")
        for i, l in scan(lines):
            if l.startswith("## ") and (not first or i != first[0]):
                err(f, i, "a section file has exactly one top-level `## ` heading, its first line")
            if MARKER.match(l):
                err(f, i, "conflict marker left in the file")
            mm = S.NUMBERED.match(l)
            if mm:
                allnums.setdefault(mm.group(2), []).append((f, i))
                lead = re.match(r"\d+(?:-bis)?", mm.group(2)).group(0)
                if lead != fnum:
                    warn(f, i, f"heading «{mm.group(2)}» sits in the file of §{fnum}")
        # relative links
        fence = False
        for i, l in enumerate(lines, 1):
            if S.is_fence(l):
                fence = not fence
                continue
            if fence:
                continue
            plain = re.sub(r"`[^`]*`", "", l)
            for target in LINK.findall(plain):
                if re.match(r"([a-z][a-z0-9+.-]*:|#|/|<|\{)", target):
                    continue
                path = target.split("#", 1)[0].split("?", 1)[0]
                if path and not (p.parent / path).resolve().exists():
                    err(f, i, f"broken relative link: {target}")

    for n, ps in sorted(files.items(), key=lambda kv: S.key(kv[0])):
        if len(ps) > 1:
            err(f"{rel}/{ps[-1].name}", 1,
                f"DUPLICATE NUMBER §{n}: used by {', '.join(x.name for x in ps)}. The one "
                f"added last renumbers: python3 scripts/spec-renumber.py {n} (if both are already "
                f"on main add --base <commit before the second one merged>)")
    for n, locs in sorted(allnums.items()):
        if len(locs) > 1:
            where = ", ".join(a.split("/")[-1] + ":" + str(b) for a, b in locs)
            f, i = locs[1]
            err(f, i, f"heading number {n} used {len(locs)} times ({where})")
    return errors, warnings, len(files)


def build_index(root: Path) -> str:
    rows = []
    for num, p in S.list_files(root):
        first = p.read_text(encoding="utf-8").split("\n", 1)[0]
        m = S.TOP.match(first)
        title = S.TRAILING_META.sub("", m.group(2)) if m else p.stem
        rows.append(f"- [§{num}]({p.name}) {title}")
    return ("# SPEC index (generated by scripts/spec-sections.py --index; do not commit)\n\n"
            + "\n".join(rows) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=str(S.ROOT))
    ap.add_argument("--index", action="store_true")
    ap.add_argument("--find", metavar="N")
    ap.add_argument("--write", action="store_true", help="obsolete")
    args = ap.parse_args(argv)
    root = Path(args.root)

    if args.write:
        print("--write is obsolete: the index is no longer inside SPEC.md. "
              "Use --index (writes the git-ignored spec/INDEX.md); add sections "
              "with scripts/spec-new.py. Nothing was changed.")
        return 0
    if args.find:
        want = args.find.lstrip("§")
        lead = re.match(r"\d+(?:-bis)?", want)
        hits = [p for n, p in S.list_files(root) if n == want]
        if not hits and lead and "." in want:
            # a sub-section: the file that holds its heading, else its section's file
            for _, p in S.list_files(root):
                if re.search(rf"(?m)^#{{3,6}} {re.escape(want)}[. ]", p.read_text("utf-8")):
                    hits.append(p)
            hits = hits or [p for n, p in S.list_files(root) if n == lead.group(0)]
        for p in hits:
            print(p.relative_to(root))
        return 0 if hits else 1
    if args.index:
        out = S.spec_dir(root) / "INDEX.md"
        out.write_text(build_index(root), encoding="utf-8")
        print(f"index written: {out.relative_to(root)} (generated, git-ignored)")
        return 0

    errors, warnings, n = check(root)
    for line in warnings + errors:
        print(line)
    if errors:
        return 1
    print(f"ok: {n} section files, no duplicate numbers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
