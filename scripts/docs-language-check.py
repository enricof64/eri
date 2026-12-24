#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""English-first guard for docs and user-facing catalogues (rule of 2026-11-30).

Everything on GitHub is in English: no Italian twins (``*.it.md``) exist any more.
Four checks; the first two and the fourth use a baseline that may only shrink (a ratchet):

1. Markdown: no tracked ``.md`` file may be mostly Italian, outside the allow-list.
2. Catalogues: a value of an English catalogue (``eri-brain-dashboard/locales/en.json``,
   ``i18n/src/en/**/*.json``) that reads as Italian is a user string in the
   wrong language. Same baseline file, entries ``string <file>::<key>``.
3. Any tracked ``*.it.md`` fails outright (not baselinable): translate or delete it.
4. Operator-facing config text (rule of 2026-12-02): comments and ``${VAR:?message}`` blocking
   messages of ``docker-compose*.yml`` / ``compose*.yml``, ``nginx*.conf``, ``build-index.py``,
   ``update-graphs.sh`` and ``docs/identity/verify.sh`` must be English. A file with an Italian
   line is an entry ``config <file>`` in the baseline (it may only shrink). Heuristic and
   deliberately conservative: it catches lines with at least two Italian function words
   (or one plus an Italian accent), not every possible sentence.

Allow-list (never flagged): the data manuals
``integrations/*/server/*/data/manuale`` (content for the assistant, kept in
Italian); the historical Italian SPEC sections 0000-0016 (they carry a banner);
``docs/store/`` and ``docs/release/app-review/metadata/`` (store listings are product localisations).
Standard library only. ``--update`` rewrites the baseline (use it only to
shrink it).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "scripts" / "docs-language-baseline.txt"
THRESHOLD = 0.30          # share of Italian function words among function words
MIN_WORDS = 40            # shorter files are not judged

IT = set("""il lo la i gli le un uno una di del dello della dei degli delle da dal dalla dai dalle
in nel nella nei nelle su sul sulla con per tra fra che chi cui non sono è sei siamo ha hanno
come quando dove anche più ma se si ci ne questo questa questi queste quello quella solo
oppure quindi perché però già ogni tutto tutti fra poi dopo prima senza sopra sotto essere
fare viene vengono può possono deve devono va vanno ancora allora mai sempre qui lì nessun
nessuna alcuni alcune altri altre stesso stessa oggi ora""".split())
EN = set("""the a an of to in on for with and or is are was were be been being it its this that these
those as at by from not no if when where which who what how can may must should will would has have
had do does did than then there here also only more most other any all each both either neither
into out up down over under about after before because so but we you they he she i our your their
one two""".split())
WORD = re.compile(r"[A-Za-zÀ-ÿ']+")


def italian_share(text: str) -> tuple[float, int]:
    """Share of Italian among the function words of ``text`` (and how many were seen)."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)       # code blocks
    text = re.sub(r"`[^`]*`", " ", text)                      # inline code
    text = re.sub(r"\]\([^)]*\)", "]", text)                  # link targets
    it = en = 0
    for w in WORD.findall(text.lower()):
        w = w.strip("'")
        if w in IT and w not in EN:
            it += 1
        elif w in EN and w not in IT:
            en += 1
    tot = it + en
    return (it / tot if tot else 0.0), tot


def tracked(*patterns: str) -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", *patterns], cwd=ROOT, capture_output=True,
                         text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def md_allowed(path: str) -> bool:
    if "/node_modules/" in path or path.startswith("LICENSES/") or path.startswith("docs/store/") or path.startswith("docs/release/app-review/metadata/"):
        return True
    if re.search(r"(^|/)data/manuale/", path):
        return True
    if re.search(r"^docs/brain-assist/spec/00(0\d|1[0-6]|10b)-", path):
        return True
    return False


def twin_files() -> list[str]:
    return [p for p in tracked("*.it.md") if (ROOT / p).is_file()]


def md_offenders() -> set[str]:
    bad = set()
    for p in tracked("*.md"):
        if md_allowed(p) or not (ROOT / p).is_file():
            continue
        try:
            text = (ROOT / p).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        share, seen = italian_share(text)
        if seen >= MIN_WORDS and share > THRESHOLD:
            bad.add(f"md {p}")
    return bad


def flatten(obj, prefix=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from flatten(v, f"{prefix}{k}.")
    elif isinstance(obj, str):
        yield prefix[:-1], obj


def string_offenders() -> set[str]:
    bad = set()
    files = ["eri-brain-dashboard/locales/en.json"] + [p for p in tracked("i18n/src/en/*.json", "i18n/src/en/**/*.json")]
    for p in files:
        f = ROOT / p
        if not f.is_file():
            continue
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for key, val in flatten(data):
            share, seen = italian_share(val)
            if seen >= 3 and share > 0.6:
                bad.add(f"string {p}::{key}")
    return bad


CONFIG_GLOBS = ("docker-compose*.yml", "*/docker-compose*.yml", "compose*.yml", "*/compose*.yml",
                "*/nginx*.conf", "nginx*.conf", "build-index.py", "update-graphs.sh", "docs/identity/verify.sh")
_MSG = re.compile(r"\$\{[A-Za-z0-9_]+:\?([^}]*)\}")
_ACCENT = re.compile(r"[àèìòù]")


def italian_line(text: str, strict: bool = False) -> bool:
    """``strict`` (blocking messages, which are short): one Italian word and no English one is enough."""
    text = re.sub(r"`[^`]*`", " ", text)
    words = [w.strip("'") for w in WORD.findall(text.lower())]
    it = sum(1 for w in words if w in IT and w not in EN)
    en = sum(1 for w in words if w in EN and w not in IT)
    return ((it >= 2 and it > en) or (it >= 1 and bool(_ACCENT.search(text)) and it >= en)
            or (strict and it >= 1 and en == 0))


def config_offenders() -> set[str]:
    bad = set()
    for p in tracked(*CONFIG_GLOBS):
        f = ROOT / p
        if not f.is_file():
            continue
        whole = p.endswith(".py")
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for line in lines:
            if any(italian_line(m.group(1), strict=True) for m in _MSG.finditer(line)):
                bad.add(f"config {p}")
                break
            parts = []
            if whole:
                parts.append(line)
            elif "#" in line:
                parts.append(line.split("#", 1)[1])
            if any(italian_line(x) for x in parts):
                bad.add(f"config {p}")
                break
    return bad


def read_baseline() -> set[str]:
    if not BASELINE.exists():
        return set()
    return {l.strip() for l in BASELINE.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")}


HEADER = ("# Known Italian leftovers (ratchet: this list may only shrink).\n"
          "# Fix the file or string, then delete its line. See scripts/docs-language-check.py.\n")


def main(argv: list[str]) -> int:
    found = md_offenders() | string_offenders() | config_offenders()
    if "--update" in argv:
        BASELINE.write_text(HEADER + "\n".join(sorted(found)) + ("\n" if found else ""), encoding="utf-8")
        print(f"baseline written: {len(found)} entries")
        return 0
    twins = twin_files()
    if twins:
        print("Italian twins are not allowed any more (everything on GitHub is English); delete or translate:")
        print("\n".join("  " + p for p in twins))
    base = read_baseline()
    new = sorted(found - base)
    stale = sorted(base - found)
    if new:
        print("Italian text found where English is expected (translate it; only the allow-list in\n"
              "scripts/docs-language-check.py may stay Italian):")
        print("\n".join("  " + n for n in new))
    if stale:
        print("Baseline entries that no longer apply (delete these lines from "
              "scripts/docs-language-baseline.txt):")
        print("\n".join("  " + s for s in stale))
    if new or stale or twins:
        return 1
    print(f"docs-language-check: ok ({len(base)} known leftovers)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
