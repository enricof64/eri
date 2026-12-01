# SPDX-License-Identifier: AGPL-3.0-only
"""Eval cases from real failures (SPEC §168.5).

When the person marked an answer «Non va» and the chat then shows the right
answer — they corrected ERI («no, è 3,23 %») or confirmed a later answer
(«esatto», «giusto») — the weekly review proposes ONE eval case for that
question: the question (and up to four earlier messages as `setup`), the
numbers of the right answer that the wrong one did not have, and a `judge`
rubric quoting the right answer. Nothing is written to the eval set until the
person taps «Aggiungi ai test»; the set lives on the server
(`EVAL_DIR/cases/<SELF_REVIEW_EVAL_SET>-<person>.json`), never in the
repository. Deterministic: no model call.

Only a candidate with at least one expected number is proposed: a case with
no deterministic check would always fail a run without `--judge` (§162.2).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..eval import cases as cases_mod
from . import store

QUESTION_CHARS = 2000
SETUP_MAX = 4
SETUP_CHARS = 1500
REFERENCE_CHARS = 600
MAX_NUMBERS = 3

CONFIRM = re.compile(
    r"(?i)^\W*(s[iì]\b|esatt|giust|corrett|perfett|ok\b|okay|ottimo|grazie|bravo|proprio cos[iì]|"
    r"ora (va|s[iì])|adesso (va|s[iì])|così va|cosi va|exact|correct|right\b|perfect|yes\b|oui\b|parfait)")
# a number worth checking: two digits or more (list indexes and «1 documento» are not)
_TOKEN = re.compile(r"(?<![\w])[-−]?\d(?:\d|[.,'’   ](?=\d))+")


def base_set() -> str:
    return re.sub(r"[^a-z0-9_-]", "", (os.getenv("SELF_REVIEW_EVAL_SET") or "feedback").lower()) or "feedback"


def set_name(person: str) -> str:
    return f"{base_set()}-{re.sub(r'[^a-z0-9_-]', '', person.lower())}"


def _numbers(text: str) -> List[tuple]:
    out = []
    for m in _TOKEN.finditer(text or ""):
        vals = cases_mod.parse_number(m.group(0))
        if vals:
            out.append((m.group(0), vals))
    return out


def _clip(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def candidate(st: Any, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The eval case a done «Non va» report suggests, from what came later in
    its chat; None when the chat does not show the right answer."""
    from ..feedback import store as fstore
    from ..skills.learn import CORRECTION
    msgs = sorted(st.all_messages(row["conversation_id"]) or [], key=lambda m: m.get("seq") or 0)
    idx = next((i for i, m in enumerate(msgs) if m["id"] == row["message_id"]), None)
    if idx is None:
        return None
    bad = msgs[idx]
    q_i = next((i for i in range(idx - 1, -1, -1) if msgs[i]["id"] == bad.get("parent_id")), None)
    if q_i is None:
        q_i = next((i for i in range(idx - 1, -1, -1) if msgs[i]["role"] == "user"), None)
    if q_i is None or not (msgs[q_i].get("content") or "").strip():
        return None
    later = msgs[idx + 1:]
    ref, kind = "", ""
    # a later answer the person confirmed (and did not report in turn)
    for j, m in enumerate(later):
        if m["role"] != "assistant" or j + 1 >= len(later):
            continue
        nxt = later[j + 1]
        txt = (nxt.get("content") or "").strip()
        if nxt["role"] == "user" and len(txt) <= 120 and CONFIRM.search(txt) and not CORRECTION.search(txt) \
                and fstore.for_message(m["id"], row["person"]) is None:
            ref, kind = m.get("content") or "", "confirmed"
            break
    # else the person's own correction right after the wrong answer
    if not ref and later and later[0]["role"] == "user" and CORRECTION.search(later[0].get("content") or ""):
        ref, kind = later[0].get("content") or "", "correction"
    if not ref:
        return None
    bad_vals = [v for _t, vs in _numbers(bad.get("content") or "") for v in vs]
    want, seen = [], set()
    for tok, vals in _numbers(ref):
        v = vals[0]
        tol = 0.005 if abs(v) < 100 else 0.5
        if v in seen or any(abs(v - b) <= tol for b in bad_vals):
            continue
        seen.add(v)
        want.append({"value": v, "label": tok.strip()})
        if len(want) >= MAX_NUMBERS:
            break
    if not want:
        return None
    setup = [{"role": m["role"], "content": _clip(m.get("content") or "", SETUP_CHARS)}
             for m in msgs[max(0, q_i - SETUP_MAX):q_i]
             if m["role"] in ("user", "assistant") and (m.get("content") or "").strip()]
    verdict = row.get("verdict") or {}
    case: Dict[str, Any] = {
        "id": "fb-" + row["id"].removeprefix("fb_")[:12],
        "category": "feedback-" + str(verdict.get("category") or "reasoning"),
        "question": _clip(msgs[q_i]["content"], QUESTION_CHARS),
        "expect": {"numbers": want},
        "judge": ("The correct answer, as the user confirmed it: «"
                  + _clip(ref, REFERENCE_CHARS) + "». Pass only if the answer agrees with it."),
        "source": {"feedback_id": row["id"], "conversation_id": row["conversation_id"], "kind": kind},
    }
    if setup:
        case["setup"] = setup
    return case


def propose(person: str, rows: List[Dict[str, Any]], *, dry_run: bool) -> List[Dict[str, Any]]:
    """Candidates for the window's reports that have none yet; stored as
    pending unless `dry_run`. Returns the proposals (stored or not)."""
    from ..history import service as hsvc
    st = hsvc.store()
    out = []
    for r in rows:
        if store.eval_case_for(person, r["id"]) is not None:
            continue
        try:
            c = candidate(st, r)
        except Exception:  # noqa: BLE001 — a chat that cannot be read gives no case
            c = None
        if c is None:
            continue
        if dry_run:
            out.append({"id": "", "status": "dry_run", "feedback_id": r["id"], "case": c})
        else:
            row = store.add_eval_case(person, r["id"], c)
            if row:
                out.append(row)
    return out


def _set_path(name: str) -> Path:
    from ..eval import runner
    return runner.eval_dir() / "cases" / f"{name}.json"


def approve(person: str, eid: str) -> Dict[str, Any]:
    """Append the case to the person's feedback set (created if missing)."""
    from ..errors import ApiError
    row = store.get_eval_case(person, eid)
    if row is None:
        raise ApiError(404, "self_review.eval_case_not_found", "no such proposed eval case")
    if row["status"] != "pending":
        return row
    name = set_name(person)
    p = _set_path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        data = {"name": name, "user": person, "client": "app", "cases": []}
    case = dict(row["case"])
    ids = {c.get("id") for c in data.get("cases") or []}
    base, n = case["id"], 2
    while case["id"] in ids:
        case["id"], n = f"{base}-{n}", n + 1
    data.setdefault("cases", []).append(case)
    cases_mod.validate(json.loads(json.dumps(data)), name)      # refuse a set that would not load
    if not store.decide_eval_case(person, eid, "approved", name):
        return store.get_eval_case(person, eid) or row
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    store.set_eval_case_json(person, eid, case)
    return store.get_eval_case(person, eid) or row


def reject(person: str, eid: str) -> Dict[str, Any]:
    from ..errors import ApiError
    if store.get_eval_case(person, eid) is None:
        raise ApiError(404, "self_review.eval_case_not_found", "no such proposed eval case")
    store.decide_eval_case(person, eid, "rejected")
    return store.get_eval_case(person, eid)  # type: ignore[return-value]


def approved_for(person: str, feedback_ids: List[str]) -> List[tuple]:
    """(set, case id) of the approved cases born from these reports."""
    out = []
    for fid in feedback_ids:
        r = store.eval_case_for(person, fid)
        if r and r["status"] == "approved" and r.get("set_name"):
            out.append((r["set_name"], (r.get("case") or {}).get("id")))
    return out


def public(r: Dict[str, Any]) -> Dict[str, Any]:
    c = r.get("case") or {}
    return {"id": r.get("id"), "status": r.get("status"), "feedback_id": r.get("feedback_id"),
            "created_at": r.get("created"), "question": c.get("question"),
            "numbers": [n.get("label") or n.get("value") for n in (c.get("expect") or {}).get("numbers") or []],
            "reference": c.get("judge"), "kind": (c.get("source") or {}).get("kind"),
            "conversation_id": (c.get("source") or {}).get("conversation_id"),
            "set": r.get("set_name") or set_name(r.get("person") or ""), "case_id": c.get("id")}
