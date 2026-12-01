#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Build the word lists of privacy-guard's noise filter (docs/dev/privacy-guard.md).

build_fingerprints.py leaves out of the blocklist the source values made only
of common words ("Apple Inc", a holiday, a shop chain): they would block
ordinary text, not personal data. This script makes the two lists it reads:

  stopwords     function words (it/en/fr…) from a stopwords-iso style JSON
                ({"it": [...], "en": [...]}) and/or plain word files
  common words  words found in at least MIN distinct files of PUBLIC texts:
                a code repository (tracked files only), package docs, public
                law texts… Minified, vendored and binary files are skipped.

    common_words.py --stopwords-json stopwords-iso.json --lang it,en,fr \\
        --git-corpus /path/to/repo:5 --corpus /usr/share/doc:10 \\
        --out-stopwords stopwords.txt --out-common common-words.txt

Only public texts belong in a corpus: a word that is common there can no
longer protect anything. The generator never treats as common a word that is a
one-word value of the owner's manual list. Standard library only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from typing import Iterable, Iterator, List, Set, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import privacy_guard as pg  # noqa: E402

TEXT_EXT = (".md", ".txt", ".rst", ".html", ".htm", ".json", ".py", ".kt", ".ts", ".js", ".yml", ".yaml",
            ".toml", ".cfg", ".ini", ".sh", ".css", ".xml", ".po")
SKIP = re.compile(r"(\.min\.(js|css)$|\.map$|\.lock$|(^|/)(vendor|node_modules/\.cache|dist)/|tiny|bundle)")
MAX_BYTES = 2 << 20


def _text(path: str) -> str:
    try:
        with open(path, "rb") as f:
            blob = f.read(MAX_BYTES)
    except OSError:
        return ""
    if b"\0" in blob[:8192]:
        return ""
    t = blob.decode("utf-8", "replace")
    return re.sub(r"<[^>]+>", " ", t) if path.endswith((".html", ".htm", ".xml")) else t


def dir_files(root: str, ext: Tuple[str, ...] = TEXT_EXT) -> Iterator[str]:
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for f in fn:
            p = os.path.join(dp, f)
            if f.lower().endswith(ext) and not SKIP.search(os.path.relpath(p, root)):
                yield p


def git_files(repo: str) -> Iterator[str]:
    out = subprocess.run(["git", "-C", repo, "ls-files", "-z"], capture_output=True, text=True, check=True).stdout
    for rel in out.split("\0"):
        if rel and rel.lower().endswith(TEXT_EXT) and not SKIP.search(rel):
            yield os.path.join(repo, rel)


def frequent(files: Iterable[str], min_files: int) -> Set[str]:
    """Words present in at least `min_files` distinct files."""
    c: Counter = Counter()
    for p in files:
        c.update(set(pg.words(_text(p))))
    return {w for w, n in c.items() if n >= min_files and len(w) >= 2 and not w.isdigit()}


def spec(s: str) -> Tuple[str, int]:
    path, _, n = s.rpartition(":")
    if not path or not n.isdigit() or int(n) < 1:
        raise argparse.ArgumentTypeError(f"expected PATH:MIN_FILES, got {s!r}")
    return path, int(n)


def write(path: str, words: Set[str], what: str) -> None:
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"# privacy-guard {what}: {len(words)} words (common_words.py)\n")
        f.writelines(w + "\n" for w in sorted(words))
    os.replace(path + ".tmp", path)


def main(argv: List[str] = None) -> int:
    ap = argparse.ArgumentParser(description="Build the noise-filter word lists of privacy-guard.")
    ap.add_argument("--stopwords-json", help="stopwords-iso style JSON: {lang: [words]}")
    ap.add_argument("--lang", default="it,en,fr", help="languages taken from --stopwords-json")
    ap.add_argument("--stopwords-file", action="append", default=[], help="plain word file (repeatable)")
    ap.add_argument("--corpus", action="append", default=[], type=spec, metavar="DIR:MIN",
                    help="text files under DIR; a word counts if it is in MIN files (repeatable)")
    ap.add_argument("--git-corpus", action="append", default=[], type=spec, metavar="REPO:MIN",
                    help="the tracked files of a git repository (repeatable)")
    ap.add_argument("--ext", default=",".join(TEXT_EXT),
                    help="file extensions read under a --corpus DIR (default: %(default)s)")
    ap.add_argument("--out-stopwords", required=True)
    ap.add_argument("--out-common", required=True)
    a = ap.parse_args(argv)
    stop: Set[str] = set()
    if a.stopwords_json:
        with open(a.stopwords_json, encoding="utf-8") as f:
            data = json.load(f)
        for lang in a.lang.split(","):
            for w in data.get(lang.strip(), []):
                stop.update(pg.words(w))
    for p in a.stopwords_file:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                stop.update(pg.words(ln.split("#", 1)[0]))
    common: Set[str] = set()
    for root, n in a.corpus:
        got = frequent(dir_files(root, tuple(e.strip().lower() for e in a.ext.split(",") if e.strip())), n)
        print(f"common_words: {root}: {len(got)} words in {n}+ files", file=sys.stderr)
        common |= got
    for repo, n in a.git_corpus:
        got = frequent(git_files(repo), n)
        print(f"common_words: {repo} (git): {len(got)} words in {n}+ files", file=sys.stderr)
        common |= got
    write(a.out_stopwords, stop, "stopwords")
    write(a.out_common, common - stop, "common words")
    print(f"common_words: {len(stop)} stopwords, {len(common - stop)} common words", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
