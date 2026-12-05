# SPDX-License-Identifier: AGPL-3.0-only
"""What happens after the person decides an approval of kind `code`: execute or deny."""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Tuple

from .. import approvals
from ..errors import ApiError
from .texts import t
from .runner_client import RunnerError
from .session_store import CLOSED, acting, row, update
from .advisor import set_advisor
from .session_view import mode_label
from .session_history import history_add
from .session_close import closed
from .pr_state import REMEMBER, _compact_pr, _keep_notified
from .watcher import _answer_runner
from .pr_watch import watch_pr
from .maintenance import run_gc
from .sessions import _start_on_runner
import assist.code.runner_client as runner_client

log = logging.getLogger("brain-assist.code")


# ── approvals of kind `code` ────────────────────────────────────────────────

async def execute_approved(ar: Dict[str, Any]) -> Tuple[bool, str, str]:
    """`approvals.EXECUTORS["code"]`: the owner approved on the phone."""
    payload = json.loads(ar.get("payload") or "{}")
    sid = str(payload.get("session_id") or "")
    action = payload.get("action")
    label = ar.get("label") or "Code"
    r = row(sid)
    if r is None:
        return False, t("failed", label=label), "session gone"
    if action == "tool":
        remember = REMEMBER.pop(str(ar.get("id") or ""), False)
        ok = await _answer_runner(sid, str(payload.get("request_id")), True, "approved on the phone", remember=remember,
                                  by=str(ar.get("decided_by") or r.get("owner") or ""))
        return ok, t("approved", label=label), "" if ok else "the request had already expired"
    if action == "advisor":
        return await _advisor_crash_yes(r, ar, payload, label)
    if action == "direct":
        try:
            await _start_on_runner(r, json.loads(r.get("start_request") or "{}"))
        except ApiError as e:
            update(sid, status="error")
            return False, t("failed", label=label), e.message
        return True, t("approved", label=label), r.get("title") or ""
    if action in ("pr", "publish"):
        body = dict(payload.get("finish") or {"action": action})
        target = payload.get("target")
        if target:
            from . import forges
            cid_ = str(target.get("connection_id") or "")
            # SPEC §55: a work session pushes through its SPACE's connection
            # (a linked one reads its person's token now, never a copy)
            conn = (forges.space_get(r["space_id"], cid_) if r.get("space_id")
                    else forges.get(r["owner"], cid_))
            if conn is None:
                return False, t("failed", label=label), "the forge connection was removed"
            try:
                await forges.ready(conn)          # SPEC §89: an App row's token, fresh
                body["forge"] = forges.forge_for(conn, str(target.get("owner") or ""), str(target["repo"]),
                                                 bool(target.get("private", True)))
            except ApiError as e:
                return False, t("failed", label=label), e.message
        try:
            out = await runner_client.runner("POST", f"/sessions/{sid}/finish", body, timeout=300)
        except ApiError as e:
            return False, t("failed", label=label), e.message
        url = out.get("pr_url") or out.get("repo_url")
        update(sid, status="finished", pr_url=url)
        done = t("pr_done") if action == "pr" else t("publish_done", repo=out.get("repo") or "")
        history_add(r.get("conversation_id"), "assistant", f"{done}: {url}", {"code": {"finished": out}})
        if action == "pr":
            # Start PR watch for CI
            watch_pr(sid)
            if r.get("ticket_id"):
                # SPEC §85: the ticket gets the PR and moves to review
                from ..tickets import eri_work
                await eri_work.on_pr(row(sid) or r, str(url or ""))
            # SPEC §144: and the chat that started it
            from ..tools import code_task
            await code_task.on_pr(row(sid) or r, str(url or ""))
        await closed(row(sid) or r, out)
        return True, done, str(url or "")
    if action == "gc":
        ids = [str(x) for x in payload.get("ids") or []]
        try:
            res = await run_gc(r["owner"], ids)
        except ApiError as e:
            return False, t("failed", label=label), e.message
        return True, t("gc_done", n=len(res.get("deleted") or [])), ""
    if action == "full_auto":
        try:
            out = await runner_client.runner("POST", f"/sessions/{sid}/mode",
                              {"code_mode": "full_auto", "approval_id": ar.get("id") or "",
                               "by": payload.get("by") or ""})
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        update(sid, code_mode="full_auto", session_mode=out.get("session_mode") or "classic")
        history_add(r.get("conversation_id"), "user", t("permission_switched", mode=mode_label("full_auto")),
                   {"code": {"mode": {"code_mode": "full_auto", "from": out.get("from")}}})
        return True, t("full_auto_on"), ""
    if action == "host_access":
        try:
            out = await runner_client.runner("POST", f"/sessions/{sid}/host-access",
                              {"enable": True, "by": payload.get("by"), "approval_id": ar.get("id") or "",
                               "reason": payload.get("reason") or "",
                               **({"manager": bool(payload["manager"])} if "manager" in payload else {})})
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        history_add(r.get("conversation_id"), "assistant", t("host_access_on"),
                   {"code": {"host_access": out.get("host_access")}})
        return True, t("host_access_on"), ""
    if action == "merge":
        try:
            out = await runner_client.runner("POST", f"/sessions/{sid}/merge",
                              {"method": payload.get("method") or "", "expected_sha": payload.get("expected_sha") or "",
                               "by": payload.get("by") or "", "approval_id": ar.get("id") or ""},
                              timeout=300)
        except RunnerError as e:
            return False, t("failed", label=label), e.message
        # Update session status and PR status
        current = row(sid)
        if current and current["status"] not in CLOSED:
            update(sid, status="finished")
        # Store merged PR status
        compact = _compact_pr({"available": True, "pr": {**{k: out.get(k) for k in ("number", "url", "title")},
                                                          "state": "closed", "merged": True},
                               "merge_ready": False, "checked_at": time.time()})
        if compact:
            update(sid, pr_status=json.dumps(_keep_notified(sid, compact)))
        # History message with local state
        local = out.get("local") or {}
        local_state = local.get("state") or "unknown"
        local_map = {"fast_forward": t("local_fast_forward"), "cleaned_fast_forward": t("local_cleaned_fast_forward"),
                     "up_to_date": t("local_up_to_date"),
                     "not_touched": t("local_not_touched", reason=local.get("reason") or "?"), "skipped": ""}
        local_text = local_map.get(local_state, f"({local_state})")
        history_add(r.get("conversation_id"), "assistant",
                   t("merge_done", number=payload.get("number") or "?", local=local_text),
                   {"code": {"merged": out}})
        log.info("code merge: session=%s pr=%s by=%s sha=%s", sid, payload.get("number"),
                 payload.get("by") or ar.get("decided_by") or r.get("owner"), out.get("sha"))
        return True, t("merge_done", number=payload.get("number") or "?", local=local_text), out.get("url") or ""
    return False, t("failed", label=label), "unknown action"


async def on_denied(ar: Dict[str, Any]) -> None:
    """The owner pressed «Deny»: tell the runner now (no waiting for a timeout)."""
    payload = json.loads(ar.get("payload") or "{}")
    sid = str(payload.get("session_id") or "")
    if payload.get("action") == "tool":
        REMEMBER.pop(str(ar.get("id") or ""), False)  # forget the remember flag on deny
        await _answer_runner(sid, str(payload.get("request_id")), False, "denied on the phone")
    elif payload.get("action") == "advisor":
        await _answer_runner(sid, str(payload.get("request_id")), False, "denied on the phone")
    elif payload.get("action") == "direct":
        update(sid, status="denied")


async def _advisor_crash_yes(r: Dict[str, Any], ar: Dict[str, Any], payload: Dict[str, Any], label: str):
    """The person approved the crash offer: the same path as the advisor menu (`set_advisor`: usable model of
    THEIRS, budget, the session becomes paid, the runner told), then the runner is answered. Any refusal
    answers the runner «no» (it was approved on the phone, not done)."""
    sid, rid = r["id"], str(payload.get("request_id"))
    try:
        if not r.get("advisor_on"):
            # already on = the person picked a model in the advisor menu meanwhile: that choice stands
            p = await acting(r)
            await set_advisor(p, r, True, str(payload.get("model") or ""))
    except ApiError as e:
        await _answer_runner(sid, rid, False, f"advisor not turned on: {e.message}")
        return False, t("failed", label=label), e.message
    ok = await _answer_runner(sid, rid, True, "approved on the phone",
                              by=str(ar.get("decided_by") or r.get("owner") or ""))
    return ok, t("approved", label=label), "" if ok else "the request had already expired"


approvals.register_executor("code", execute_approved)
approvals.register_deny_handler("code", on_denied)
