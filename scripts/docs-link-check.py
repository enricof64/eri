#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Fail when a relative Markdown link points to a file that is not tracked.

Checks ``[text](path)`` and ``[text](path#anchor)`` in tracked ``.md`` files (code blocks
ignored); http(s)/mailto/#anchor-only links are skipped. Standard library only.
"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")


def main() -> int:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    files = [p for p in out.split("\0") if p]
    known = set(files)
    dirs = {str(Path(p).parent.as_posix()) for p in files} | {""}
    for p in list(dirs):
        while "/" in p:
            p = p.rsplit("/", 1)[0]
            dirs.add(p)
    bad = []
    for f in files:
        if not f.endswith(".md") or "node_modules" in f or not (ROOT / f).is_file():
            continue
        text = re.sub(r"```.*?```", "", (ROOT / f).read_text(encoding="utf-8", errors="replace"), flags=re.S)
        text = re.sub(r"`[^`\n]*`", "", text)
        for m in LINK.finditer(text):
            target = m.group(1).split("#")[0].split("?")[0]
            if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("/"):
                continue
            norm = Path(f).parent.joinpath(target).as_posix()
            parts = []
            for seg in norm.split("/"):
                if seg == "..":
                    if parts:
                        parts.pop()
                elif seg not in ("", "."):
                    parts.append(seg)
            n = "/".join(parts)
            if n not in known and n not in dirs:
                bad.append(f"{f}: {m.group(1)}")
    if bad:
        print("Broken relative links:")
        print("\n".join("  " + b for b in bad))
        return 1
    print("docs-link-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
