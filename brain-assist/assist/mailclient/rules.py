# SPDX-License-Identifier: MPL-2.0
"""ERI-side mail rules (SPEC §941.5B): deterministic, previewed before they run, never destructive.

A rule is a plain JSON object `{id, name, enabled, order, when, then, stop, target, created_at}` kept in the mailbox's own store.
* `when` is an AND/OR tree of leaf conditions over the fields the store already has (sender, recipient, list-id, subject, snippet,
  size, attachments, age, the §820 triage label, container, read state). **No condition reads the message body and none is
  evaluated by a model.** A text match is a plain `is | contains | starts | glob` (`*` and `?` only: there is no regular
  expression to make a rule slow or to attack).
* `then` is a list of SAFE actions: `label`, `move`, `archive`, `mark_read`, `star`, `snooze`. **Deleting, trashing, forwarding
  and replying are not rule actions, and the validator says so.** `stop` ends the evaluation for that message.
* A rule is created **disabled**; it can only be enabled after its CURRENT text was previewed (the preview stores a hash).
* At `connect` depth (writes off) a rule changes only what ERI itself shows: labels and snoozes are local tags, nothing is written
  at the provider and no list state is changed. With writes on (all three conditions of `write/actions.py`) the other actions go to
  the provider FIRST and are undoable as one batch.
Mail text appears in a preview sample only (shown to the person, never logged).
"""
from __future__ import annotations

import fnmatch  # noqa: F401 - documents that globs are fnmatch-like; the matcher below is our own, anchored and linear
import hashlib
import json
import re
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

TARGETS = ("eri", "provider")
FIELDS = ("sender", "sender_domain", "sender_name", "recipient", "list_id", "subject", "snippet", "size", "attachments",
          "attachment_name", "age_days", "triage", "ai_label", "container", "read", "starred")
TEXT_FIELDS = {"sender", "sender_domain", "sender_name", "recipient", "list_id", "subject", "snippet", "attachment_name", "container"}
TEXT_OPS = ("is", "contains", "starts", "glob")
NUM_FIELDS = {"size", "age_days", "attachments"}
NUM_OPS = ("gt", "lt", "is")
BOOL_FIELDS = {"read", "starred"}
TRIAGE = ("people", "transactional", "notification", "newsletter", "promo", "spam", "unknown")
AI_LABELS = ("needs_reply", "important", "newsletter", "updates", "promotions", "fyi", "phishing_suspected")   # the M6 layer, ai/triage.py
ACTIONS = ("label", "move", "archive", "mark_read", "star", "snooze")
LOCAL_ACTIONS = ("label", "snooze")                     # what a rule may do at `connect` depth
REFUSED = ("trash", "delete", "spam", "forward", "reply", "auto_reply", "notify", "route_to_agent", "forward_proposal", "skip_rag")
MAX_RULES, MAX_LEAVES, MAX_DEPTH, MAX_THEN = 100, 20, 4, 6


class RuleError(Exception):
    def __init__(self, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.code, self.extra = code, extra


# ── validation ─────────────────────────────────────────────────────────────

def _text(v: Any, n: int = 200) -> str:
    return " ".join(str(v or "").split())[:n]


def _leaf(raw: Dict[str, Any]) -> Dict[str, Any]:
    f, op, val = raw.get("field"), raw.get("op"), raw.get("value")
    if f not in FIELDS:
        raise RuleError("mail.rule_bad_condition", f"unknown condition «{_text(f, 30)}»: no condition reads the message body")
    if f in TEXT_FIELDS:
        if op not in TEXT_OPS or not _text(val):
            raise RuleError("mail.rule_bad_condition", f"{f}: use is, contains, starts or glob with a text")
        return {"field": f, "op": op, "value": _text(val), "not": raw.get("not") is True}
    if f in NUM_FIELDS:
        try:
            n = int(val)
        except (TypeError, ValueError):
            raise RuleError("mail.rule_bad_condition", f"{f}: give a whole number") from None
        if op not in NUM_OPS or n < 0 or n > 10 ** 12:
            raise RuleError("mail.rule_bad_condition", f"{f}: use gt, lt or is with a positive number")
        return {"field": f, "op": op, "value": n, "not": raw.get("not") is True}
    if f in BOOL_FIELDS:
        return {"field": f, "op": "is", "value": bool(val), "not": False}
    if f == "ai_label":                                                 # the verdict of the live smart inbox (the person's own opt-in), never the text
        if val not in AI_LABELS:
            raise RuleError("mail.rule_bad_condition", "ai_label: one of " + ", ".join(AI_LABELS))
        return {"field": f, "op": "is", "value": val, "not": raw.get("not") is True}
    if val not in TRIAGE:                                               # triage
        raise RuleError("mail.rule_bad_condition", "triage: one of " + ", ".join(TRIAGE))
    return {"field": f, "op": "is", "value": val, "not": raw.get("not") is True}


def _tree(raw: Any, depth: int, count: List[int]) -> Dict[str, Any]:
    if depth > MAX_DEPTH or not isinstance(raw, dict):
        raise RuleError("mail.rule_too_deep", "the conditions are nested too deeply")
    for k in ("all", "any"):
        if k in raw:
            kids = raw[k]
            if not isinstance(kids, list) or not kids or len(kids) > MAX_LEAVES:
                raise RuleError("mail.rule_bad_condition", "a group needs at least one condition")
            return {k: [_tree(x, depth + 1, count) for x in kids]}
    count[0] += 1
    if count[0] > MAX_LEAVES:
        raise RuleError("mail.rule_too_many", f"at most {MAX_LEAVES} conditions")
    return _leaf(raw)


def _then(raw: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw, list) or not raw or len(raw) > MAX_THEN:
        raise RuleError("mail.rule_bad_action", f"give 1 to {MAX_THEN} actions")
    out = []
    for a in raw:
        name = (a or {}).get("action") if isinstance(a, dict) else None
        if name in REFUSED:
            raise RuleError("mail.rule_action_refused", f"«{name}» is not available to rules: deleting, forwarding and replying are only ever "
                            "done by you, one at a time")
        if name not in ACTIONS:
            raise RuleError("mail.rule_bad_action", "unknown action")
        tgt = _text(a.get("target"), 120)
        if name in ("label", "move") and not tgt:
            raise RuleError("mail.rule_bad_action", f"{name} needs a target")
        if name == "snooze":
            try:
                days = int(a.get("target"))
            except (TypeError, ValueError):
                raise RuleError("mail.rule_bad_action", "snooze needs a number of days (1-90)") from None
            if not 1 <= days <= 90:
                raise RuleError("mail.rule_bad_action", "snooze needs a number of days (1-90)")
            tgt = str(days)
        out.append({"action": name, **({"target": tgt} if name in ("label", "move", "snooze") else {})})
    return out


def validate(raw: Any, *, rid: Optional[str] = None) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        raise RuleError("mail.rule_bad", "a rule is an object")
    name = _text(raw.get("name"), 80)
    if not name:
        raise RuleError("mail.rule_bad", "give the rule a name")
    target = raw.get("target", "eri")
    if target not in TARGETS:
        raise RuleError("mail.rule_bad", "target is eri or provider")
    return {"id": rid or raw.get("id") or "r" + secrets.token_hex(6), "name": name, "enabled": False,
            "when": _tree(raw.get("when"), 0, [0]), "then": _then(raw.get("then")), "stop": raw.get("stop") is True,
            "target": target, "created_at": int(raw.get("created_at") or time.time())}


def digest(rule: Dict[str, Any]) -> str:
    body = {k: rule[k] for k in ("when", "then", "stop", "target")}
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:20]


# ── evaluation ─────────────────────────────────────────────────────────────

def _glob(pat: str, s: str) -> bool:
    """`*` any run, `?` one character, everything else literal, anchored, case-insensitive. Linear: no backtracking explosion
    (the pattern is split on `*` and matched piece by piece)."""
    pat, s = pat.lower(), s.lower()
    parts = pat.split("*")

    def piece(p: str, t: str, at: int) -> int:
        n = len(p)
        for i in range(at, len(t) - n + 1):
            if all(c == "?" or c == t[i + k] for k, c in enumerate(p)):
                return i
        return -1
    if len(parts) == 1:
        return len(pat) == len(s) and all(c == "?" or c == s[i] for i, c in enumerate(pat))
    first, last = parts[0], parts[-1]
    if len(s) < len(first) + len(last) or not all(c == "?" or c == s[i] for i, c in enumerate(first)):
        return False
    pos = len(first)
    for mid in parts[1:-1]:
        if not mid:
            continue
        i = piece(mid, s, pos)
        if i < 0:
            return False
        pos = i + len(mid)
    tail_start = len(s) - len(last)
    return tail_start >= pos and all(c == "?" or c == s[tail_start + i] for i, c in enumerate(last))


def _values(item: Dict[str, Any], field: str, now: float) -> List[Any]:
    f = item.get("from") or {}
    addr = str(f.get("addr") or "").lower()
    if field == "sender":
        return [addr]
    if field == "sender_domain":
        return [addr.rpartition("@")[2]]
    if field == "sender_name":
        return [str(f.get("name") or "")]
    if field == "recipient":
        return [str(x) for x in list(item.get("to") or []) + list(item.get("cc") or [])]
    if field == "list_id":
        return [str(item.get("list_id") or "")]
    if field == "subject":
        return [str(item.get("subject") or "")]
    if field == "snippet":
        return [str(item.get("snippet") or "")]
    if field == "size":
        return [int(item.get("size") or 0)]
    if field == "attachments":
        return [len(item.get("attachments") or [])]
    if field == "attachment_name":
        return [str(a.get("name") or "") for a in item.get("attachments") or []]
    if field == "age_days":
        try:
            from datetime import datetime
            return [int((now - datetime.fromisoformat(item["date"]).timestamp()) // 86400)]
        except (KeyError, ValueError):
            return [0]
    if field == "triage":
        return [str((item.get("triage") or {}).get("label") or "unknown")]
    if field == "ai_label":
        return [str((item.get("ai") or {}).get("label") or "")]
    if field == "container":
        return [str(c) for c in item.get("containers") or []]
    if field == "read":
        return ["seen" in (item.get("flags") or [])]
    if field == "starred":
        return ["flagged" in (item.get("flags") or [])]
    return []


def _hit(leaf: Dict[str, Any], item: Dict[str, Any], now: float) -> bool:
    vals = _values(item, leaf["field"], now)
    op, want = leaf["op"], leaf["value"]
    if leaf["field"] in NUM_FIELDS:
        r = any((v > want) if op == "gt" else (v < want) if op == "lt" else v == want for v in vals)
    elif leaf["field"] in BOOL_FIELDS:
        r = any(bool(v) == bool(want) for v in vals)
    elif leaf["field"] in ("triage", "ai_label"):
        r = any(v == want for v in vals)
    else:
        w = str(want).lower()
        r = any((w == str(v).lower()) if op == "is" else (w in str(v).lower()) if op == "contains"
                else str(v).lower().startswith(w) if op == "starts" else _glob(w, str(v)) for v in vals)
    return (not r) if leaf.get("not") else r


def matches(tree: Dict[str, Any], item: Dict[str, Any], now: Optional[float] = None) -> bool:
    now = now or time.time()
    if "all" in tree:
        return all(matches(t, item, now) for t in tree["all"])
    if "any" in tree:
        return any(matches(t, item, now) for t in tree["any"])
    return _hit(tree, item, now)


def plan(rules: List[Dict[str, Any]], item: Dict[str, Any], now: Optional[float] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """The `(rule id, action)` list for one message: rules in `order`, labels accumulate, the FIRST move wins, `stop` ends it."""
    out: List[Tuple[str, Dict[str, Any]]] = []
    moved = False
    for r in rules:
        if not r.get("enabled") or r.get("target") != "eri" or not matches(r["when"], item, now):
            continue
        for a in r["then"]:
            if a["action"] == "move":
                if moved:
                    continue
                moved = True
            out.append((r["id"], a))
        if r.get("stop"):
            break
    return out


# ── the store of rules ──────────────────────────────────────────────────────

def listing(st: Any) -> List[Dict[str, Any]]:
    out = []
    for r in st.meta.execute("SELECT * FROM rule ORDER BY ord, rowid"):
        d = json.loads(r["doc"])
        d.update(order=int(r["ord"]), runs=int(r["ran"]), touched=int(r["touched"]), previewed=bool(r["previewed"]) and _prev(st, d["id"]) == digest(d))
        out.append(d)
    return out


def _prev(st: Any, rid: str) -> str:
    r = st.get_state("rule_prev_" + rid)
    return r


def get(st: Any, rid: str) -> Dict[str, Any]:
    for r in listing(st):
        if r["id"] == rid:
            return r
    raise RuleError("mail.rule_not_found", "no such rule")


def save(st: Any, rule: Dict[str, Any]) -> Dict[str, Any]:
    n = st.meta.execute("SELECT COUNT(*) FROM rule").fetchone()[0]
    ex = st.meta.execute("SELECT ord FROM rule WHERE id=?", (rule["id"],)).fetchone()
    if ex is None and n >= MAX_RULES:
        raise RuleError("mail.rule_too_many", f"at most {MAX_RULES} rules")
    doc = json.dumps({k: rule[k] for k in ("id", "name", "enabled", "when", "then", "stop", "target", "created_at")}, sort_keys=True)
    if ex is None:
        st.meta.execute("INSERT INTO rule(id, ord, doc) VALUES (?,?,?)", (rule["id"], n, doc))
    else:
        st.meta.execute("UPDATE rule SET doc=?, previewed=0 WHERE id=?", (doc, rule["id"]))
    st.meta.commit()
    return get(st, rule["id"])


def replace(st: Any, rid: str, raw: Any) -> Dict[str, Any]:
    old = get(st, rid)
    new = validate(raw, rid=rid)
    new["created_at"] = old["created_at"]
    new["enabled"] = False                                              # an edited rule is disabled until it is previewed again
    return save(st, new)


def delete(st: Any, rid: str) -> None:
    get(st, rid)
    st.meta.execute("DELETE FROM rule WHERE id=?", (rid,))
    st.meta.commit()


def set_enabled(st: Any, rid: str, on: bool) -> Dict[str, Any]:
    r = get(st, rid)
    if on and not r["previewed"]:
        raise RuleError("mail.rule_preview_needed", "see what this rule would do (Preview) before you turn it on")
    r["enabled"] = on
    return save_keep_preview(st, r)


def save_keep_preview(st: Any, rule: Dict[str, Any]) -> Dict[str, Any]:
    doc = json.dumps({k: rule[k] for k in ("id", "name", "enabled", "when", "then", "stop", "target", "created_at")}, sort_keys=True)
    st.meta.execute("UPDATE rule SET doc=? WHERE id=?", (doc, rule["id"]))
    st.meta.commit()
    return get(st, rule["id"])


def reorder(st: Any, ids: List[str]) -> List[Dict[str, Any]]:
    have = [r["id"] for r in listing(st)]
    if sorted(ids) != sorted(have):
        raise RuleError("mail.rule_order", "give every rule once")
    for i, rid in enumerate(ids):
        st.meta.execute("UPDATE rule SET ord=? WHERE id=?", (i, rid))
    st.meta.commit()
    return listing(st)


def mark_previewed(st: Any, rule: Dict[str, Any]) -> None:
    st.set_state(**{"rule_prev_" + rule["id"]: digest(rule)})
    st.meta.execute("UPDATE rule SET previewed=1 WHERE id=?", (rule["id"],))
    st.meta.commit()


def bump(st: Any, rid: str, touched: int) -> None:
    st.meta.execute("UPDATE rule SET ran=ran+1, touched=touched+? WHERE id=?", (touched, rid))
    st.meta.commit()


# ── preview and apply ───────────────────────────────────────────────────────

def preview_items(rule: Dict[str, Any], items: List[Dict[str, Any]], *, sample: int = 8, writes: bool = False) -> Dict[str, Any]:
    """«This rule would touch N messages: A archived, B labelled». `writes=False` marks the actions that need provider writes as
    `needs_organise` (they would not be applied at `connect` depth). The sample is shown to the person, never logged."""
    probe = dict(rule, enabled=True, target="eri")
    by: Dict[str, int] = {}
    hit = []
    for it in items:
        if matches(probe["when"], it):
            hit.append(it)
            for a in probe["then"]:
                by[a["action"]] = by.get(a["action"], 0) + 1
    return {"checked": len(items), "would_touch": len(hit), "by_action": by,
            "needs_organise": [] if writes else sorted(a for a in by if a not in LOCAL_ACTIONS),
            "sample": [{"id": i["id"], "from": (i.get("from") or {}).get("addr", ""), "subject": str(i.get("subject") or "")[:80],
                        "date": i.get("date", "")} for i in hit[:sample]]}


FORMAT = "eri.mail.rules/v1"


def export(st: Any) -> Dict[str, Any]:
    rules = [{k: r[k] for k in ("id", "name", "when", "then", "stop", "target")} for r in listing(st)]
    return {"format": FORMAT, "rules": rules}


def import_plan(st: Any, doc: Any) -> Dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("rules"), list):
        raise RuleError("mail.rule_import", "this is not an ERI rules file")
    have = {r["id"] for r in listing(st)}
    create, replace_, bad = [], [], []
    clean = []
    for raw in doc["rules"][:MAX_RULES]:
        try:
            rid = str((raw or {}).get("id") or "") if isinstance(raw, dict) else ""
            r = validate(dict(raw, enabled=False), rid=rid if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", rid) else None)
        except RuleError as e:
            bad.append({"name": _text((raw or {}).get("name") if isinstance(raw, dict) else "", 60), "code": e.code})
            continue
        (replace_ if r["id"] in have else create).append(r["name"])
        clean.append(r)
    return {"would_create": create, "would_replace": replace_, "conflicts": bad, "_rules": clean}


def import_commit(st: Any, rules: List[Dict[str, Any]]) -> int:
    for r in rules:
        r["enabled"] = False                                            # always disabled on import
        save(st, r)
    return len(rules)
