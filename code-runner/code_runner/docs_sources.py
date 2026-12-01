# SPDX-License-Identifier: AGPL-3.0-only
"""The `Sources:` footer for offline docs (SPEC 781.7), built by the runner from the tool log.

The model does not write it and cannot forget it: every `docs_search` / `docs_open` result the run produced is
parsed here, and the footer is appended to the run's final answer. Opened results first, shown results after.
"""
from __future__ import annotations

import re
from typing import Dict, List

DOCS_TOOLS = ("docs_search", "docs_open", "docs_read", "search_offline_docs", "read_offline_doc")
MAX_LINES = 6
_HIT = re.compile(r"^\s*\d+\.\s+id=(\S+)\s+(.*?)\s+\[copy:[^\]]*\]\s*$")
_OPEN = re.compile(r"docs_open id=(\S+) \[(.*?)\] \[copy:[^\]]*\]\s*$")
_WRAP = re.compile(r"^<external-content[^>]*>")
_URL = re.compile(r"^\s*(https?://\S+)\s*$")


def parse_docs_result(tool: str, text: str) -> List[Dict]:
    """[{id, meta, url, opened}] from one tool result (format of eri-coding-mcp/docs_tools.py)."""
    lines = (text or "").split("\n")
    if lines:
        lines[0] = _WRAP.sub("", lines[0])           # the MCP wraps results in <external-content ...> on the first line
    out: List[Dict] = []
    for i, line in enumerate(lines):
        opened = line.startswith("docs_open ")
        m = (_OPEN if opened else _HIT).match(line)
        if m is None:
            continue
        url = lines[i + 1].strip() if i + 1 < len(lines) and _URL.match(lines[i + 1]) else ""
        out.append({"id": m.group(1), "meta": m.group(2).strip(), "url": url, "opened": opened})
    return out


class DocsLedger:
    def __init__(self) -> None:
        self.items: Dict[str, Dict] = {}

    def add(self, tool: str, text: str) -> None:
        if tool not in DOCS_TOOLS:
            return
        for e in parse_docs_result(tool, text):
            cur = self.items.get(e["id"])
            if cur is None:
                self.items[e["id"]] = e
            elif e["opened"]:
                cur["opened"] = True

    def footer(self) -> str:
        if not self.items:
            return ""
        ordered = [e for e in self.items.values() if e["opened"]] + [e for e in self.items.values() if not e["opened"]]
        rows = [f"- {e['meta']}" + (f" ({e['url']})" if e["url"] else "") for e in ordered[:MAX_LINES]]
        return "Sources:\n" + "\n".join(rows)
