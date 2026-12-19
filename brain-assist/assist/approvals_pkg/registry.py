# SPDX-License-Identifier: MPL-2.0
"""Per-kind handler registries (executors, deny/outcome/remember handlers), `cancel`, the card image
store and the extras shown on a card."""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from .rules import log


# Executors of the other kinds: kind -> async fn(row) -> (ok, title, body).
# Registered by the modules that create those approvals (mcp_client).
EXECUTORS: Dict[str, Any] = {}


def register_executor(kind: str, fn) -> None:
    EXECUTORS[kind] = fn


def cancel(aid: str, reason: str) -> bool:
    """Withdraw a request still pending (its requester no longer waits)."""
    return _ap._write("UPDATE approvals SET status='cancelled', result=? WHERE id=? AND status='pending'",
                  (reason[:200], aid)) == 1


# Optional: kind -> async fn(row) called right after a «Deny» (the requester
# is told at once instead of waiting for its own timeout, e.g. ERI Code).
DENY_HANDLERS: Dict[str, Any] = {}


def register_deny_handler(kind: str, fn) -> None:
    DENY_HANDLERS[kind] = fn


# Optional: kind -> async fn(row) called once a request of that kind is settled
# (executed, failed, denied, expired), after the cards update: the requester
# learns any outcome, the expiry included (SPEC §144, `code_task`).
OUTCOME_HANDLERS: Dict[str, Any] = {}


def register_outcome_handler(kind: str, fn) -> None:
    OUTCOME_HANDLERS[kind] = fn


# SPEC §157.3: kind -> fn(row) recording «allow this for the rest of the
# session» when a request offering it (`remember`) is approved with it.
REMEMBER_HANDLERS: Dict[str, Any] = {}


def register_remember_handler(kind: str, fn) -> None:
    REMEMBER_HANDLERS[kind] = fn


# ── an image on the card (SPEC §157.3) ──────────────────────────────────────
# A JPEG next to the store, one per request, readable only by whoever may see
# the request (`mine`); removed by the sweeper after IMAGE_TTL_S.
IMAGE_TTL_S = 86400.0
IMAGE_MAX_BYTES = 2 * 1024 * 1024


def image_dir() -> str:
    return os.getenv("OPS_APPROVAL_IMAGES") or os.path.join(os.path.dirname(_ap._store()) or ".",
                                                            "approval_images")


def image_path(aid: str) -> Optional[str]:
    if not _ap.ID_RX.match(aid or ""):
        return None
    return os.path.join(image_dir(), f"{aid}.jpg")


def _save_image(aid: str, raw: bytes) -> None:
    path = image_path(aid)
    if path is None or not raw or len(raw) > IMAGE_MAX_BYTES or raw[:3] != b"\xff\xd8\xff":
        return
    os.makedirs(os.path.dirname(path), exist_ok=True, mode=0o700)
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    os.replace(path + ".tmp", path)


def _prune_images(now: Optional[float] = None) -> int:
    d = image_dir()
    if not os.path.isdir(d):
        return 0
    now = now if now is not None else time.time()
    n = 0
    for name in os.listdir(d):
        p = os.path.join(d, name)
        try:
            if now - os.path.getmtime(p) > IMAGE_TTL_S:
                os.unlink(p)
                n += 1
        except OSError:
            continue
    return n


def _extras(row: Dict[str, Any], meta: Dict[str, Any]) -> Dict[str, Any]:
    """`image` (the path of the card's picture) and `remember` (the label of
    the «allow for this session» choice, while pending) when the request has them."""
    out: Dict[str, Any] = {}
    p = image_path(row.get("id") or "")
    if meta.get("image") and p and os.path.isfile(p):
        out["image"] = f"/v1/app/approvals/{row['id']}/image"
    if meta.get("remember") and row.get("status") == "pending":
        out["remember"] = str(meta["remember"])
    if row.get("kind") == "mcp" and row.get("status") in ("executed", "failed"):
        from .. import outcome_check          # SPEC §420: only with the flag `on`
        v = outcome_check.visible(row)
        if v:
            out["outcome_check"] = v
    return out


def store_outcome_check(aid: str, verdict: Dict[str, Any]) -> None:
    """SPEC §420: keep the outcome-check verdict in the row's JSON payload (not in `result`, which is
    the raw tool text). Never raises."""
    try:
        r = _ap.get(aid)
        d = _ap._payload_dict((r or {}).get("payload"))
        if r is None or not d:
            return
        d["outcome_check"] = verdict
        _ap._write("UPDATE approvals SET payload=? WHERE id=?", (json.dumps(d, ensure_ascii=False, sort_keys=True), aid))
    except Exception:  # noqa: BLE001
        log.exception("APPROVAZIONE %s: outcome check not stored", aid)
