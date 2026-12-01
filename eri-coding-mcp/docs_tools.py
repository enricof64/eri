# SPDX-License-Identifier: AGPL-3.0-only
"""docs_search / docs_open for the eri-coding MCP (SPEC 781.3): per-turn budget, licence flags, Sources footer.

The model never enforces any of this: the budget, the `copy:` flag and the footer are produced here, from the
index's own fields. Importable without fastmcp (tests load it by path).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import httpx

MAX_SEARCHES, MAX_OPENS, MAX_TOKENS, MAX_SESSION_CALLS = 4, 3, 4000, 60
IDLE_TURN_S = 120.0          # a turn with no explicit id ends after this much silence
EXCERPT_CAP = 550
REFUSED = "docs budget for this turn used; answer from what you have or say what is missing"
NO_INDEX = "no offline docs index on this machine"
COPY_HINT = {"ok": "copy: ok", "ask": "copy: ask (<=6 lines of code, say where it comes from)",
             "no": "copy: no (explain the idea, do not paste code)"}


def est_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


@dataclass
class Turn:
    key: str
    searches: int = 0
    opens: int = 0
    tokens: int = 0
    last: float = 0.0
    sources: list = field(default_factory=list)   # [{"id", "attribution", "opened"}]


class DocsBudget:
    """4 searches, 3 opens, 4000 tokens of docs output per turn; 60 calls per session (loop guard)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.turns: dict[str, Turn] = {}
        self.session_calls: dict[str, int] = {}

    def turn(self, session: str, turn_id: Optional[str]) -> Turn:
        now = self.clock()
        cur = self.turns.get(session)
        if turn_id:
            if cur is None or cur.key != f"id:{turn_id}":
                cur = self.turns[session] = Turn(f"id:{turn_id}")
        elif cur is None or now - cur.last > IDLE_TURN_S:
            cur = self.turns[session] = Turn(f"idle:{now:.0f}")
        cur.last = now
        if len(self.turns) > 500:                           # forget old sessions
            for k in sorted(self.turns, key=lambda k: self.turns[k].last)[:100]:
                self.turns.pop(k, None)
        return cur

    def header(self, t: Turn) -> str:
        left = max(0, MAX_TOKENS - t.tokens)
        return (f"budget: {t.searches}/{MAX_SEARCHES} searches, {t.opens}/{MAX_OPENS} opens, "
                f"~{left / 1000:.1f}k/{MAX_TOKENS // 1000}k tokens left this turn")

    def admit(self, session: str, turn_id: Optional[str], kind: str) -> tuple[Optional[Turn], Optional[str]]:
        """-> (turn, None) if the call may go on, (None, refusal line) otherwise. Charges the call."""
        n = self.session_calls.get(session, 0)
        if n >= MAX_SESSION_CALLS:
            return None, "docs call limit for this session reached; answer from what you have"
        t = self.turn(session, turn_id)
        if t.tokens >= MAX_TOKENS or (kind == "search" and t.searches >= MAX_SEARCHES) or (kind == "open" and t.opens >= MAX_OPENS):
            return None, REFUSED
        self.session_calls[session] = n + 1
        if kind == "search":
            t.searches += 1
        else:
            t.opens += 1
        return t, None


def _meta(r: dict) -> str:
    bits = [r.get("source_label") or r.get("source", ""), r.get("kind", "")]
    if r.get("kind") == "qa":
        bits.append("answer, accepted" if r.get("accepted") else "answer")
        bits.append(f"{int(r.get('score') or 0):+d}")
    if r.get("year"):
        bits.append(str(r["year"]))
    bits.append(r.get("licence") or "unknown licence")
    if r.get("author"):
        bits.append(f"by {r['author']}")
    return ", ".join(b for b in bits if b)


def format_search(query: str, data: dict, budget_hdr: str) -> str:
    res = data.get("results") or []
    mode = data.get("mode", "keyword")
    lines = [f'docs_search "{query[:80]}" -> {len(res)} result{"s" if len(res) != 1 else ""} [mode: {mode}; {budget_hdr}]']
    if not res:
        lines.append(data.get("note") or "no match; try other key terms, a `source`, or say what is missing")
    for i, r in enumerate(res, 1):
        ex = (r.get("excerpt") or "")[:EXCERPT_CAP]
        lines.append(f"{i}. id={r['id']}  {_meta(r)}  [{COPY_HINT.get(r.get('copy'), COPY_HINT['no'])}]")
        lines.append(f"   {r.get('url', '')}")
        lines.extend("   " + l for l in ex.split("\n"))
    return "\n".join(lines)


def format_open(data: dict, budget_hdr: str) -> str:
    head = (f"docs_open id={data['id']} [{_meta(data)}] [{COPY_HINT.get(data.get('copy'), COPY_HINT['no'])}; {budget_hdr}]\n"
            f"{data.get('url', '')}")
    return head + "\n" + data.get("text", "")


def record(t: Turn, entries: list[dict], opened: bool) -> None:
    for e in entries:
        for s in t.sources:
            if s["id"] == e["id"]:
                s["opened"] = s["opened"] or opened
                break
        else:
            t.sources.append({"id": e["id"], "attribution": e["attribution"], "opened": opened})


def sources_footer(t: Optional[Turn], max_lines: int = 6) -> str:
    """Deterministic footer from the tool log: every opened unit, then shown results; '' if nothing was used."""
    if t is None or not t.sources:
        return ""
    ordered = [s for s in t.sources if s["opened"]] + [s for s in t.sources if not s["opened"]]
    return "Sources:\n" + "\n".join(f"- {s['attribution']}" for s in ordered[:max_lines])


async def call_index(url: str, token: str, path: str, payload: dict, timeout: float = 25.0) -> tuple[bool, dict | str]:
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(f"{url.rstrip('/')}{path}", json=payload,
                             headers={"Authorization": f"Bearer {token}"} if token else {})
        if r.status_code == 404:
            return False, "unknown id"
        r.raise_for_status()
        return True, r.json()
    except httpx.HTTPError as e:
        return False, f"docs index unavailable ({type(e).__name__})"
