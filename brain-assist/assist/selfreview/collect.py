# SPDX-License-Identifier: AGPL-3.0-only
"""Evidence of the week and its deterministic grouping (SPEC §168.2).

Three sources, all already on the server — no model call here:

* **«Non va» diagnoses** (§152): the person's reports diagnosed in the window,
  with the verdict's category, cause, general fix and procedure (§159);
* **eval failures** (§162): the failed cases of the person's latest eval run
  (`EVAL_DIR/runs/`) when it is recent enough;
* **limits** of the person's own answers: the loop guard stopping a tool and
  tool calls that timed out (`meta.trace` of the recorded turns, §152) — not
  the in-memory log ring, which a restart empties.

Each piece of evidence is an *item*; items are grouped by a **general key**
(`family`, plus the tool for the families that are about one tool). A group
qualifies as a recurring problem only with at least `min_evidence` items from
at least `min_sources` distinct conversations or eval cases: one conversation
that looped five times is still a one-off.
"""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple

#: the verdict's categories (§152) plus what the eval and the limits add
FAMILIES = ("retrieval", "tool_error", "timeout", "reasoning", "prompt", "ux", "data",
            "routing", "loop_guard")
#: families keyed by tool: «web_search times out» is one problem, «a tool times out» is not
TOOL_FAMILIES = ("tool_error", "timeout", "loop_guard")
DOC_TOOLS = ("ask_brain", "search_documents", "get_document", "estrai_da_documenti",
             "elenca_documenti", "conta_documenti", "search_memories")
TEXT_CHARS = 300
ITEMS_PER_CLUSTER = 12
_TIMEOUT = re.compile(r"(?i)time[d ]?out|timed out|deadline")


def _clip(s: Any, n: int = TEXT_CHARS) -> str:
    from ..feedback.trace import redact
    t = " ".join(redact(s).split())
    return t if len(t) <= n else t[:n - 1] + "…"


# ── «Non va» (It doesn't work) ──────────────────────────────────────────────

def _failed_tool(tr: Dict[str, Any]) -> str:
    for t in (tr or {}).get("tools") or []:
        if isinstance(t, dict) and (t.get("error") or t.get("status") in ("error", "failed")):
            return str(t.get("tool") or "")
    return ""


def feedback_items(person: str, since: float, until: float) -> List[Dict[str, Any]]:
    from ..feedback import store as fstore
    out = []
    for r in fstore.done_since(person, since, until):
        v = r.get("verdict") or {}
        if not isinstance(v, dict) or not v:
            continue
        fam = v.get("category") if v.get("category") in FAMILIES else "reasoning"
        proc = (v.get("procedure") or {}).get("name") or (v.get("skill") or {}).get("name") or ""
        out.append({"source": "feedback", "family": fam,
                    "subject": _failed_tool(r.get("trace") or {}) if fam in TOOL_FAMILIES else "",
                    "occ": "chat:" + str(r["conversation_id"]), "ref": r["id"],
                    "text": _clip(" — ".join(x for x in (v.get("what_went_wrong"), v.get("cause")) if x)),
                    "fix": _clip(v.get("fix") or ""), "procedure": _clip(proc, 80),
                    "severity": v.get("severity") or "medium",
                    "link": f"brain://chat/{r['conversation_id']}", "message_id": r["message_id"],
                    "ticket": (r.get("ticket") or {}).get("key") or "", "at": r["created"]})
    return out


# ── eval ────────────────────────────────────────────────────────────────────

def _check_family(check: str, tools: List[str]) -> str:
    c = check.casefold()
    if c == "error":
        return "tool_error"
    if c.startswith(("tool ", "any tool", "no tool", "agent ")):
        return "routing"
    if "clarifying" in c:
        return "ux"
    if c.startswith("under "):
        return "timeout"
    return "retrieval" if any(t in DOC_TOOLS for t in tools) else "reasoning"


#: when a case fails several checks, the one that names the problem best
_PRIORITY = ("tool_error", "routing", "ux", "retrieval", "reasoning", "timeout")


def latest_run(person: str, since: float) -> Optional[Dict[str, Any]]:
    """The person's most recent eval run started after `since`, or None."""
    from ..eval import runner
    best = None
    try:
        files = list((runner.eval_dir() / "runs").glob("*.json"))
    except OSError:
        return None
    for p in files:
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (r.get("user") or "") != person or float(r.get("started") or 0) < since:
            continue
        if best is None or float(r["started"]) > float(best["started"]):
            best = r
    return best


def eval_items(run: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not run:
        return []
    out = []
    for r in run.get("results") or []:
        if r.get("ok"):
            continue
        failed = [c for c in r.get("checks") or [] if not c.get("ok")]
        fams = [_check_family(str(c.get("check") or ""), list(r.get("tools") or [])) for c in failed] \
            or ["tool_error" if r.get("error") else "reasoning"]
        fam = min(fams, key=_PRIORITY.index)
        detail = "; ".join(f"{c.get('check')}: {c.get('detail')}".strip(": ") for c in failed[:3])
        out.append({"source": "eval", "family": fam, "subject": "",
                    "occ": f"eval:{run.get('set')}:{r.get('id')}", "ref": r.get("id"),
                    "text": _clip(f"[{r.get('category')}] {detail or r.get('error') or 'failed'}"),
                    "fix": "", "procedure": "", "severity": "medium", "link": "",
                    "set": run.get("set"), "run_id": run.get("run_id"), "at": run.get("started")})
    return out


# ── limits of the person's own answers ──────────────────────────────────────

def limit_items(person: str, since: float, until: float, max_rows: int = 3000) -> List[Dict[str, Any]]:
    from ..history import service as hsvc
    try:
        rows = hsvc.store().execute(
            "SELECT m.id, m.conversation_id, m.meta, m.created_at FROM messages m "
            "JOIN conversations c ON c.id = m.conversation_id "
            "WHERE c.owner=? AND m.role='assistant' AND m.created_at>=? AND m.created_at<? "
            "AND (m.meta LIKE '%loop_stopped%' OR m.meta LIKE '%imeout%' OR m.meta LIKE '%imed out%') "
            "ORDER BY m.created_at LIMIT ?", (person, since, until, max_rows))
    except Exception:  # noqa: BLE001 — a store problem leaves this source empty
        return []
    out = []
    for m in rows:
        meta = m.get("meta")
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except ValueError:
                continue
        tr = (meta or {}).get("trace") or {}
        cid = m["conversation_id"]
        base = {"source": "limit", "occ": "chat:" + str(cid), "ref": m["id"], "fix": "", "procedure": "",
                "severity": "medium", "link": f"brain://chat/{cid}", "message_id": m["id"],
                "at": m["created_at"]}
        stopped = (tr.get("limits") or {}).get("loop_stopped")
        if stopped:
            tool = stopped if isinstance(stopped, str) else ""
            out.append({**base, "family": "loop_guard", "subject": tool,
                        "text": _clip(f"loop guard stopped {tool or 'a tool'}")})
        seen = set()
        for c in tr.get("calls") or []:
            if not isinstance(c, dict) or c.get("ok") is not False or not _TIMEOUT.search(str(c.get("err") or "")):
                continue
            tool = str(c.get("tool") or "")
            if tool in seen:
                continue
            seen.add(tool)
            out.append({**base, "family": "timeout", "subject": tool,
                        "text": _clip(f"{tool} timed out after {c.get('ms')} ms ({c.get('err')})")})
    return out


# ── grouping ────────────────────────────────────────────────────────────────

def key(item: Dict[str, Any]) -> str:
    fam = item.get("family") or "reasoning"
    sub = item.get("subject") or ""
    return f"{fam}:{sub}" if fam in TOOL_FAMILIES and sub else fam


_SEV = {"high": 3, "medium": 2, "low": 1}


def group(items: Iterable[Dict[str, Any]], *, min_evidence: int = 3,
          min_sources: int = 2) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(recurring, isolated): clusters sorted by weight (items, high-severity
    items, distinct sources). Each cluster keeps its newest items."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for it in items:
        by.setdefault(key(it), []).append(it)
    clusters = []
    for k, its in by.items():
        its.sort(key=lambda x: float(x.get("at") or 0), reverse=True)
        occ = {x["occ"] for x in its}
        fb = [x for x in its if x["source"] == "feedback"]
        procs = Counter(x["procedure"] for x in fb if x.get("procedure"))
        proc, pn = (procs.most_common(1)[0] if procs else ("", 0))
        fixes = Counter(x["fix"] for x in fb if x.get("fix"))
        clusters.append({
            "key": k, "family": its[0]["family"], "subject": its[0].get("subject") or "",
            "count": len(its), "sources": len(occ),
            "by_source": dict(Counter(x["source"] for x in its)),
            "severity": max((x.get("severity") or "medium" for x in its), key=lambda s: _SEV.get(s, 2)),
            # §159: a fix that is a way of working → a skill update, not code
            "procedure": proc if fb and pn * 2 >= len(fb) else "",
            "fix": fixes.most_common(1)[0][0] if fixes else "",
            "eval_cases": sorted({(x["set"], x["ref"], x.get("run_id") or "") for x in its
                                  if x["source"] == "eval"}),
            "feedback_ids": [x["ref"] for x in fb],
            "items": its[:ITEMS_PER_CLUSTER],
            "weight": (len(its), sum(1 for x in its if x.get("severity") == "high"), len(occ)),
        })
    clusters.sort(key=lambda c: c["weight"], reverse=True)
    rec = [c for c in clusters if c["count"] >= min_evidence and c["sources"] >= min_sources]
    iso = [c for c in clusters if c not in rec]
    return rec, iso


def window(days: float, now: Optional[float] = None) -> Tuple[float, float]:
    t = now if now is not None else time.time()
    return t - days * 86400, t
