# SPDX-License-Identifier: AGPL-3.0-only
"""Level 3 in the chat: the model PROPOSES a typed host change, the administrator approves it, the host applies it
(docs/design/2026-11-17-conversational-setup.md §19.2). This module holds the proposals of a session in memory and builds the
change-set file; `hostchanges.py` owns the allow-list, the preview and the apply. Nothing here touches the host.

Off unless `SETUP_HOST_CHANGES=1`, and only for an administrator, and only after a discovery file was loaded (its networks and its
root are the only networks and folder a proposal may name).
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, List

from . import authz, discovery, hostchanges
from .errors import ApiError

_PROPS: Dict[str, Dict[str, Dict[str, Any]]] = {}
MAX_PROPOSALS = 20


def enabled() -> bool:
    return os.getenv("SETUP_HOST_CHANGES", "").strip().lower() in ("1", "true", "yes", "on")


def reset() -> None:
    _PROPS.clear()


def available(person: str) -> bool:
    """Is Level 3 offered to this person right now?"""
    return enabled() and authz.is_admin_user(person) and discovery.get(person) is not None


def _live(person: str) -> Dict[str, Dict[str, Any]]:
    now = time.time()
    d = _PROPS.setdefault(person, {})
    for pid in [k for k, v in d.items() if v["exp"] < now]:
        del d[pid]
    return d


def propose(person: str, kind: str, params: Any) -> Dict[str, Any]:
    """Validate and store a proposal. Raises `hostchanges.Refused` (the tool's answer is its closed reason)."""
    if not available(person):
        raise hostchanges.Refused("level3.off", "host changes are not available here: they need an administrator, a loaded discovery "
                                                "file and SETUP_HOST_CHANGES=1")
    disc = discovery.get(person) or {}
    nets = [n["name"] for n in disc.get("networks", [])]
    roots = [disc["root"]] if disc.get("root") else []
    d = _live(person)
    if len(d) >= MAX_PROPOSALS:
        raise hostchanges.Refused("level3.too_many", "too many open proposals: approve or reject some first")
    p = hostchanges.make_proposal(kind, params, nets, roots)
    d[p["id"]] = {"proposal": p, "state": "proposed", "exp": time.time() + hostchanges.TTL_S}
    return p


def view(person: str) -> Dict[str, Any]:
    d = _live(person)
    return {"enabled": available(person), "ttl_s": hostchanges.TTL_S,
            "proposals": [{"id": k, "kind": v["proposal"]["kind"], "params": v["proposal"]["params"], "preview": v["proposal"]["preview"],
                           "state": v["state"], "expires_in_s": max(0, int(v["exp"] - time.time()))} for k, v in d.items()]}


def decide(person: str, pid: str, approve: bool) -> Dict[str, Any]:
    if not available(person):
        raise ApiError(403, "level3.off", "host changes are not available here")
    v = _live(person).get(pid)
    if v is None:
        raise ApiError(404, "level3.not_found", "no such proposal")
    if v["state"] != "proposed":
        raise ApiError(409, "level3.state", f"the proposal is {v['state']}")
    v["state"] = "approved" if approve else "rejected"
    return view(person)


def export(person: str) -> Dict[str, Any]:
    """The change set of every APPROVED proposal (and nothing else), valid for the TTL. They move to `exported`."""
    if not available(person):
        raise ApiError(403, "level3.off", "host changes are not available here")
    d = _live(person)
    chosen: List[Dict[str, Any]] = [v["proposal"] for v in d.values() if v["state"] == "approved"]
    if not chosen:
        raise ApiError(409, "level3.empty", "nothing is approved")
    for v in d.values():
        if v["state"] == "approved":
            v["state"] = "exported"
    return hostchanges.changeset(chosen)
