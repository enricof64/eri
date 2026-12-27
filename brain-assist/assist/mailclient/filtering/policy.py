# SPDX-License-Identifier: MPL-2.0
"""The per-mailbox filter policy: what the person chose, validated, with defaults that change NOTHING.

    mode        tag_only (default) | sort        sort = move junk into a dedicated folder, never delete
    notify      all (default) | important_only | none
    on_unknown  notify (default) | silent        what a push does when the verdict is not ready after the bounded wait
    sort_labels which kinds of mail `sort` moves: any of spam, promotions, newsletter, updates (default: spam). Suspected phishing
                always goes to its own folder in `sort` mode, when that folder is set.
    folders     the provider folder id of each target (junk, bulk, phishing). ERI never creates a folder: an unset or missing one
                means that kind is not moved. A trash or spam folder is refused: providers purge those on their own.
    always_notify / never_notify   senders and domains, kept as HASHES (the app shows them as ids, never as text)
    live_notify / live_sort        the person's flip from SHADOW (log what would happen) to LIVE. Off until they say so. Flipping `live_sort`
                                   stamps `live_sort_at`: mail the filter saw before that moment is never swept up by the sort.
    shadow_days how many days of counts the report covers (1..90, default 14)
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List

from ... import mail_triage
from ...errors import ApiError
from . import db

MODES = ("tag_only", "sort")
NOTIFY = ("all", "important_only", "none")
UNKNOWN = ("notify", "silent")
SORTABLE = ("spam", "promotions", "newsletter", "updates")
DEFAULT: Dict[str, Any] = {"mode": "tag_only", "notify": "all", "on_unknown": "notify", "sort_labels": ["spam"],
                           "folders": {"junk": "", "bulk": "", "phishing": ""}, "always_notify": [], "never_notify": [],
                           "live_notify": False, "live_sort": False, "live_sort_at": 0, "shadow_days": 14}
FOLDER_KEYS = ("junk", "bulk", "phishing")
_ID = re.compile(r"^[A-Za-z0-9_.:~=/ -]{1,300}$")
_HASH = re.compile(r"^h:([0-9a-f]{24})$")
_ADDR = re.compile(r"^[a-z0-9._%+'-]{1,64}@[a-z0-9.-]{1,200}\.[a-z]{2,24}$")
_DOM = re.compile(r"^@?([a-z0-9.-]{1,200}\.[a-z]{2,24})$")
MAX_LIST = 200


def entry_of(raw: Any) -> Dict[str, str]:
    """`h:<hash>` (a kept entry coming back from GET), an address (a sender) or `@domain` / `domain` -> `{k, h}`. Else ValueError."""
    s = str(raw or "").strip().lower()
    m = _HASH.fullmatch(s)
    if m:
        return {"k": "?", "h": m.group(1)}
    if _ADDR.fullmatch(s):
        return {"k": "sender", "h": mail_triage.h(s)}
    m = _DOM.fullmatch(s)
    if m:
        return {"k": "domain", "h": mail_triage.h(m.group(1))}
    raise ValueError("not an address or a domain")


def _clean_list(raw: Any, old: List[Dict[str, str]]) -> List[Dict[str, str]]:
    if not isinstance(raw, list) or len(raw) > MAX_LIST:
        raise ApiError(422, "mail.filter_policy", f"give a list of at most {MAX_LIST} addresses or domains")
    kinds = {e["h"]: e["k"] for e in old}
    out: List[Dict[str, str]] = []
    for r in raw:
        try:
            e = entry_of(r)
        except ValueError:
            raise ApiError(422, "mail.filter_policy", "each entry is an address, a domain or an id this server gave back") from None
        if e["k"] == "?":
            e["k"] = kinds.get(e["h"], "sender")
        if e["h"] not in {x["h"] for x in out}:
            out.append(e)
    return out


def get(user: str, mailbox: str) -> Dict[str, Any]:
    d = db.policy_doc(user, mailbox)
    out = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in DEFAULT.items()}
    if d.get("mode") in MODES:
        out["mode"] = d["mode"]
    if d.get("notify") in NOTIFY:
        out["notify"] = d["notify"]
    if d.get("on_unknown") in UNKNOWN:
        out["on_unknown"] = d["on_unknown"]
    if isinstance(d.get("sort_labels"), list):
        out["sort_labels"] = [x for x in SORTABLE if x in d["sort_labels"]]
    if isinstance(d.get("folders"), dict):
        out["folders"] = {k: str(d["folders"].get(k) or "") for k in FOLDER_KEYS}
    for k in ("always_notify", "never_notify"):
        if isinstance(d.get(k), list):
            out[k] = [{"k": e.get("k", "sender"), "h": e["h"]} for e in d[k] if isinstance(e, dict) and re.fullmatch(r"[0-9a-f]{24}", str(e.get("h", "")))]
    for k in ("live_notify", "live_sort"):
        out[k] = d.get(k) is True
    try:
        out["live_sort_at"] = int(d.get("live_sort_at") or 0)
    except (TypeError, ValueError):
        pass
    try:
        out["shadow_days"] = max(1, min(90, int(d.get("shadow_days", 14))))
    except (TypeError, ValueError):
        pass
    return out


def public(p: Dict[str, Any]) -> Dict[str, Any]:
    """What GET returns: lists as `{kind, id}` (ids are hashes: the text of an address is never kept)."""
    out = dict(p)
    for k in ("always_notify", "never_notify"):
        out[k] = [{"kind": e["k"], "id": "h:" + e["h"]} for e in p[k]]
    return out


def put(user: str, mailbox: str, changes: Dict[str, Any], *, sort_released: bool) -> Dict[str, Any]:
    """Merge validated changes. Switching the sort live while the operator has not released it is a 409, not a silent no-op."""
    cur = get(user, mailbox)
    for k, v in changes.items():
        if v is None:
            continue
        if k == "mode" and v in MODES:
            cur["mode"] = v
        elif k == "notify" and v in NOTIFY:
            cur["notify"] = v
        elif k == "on_unknown" and v in UNKNOWN:
            cur["on_unknown"] = v
        elif k == "sort_labels" and isinstance(v, list) and all(x in SORTABLE for x in v):
            cur["sort_labels"] = [x for x in SORTABLE if x in v]
        elif k == "folders" and isinstance(v, dict):
            for fk, fv in v.items():
                if fk not in FOLDER_KEYS or not isinstance(fv, str) or (fv and not _ID.fullmatch(fv)):
                    raise ApiError(422, "mail.filter_policy", "folders: junk, bulk and phishing, each a folder id")
                cur["folders"][fk] = fv
        elif k in ("always_notify", "never_notify"):
            cur[k] = _clean_list(v, cur[k])
        elif k in ("live_notify", "live_sort") and isinstance(v, bool):
            if k == "live_sort" and v and not cur["live_sort"]:
                cur["live_sort_at"] = int(time.time())             # only mail seen after this moment can be sorted: no sweep of the backlog
            cur[k] = v
        elif k == "shadow_days" and isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 90:
            cur["shadow_days"] = v
        else:
            raise ApiError(422, "mail.filter_policy", f"{k}: not an accepted value")
    if cur["live_sort"] and cur["mode"] == "sort" and not sort_released:
        raise ApiError(409, "mail.filter_sort_off", "sorting is not released on this server (MAIL_FILTER_SORT): it stays in shadow")
    db.policy_put(user, mailbox, cur)
    return cur


def matches(entries: List[Dict[str, str]], sender: str, domains: List[str]) -> bool:
    hs = {e["h"] for e in entries}
    return sender in hs or any(d in hs for d in domains)
