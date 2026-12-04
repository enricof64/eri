# SPDX-License-Identifier: AGPL-3.0-only
"""Numbers in a memory that disagree with a document (SPEC §166.2).

Cheap on purpose, and never a sweep: a check runs only when a memory and
documents are retrieved TOGETHER (/v1/ask, the review «Cosa so di te su X»).
The owner does not want a nightly job reading every memory.

1. Deterministic first. The typed numbers of both texts — amounts, percents,
   durations, dates — each with the words just before it (its label). Same
   kind, overlapping label, and the document has no equal value: a conflict
   when the labels clearly match, «ambiguous» when they share one word.
2. Ambiguous pairs go to an LLM, batched, one call at a time, at most
   `MEMORY_CONFLICT_LLM_DAILY` pairs a day (default 30; 0 = never), only after
   `MEMORY_CONFLICT_LLM_DELAY_S` of quiet so they never compete with a turn.

A conflict is stored on the memory (`conflicts`) so it shows in «Da rivedere»
and lowers the memory in prefetch until the person rules on it.
"""

from __future__ import annotations

from .safelog import safe_trace
import asyncio
import json
import os
import re
import time
import traceback
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from brain_core import llm_guard
from brain_core.llm_text import completion_text

ENABLED = os.getenv("MEMORY_CONFLICT_CHECK", "1") != "0"
LLM_DAILY = int(os.getenv("MEMORY_CONFLICT_LLM_DAILY", "30") or 0)
LLM_DELAY_S = float(os.getenv("MEMORY_CONFLICT_LLM_DELAY_S", "20") or 0)
LLM_BATCH = 8
MAX_STORED = 5

_MONTH_NAMES = (
    ("gennaio", "january", "janvier", "jan", "gen"), ("febbraio", "february", "fevrier", "feb", "fev"),
    ("marzo", "march", "mars", "mar"), ("aprile", "april", "avril", "apr", "avr"),
    ("maggio", "may", "mai", "mag"), ("giugno", "june", "juin", "giu", "jun"),
    ("luglio", "july", "juillet", "lug", "jul"), ("agosto", "august", "aout", "ago", "aug"),
    ("settembre", "september", "septembre", "set", "sep", "sept"),
    ("ottobre", "october", "octobre", "ott", "oct"), ("novembre", "november", "nov"),
    ("dicembre", "december", "decembre", "dic", "dec"))
_MONTHS = {m: i + 1 for i, names in enumerate(_MONTH_NAMES) for m in names}

_STOP = set("""
il lo la i gli le un uno una di da del della dei delle dello al alla ai alle in con su per tra fra
e ed o che non piu meno come anche sono era sara ha hanno essere stato stata pari circa totale
the a an of to in on for and or is are was be by at as with from that this per total about
le la les des du de un une et ou est sont pour par sur avec dans au aux en total environ
euro euros eur mesi mese anni anno giorni giorno months month years year days day mois ans jours
""".split())  # prompt-lang:allow (stop-word data, not an instruction)

_NUM = (r"(?<![\d.,])(?:\d{1,3}(?:[.\u202f\u00a0 ',]\d{3})+(?:[.,]\d{1,2})?(?!\d)"
        r"|\d+(?:[.,]\d+)?)")
_TYPED = re.compile(
    r"(?P<pre>(?:€|eur\b|euro\b)\s*)?(?P<num>" + _NUM + r")\s*"
    r"(?P<unit>€|eur(?:o|os)?\b|%|per\s?cento\b|mes[ei]\b|months?\b|mois\b|ann[oi]\b|years?\b|ans\b"
    r"|giorn[oi]\b|days?\b|jours?\b)?", re.I)
_DATE_NUM = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_TXT = re.compile(r"\b(\d{1,2})\s+([a-zà-ü]{3,9})\.?\s+(\d{4})\b", re.I)
_WORD = re.compile(r"[a-zà-ü0-9]+", re.I)


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).lower()


def _value(raw: str) -> Optional[float]:
    """«4.380» 4380, «5 269.00» 5269, «150.000,50», «60,000,000», «2,95» 2.95:
    a separator before exactly three digits groups thousands, one before one
    or two digits is the decimal point (Italian, French and English alike)."""
    s = raw.replace("\u202f", " ").replace("\u00a0", " ")
    m = re.fullmatch(r"(\d{1,3}(?:[., ']\d{3})+)(?:[.,](\d{1,2}))?", s)
    if m:
        s = re.sub(r"\D", "", m.group(1)) + ("." + m.group(2) if m.group(2) else "")
    else:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _stems(text: str) -> List[str]:
    """Content words, folded and cut to 5 letters (cheap stemming across
    «cauzione / cauzionale», «mensile / mensili»). Short acronyms stay."""
    out = []
    for w in _WORD.findall(text):
        f = _fold(w)
        if f.isdigit() or f in _STOP:
            continue
        if len(f) >= 4 or (len(w) >= 2 and w.isupper()):
            out.append(f[:5])
    return out


def extract(text: str) -> List[Dict[str, Any]]:
    """Typed numbers of `text`: [{kind, value, raw, label}] — kind is money,
    percent, months, days or date (years are counted as months); `raw` is the
    exact substring, `label` the stems of up to five words before it, `after`
    up to two after it (same clause)."""
    text = text or ""
    out: List[Dict[str, Any]] = []
    taken: List[Tuple[int, int]] = []

    def _label(start: int) -> List[str]:
        return _stems(text[max(0, start - 60):start])[-5:]

    def _after(end: int) -> List[str]:
        tail = re.split(r"[.;:()\n]", text[end:end + 40], maxsplit=1)[0]
        return _stems(tail)[:2]

    for m in _DATE_NUM.finditer(text):
        if m.group(3):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        else:
            y, mo, d = int(m.group(4)), int(m.group(5)), int(m.group(6))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            out.append({"kind": "date", "value": f"{y:04d}-{mo:02d}-{d:02d}", "raw": m.group(0),
                        "label": _label(m.start()), "after": _after(m.end()), "pos": m.start()})
            taken.append(m.span())
    for m in _DATE_TXT.finditer(text):
        mo = _MONTHS.get(_fold(m.group(2)))
        if mo and 1 <= int(m.group(1)) <= 31:
            out.append({"kind": "date", "value": f"{int(m.group(3)):04d}-{mo:02d}-{int(m.group(1)):02d}",
                        "raw": m.group(0), "label": _label(m.start()), "after": _after(m.end()),
                        "pos": m.start()})
            taken.append(m.span())
    for m in _TYPED.finditer(text):
        if any(a <= m.start("num") < b for a, b in taken):
            continue
        unit = _fold(m.group("unit") or "").replace(" ", "")
        if m.group("pre") or unit.startswith(("€", "eur")):
            kind = "money"
        elif unit in ("%", "percento"):
            kind = "percent"
        elif unit.startswith(("mes", "month", "mois")):
            kind = "months"
        elif unit.startswith(("ann", "year", "ans")):
            kind = "months"
        elif unit.startswith(("giorn", "day", "jour")):
            kind = "days"
        else:
            continue            # a bare number says too little to compare
        v = _value(m.group("num"))
        if v is None:
            continue
        if unit.startswith(("ann", "year", "ans")):
            v *= 12
        out.append({"kind": kind, "value": round(v, 2), "raw": m.group(0).strip(),
                    "num": m.group("num"), "label": _label(m.start()), "after": _after(m.end()),
                    "pos": m.start()})
    return out


def _same(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    if a["kind"] == "date":
        return a["value"] == b["value"]
    x, y = float(a["value"]), float(b["value"])
    return abs(x - y) <= max(0.005 * max(abs(x), abs(y)), 0.01)


def _overlap(a: Dict[str, Any], b: Dict[str, Any]) -> int:
    """Shared words around the two numbers; a word right next to BOTH numbers
    (the two before or the two after) counts double."""
    near_a = set(a["label"][-2:]) | set(a.get("after") or [])
    near_b = set(b["label"][-2:]) | set(b.get("after") or [])
    s = 0
    for w in (set(a["label"]) | set(a.get("after") or [])) & (set(b["label"]) | set(b.get("after") or [])):
        s += 2 if (w in near_a and w in near_b) else 1
    return s


def _status(n: Dict[str, Any], d: Dict[str, Any], score: int, mem: List[Dict[str, Any]]) -> str:
    """«conflict» only when the pair clearly speaks of one quantity. Measured
    on the real archive (each distilled memory against its own evidence, which
    must agree): dates, a memory holding several values of the kind, and
    amounts of a different order of magnitude (a loan and its instalment) were
    the false alarms — those go to the LLM lane instead."""
    if score < 2:
        return "ambiguous"
    if sum(1 for x in mem if x["kind"] == n["kind"]) > 1:
        return "ambiguous"
    if n["kind"] == "date":
        return "conflict" if score >= 3 else "ambiguous"
    x, y = abs(float(n["value"])), abs(float(d["value"]))
    if min(x, y) == 0 or max(x, y) / min(x, y) > 3:
        return "ambiguous"
    return "conflict"


def compare(memory_text: str, doc_text: str) -> List[Dict[str, Any]]:
    """Disagreements between a memory and a document snippet:
    [{status: conflict|ambiguous, memory_value, memory_raw, document_value, snippet}]."""
    mem = extract(memory_text)
    if not mem:
        return []
    doc = extract(doc_text)
    out = []
    for n in mem:
        if not n["label"] and not n.get("after"):
            continue
        same_kind = [d for d in doc if d["kind"] == n["kind"]]
        if not same_kind:
            continue
        scored = [(_overlap(n, d), d) for d in same_kind]
        related = [(s, d) for s, d in scored if s > 0]
        if not related or any(_same(n, d) for d in same_kind):
            continue            # the document states the memory's value somewhere
        s, d = max(related, key=lambda x: x[0])
        a = max(0, d["pos"] - 120)
        out.append({"status": _status(n, d, s, mem), "kind": n["kind"],
                    "memory_value": n["raw"], "memory_raw": n.get("num") or n["raw"],
                    "document_value": d["raw"], "document_raw": d.get("num") or d["raw"],
                    "snippet": doc_text[a:d["pos"] + 160].strip()})
    return out


# ── on access: memories × documents of the same retrieval ───────────────────

_SEEN: Dict[str, float] = {}          # pair key → when checked (bounded, see _remember)


def _pair_key(mem: Dict[str, Any], doc: Dict[str, Any]) -> str:
    return f"{mem.get('id')}|{mem.get('hash') or hash(mem.get('text') or '')}|{doc.get('doc_id')}|{doc.get('chunk')}"


def _remember(key: str) -> bool:
    """True when the pair was already checked (in this process)."""
    if key in _SEEN:
        return True
    if len(_SEEN) > 20000:
        for k in sorted(_SEEN, key=_SEEN.get)[:5000]:
            _SEEN.pop(k, None)
    _SEEN[key] = time.time()
    return False


def check(memories: List[Dict[str, Any]], documents: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Deterministic pass. `memories`: [{id, text, hash?, conflicts_dismissed?}],
    `documents`: [{doc_id, title, source, page, text, chunk?}].
    Returns (conflicts, ambiguous), each item {memory_id, doc_id, title, page, …}."""
    found, unsure = [], []
    for m in memories:
        if not m.get("id") or not extract(m.get("text") or ""):
            continue
        dismissed = {str(x) for x in (m.get("conflicts_dismissed") or [])}
        for d in documents:
            if not d.get("doc_id") or str(d["doc_id"]) in dismissed:
                continue
            if _remember(_pair_key(m, d)):
                continue
            for c in compare(m.get("text") or "", d.get("text") or ""):
                item = {**c, "memory_id": m["id"], "memory_text": m.get("text") or "",
                        "doc_id": str(d["doc_id"]), "title": d.get("title"), "source": d.get("source"),
                        "page": d.get("page"), "user_id": d.get("user_id")}
                (found if c["status"] == "conflict" else unsure).append(item)
    return found, unsure


def stored(c: Dict[str, Any], method: str) -> Dict[str, Any]:
    """The shape a conflict has inside a memory's payload."""
    out = {k: c.get(k) for k in ("doc_id", "title", "source", "page", "kind", "memory_value",
                                 "memory_raw", "document_value", "document_raw")}
    out["snippet"] = (c.get("snippet") or "")[:400]
    out["method"] = method
    out["detected_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {k: v for k, v in out.items() if v not in (None, "")}


def merge(existing: List[Dict[str, Any]], new: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Existing conflicts plus the new ones, one per (document, memory value, document value)."""
    out, keys = [], set()
    for c in list(existing or []) + list(new or []):
        k = (str(c.get("doc_id")), str(c.get("memory_value")), str(c.get("document_value")))
        if k in keys:
            continue
        keys.add(k)
        out.append(c)
    return out[-MAX_STORED:]


def replace_value(text: str, conflict: Dict[str, Any]) -> Optional[str]:
    """The memory with the document's value in place of its own (first
    occurrence), or None when the memory no longer holds that value."""
    old = str(conflict.get("memory_raw") or conflict.get("memory_value") or "")
    new = str(conflict.get("document_raw") or conflict.get("document_value") or "")
    if not old or not new or old not in text:
        return None
    return text.replace(old, new, 1)


# ── the low-priority LLM lane for ambiguous pairs ───────────────────────────

_QUEUE: List[Dict[str, Any]] = []
_BUDGET = {"day": "", "used": 0}
_WORKER: Dict[str, Any] = {"task": None}
STATS = {"deterministic": 0, "ambiguous": 0, "llm_pairs": 0, "llm_conflicts": 0, "llm_skipped_budget": 0}

LLM_PROMPT = """You compare remembered facts with excerpts of the person's documents.
For each pair say whether the memory's number/date/amount CONTRADICTS the document
(same quantity, different value), AGREES, or is UNRELATED (a different quantity).
Answer with JSON only: {"pairs": [{"i": <n>, "verdict": "conflict"|"agree"|"unrelated",
"document_value": "<the document's value for that quantity, as written>"}]}

"""


def _budget_left() -> int:
    day = datetime.now(timezone.utc).date().isoformat()
    if _BUDGET["day"] != day:
        _BUDGET.update(day=day, used=0)
    return max(0, LLM_DAILY - _BUDGET["used"])


def enqueue(pairs: List[Dict[str, Any]], persist) -> None:
    """Queue ambiguous pairs; `persist(memory_id, [stored conflict])` writes a
    confirmed one. Nothing happens when the daily budget is spent."""
    if not pairs or LLM_DAILY <= 0:
        return
    room = max(0, 200 - len(_QUEUE))
    _QUEUE.extend(pairs[:room])
    STATS["ambiguous"] += len(pairs)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    t = _WORKER.get("task")
    if t is None or t.done():
        _WORKER["task"] = loop.create_task(_drain(persist))


async def _drain(persist) -> None:
    from .llm import _extract_json, llm_conf
    import httpx
    while _QUEUE:
        await asyncio.sleep(LLM_DELAY_S)        # after the turn that found them
        left = _budget_left()
        if left <= 0:
            STATS["llm_skipped_budget"] += len(_QUEUE)
            _QUEUE.clear()
            return
        batch = [_QUEUE.pop(0) for _ in range(min(LLM_BATCH, left, len(_QUEUE)))]
        _BUDGET["used"] += len(batch)
        STATS["llm_pairs"] += len(batch)
        body = LLM_PROMPT + "\n\n".join(
            f"[{i}] MEMORY: {p['memory_text'][:300]}\n    DOCUMENT \"{p.get('title') or p['doc_id']}\": {p['snippet'][:500]}"
            for i, p in enumerate(batch))
        try:
            base, key, model = llm_conf("conflict")
            async with httpx.AsyncClient(timeout=120) as c:
                r = await c.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"},
                                 json={"model": model, "temperature": 0, "max_tokens": 600,
                                       "metadata": llm_guard.service_tag("conflicts"),
                                       "chat_template_kwargs": llm_guard.no_thinking(),
                                       "messages": [{"role": "user", "content": body}]})
                r.raise_for_status()
                msg = (r.json().get("choices") or [{}])[0].get("message") or {}
            res = _extract_json(completion_text(msg))
        except Exception:
            print("memory conflict LLM failed:\n" + traceback.format_exc())
            continue
        for v in res.get("pairs") or []:
            try:
                p = batch[int(v.get("i"))]
            except (TypeError, ValueError, IndexError):
                continue
            if v.get("verdict") != "conflict":
                continue
            STATS["llm_conflicts"] += 1
            dv = str(v.get("document_value") or "").strip()
            got = [x for x in extract(dv) if x["kind"] == p.get("kind")]
            c = dict(p, document_value=dv or p["document_value"],
                     document_raw=(got[0].get("num") or got[0]["raw"]) if got else p["document_raw"])
            try:
                await asyncio.to_thread(persist, p["memory_id"], [stored(c, "llm")])
            except Exception:
                print(traceback.format_exc())


def to_json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False)
