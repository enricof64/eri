# SPDX-License-Identifier: AGPL-3.0-only
"""Shared helpers for the SPEC tooling (scripts/spec-*.py).

The SPEC lives in `docs/brain-assist/spec/`: ONE file per numbered section,
`NNNN-slug.md` (`NNNNb-slug.md` for a «-bis» section such as §10-bis). The
section number is in the heading and in the file name; the slug is cosmetic.
`docs/brain-assist/SPEC.md` is only a short entry point.

Standard library only.
"""
import re
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_REL = "docs/brain-assist/SPEC.md"
DIR_REL = "docs/brain-assist/spec"

NUM = r"\d+(?:-bis)?"
TOP = re.compile(rf"^## ({NUM})\. (.*?)\s*$")
# any numbered heading (levels 2-6), used for the duplicate check
NUMBERED = re.compile(r"^(#{2,6}) (\d+(?:-bis)?(?:\.[0-9A-Za-z-]+)*)\.? ")
FNAME = re.compile(r"^(\d{4})(b?)-([a-z0-9][a-z0-9-]*)\.md$")
TRAILING_META = re.compile(r"\s*\((?:20\d\d-\d\d-\d\d|branch|ramo)[^)]*\)\s*$")
INDEX_BEGIN = "<!-- spec-index:begin"


def is_fence(line: str) -> bool:
    return line.lstrip().startswith(("```", "~~~"))


def key(num: str):
    """Sort key of a section number: '10' < '10-bis' < '11'."""
    m = re.fullmatch(r"(\d+)(-bis)?", num)
    return (int(m.group(1)), 1 if m.group(2) else 0)


def num_token(num: str) -> str:
    n, bis = key(num)
    return f"{n:04d}{'b' if bis else ''}"


def token_num(tok: str) -> str:
    return str(int(tok[:4])) + ("-bis" if tok.endswith("b") else "")


def slugify(title: str, limit: int = 60) -> str:
    title = TRAILING_META.sub("", title)
    title = re.sub(r"`", "", title)
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    t = re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")
    if len(t) > limit:
        t = t[:limit].rsplit("-", 1)[0] if "-" in t[:limit] else t[:limit]
    return t.strip("-") or "section"


def filename(num: str, title: str) -> str:
    return f"{num_token(num)}-{slugify(title)}.md"


# ---- monolith / section parsing -------------------------------------------

class Section:
    def __init__(self, num, title, text):
        self.num, self.title, self.text = num, title, text


def split_monolith(text: str):
    """(preamble, [Section]) in file order. A section runs from its numbered
    `## N.` heading (outside code fences) to the line before the next one, so
    trailing `---` and blank lines belong to it. Unnumbered `## ` headings are
    not boundaries (reported by the caller via `unnumbered_h2`)."""
    lines = text.splitlines(keepends=True)
    fence = False
    starts = []
    for i, line in enumerate(lines):
        if is_fence(line):
            fence = not fence
            continue
        if fence:
            continue
        m = TOP.match(line.rstrip("\r\n"))
        if m:
            starts.append((i, m.group(1), m.group(2)))
    if not starts:
        return text, []
    pre = "".join(lines[: starts[0][0]])
    secs = []
    for n, (i, num, title) in enumerate(starts):
        j = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        secs.append(Section(num, title, "".join(lines[i:j])))
    return pre, secs


def unnumbered_h2(text: str):
    fence, out = False, []
    for i, line in enumerate(text.splitlines(), 1):
        if is_fence(line):
            fence = not fence
        elif not fence and line.startswith("## ") and not TOP.match(line):
            out.append((i, line))
    return out


def shift_links(text: str, delta: int) -> str:
    """Section files sit one directory deeper than the old SPEC.md: a relative
    link `](../x)` becomes `](../../x)` (delta=+1) and back (delta=-1). Outside
    code fences only; the two directions are exact inverses."""
    out, fence = [], False
    for line in text.splitlines(keepends=True):
        if is_fence(line):
            fence = not fence
        elif not fence:
            if delta > 0:
                line = line.replace("](../", "](../../")
            else:
                line = line.replace("](../../", "](../")
        out.append(line)
    return "".join(out)


# ---- the folder ------------------------------------------------------------

def spec_dir(root: Path) -> Path:
    return root / DIR_REL


def list_files(root: Path):
    """[(num, Path)] of the section files, sorted numerically."""
    d = spec_dir(root)
    out = []
    if d.is_dir():
        for p in d.iterdir():
            m = FNAME.match(p.name)
            if m:
                out.append((token_num(m.group(1) + m.group(2)), p))
    return sorted(out, key=lambda t: (key(t[0]), t[1].name))


def git(root: Path, *args, check=False):
    r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r


def remote_numbers(root: Path, ref: str = "origin/main"):
    """Section numbers already on `ref` (empty if the ref does not exist)."""
    r = git(root, "ls-tree", "--name-only", ref, DIR_REL + "/")
    nums = set()
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            m = FNAME.match(Path(line).name)
            if m:
                nums.add(token_num(m.group(1) + m.group(2)))
    return nums


def used_numbers(root: Path, ref: str = "origin/main"):
    return {n for n, _ in list_files(root)} | remote_numbers(root, ref)


def next_free(root: Path, ref: str = "origin/main", extra=()) -> int:
    used = used_numbers(root, ref) | set(extra)
    return max((key(n)[0] for n in used), default=-1) + 1


# ---- references ------------------------------------------------------------

def ref_patterns(old: str):
    o = re.escape(old)
    tail = r"(?!\d)" if "-bis" in old else r"(?!\d|-bis)"
    return [re.compile(rf"(§+\s?){o}{tail}"),
            re.compile(rf"(\bSPEC\s+(?:§\s?)?){o}{tail}")]


def rewrite_refs(text: str, old: str, new: str, only=None):
    """Rewrite «§old», «§old.M», «SPEC old» to the new number. `only`: a set of
    exact line texts (without newline); lines not in it are left alone."""
    pats = ref_patterns(old)
    out, n = [], 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if only is None or body in only:
            new_line = body
            for p in pats:
                new_line = p.sub(lambda m: m.group(1) + new, new_line)
            if new_line != body:
                n += 1
                line = new_line + line[len(body):]
        out.append(line)
    return "".join(out), n


def renumber_headings(text: str, old: str, new: str) -> str:
    """`## old.` -> `## new.` and `### old.M` -> `### new.M` (levels 2-6)."""
    o = re.escape(old)
    return re.sub(rf"(?m)^(#{{2,6}} ){o}(?=\.)", lambda m: m.group(1) + new, text)


def added_lines(root: Path, mb: str, ref: str | None = None):
    """{relative file: set of added line texts} between merge-base `mb` and
    `ref` (or the working tree + untracked files when ref is None)."""
    args = ["diff", "-U0", "--no-renames", "--no-color", mb] + ([ref] if ref else [])
    r = git(root, *args)
    res, cur = {}, None
    for line in r.stdout.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
            res.setdefault(cur, set())
        elif line.startswith("+++ "):
            cur = None
        elif cur and line.startswith("+") and not line.startswith("+++"):
            res[cur].add(line[1:])
    if ref is None:
        u = git(root, "ls-files", "--others", "--exclude-standard")
        for f in u.stdout.splitlines():
            try:
                res[f] = set((root / f).read_text(encoding="utf-8").splitlines())
            except (UnicodeDecodeError, OSError):
                pass
    return res
