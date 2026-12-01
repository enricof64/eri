# SPDX-License-Identifier: AGPL-3.0-only
"""Pre-answer verification of numbers and quotes (SPEC §162.4).

Only for a typed answer that states numbers, amounts, dates or quotes AND was
built on tool results (documents, Brain, web...). One short extra call, no
tools: the draft plus the source EXCERPTS around the numbers it uses (never
whole documents), asking for contradictions — a number that is not in the
sources, a sum that does not add up, a value under the wrong label (TAEG
given as the nominal rate, gross as net). It returns OK or up to three
issues, which become a short correction note AFTER the answer: the answer
itself has already streamed, nothing is held back.

`VERIFY_ANSWERS`: `0` off (default), `1` on, `shadow` = run and record the
outcome in the turn's timings without touching the answer (measurement).
A turn's channel may override it with `verify` (the eval does).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .lang import localize

log = logging.getLogger("brain-assist.verify")

# A number as people and documents write it: 1.580,35 · 1 580,35 · 3,23 % · 05.01.2027
_NUM = re.compile(r"(?<![\w\[])\d(?:[\d]|[.,'’   ](?=\d))*")
_QUOTE = re.compile(r"[«“\"]([^«»“”\"\n]{12,200})[»”\"]")
_CITE = re.compile(r"\[\d{1,2}\]")

SYSTEM = (
    "You check a DRAFT answer against the SOURCES it was based on (excerpts of tool results). "
    "Report ONLY real contradictions:\n"
    "1. a number, amount, date or percentage that is neither in the sources nor computable from them;\n"
    "2. arithmetic that does not add up (sums, differences, products, totals, counts);\n"
    "3. a value attached to the wrong label: an effective annual rate (TAEG, APR, TAE) presented as "
    "the nominal or interest rate, gross as net, a monthly amount as a total, one month's or one "
    "person's value under another;\n"
    "4. a quotation that is not in the sources.\n"
    "Do NOT report: style, missing information, rounded or approximate values (13.4 written as 13, "
    "«circa», «quasi», «~»), values the draft itself calls an estimate, numbers taken from the user's "
    "own question, list numbering, counts of search results. When the sources disagree with each "
    "other (an older note against a document), do not report the draft for following one of them.\n"
    "Report only what you are sure of: the correct value must be written in the sources or follow "
    "from them by plain arithmetic. When in doubt, reply ok.\n"
    'Reply with JSON only: {"ok": true} or {"ok": false, "issues": ["..."]} — at most 3 issues, each '
    "one short sentence IN <<LANGUAGE>> that names the wrong value and the right one from the sources."
)

NOTE_HEAD = "**Verifica automatica** — controlla questi punti:"


def _env(name: str, default: str) -> str:
    return (os.environ.get(name) or default).strip()


def _num(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


def mode(channel: Optional[Dict[str, Any]] = None) -> str:
    """`off`, `on` or `shadow` for this turn."""
    raw = str((channel or {}).get("verify") or _env("VERIFY_ANSWERS", "0")).lower()
    if raw in ("1", "on", "true", "yes"):
        return "on"
    if raw == "shadow":
        return "shadow"
    return "off"


def _key(n: str) -> str:
    return re.sub(r"\D", "", n)


def numbers(text: str) -> List[str]:
    """The numbers of `text` worth checking: at least two digits (a lone «3»
    is a count or a list item), citation markers [n] excluded."""
    t = _CITE.sub(" ", text or "")
    out = []
    for m in _NUM.finditer(t):
        n = m.group(0).strip(" .,'’  ")
        if len(_key(n)) >= 2:
            out.append(n)
    return list(dict.fromkeys(out))


def quotes(text: str) -> List[str]:
    return [q.strip() for q in _QUOTE.findall(text or "")]


def triggered(draft: str, sources: List[str]) -> bool:
    """Worth a check: the answer states numbers or quotes and tool results exist."""
    if not draft or not any((s or "").strip() for s in sources):
        return False
    return bool(numbers(draft)) or bool(quotes(draft))


def _windows(src: str, keys: List[str], quoted: List[str], half: int) -> Tuple[List[Tuple[int, int]], set]:
    found: set = set()
    spans: List[Tuple[int, int]] = []
    for m in _NUM.finditer(src):
        k = _key(m.group(0))
        if k in keys and k not in found:
            found.add(k)
            spans.append((max(0, m.start() - half), min(len(src), m.end() + half)))
    low = src.lower()
    for q in quoted:
        i = low.find(q.lower()[:60])
        if i >= 0:
            found.add("q:" + q)
            spans.append((max(0, i - half // 2), min(len(src), i + len(q) + half // 2)))
    return spans, found


def _merge(spans: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def excerpts(draft: str, sources: List[str], budget: Optional[int] = None,
             half: int = 160) -> Tuple[str, List[str]]:
    """Bounded evidence: the windows of the sources around every number and
    quote of the draft, merged, at most `budget` characters. Returns the
    excerpts and the draft's numbers found nowhere in the sources."""
    budget = int(budget or _num("VERIFY_SOURCE_CHARS", 5000))
    nums = numbers(draft)
    keys = [_key(n) for n in nums]
    quoted = quotes(draft)
    parts: List[str] = []
    seen: set = set()
    for i, src in enumerate(s for s in sources if (s or "").strip()):
        spans, found = _windows(src, keys, quoted, half)
        seen |= found
        for a, b in _merge(spans):
            parts.append(f"[source {i + 1}] …{src[a:b]}…")
    if not parts:
        # nothing quoted literally (computed values): the start of each source
        n = max(1, len([s for s in sources if (s or "").strip()]))
        parts = [f"[source {i + 1}] {s[: budget // n]}" for i, s in enumerate(x for x in sources if (x or "").strip())]
    text, used = [], 0
    for p in parts:
        if used + len(p) > budget:
            if budget - used > 200:
                text.append(p[: budget - used] + "…")
            break
        text.append(p)
        used += len(p) + 1
    missing = [n for n, k in zip(nums, keys) if k not in seen]
    return "\n".join(text), missing


def parse(raw: str) -> Optional[Dict[str, Any]]:
    """`{"ok": bool, "issues": [...]}` from the model's reply, None if unreadable."""
    s = (raw or "").strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    issues = [str(x).strip() for x in (d.get("issues") or []) if str(x).strip()][:3]
    ok = bool(d.get("ok")) and not issues
    return {"ok": ok, "issues": [] if ok else issues}


# Closed set of flag kinds (SPEC §698): the only thing of an issue that is ever stored. The text
# of an issue quotes values of the person's documents and is never kept.
KINDS = ("arithmetic", "label", "quote", "missing", "other")
_KIND_RX = (("arithmetic", re.compile(r"somm|total|conto|non torna|aritmet|differenz|prodott|calcol", re.I)),
            ("label", re.compile(r"taeg|\btae\b|\bapr\b|nominal|lord|nett|mensil|annu|etichett|riferit", re.I)),
            ("quote", re.compile(r"citaz|virgolett|[«»“”\"]", re.I)),
            ("missing", re.compile(r"non (?:è |e' )?(?:present|trovat|compar|indicat|riport)|assent|manc", re.I)))


def kind_of(issue: str) -> str:
    """The kind of one issue, from KINDS (a guess from keywords; `other` when none fits)."""
    for k, rx in _KIND_RX:
        if rx.search(issue or ""):
            return k
    return "other"


def note(issues: List[str]) -> str:
    return "\n\n---\n" + NOTE_HEAD + "\n" + "\n".join(f"- {i}" for i in issues)


def messages(draft: str, sources: List[str], question: str = "") -> List[Dict[str, str]]:
    ex, missing = excerpts(draft, sources)
    body = [f"SOURCES (excerpts):\n{ex}"]
    if missing:
        body.append("NUMBERS OF THE DRAFT NOT FOUND LITERALLY IN THE SOURCES (computed or wrong): "
                    + ", ".join(missing[:20]))
    if question:
        body.append(f"USER QUESTION:\n{question[:600]}")
    body.append(f"DRAFT:\n{draft[:6000]}")
    return [{"role": "system", "content": localize(SYSTEM)}, {"role": "user", "content": "\n\n".join(body)}]


async def check(draft: str, sources: List[str], question: str = "",
                model: Optional[str] = None) -> Dict[str, Any]:
    """Run the check. Never raises: a failure is `{"error": ...}` and the
    answer stays as it is."""
    from . import llm
    from .config import settings
    t0 = time.perf_counter()
    out: Dict[str, Any] = {"triggered": True}
    try:
        msgs = messages(draft, sources, question)
        out["input_chars"] = sum(len(m["content"]) for m in msgs)
        import asyncio
        res = await asyncio.wait_for(
            llm.chat(msgs, None, model or _env("VERIFY_MODEL", "") or settings().model_default,
                     int(_num("VERIFY_MAX_TOKENS", 260))),
            timeout=_num("VERIFY_TIMEOUT_S", 12))
        msg = res.get("message") or {}
        got = parse(msg.get("content") or "")
        u = res.get("usage") or {}
        out.update(prompt_tokens=u.get("prompt_tokens"), completion_tokens=u.get("completion_tokens"),
                   cached_tokens=(u.get("prompt_tokens_details") or {}).get("cached_tokens"))
        if got is None:
            out["error"] = "unparsed"
        else:
            out.update(got)
    except Exception as e:  # noqa: BLE001 — the check must never fail a turn
        out["error"] = type(e).__name__
        log.warning("verify: %s", e)
    out["ms"] = round((time.perf_counter() - t0) * 1000)
    return out


def turn_sources(messages_: List[Dict[str, Any]], user_index: int) -> List[str]:
    """The evidence of a turn: the user message (prefetched Brain blocks,
    attached files) and every tool result after it."""
    out: List[str] = []
    for i, m in enumerate(messages_):
        if i < user_index:
            continue
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(p.get("text") or "") for p in c if isinstance(p, dict))
        if not isinstance(c, str) or not c.strip():
            continue
        if m.get("role") == "tool" or (i == user_index and "[" in c):
            out.append(c)
    return out
