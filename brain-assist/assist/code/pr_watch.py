# SPDX-License-Identifier: MPL-2.0
"""The pull request watch: polls a session's PR until it merges, closes or ages out."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Dict

from .. import ledger_auto, notify
from .texts import t
from .session_store import row, update
from .pr_state import pr_status
import assist.code.session_store as session_store

log = logging.getLogger("brain-assist.code")


PR_WATCH: Dict[str, asyncio.Task] = {}     # session id -> watch task


def _pr_watch_interval() -> float:
    """PR watch interval in seconds; min 10."""
    try:
        return max(10.0, float(os.getenv("CODE_PR_WATCH_INTERVAL_S", "60")))
    except ValueError:
        return 60.0


def _pr_watch_max_age() -> float:
    """Max age of a PR before stopping watch in seconds."""
    try:
        return max(60.0, float(os.getenv("CODE_PR_WATCH_MAX_S", "21600")))
    except ValueError:
        return 21600.0


_sleep = asyncio.sleep       # tests replace THIS, never asyncio.sleep itself


def _ledger(r, pr: Dict, ci_state, st: Dict) -> None:
    """The PR's CI conclusion and its end (merged / closed) are machine signals for the agent ledger. Every poll that
    reaches here would repeat them, and the ledger takes a repeat of the same head as a replay, so nothing counts twice."""
    try:
        failed = (st.get("ci") or {}).get("failed_checks") or []
        ledger_auto.on_ci(r, ci_state, pr.get("number"), pr.get("head_sha"), (failed[0].get("name") if failed else "") or "")
        if pr.get("merged"):
            ledger_auto.on_pr(r, "merged", pr.get("number"), pr.get("head_sha"))
        elif pr.get("state") == "closed":
            ledger_auto.on_pr(r, "closed", pr.get("number"), pr.get("head_sha"))
    except Exception:  # noqa: BLE001 - the ledger never stops the watch
        log.debug("code: ledger signal for the PR not sent", exc_info=True)


async def _pr_watch(sid: str) -> None:
    """Watch PR CI until success/failure or max age exceeded."""
    interval = _pr_watch_interval()
    max_age = _pr_watch_max_age()
    error_count = 0
    notified_sha = None
    while True:
        try:
            await _sleep(interval)
            r = row(sid)
            # a PR session is `finished` (closed with its PR): only a discarded/deleted one stops
            if r is None or r["status"] in ("discarded", "deleted", "denied"):
                return
            st = await pr_status(r)
            if not st.get("available"):
                error_count += 1
                if error_count >= 10:
                    return
                continue
            error_count = 0
            ci = st.get("ci") or {}
            ci_state = ci.get("state")
            pr = st.get("pr") or {}
            # Check age
            created = r.get("created") or time.time()
            age = time.time() - float(created)
            if age > max_age:
                return
            # Check if done
            if ci_state in ("success", "failure") or pr.get("merged") or pr.get("state") == "closed":
                _ledger(r, pr, ci_state, st)
                # Get stored notified_sha
                pr_data = json.loads(r.get("pr_status") or "null") or {}
                notified = pr_data.get("notified_sha")
                head_sha = pr.get("head_sha")
                if notified == head_sha:
                    return  # Already notified
                # Send notification
                from .. import spaces
                p = session_store.principal_of(r)
                notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
                if ci_state == "success" and st.get("merge_ready"):
                    title = t("ci_green_title", number=pr.get("number") or "?")
                    body = t("ci_green_body", title=pr.get("title") or "?")
                elif ci_state == "success":
                    title = t("ci_green_title", number=pr.get("number") or "?")
                    blockers = st.get("blockers") or []
                    blocker_text = ", ".join(blockers[:2])
                    body = t("ci_green_not_ready_body", blockers=blocker_text)
                elif ci_state == "failure":
                    title = t("ci_red_title", number=pr.get("number") or "?")
                    failed = st.get("ci", {}).get("failed_checks") or []
                    check_name = failed[0].get("name") if failed else "?"
                    body = t("ci_red_body", check=check_name)
                else:
                    return  # Unknown state
                await notify.notify(notify_to, {"title": title, "body": body,
                                               "deep_link": f"brain://code/{sid}"}, category="job",
                                   source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
                # Update with notified_sha
                pr_data["notified_sha"] = head_sha
                update(sid, pr_status=json.dumps(pr_data))
                return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("code: PR watch for %s", sid)
            error_count += 1
            if error_count >= 10:
                return


def watch_pr(sid: str) -> None:
    """Start PR watch task if not already running."""
    t_ = PR_WATCH.get(sid)
    if t_ is not None and not t_.done():
        return
    try:
        PR_WATCH[sid] = asyncio.get_running_loop().create_task(_pr_watch(sid))
    except RuntimeError:
        pass
