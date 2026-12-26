# SPDX-License-Identifier: MPL-2.0
"""The person's own per-mailbox settings of ERI Mail (SPEC §941.3, §941.4.7): the copy mode, writes on/off, the backfill limits.

`<MAIL_STORE_DIR>/<person-hash>/client.json`, mode 0600, atomic writes. It holds choices only, never mail content, and it
lives beside the store (not in the connector row, which belongs to another service). A missing file, an unreadable one or a
store directory that cannot be used all read as «no settings»: the mailbox behaves as it did in slice 1. Nothing here
is ever written by an agent or a tool: only `routes.py` writes it, and only for the person's own session.
"""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from . import crypto, store as S

MODES = ("live", "index", "full")
LIMIT_KEYS = ("rate_per_s", "max_bytes", "max_message_mb", "since", "containers", "daily_byte_cap", "keep_deleted_days")
DEFAULT_LIMITS: Dict[str, Any] = {"rate_per_s": 10, "max_bytes": 0, "max_message_mb": 25, "since": None, "containers": None,
                                  "daily_byte_cap": 0, "keep_deleted_days": 30}
_BOUNDS = {"rate_per_s": (1, 50), "max_bytes": (0, 1 << 42), "max_message_mb": (1, 100), "daily_byte_cap": (0, 1 << 40),
           "keep_deleted_days": (0, 3650)}


def _path(user: str) -> Optional[str]:
    try:
        base = S.check_dir()
    except crypto.StoreUnavailable:
        return None
    pdir = os.path.join(base, crypto.opaque_name(crypto.store_salt(base), "person", user))
    os.makedirs(pdir, mode=0o700, exist_ok=True)
    return os.path.join(pdir, "client.json")


def _load(user: str) -> Dict[str, Any]:
    p = _path(user)
    if not p:
        return {}
    try:
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def clean_limits(raw: Any) -> Dict[str, Any]:
    """Only the known limit keys, each clamped to its bounds. A bad value is dropped (the default applies), never stored."""
    out: Dict[str, Any] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k not in LIMIT_KEYS:
            continue
        if k in _BOUNDS:
            try:
                n = int(v)
            except (TypeError, ValueError):
                continue
            lo, hi = _BOUNDS[k]
            out[k] = max(lo, min(hi, n))
        elif k == "since":
            s = str(v or "")[:10]
            if len(s) == 10 and s[4] == "-" and s[7] == "-" and s.replace("-", "").isdigit():
                out[k] = s
            elif v in (None, ""):
                out[k] = None
        elif k == "containers" and isinstance(v, dict):
            out[k] = {"include": [str(x)[:300] for x in (v.get("include") or [])][:100],
                      "exclude": [str(x)[:300] for x in (v.get("exclude") or [])][:100]}
    return out


UNDO_MIN_S, UNDO_MAX_S, UNDO_DEFAULT_S = 5, 30, 10
SIGNATURE_MAX = 1000
ALIASES_MAX = 10


def clean_undo(v: Any) -> int:
    """The undo-send window of this mailbox in seconds, clamped to 5..30 (a bad value is the 10 s default)."""
    try:
        return max(UNDO_MIN_S, min(UNDO_MAX_S, int(v)))
    except (TypeError, ValueError):
        return UNDO_DEFAULT_S


def clean_signature(v: Any) -> str:
    """Plain text appended under the body; no control characters but line breaks."""
    s = "".join(c for c in str(v or "") if c in "\n" or ord(c) >= 32).replace("\r", "")
    return s.strip()[:SIGNATURE_MAX]


def clean_aliases(v: Any) -> list:
    """The person's own send-as addresses, listed by them (reading Gmail's list needs a settings scope ERI does not ask for)."""
    import re
    out: list = []
    for a in (v if isinstance(v, list) else []):
        a = str(a or "").strip().lower()
        if re.fullmatch(r"[a-z0-9._%+'-]{1,64}@[a-z0-9.-]{1,200}\.[a-z]{2,24}", a) and a not in out:
            out.append(a)
    return out[:ALIASES_MAX]


def get(user: str, mailbox: str) -> Dict[str, Any]:
    d = (_load(user).get("mailboxes") or {}).get(mailbox)
    d = d if isinstance(d, dict) else {}
    out: Dict[str, Any] = {"mode": d.get("mode") if d.get("mode") in MODES else None,
                           "write_enabled": d.get("write_enabled") is True,
                           # SENDING is its own switch: «organise» never grants it (SPEC §941.7, M5)
                           "send_enabled": d.get("send_enabled") is True,
                           # the text of attachments in the search index (SPEC §941.3.6): the person's choice, off by default
                           "attachment_text": d.get("attachment_text") is True,
                           "signature": clean_signature(d.get("signature")),
                           "aliases": clean_aliases(d.get("aliases")),
                           "undo_s": clean_undo(d.get("undo_s")),
                           "limits": dict(DEFAULT_LIMITS, **clean_limits(d.get("limits")))}
    return out


def put(user: str, mailbox: str, **changes: Any) -> Dict[str, Any]:
    """Merge `mode`, `write_enabled`, `limits` into the mailbox's settings and return them. `StoreUnavailable` when the
    directory cannot be used (the caller answers 503)."""
    p = _path(user)
    if not p:
        raise crypto.StoreUnavailable("mail.store_unavailable", "the mail store is not available")
    doc = _load(user)
    boxes = doc.setdefault("mailboxes", {})
    cur = boxes.setdefault(mailbox, {})
    if "mode" in changes and changes["mode"] in MODES:
        cur["mode"] = changes["mode"]
    if "write_enabled" in changes:
        cur["write_enabled"] = bool(changes["write_enabled"])
    if "send_enabled" in changes:
        cur["send_enabled"] = bool(changes["send_enabled"])
    if "attachment_text" in changes:
        cur["attachment_text"] = bool(changes["attachment_text"])
    if "signature" in changes:
        cur["signature"] = clean_signature(changes["signature"])
    if "aliases" in changes:
        cur["aliases"] = clean_aliases(changes["aliases"])
    if "undo_s" in changes:
        cur["undo_s"] = clean_undo(changes["undo_s"])
    if "limits" in changes:
        cur["limits"] = dict(clean_limits(cur.get("limits")), **clean_limits(changes["limits"]))
    tmp = f"{p}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, sort_keys=True)
    os.replace(tmp, p)
    return get(user, mailbox)


def forget(user: str, mailbox: str) -> None:
    p = _path(user)
    if not p:
        return
    doc = _load(user)
    if (doc.get("mailboxes") or {}).pop(mailbox, None) is not None:
        tmp = f"{p}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, sort_keys=True)
        os.replace(tmp, p)
