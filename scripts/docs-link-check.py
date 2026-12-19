#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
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


def slug(heading: str) -> str:
    """GitHub's heading anchor: lower case, markup and punctuation dropped, spaces to hyphens."""
    h = re.sub(r"<[^>]+>", "", heading)
    h = re.sub(r"[*`]", "", h)
    h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h)
    h = re.sub(r"[^\w\- ]", "", h.strip().lower(), flags=re.U)
    return h.replace(" ", "-")


_ANCHORS: dict[str, set[str]] = {}


def anchors_of(path: str) -> set[str]:
    if path not in _ANCHORS:
        text = re.sub(r"```.*?```", "", (ROOT / path).read_text(encoding="utf-8", errors="replace"), flags=re.S)
        seen: dict[str, int] = {}
        out: set[str] = set()
        for m in re.finditer(r"^#{1,6}\s+(.+?)\s*#*\s*$", text, flags=re.M):
            s = slug(m.group(1))
            n = seen.get(s, 0)
            seen[s] = n + 1
            out.add(s if n == 0 else f"{s}-{n}")
        out |= set(re.findall(r'<a\s+(?:name|id)="([^"]+)"', text))
        _ANCHORS[path] = out
    return _ANCHORS[path]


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
            if not target and m.group(1).startswith("#"):
                frag = m.group(1)[1:]
                if frag and frag.lower() not in anchors_of(f):
                    bad.append(f"{f}: {m.group(1)} (no such heading)")
                continue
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
            elif "#" in m.group(1) and n in known and n.endswith(".md"):
                frag = m.group(1).split("#", 1)[1].split("?")[0]
                if frag and not frag.lower().startswith(("l", "diff")) and frag.lower() not in anchors_of(n):
                    bad.append(f"{f}: {m.group(1)} (no such heading)")
    if bad:
        print("Broken relative links:")
        print("\n".join("  " + b for b in bad))
        return 1
    print("docs-link-check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
