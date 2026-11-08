#!/usr/bin/env python3
"""Section numbers of docs/brain-assist/SPEC.md: check and index.

    python3 scripts/spec-sections.py            # check (CI)
    python3 scripts/spec-sections.py --write    # regenerate the index at the top

The check FAILS on a section number used twice (`## 10.` twice, or `### 10.1`
twice): a reference like «§10» must name one place. It only WARNS when the
index between the markers is stale, because parallel PRs append sections at
the end and should not all collide on the index: whoever merges runs --write.

Sections out of numeric order are fine (they record the merge order of
parallel PRs); the index lists them in numeric order with links.
Standard library only.
"""
import re
import sys
import unicodedata
from pathlib import Path

SPEC = Path(__file__).resolve().parent.parent / "docs" / "brain-assist" / "SPEC.md"
BEGIN = "<!-- spec-index:begin (scripts/spec-sections.py --write) -->"
END = "<!-- spec-index:end -->"
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
NUMBERED = re.compile(r"^(#{2,5}) (\d+(?:-bis)?(?:\.[0-9A-Za-z-]+)*)\.? ")


def slug(text: str) -> str:
    """GitHub's heading id (github-slugger): lowercase, drop punctuation and
    symbols except '-' and '_', spaces become '-'."""
    text = re.sub(r"`([^`]*)`", r"\1", text).lower()
    keep = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch in "-_" or cat[0] in "LNM":
            keep.append(ch)
        elif ch == " ":
            keep.append("-")
    return "".join(keep)


def scan(lines):
    """Yield (line_no, level, text, anchor) for every heading outside code fences."""
    seen = {}
    fence = False
    for i, line in enumerate(lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        m = HEADING.match(line)
        if not m:
            continue
        base = slug(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        yield i, len(m.group(1)), m.group(2), base if n == 0 else f"{base}-{n}"


def sort_key(num: str):
    parts = []
    for p in re.split(r"[.]", num):
        m = re.match(r"(\d+)(.*)", p)
        parts.append((int(m.group(1)), m.group(2)) if m else (10**9, p))
    return parts


def build_index(lines) -> str:
    rows = []
    for _, level, text, anchor in scan(lines):
        if level != 2:
            continue
        m = re.match(r"(\d+(?:-bis)?)\. (.*)", text)
        if m:
            title = m.group(2)
            title = re.sub(r"\s*\((?:20\d\d-\d\d-\d\d|branch|ramo)[^)]*\)\s*$", "", title)
            rows.append((sort_key(m.group(1)), f"[§{m.group(1)}](#{anchor}) {title}"))
    rows.sort(key=lambda r: r[0])
    body = "\n".join(f"- {r[1]}" for r in rows)
    return (f"{BEGIN}\n<details>\n<summary>Indice delle sezioni in ordine numerico "
            f"(nel file stanno in ordine di merge)</summary>\n\n{body}\n\n</details>\n{END}")


def main() -> int:
    text = SPEC.read_text(encoding="utf-8")
    lines = text.split("\n")

    nums = {}
    for no, _, _, _ in scan(lines):
        m = NUMBERED.match(lines[no - 1])
        if m:
            nums.setdefault(m.group(2), []).append(no)
    dups = {k: v for k, v in nums.items() if len(v) > 1}

    index = build_index(lines)
    if "--write" in sys.argv:
        if BEGIN in text:
            start, rest = text.split(BEGIN, 1)
            text = start + index + rest.split(END, 1)[1]
        else:
            text = text.replace("\n---\n", "\n" + index + "\n\n---\n", 1)
        SPEC.write_text(text, encoding="utf-8")
        print("index written")

    if dups:
        for k, v in sorted(dups.items(), key=lambda kv: sort_key(kv[0])):
            print(f"::error file=docs/brain-assist/SPEC.md,line={v[1]}::§{k} used "
                  f"{len(v)} times (lines {', '.join(map(str, v))}): give the newer one "
                  f"the next free number or a -bis suffix, and update its references")
        return 1
    if "--write" not in sys.argv and index not in text:
        print("::warning file=docs/brain-assist/SPEC.md::the section index is stale: "
              "run python3 scripts/spec-sections.py --write")
    print(f"ok: {len(nums)} numbered headings, no duplicates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
