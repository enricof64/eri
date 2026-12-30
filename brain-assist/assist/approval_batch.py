# SPDX-License-Identifier: MPL-2.0
"""Batch approvals and the readable outcome (SPEC section «batch approvals»).

Many pending approvals of the SAME conversation (or ERI Code session), the SAME
agent and the SAME tool class are shown as ONE card and decided with ONE call.
The person still sees and decides every item: nothing is approved that was not
listed, with its own id, nonce and fingerprint.

This module holds the deterministic rules (never a model):

* `classify` - may this request ever join a group (`no_batch` list) and under
  which key; which items are `higher` risk;
* `fingerprint` - the short hash of what the item will do (the stored frozen
  action), echoed back by the client so a changed action is never approved;
* `display_of` - the compact, human outcome of an executed approval
  (`summary`, `status`, `fields`), derived from arbitrary tool JSON when the
  tool declares no `display` of its own.

Values are never read by the policy engine of §225; here they are read ONLY to
refuse (`no_batch`) or to flag (`higher`), never to widen anything.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

BATCH_MAX = 50                 # items per decision call and per group
GROUP_JOIN_WINDOW_S = 900.0    # a request joins a group only while one member is still pending
GROUP_ROWS_PER_WINDOW = 100    # rows that joined a group, per person, per approvals window
BATCH_CALLS_PER_MIN = 20       # decision calls per person per minute

# Kinds that are NEVER batched: they act on the host, on credentials, on a
# browser session, on code or accounts, or are a generic UI card.
NO_BATCH_KINDS = ("ops", "credential", "architect", "browser", "code_task", "code_project", "ui_action",
                  "tickets", "interview", "terapia", "mail_intake_tx", "finance_write", "project_link_folder", "finance_source_switch", "finance_portfolio_switch")

# Tool-name classes that need an individual confirmation (money, destruction,
# sending from a personal mailbox / publishing, credentials and access, host
# or system changes, shell). Derived from the §225 `never` list, narrowed: the
# generic write verbs (create, add, update, set, import, sync, confirm...) are
# NOT here, otherwise nothing would ever be batchable. English, Italian, French.
NO_BATCH_NAME_RX = re.compile(
    r"(pay|pag[ao]|buy|acquist|purchase|order|checkout|transfer|bonific|refund|rimbors|donat|"
    r"withdraw|payout|subscribe|abbonam|"
    r"delete|remove|removal|rimoz|elimin|cancell|suppr|purge|wipe|drop|destroy|trash|forget|erase|"
    r"truncate|revoke|reset|format|kill|terminat|"
    r"send|invi[ao]|reply|rispond|forward|inoltr|mail|post(?!a)|publish|pubblic|share|condivid|"
    r"tweet|message|sms|whatsapp|notify|"
    r"password|credential|secret|token|login|logout|grant|permission|oauth|invite|"
    r"install|deploy|restart|reboot|shutdown|migrate|push|merge|exec|shell|command)", re.I)
# a confirm step carries a token argument: `token` in the tool NAME is not the argument
_NAME_TOKEN_OK = re.compile(r"confirm|conferm", re.I)

MONEY_KEY_RX = re.compile(r"(^|_)(amount|price|prezzo|importo|cost|costo|total|totale|iban|euro|eur|usd|"
                          r"currency|valuta|payment|pagamento)($|_)", re.I)


def _norm(*parts: Any) -> str:
    return "|".join(str(p or "") for p in parts)


def no_batch_reason(kind: str, verb: str, arg: str, destructive: bool = False,
                    payload: Optional[Dict[str, Any]] = None) -> str:
    """Why this request can never be in a group ('' = it may)."""
    kind = kind or "ops"
    if kind in NO_BATCH_KINDS:
        return f"kind:{kind}"
    if destructive:
        return "destructive"
    if kind == "code":
        # ERI Code: not grouped. The runner blocks on each approval (one at a time per session) and
        # the tool name is not part of the stored request; revisit when parallel approvals exist.
        return "code:not_grouped"
    if kind == "mcp":
        name = str(arg or "")
        probe = _NAME_TOKEN_OK.sub("", name)
        m = NO_BATCH_NAME_RX.search(probe)
        if m:
            return f"name:{m.group(1).lower()}"
        return ""
    return f"kind:{kind}"


def fingerprint(kind: str, verb: str, arg: str, payload_json: Optional[str], label: str = "") -> str:
    """16 hex chars of what the item will do: the frozen payload (secrets are
    inside it and hashed, never shown) plus the class and the label the person
    reads. The client echoes it back; a mismatch means the item changed."""
    raw = _norm(kind, verb, arg, payload_json or "", label)
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:16]


def risk_of(params: Any, arg: str, group_first_arg: Optional[str]) -> str:
    """`higher` for an item that deserves its own look inside a group: a money
    field, or a tool class different from the group's first item (a group
    declared by `batch_key`). Everything else is `normal`."""
    if isinstance(params, dict) and any(MONEY_KEY_RX.search(str(k)) for k in params):
        return "higher"
    if group_first_arg is not None and arg != group_first_arg:
        return "higher"
    return "normal"


def group_key(owner: str, space: str, scope_id: str, agent: str, kind: str, bkey: str) -> str:
    return hashlib.sha256(_norm(owner, space, scope_id, agent, kind, bkey).encode()).hexdigest()[:24]


# ── readable outcome ────────────────────────────────────────────────────────

DISPLAY_STATUS = ("done", "requested", "failed", "partial")
# `display.type == "progress_list"`: a live list with one status per item. Closed, ORDERED
# vocabulary (display order of attention rows: PROGRESS_ATTENTION).
PROGRESS_STATUSES = ("queued", "searching", "found", "not_found", "downloading", "importing", "done",
                     "failed", "skipped", "needs_action")
PROGRESS_ATTENTION = ("failed", "needs_action", "not_found")   # shown first / highlighted
PROGRESS_ACTIVE = ("searching", "downloading", "importing")      # the only ones that animate
PROGRESS_MAX_ITEMS = 200
_DONE_WORDS = ("done", "ok", "success", "completed", "fatto", "eseguito")
_REQ_WORDS = ("requested", "richiesto", "queued", "in_coda", "accodato", "pending", "started", "avviato")
_FAIL_WORDS = ("failed", "error", "errore", "fallito", "ko")
_PARTIAL_WORDS = ("partial", "parziale")
_STATUS_KEYS = ("esito", "status", "stato", "result", "outcome")
_SUMMARY_KEYS = ("summary", "riepilogo", "message", "messaggio", "nota", "note")
_FIELD_CAP = 12
_VALUE_CAP = 400


def _label(key: str) -> str:
    k = str(key).replace("_", " ").strip()
    return (k[:1].upper() + k[1:])[:60]


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (dict, list)):
        try:
            v = json.dumps(v, ensure_ascii=False)
        except (TypeError, ValueError):
            v = str(v)
    return " ".join(str(v).split())[:_VALUE_CAP]


def _status_from(word: Any, ok: bool) -> str:
    w = str(word or "").strip().lower()
    if w in _PARTIAL_WORDS:
        return "partial"
    if w in _REQ_WORDS:
        return "requested"
    if w in _FAIL_WORDS:
        return "failed"
    if w in _DONE_WORDS:
        return "done"
    return "done" if ok else "failed"


def clean_progress(d: Any) -> Optional[Dict[str, Any]]:
    """A `progress_list` display, sanitized: closed status vocabulary (an unknown status is
    `queued`), capped lengths, `progress` clamped to 0..1, unique ids. None when malformed."""
    if not isinstance(d, dict) or d.get("type") != "progress_list" or not isinstance(d.get("items"), list):
        return None
    items, seen = [], set()
    for i, it in enumerate(d["items"][:PROGRESS_MAX_ITEMS]):
        if not isinstance(it, dict):
            continue
        iid = " ".join(str(it.get("id", i)).split())[:64] or str(i)
        if iid in seen:
            continue
        seen.add(iid)
        o: Dict[str, Any] = {"id": iid, "label": _value(it.get("label", ""))[:120],
                             "status": it.get("status") if it.get("status") in PROGRESS_STATUSES else "queued"}
        for k, n in (("sublabel", 120), ("detail", 300)):
            if it.get(k) not in (None, ""):
                o[k] = _value(it[k])[:n]
        pr = it.get("progress")
        if isinstance(pr, (int, float)) and not isinstance(pr, bool):
            o["progress"] = max(0.0, min(1.0, float(pr)))
        items.append(o)
    out: Dict[str, Any] = {"type": "progress_list", "title": _value(d.get("title", ""))[:120], "items": items}
    if d.get("summary") not in (None, ""):
        out["summary"] = _value(d["summary"])[:300]
    return out


def display_of(result: Any, ok: bool, fallback_summary: str = "") -> Dict[str, Any]:
    """`{summary, status, fields[{label, value}]}` for an executed approval.

    A tool may declare its own: a top-level `display` object in its JSON result
    (`summary`, `status` done|requested|failed|partial, `fields`). Otherwise the
    view is derived from the JSON: the status word (`esito`/`status`...), the
    first sentence-like field as summary and the remaining scalar fields as
    rows. Never the raw JSON; the raw result stays in `result` («technical
    details»). Secret-looking keys are left out."""
    from . import approvals
    data: Any = result
    if isinstance(result, str):
        s = result.strip()
        if s[:1] in "{[":
            try:
                data = json.loads(s)
            except ValueError:
                data = None
        else:
            data = None
    out: Dict[str, Any] = {"summary": (fallback_summary or "")[:300],
                           "status": "done" if ok else "failed", "fields": []}
    if not isinstance(data, dict):
        if isinstance(result, str) and result.strip() and not out["summary"]:
            out["summary"] = " ".join(result.split())[:300]
        return out
    d = data.get("display")
    if isinstance(d, dict) and d.get("type") == "progress_list":
        pl = clean_progress(d)
        if pl:
            counts = {st: sum(1 for x in pl["items"] if x["status"] == st) for st in PROGRESS_STATUSES}
            bad = counts["failed"] + counts["not_found"] + counts["needs_action"]
            pl["status"] = ("failed" if pl["items"] and bad == len(pl["items"]) else
                            "partial" if bad else
                            "requested" if any(counts[x] for x in ("queued",) + PROGRESS_ACTIVE) else "done")
            pl["fields"] = []
            pl["summary"] = pl.get("summary") or fallback_summary[:300]
            return pl
    if isinstance(d, dict):
        out["summary"] = _value(d.get("summary") or out["summary"])[:300]
        out["status"] = _status_from(d.get("status"), ok) if d.get("status") else out["status"]
        flds = d.get("fields")
        if isinstance(flds, list):
            for f in flds[:_FIELD_CAP]:
                if isinstance(f, dict) and f.get("label") not in (None, ""):
                    out["fields"].append({"label": _label(f["label"]), "value": _value(f.get("value", ""))})
        return out
    status_word = next((data[k] for k in _STATUS_KEYS if isinstance(data.get(k), (str, bool)) ), None)
    out["status"] = _status_from(status_word, ok) if status_word is not None else out["status"]
    summary = next((str(data[k]) for k in _SUMMARY_KEYS if isinstance(data.get(k), str) and data[k].strip()), "")
    if summary:
        out["summary"] = " ".join(summary.split())[:300]
    used = set(_STATUS_KEYS) | set(_SUMMARY_KEYS)
    for k, v in data.items():
        if len(out["fields"]) >= _FIELD_CAP:
            break
        if k in used or approvals.is_secret_key(k) or v in (None, "", [], {}):
            continue
        out["fields"].append({"label": _label(k), "value": _value(v)})
    return out
