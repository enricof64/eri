# SPDX-License-Identifier: AGPL-3.0-only
"""Numbered sources of a turn and the `[n]` citations of the answer (SPEC §37.1).

The turn keeps a list of the sources its tools ACTUALLY returned (web search
results, pages read, Brain documents). A tool shows each one to the model with
its number (`[3] Title — https://…`) and the model cites `[3]` in the answer.
`finalize` then keeps only the numbers that exist, renumbers them 1…k in order
of first use and returns the list the clients show under the answer («Fonti»).

A URL in the list is always one a tool returned: the model can only point at a
number, never add a source of its own.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

MAX_SOURCES = 20          # per turn and per answer
FALLBACK = 5              # listed when the answer cites nothing
TITLE_CHARS = 160

PROMPT_RULE = (
    "Sources: web_search, read_url and ask_brain number their sources [n]. When you use "
    "information from one, cite [n] right after the sentence (several: [1][2]). Use only the "
    "numbers shown in the tool results, write no URL the tools did not return and add no "
    "source list at the end: the app shows it.")

TOOL_HINT = "(Cite these sources in the answer by their number, e.g. [1].)"


def clients() -> List[str]:
    raw = os.getenv("CITE_CLIENTS", "chat")
    return [c.strip().lower() for c in raw.split(",") if c.strip()]


def enabled_for(channel: str) -> bool:
    return (channel or "").lower() in clients()


def clean_url(url: str) -> Optional[str]:
    """http(s) only, no credentials, no fragment; None when unusable."""
    try:
        u = urlsplit(str(url or "").strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password:
        return None
    if len(url) > 2048:
        return None
    return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))


def domain_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _title(s: Any) -> str:
    t = " ".join(str(s or "").split())
    return t if len(t) <= TITLE_CHARS else t[:TITLE_CHARS - 1] + "…"


QUOTE_CHARS = 300


def _int(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n < 10_000_000 else None


def _position(chunk: Any, page: Any, quote: Any, page_end: Any = None) -> Dict[str, Any]:
    """The checked `chunk`, `page` (≥ 1), `page_end` (≥ page, SPEC §156: the
    chunk spans more than one PDF page) and `quote` (one line) of a source."""
    out: Dict[str, Any] = {}
    c = _int(chunk)
    if c is not None:
        out["chunk"] = c
    pg = _int(page)
    if pg:
        out["page"] = pg
        pe = _int(page_end)
        if pe and pe > pg:
            out["page_end"] = pe
    q = " ".join(str(quote or "").split())
    if q:
        out["quote"] = q[:QUOTE_CHARS]
    return out


@dataclass
class TurnSources:
    """The sources of one turn, numbered from 1 in order of arrival."""
    items: List[Dict[str, Any]] = field(default_factory=list)

    def _key(self, s: Dict[str, Any]) -> str:
        if s["kind"] == "web":
            return "w:" + s["url"].rstrip("/").lower()
        return "b:" + str(s.get("user_id") or "") + ":" + s["doc_id"]

    def _add(self, s: Dict[str, Any], read: bool) -> Optional[int]:
        k = self._key(s)
        for i, x in enumerate(self.items, 1):
            if self._key(x) == k:
                if read:
                    x["read"] = True
                if s.get("title") and (not x.get("title") or x["title"] == x.get("url")):
                    x["title"] = s["title"]
                return i
        if len(self.items) >= MAX_SOURCES * 2:
            return None
        s["read"] = read
        self.items.append(s)
        return len(self.items)

    def add_web(self, url: str, title: str = "", read: bool = False) -> Optional[int]:
        u = clean_url(url)
        if u is None:
            return None
        return self._add({"kind": "web", "url": u, "domain": domain_of(u),
                          "title": _title(title) or domain_of(u)}, read)

    def add_brain(self, doc_id: str, title: str = "", source: str = "",
                  user_id: str = "", link: Optional[str] = None,
                  chunk: Any = None, page: Any = None, quote: Any = None,
                  page_end: Any = None) -> Optional[int]:
        """`chunk` / `page` / `quote` (SPEC §153.3): where in the document the
        answer read — the chunk index of the hit (as `GET /v1/document`
        numbers its chunks), a page when known, the words to highlight. The
        first one seen for a document is kept (the most relevant hit)."""
        did = str(doc_id or "").strip()
        if not did:
            return None
        s: Dict[str, Any] = {"kind": "brain", "doc_id": did[:500],
                             "title": _title(title) or did.rsplit("/", 1)[-1][:TITLE_CHARS],
                             "source": str(source or "")[:40], "user_id": str(user_id or "")[:80]}
        lk = clean_url(link or "")
        if lk:
            s["link"] = lk
        pos = _position(chunk, page, quote, page_end)
        s.update(pos)
        n = self._add(s, True)
        if n is not None:
            x = self.items[n - 1]
            for k, v in pos.items():
                x.setdefault(k, v)
        return n

    def get(self, n: int) -> Optional[Dict[str, Any]]:
        return self.items[n - 1] if 1 <= n <= len(self.items) else None


# ── the answer ──────────────────────────────────────────────────────────────

# fenced blocks and inline code are left alone
_CODE = re.compile(r"```.*?(?:```|$)|`[^`\n]*`", re.S)
# [1]  [1, 2]  [1][2]  [1](https://…) — one group of adjacent markers
_ONE = r"\[\s*\d{1,3}(?:\s*[,;]\s*\d{1,3})*\s*\](?:\(\s*[^)\s]*\s*\))?"
_GROUP = re.compile(r"( ?)((?:" + _ONE + r")+)(?!\()")
_NUM = re.compile(r"\d{1,3}")
_LINKED = re.compile(r"\]\(\s*[^)\s]*\s*\)")


def _segments(text: str) -> List[Tuple[bool, str]]:
    """(is_code, piece) in order."""
    out, pos = [], 0
    for m in _CODE.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos:m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def finalize(text: str, ts: Optional[TurnSources],
             keep_numbers: bool = False) -> Tuple[str, List[Dict[str, Any]]]:
    """`(text, sources)`: markers renumbered 1…k in order of first use, unknown
    ones removed; `sources` = the cited ones with their `n` (or, when nothing
    is cited, the main sources used, without markers).

    `keep_numbers` (a Deep Search report, §37.1): the numbers stay those of the
    evidence and every source is listed."""
    if ts is None or not ts.items:
        return text, []
    remap: Dict[int, int] = {i: i for i in range(1, len(ts.items) + 1)} if keep_numbers else {}

    def group(m: "re.Match[str]") -> str:
        lead, body = m.group(1), m.group(2)
        nums: List[int] = []
        for piece in re.finditer(_ONE, body):
            # `[3](https://…)`: the link is dropped, the number decides
            for x in _NUM.findall(_LINKED.sub("]", piece.group(0))):
                n = int(x)
                if ts.get(n) is not None and n not in nums:
                    nums.append(n)
        if not nums:
            return ""
        out = []
        for n in nums:
            if n not in remap:
                if len(remap) >= MAX_SOURCES:
                    continue
                remap[n] = len(remap) + 1
            out.append(f"[{remap[n]}]")
        return (lead + "".join(out)) if out else ""

    parts = [p if code else _GROUP.sub(group, p) for code, p in _segments(text or "")]
    new_text = "".join(parts)
    if keep_numbers:
        return new_text, [dict(s, n=i) for i, s in enumerate(ts.items[:MAX_SOURCES], 1)]
    if remap:
        cited = sorted(remap.items(), key=lambda kv: kv[1])
        return new_text, [dict(ts.get(old), n=new) for old, new in cited]
    used = [s for s in ts.items if s.get("read")] or list(ts.items)
    return new_text, [dict(s, n=i) for i, s in enumerate(used[:FALLBACK], 1)]


def sanitize(sources: Any) -> List[Dict[str, Any]]:
    """Sources from a stored row or a client, re-checked (never raises)."""
    if not isinstance(sources, list):
        return []
    out: List[Dict[str, Any]] = []
    for s in sources[:MAX_SOURCES * 2]:
        if len(out) >= MAX_SOURCES:
            break
        if not isinstance(s, dict) or s.get("kind") not in ("web", "brain"):
            continue
        try:
            n = int(s.get("n"))
        except (TypeError, ValueError):
            continue
        d: Dict[str, Any] = {"n": n, "kind": s["kind"], "title": _title(s.get("title"))}
        if s["kind"] == "web":
            u = clean_url(s.get("url") or "")
            if u is None:
                continue
            d.update(url=u, domain=domain_of(u))
        else:
            did = str(s.get("doc_id") or "").strip()[:500]
            if not did:
                continue
            d.update(doc_id=did, source=str(s.get("source") or "")[:40],
                     user_id=str(s.get("user_id") or "")[:80])
            lk = clean_url(s.get("link") or "")
            if lk:
                d["link"] = lk
            d.update(_position(s.get("chunk"), s.get("page"), s.get("quote"), s.get("page_end")))
        if isinstance(s.get("read"), bool):
            d["read"] = s["read"]
        out.append(d)
    return out
