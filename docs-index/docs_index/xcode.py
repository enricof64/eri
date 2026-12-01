# SPDX-License-Identifier: AGPL-3.0-only
"""Xcode documentation -> a LOCAL-ONLY shard (SPEC 781.6).

Apple's SwiftUI / UIKit / AppKit reference is proprietary and not redistributable. It may be indexed only on the machine that
has Xcode, in a shard that never leaves it: the manifest says `local_only`, the licence of every unit is
`proprietary (Apple, local only)` (so `copy: no`: the model may explain an API, never paste Apple's text), and the server side
(`pack_listing` / `servable`) never lists or serves such a shard.

Input: a folder with DocC render JSON, the format Xcode's documentation is stored in (`<archive>/data/documentation/<module>/
<symbol>.json`; a `.doccarchive`, or a cache folder holding some). Run this on the Mac, pointing `--xcode-dir` at it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator

from .sources import text_to_units

LICENCE = "proprietary (Apple, local only)"
SHARD = "swiftui-xcode"
_MAX_DEPTH = 6


def find_roots(path: str | Path) -> list[Path]:
    """Every `data/documentation` folder at or below `path` (a .doccarchive, or a folder that holds several)."""
    base = Path(path)
    if not base.is_dir():
        return []
    direct = base / "data" / "documentation"
    if direct.is_dir():
        return [direct]
    if base.name == "documentation" and base.parent.name == "data":
        return [base]
    out: list[Path] = []
    stack = [(base, 0)]
    while stack:
        d, depth = stack.pop()
        if depth > _MAX_DEPTH:
            continue
        try:
            subs = sorted(x for x in d.iterdir() if x.is_dir())
        except OSError:
            continue
        for x in subs:
            if x.name == "data" and (x / "documentation").is_dir():
                out.append(x / "documentation")
            else:
                stack.append((x, depth + 1))
    return sorted(out)


def _inline(nodes: list, refs: dict) -> str:
    out: list[str] = []
    for n in nodes or []:
        t = n.get("type")
        if t == "text":
            out.append(n.get("text", ""))
        elif t == "codeVoice":
            out.append(f"`{n.get('code', '')}`")
        elif t in ("emphasis", "strong", "newTerm", "inlineHead"):
            out.append(_inline(n.get("inlineContent", []), refs))
        elif t == "reference":
            r = refs.get(n.get("identifier", ""), {})
            out.append(n.get("overridingTitle") or r.get("title") or n.get("identifier", "").rsplit("/", 1)[-1])
        elif t == "image":
            continue
        else:
            out.append(n.get("text") or n.get("code") or "")
    return "".join(out)


def _blocks(blocks: list, refs: dict, depth: int = 0) -> list[str]:
    out: list[str] = []
    for b in blocks or []:
        t = b.get("type")
        if t == "paragraph":
            out.append(_inline(b.get("inlineContent", []), refs))
        elif t == "heading":
            out.append("#" * min(max(int(b.get("level", 2)), 2), 6) + " " + b.get("text", ""))
        elif t == "codeListing":
            out.append(f"```{b.get('syntax') or ''}\n" + "\n".join(b.get("code", [])) + "\n```")
        elif t in ("unorderedList", "orderedList"):
            for i, item in enumerate(b.get("items", []), 1):
                body = " ".join(x for x in _blocks(item.get("content", []), refs, depth + 1) if x)
                out.append(f"{'-' if t == 'unorderedList' else f'{i}.'} {body}")
        elif t == "aside":
            inner = " ".join(_blocks(b.get("content", []), refs, depth + 1))
            out.append(f"{b.get('name') or b.get('style', 'Note')}: {inner}")
        elif t == "table":
            for row in b.get("rows", []):
                out.append(" | ".join(" ".join(_blocks(c, refs, depth + 1)) for c in row))
        elif b.get("inlineContent"):
            out.append(_inline(b["inlineContent"], refs))
    return out


def render_node_text(node: dict) -> tuple[str, str]:
    """(title, markdown-ish text) of one DocC render node; headings are kept so the chunker can split on them."""
    refs = node.get("references") or {}
    meta = node.get("metadata") or {}
    title = meta.get("title") or ""
    parts: list[str] = []
    if node.get("abstract"):
        parts.append(_inline(node["abstract"], refs))
    for sec in node.get("primaryContentSections") or []:
        kind = sec.get("kind")
        if kind == "declarations":
            for d in sec.get("declarations", []):
                parts.append("```swift\n" + "".join(tok.get("text", "") for tok in d.get("tokens", [])) + "\n```")
        elif kind == "content":
            parts.extend(_blocks(sec.get("content", []), refs))
        elif kind in ("parameters", "properties", "restParameters"):
            items = sec.get("parameters") or sec.get("items") or []
            if items:
                parts.append("## Parameters" if kind == "parameters" else "## Properties")
            for p in items:
                body = " ".join(_blocks(p.get("content", []), refs))
                parts.append(f"- `{p.get('name', '')}`: {body}")
    for ts in node.get("topicSections") or []:
        names = [refs.get(i, {}).get("title") or i.rsplit("/", 1)[-1] for i in ts.get("identifiers", [])]
        if names:
            parts.append(f"## {ts.get('title') or 'Topics'}\n" + ", ".join(names[:60]))
    return title, "\n\n".join(p for p in parts if p and p.strip())


def public_path(node: dict, rel: str) -> str:
    url = (node.get("identifier") or {}).get("url", "")
    m = re.search(r"/documentation/.*$", url)
    return "https://developer.apple.com" + (m.group(0) if m else "/documentation/" + rel.removesuffix(".json"))


def iter_docc(path: str | Path, start: int = 0) -> Iterator[tuple[str, list[dict]]]:
    """One (cursor, units) per JSON file in sorted order; `start` = index of the first file to read."""
    files: list[tuple[Path, Path]] = []
    for root in find_roots(path):
        files += [(root, p) for p in sorted(root.rglob("*.json"))]
    for i, (root, p) in enumerate(files):
        if i < start:
            continue
        rel = str(p.relative_to(root))
        try:
            node = json.loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(node, dict) or "primaryContentSections" not in node and "abstract" not in node:
            continue
        title, text = render_node_text(node)
        if len(text) < 40:
            continue
        module = ((node.get("metadata") or {}).get("modules") or [{}])[0].get("name") or rel.split("/", 1)[0]
        units = list(text_to_units(SHARD, module.lower(), rel.removesuffix(".json"), title or rel, text, licence=LICENCE,
                                   url_path=public_path(node, rel)))
        for u in units:
            u["tags"] = f"{module.lower()} swiftui apple xcode"
        yield str(i + 1), units
