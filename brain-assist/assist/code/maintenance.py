# SPDX-License-Identifier: MPL-2.0
"""Stale-worktree maintenance through the runner and the approval that deletes branches."""
from __future__ import annotations

from typing import Any, Dict, List

from .. import approvals
from ..auth import Principal
from ..errors import ApiError
from .texts import t
from .access import assistant
from .session_store import list_rows, update
import assist.code.runner_client as runner_client


# ── maintenance (P3): stale worktrees through the runner ────────────────────

async def maintenance(owner: str) -> Dict[str, Any]:
    out = await runner_client.runner("GET", "/maintenance")
    mine = {x["id"]: x for x in list_rows(owner, None, 500)}
    out["stale"] = [{**s_, "title": (mine.get(s_["id"]) or {}).get("title") or s_.get("title")}
                    for s_ in out.get("stale") or [] if s_.get("id") in mine]
    return out


async def run_gc(owner: str, delete_branches: List[str]) -> Dict[str, Any]:
    mine = {x["id"] for x in list_rows(owner, None, 500)}
    res = await runner_client.runner("POST", "/maintenance/gc", {"delete_branches": [i for i in delete_branches if i in mine]},
                       timeout=300)
    for sid in res.get("deleted") or []:
        if sid in mine:
            update(sid, status="discarded")
    return res


async def request_gc(p: Principal, delete_branches: List[str]) -> Dict[str, Any]:
    """Clean stale worktrees now. Deleting a branch whose commits no remote
    has is a phone approval; the rest is the runner's automatic policy."""
    m = await maintenance(p.user_id)
    risky = [s_ for s_ in m.get("stale") or [] if s_["id"] in set(delete_branches)
             and s_.get("unpushed") and s_.get("action") in ("park", "needs_approval")]
    if not risky:
        return await run_gc(p.user_id, [])
    ids = sorted(s_["id"] for s_ in risky)
    branches = ", ".join(str(s_.get("branch")) for s_ in risky[:5]) + ("…" if len(risky) > 5 else "")
    res = await approvals.create_custom(
        p, {"channel": "code"}, None, "code", "gc", f"{len(ids)}", t("label_gc", n=len(ids)),
        {"session_id": ids[0], "action": "gc", "ids": ids},
        t("approval_gc_title", assistant=assistant(p.user_id), n=len(ids)),
        t("approval_gc_body", branches=branches), "eri-code")
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    # the safe part runs now; the approved deletions follow on the phone's «Approva»
    out = await run_gc(p.user_id, [])
    return {**out, "status": "approval_pending", "approval_id": res["row"]["id"]}
