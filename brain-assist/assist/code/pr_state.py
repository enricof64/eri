# SPDX-License-Identifier: AGPL-3.0-only
"""Pull request state of a session: the compact form, status, the keep-notified marker, approvals to remember."""
from __future__ import annotations

import json
from typing import Any, Dict, Optional

from .session_store import row, update
import assist.code.runner_client as runner_client


# ── PR status and merge ────────────────────────────────────────────────────

REMEMBER: Dict[str, bool] = {}             # approval id -> remember this decision for the session


def _compact_pr(out: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract compact PR status for caching in the row."""
    if not out.get("available") or not out.get("pr"):
        return None
    pr = out["pr"]
    ci = out.get("ci") or {}
    return {
        "number": pr.get("number"),
        "url": pr.get("url"),
        "state": pr.get("state"),
        "draft": pr.get("draft"),
        "merged": pr.get("merged"),
        "mergeable_state": pr.get("mergeable_state"),
        "ci": {"state": ci.get("state"), "total": ci.get("total"), "passed": ci.get("passed"),
               "failed": ci.get("failed"), "pending": ci.get("pending")},
        "merge_ready": out.get("merge_ready"),
        "checked_at": out.get("checked_at"),
    }


async def pr_status(r: Dict[str, Any]) -> Dict[str, Any]:
    """Fetch PR status from runner and store compact copy in the row."""
    out = await runner_client.runner("GET", f"/sessions/{r['id']}/pr")
    if out.get("available"):
        compact = _compact_pr(out)
        if compact:
            update(r["id"], pr_status=json.dumps(_keep_notified(r["id"], compact)))
    return out


def _keep_notified(sid: str, compact: Dict[str, Any]) -> Dict[str, Any]:
    """A new status keeps the head the CI notification was sent for (once per head)."""
    cur = json.loads((row(sid) or {}).get("pr_status") or "null") or {}
    if cur.get("notified_sha"):
        return {**compact, "notified_sha": cur["notified_sha"]}
    return compact


def _remember_approval(sid: str, key: str, aid: str) -> None:
    """Clients find the phone approval of a session in `approvals[key]`."""
    r = row(sid)
    maps = json.loads((r or {}).get("approvals") or "{}")
    maps[key] = aid
    update(sid, approvals=json.dumps(maps))
