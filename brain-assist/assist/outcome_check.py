# SPDX-License-Identifier: AGPL-3.0-only
"""Outcome check (SPEC §420): what RAN against what the person APPROVED.

A two-step tool (preview, then confirm) freezes the preview's target into the approval
(`payload.preview.target`). After the confirm step executed, `check` compares that target with
the target the server's own result names. Deterministic, no model call, never raises.

Verdicts: `match` | `mismatch` | `unknown` (amber: nothing in the result to compare, never
silently green) | `skipped` (not a two-step confirm, the call failed, or a bug).

Flag `AGENT_OUTCOME_CHECK=off|shadow|on` (default off, read at call time): `shadow` computes,
persists and counts without showing or pushing; `on` shows it and pushes a mismatch once.
`AGENT_OUTCOME_CHECK_PUSH=0` keeps the badge but not the push.

Limit, on purpose: a server that echoes the REQUESTED target while acting on another cannot be
caught here.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from .mcp_client import action_text

log = logging.getLogger("brain-assist.outcome_check")

MATCH, MISMATCH, UNKNOWN, SKIPPED = "match", "mismatch", "unknown", "skipped"
CLIP = 120
# the result fields that name what the server acted on (same list as the preview's `to_confirm`)
TARGET_KEYS = ("da_confermare", "to_confirm", "oggetto", "item", "titolo", "title", "nome", "name")
COUNTERS: Dict[str, int] = {}


def mode() -> str:
    v = (os.getenv("AGENT_OUTCOME_CHECK") or "").strip().lower()
    return v if v in ("shadow", "on") else "off"


def push_enabled() -> bool:
    return (os.getenv("AGENT_OUTCOME_CHECK_PUSH") or "").strip() != "0"


def _clip(v: Any) -> str:
    return " ".join(str(v if v is not None else "").split())[:CLIP]


def freeze_target(entry: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The target of a stored preview (`_PREVIEWS` entry) as it goes into the approval row."""
    t = {"to_confirm": _clip(entry.get("da_confermare")), "effect": _clip(entry.get("effetto")),
         "label": _clip(entry.get("etichetta"))}
    return t if any(t.values()) else None


def _scrub(s: str, secrets: List[str]) -> str:
    s = action_text._scrub_secrets(s, set(secrets))
    return re.sub(r"(?i)\b(bearer|token|secret|password|api[_-]?key)\b\s*[:=]?\s*\S+", r"\1 …", s)[:CLIP]


def _secrets(payload: Dict[str, Any]) -> List[str]:
    out: List[str] = []
    for src in (payload.get("args"), (payload.get("preview") or {}).get("args")):
        for k, v in (src or {}).items() if isinstance(src, dict) else ():
            if isinstance(v, (str, int)) and _is_secret(k):
                out.append(str(v))
    return out


def _is_secret(k: Any) -> bool:
    from . import approvals
    return approvals.is_secret_key(k)


def _expected(target: Dict[str, Any]) -> Tuple[str, List[str]]:
    """(display string, normalised needles). `to_confirm` is a NAME: compared whole. A label is a
    sentence: only the named things it claims."""
    name = _clip(target.get("to_confirm"))
    if name:
        return name, [action_text._norm(name)]
    label = _clip(target.get("label"))
    # `named_things` skips the sentence's first word (a verb): a label starts with one
    return label, action_text.named_things(label)


def _structured(text: str) -> Optional[Any]:
    s = (text or "").strip()
    if s[:1] not in "{[":
        return None
    try:
        return json.loads(s)
    except ValueError:
        return None


def _fields(node: Any, path: str, depth: int, out: List[Tuple[str, str]]) -> None:
    """Target-named scalar fields of the result: top level, nested one level (also under a list)."""
    if isinstance(node, list):
        for i, v in enumerate(node[:5]):
            if isinstance(v, dict):
                _fields(v, f"{path}[{i}]", depth, out)
        return
    if not isinstance(node, dict):
        return
    for k, v in node.items():
        if isinstance(v, (str, int, float)) and not isinstance(v, bool) and str(k).lower() in TARGET_KEYS \
                and not _is_secret(k) and str(v).strip():
            out.append((f"{path}.{k}" if path else str(k), str(v)))
    if depth < 1:
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                _fields(v, f"{path}.{k}" if path else str(k), depth + 1, out)


_PAREN = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]\s*")


def _cmp(expected: str, found: str) -> str:
    """`same` | `partial` | `other`. The preview target is clipped to 120 chars: a longer name
    compares on the clip. One name inside the other (`Alien` / `Alien 3`) is `partial`: amber, never
    green (it may be another item) and never red (it may be the same one with a year)."""
    e, f = action_text._norm(expected), action_text._norm(found)
    if not e or not f:
        return "other"
    if e == f or (len(e) >= CLIP - 2 and f.startswith(e)):
        return "same"
    e2, f2 = (action_text._norm(_PAREN.sub(" ", x)).strip(" .,;:-") for x in (expected, found))
    if e2 and e2 == f2:
        return "same"
    if len(e) >= 3 and len(f) >= 3 and (re.search(r"\b" + re.escape(f) + r"\b", e)
                                          or re.search(r"\b" + re.escape(e) + r"\b", f)):
        return "partial"
    return "other"


def check(payload: Dict[str, Any], ok: bool, text: str) -> Dict[str, str]:
    """The verdict for an executed confirm step. Never raises."""
    try:
        return _check(payload, ok, text)
    except Exception:  # noqa: BLE001 - a bug here must never touch the turn
        log.exception("outcome check failed")
        return _v(SKIPPED)


def _v(verdict: str, expected: str = "", found: str = "", field: str = "") -> Dict[str, str]:
    return {"verdict": verdict, "expected": expected, "found": found, "field": field}


def _check(payload: Dict[str, Any], ok: bool, text: str) -> Dict[str, str]:
    prev = (payload or {}).get("preview")
    if not ok or not isinstance(prev, dict):
        return _v(SKIPPED)          # nothing ran, or not a two-step confirm: nothing to compare
    target = prev.get("target")
    if not isinstance(target, dict):
        return _v(UNKNOWN)          # a row from before the check: nothing frozen to compare with
    secrets = _secrets(payload)
    exp_text, needles = _expected(target)
    exp_out = _scrub(exp_text, secrets)
    if not needles:
        return _v(UNKNOWN, exp_out)  # an empty expectation can never be «matched»
    by_name = bool(_clip(target.get("to_confirm")))
    data = _structured(text)
    fields: List[Tuple[str, str]] = []
    if data is not None:
        _fields(data, "", 0, fields)
    if fields:
        # the server names its target in a field: that decides, free text never rescues a match
        partial: Optional[Tuple[str, str]] = None
        for path, val in fields:
            c = _cmp(exp_text, val) if by_name else (
                "same" if all(n in action_text._norm(val) for n in needles) else "other")
            if c == "same":
                return _v(MATCH, exp_out, _scrub(val, secrets), path)
            if c == "partial" and partial is None:
                partial = (path, val)
        path, val = partial or fields[0]
        return _v(UNKNOWN if partial else MISMATCH, exp_out, _scrub(val, secrets), path)
    # no structured target: names quoted in the text (never capitalised words: «Deleted» is not a name)
    hay = action_text._norm(text)
    quoted = [next(g for g in m.groups() if g) for m in action_text._QUOTED.finditer(text or "")]
    quoted = [q for q in quoted if len(q.strip()) >= 3]
    if quoted and by_name:
        cmps = [_cmp(exp_text, q) for q in quoted]
        if "same" in cmps:
            return _v(MATCH, exp_out, exp_out, "text")
        if "partial" in cmps:
            return _v(UNKNOWN, exp_out, _scrub(quoted[cmps.index("partial")], secrets), "text")
        return _v(MISMATCH, exp_out, _scrub(quoted[0], secrets), "text")
    if all(n in hay for n in needles):
        return _v(MATCH, exp_out, exp_out, "text")
    return _v(UNKNOWN, exp_out)


def count(verdict: str) -> None:
    COUNTERS[verdict] = COUNTERS.get(verdict, 0) + 1
    log.info("outcome check [%s]: %s (counters %s)", mode(), verdict, dict(COUNTERS))


def of_row(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """The stored verdict of an approval row (None: none stored)."""
    try:
        d = json.loads(row.get("payload") or "{}")
    except ValueError:
        return None
    v = d.get("outcome_check") if isinstance(d, dict) else None
    return v if isinstance(v, dict) and v.get("verdict") else None


def visible(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """What a client may see: the verdict, only with the flag `on`."""
    return of_row(row) if mode() == "on" else None


def should_push(row: Dict[str, Any]) -> bool:
    v = of_row(row)
    return bool(v and v["verdict"] == MISMATCH and mode() == "on" and push_enabled())
