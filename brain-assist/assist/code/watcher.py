# SPDX-License-Identifier: MPL-2.0
"""The per-session watcher: follows the runner's events, turns them into history, approvals and notifications."""
from __future__ import annotations

import asyncio
import json
import re
import logging
import time
from typing import Any, Dict, List

from .. import approvals
from .. import notify
from ..auth import Principal
from ..errors import ApiError
from .texts import t
from .access import assistant, cfg
from .runner_client import RunnerError
from .session_store import ACTIVE, CLOSED, GONE, SESSION_APPROVALS, acting, row, update
from .advisor import ADVISOR_CRASH_TOOL, NO_ADVISOR_MODEL, advisor_offer_model, advisor_view
from .. import ledger_auto
from .session_view import _last_check, done_notification, record_paid, steps_of
from .session_history import history_add
from .viewers import attached
from .pr_state import _compact_pr, _keep_notified
import assist.code.runner_client as runner_client
import assist.code.session_store as session_store

log = logging.getLogger("brain-assist.code")


TOOL_APPROVAL_S = 120.0       # a tool call's approval (the runner waits 150 s)


# ── watchers ────────────────────────────────────────────────────────────────

WATCHERS: Dict[str, asyncio.Task] = {}


_RUN_EVENTS: Dict[str, List[Dict[str, Any]]] = {}


def watch(sid: str) -> None:
    if not cfg()["watch"]:
        return
    t_ = WATCHERS.get(sid)
    if t_ is not None and not t_.done():
        return
    try:
        WATCHERS[sid] = asyncio.get_running_loop().create_task(_watch(sid))
    except RuntimeError:
        pass


async def stop_watchers() -> None:
    for t_ in list(WATCHERS.values()):
        t_.cancel()
    await asyncio.gather(*WATCHERS.values(), return_exceptions=True)
    WATCHERS.clear()


async def _watch(sid: str) -> None:
    backoff = 1.0
    while True:
        try:
            # inside the try: a SQLite error here used to end the watcher
            r = row(sid)
            if r is None or r["status"] in CLOSED:
                return
            if r.get("space_id"):
                # SPEC §55: running work of a person who left stops here
                try:
                    await acting(r)
                except ApiError as e:
                    if e.code in GONE:
                        await stop_gone(r, e.code)
                        return
                    if e.code == "space.disabled":     # flag off: work rows rest
                        return
                    raise
            async for ev in runner_client.runner_events(sid, int(r["last_seq"] or 0)):
                backoff = 1.0
                stop = await handle(sid, ev)
                update(sid, last_seq=int(ev.get("seq") or 0))
                if stop:
                    return
        except asyncio.CancelledError:
            raise
        except RunnerError as e:
            if e.code == "session.not_found":
                update(sid, status="deleted")
                return
            log.warning("code watcher %s: %s", sid, e.message)
        except Exception as e:  # noqa: BLE001
            log.warning("code watcher %s: %s", sid, type(e).__name__)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 30.0)


def _by_base(usage_by_model: Dict[str, Any]) -> Dict[str, Any]:
    from .model_choice import by_base
    return by_base(usage_by_model)


async def handle(sid: str, ev: Dict[str, Any]) -> bool:
    """Process one runner event; True = the watcher can stop (session idle/closed)."""
    r = row(sid)
    if r is None:
        return True
    typ = ev.get("type")
    buf = _RUN_EVENTS.setdefault(sid, [])
    if typ in ("step", "user_message"):
        buf.append(ev)
    if typ == "status":
        st = ev.get("status")
        if st in ACTIVE or st == "idle":
            update(sid, status=st)
    elif typ == "approval_pending":
        await _ask_phone(r, ev)
    elif typ == "plan":
        await _on_plan(r, ev.get("plan") or {})
    elif typ == "mode":
        if ev.get("code_mode"):
            update(sid, code_mode=ev["code_mode"], session_mode=str(ev.get("session_mode") or "classic"))
        else:
            update(sid, session_mode=str(ev.get("to") or "classic"))
    elif typ == "budget_warning":
        if not attached(sid):
            from .. import spaces
            p = session_store.principal_of(r)
            notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
            limit = ev.get("limit") or ""
            remaining = ev.get("remaining")
            unit = ev.get("unit")
            remaining = int(remaining or 0)
            if limit.endswith("_wall"):
                body = t("budget_warning_body_wall", min=max(1, remaining // 60) if unit == "s" else remaining)
            else:
                body = t("budget_warning_body_calls", n=remaining)
            await notify.notify(notify_to, {"title": t("budget_warning_title"), "body": body,
                                           "deep_link": f"brain://code/{sid}"}, category="job",
                               source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
    elif typ == "risky_action":
        # A destructive action ran without approval (Full-auto mode)
        # Push notification and add to pending risky list
        what = str(ev.get("what") or "")
        if not attached(sid):
            from .. import spaces
            p = session_store.principal_of(r)
            notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
            await notify.notify(notify_to, {"title": t("risky_action_notification", assistant=assistant(notify_to), what=what),
                                           "deep_link": f"brain://code/{sid}"}, category="job",
                               source="eri-code", space=spaces.notify_space(p) if r.get("space_id") else None)
    elif typ == "pr_status":
        # the runner's event already carries the compact status (SPEC §97.4)
        pr_data = ev.get("pr")
        if isinstance(pr_data, dict) and pr_data.get("number"):
            keys = ("number", "url", "state", "draft", "merged", "mergeable_state", "ci", "merge_ready", "checked_at")
            update(sid, pr_status=json.dumps(_keep_notified(sid, {k: pr_data.get(k) for k in keys})))
    elif typ == "check":
        ledger_auto.on_check(r, ev)                  # the check's exit code, for the agent ledger (off by default)
    elif typ == "merged":
        ledger_auto.on_pr(r, "merged", ev.get("number"))
        compact = _compact_pr({"available": True, "pr": {**{k: ev.get(k) for k in ("number", "url", "title")},
                                                         "state": "closed", "merged": True},
                               "merge_ready": False, "checked_at": time.time()})
        if compact:
            update(sid, pr_status=json.dumps(_keep_notified(sid, compact)))
    elif typ == "done":
        # requests the agent no longer waits for (abort, timeout) leave the phone;
        # the session-level ones (start of a direct session, draft PR) stay
        for rid, aid in json.loads(r.get("approvals") or "{}").items():
            if rid not in SESSION_APPROVALS:
                approvals.cancel(aid, "Code run ended")
        try:
            record_paid(r, _by_base(ev.get("usage_by_model") or {}))
        except Exception:  # noqa: BLE001 - accounting never stops the watcher
            log.exception("code: paid usage not recorded for %s", sid)
        if r.get("space_id") and r.get("project_id"):
            try:                           # SPEC §106.3: the project's budget
                from .. import work_budget
                work_budget.record_code_run(r, _by_base(ev.get("usage_by_model") or {}),
                                            float(ev.get("elapsed_s") or 0))
            except Exception:  # noqa: BLE001
                log.exception("code: project usage not recorded for %s", sid)
        stopped = await _on_done(row(sid) or r, ev, buf)
        _RUN_EVENTS.pop(sid, None)
        if stopped:
            return True
        if ev.get("more"):
            update(sid, status="queued")      # a queued follow-up runs next: keep watching
            return False
        update(sid, status="idle")
        return True
    elif typ == "finished":
        update(sid, status="discarded" if ev.get("action") == "discard" else "finished",
               pr_url=ev.get("pr_url"))
        return True
    return False


async def _on_plan(r: Dict[str, Any], plan: Dict[str, Any]) -> None:
    """The runner's plan changed: keep its state; a plan READY FOR REVIEW goes
    to the history (the push follows with the run's `done`)."""
    state = plan.get("state")
    if state == r.get("plan_state"):
        return
    update(r["id"], plan_state=state)
    if state != "proposed":
        return
    history_add(r.get("conversation_id"), "assistant",
                t("plan_ready_body", change=plan.get("change") or "", n=int(plan.get("total") or 0)),
                {"code": {"plan": {k: plan.get(k) for k in ("state", "change", "revision", "done", "total")}}})
    if r.get("ticket_id"):
        # SPEC §85: the plan goes to its ticket (once per revision: once per state change)
        from ..tickets import eri_work
        await eri_work.on_plan(r, plan)


async def on_review(r: Dict[str, Any], action: str, feedback: str, out: Dict[str, Any]) -> Dict[str, Any]:
    """After the runner accepted a review: history, status, watcher."""
    label = {"approve": t("review_approve"), "reject": t("review_reject"), "revise": t("review_revise")}[action]
    history_add(r.get("conversation_id"), "user", label + (f": {feedback.strip()}" if feedback.strip() else ""),
                {"code": {"review": action}})
    if out.get("started"):
        update(r["id"], status="running")
        watch(r["id"])
    elif action == "reject":
        update(r["id"], plan_state="rejected")
    return out


async def _ask_phone(r: Dict[str, Any], ev: Dict[str, Any]) -> None:
    rid = str(ev.get("request_id") or "")
    try:
        p = await acting(r)
    except ApiError as e:
        if e.code not in GONE:
            raise
        # SPEC §55: nobody may approve for a person who left: deny and stop
        await _answer_runner(r["id"], rid, False, "the person is no longer a member")
        await stop_gone(r, e.code)
        return
    # `args` may be multi-line (host_write diff, host_exec command, SPEC §27):
    # the short label keeps its first line, the push body carries it whole
    reason, args = str(ev.get("reason") or "?"), str(ev.get("args") or "")
    advisor_mid = ""
    if ev.get("tool") == ADVISOR_CRASH_TOOL:
        # SPEC §203: «the local model keeps failing, ask an API advisor?» — the model is picked HERE, among the
        # person's own; none = no card, the runner tells the agent
        advisor_mid = advisor_offer_model(p, r)
        if not advisor_mid:
            await _answer_runner(r["id"], rid, False, NO_ADVISOR_MODEL + ": the person has no API model to use")
            return
    # The runner waits CODE_APPROVAL_TIMEOUT_S (150 s) for the answer: a tool
    # approval keeps the old 2-minute life, not the 15 minutes of §26.7, or the
    # phone could approve a call the session already gave up on (2026-10-25).
    life = min(approvals.ttl_s(), TOOL_APPROVAL_S)
    mins = max(1, round(life / 60))
    label = t("label_tool", reason=reason)
    body = t("approval_tool_body", title=r.get("title") or "", args=args, mins=mins)
    card_title = t("approval_tool_title", assistant=assistant(r["owner"]), reason=reason)
    if args:
        body += " " + t("approval_len", n=len(args))       # the owner sees how long the thing is, whatever the card shows
    payload: Dict[str, Any] = {"session_id": r["id"], "request_id": rid, "action": "tool"}
    if re.fullmatch(r"[a-z_]{3,40}", str(ev.get("category") or "")):
        payload["cat"] = str(ev["category"])          # the rate cap is per category of action (approval policy)
    if advisor_mid:
        model = advisor_view({"advisor_model": advisor_mid}).get("label") or advisor_mid
        body = t("approval_advisor_body", title=r.get("title") or "", model=model, mins=mins)
        card_title = t("approval_advisor_title", assistant=assistant(r["owner"]), model=model)
        payload = {**payload, "action": "advisor", "model": advisor_mid}
    if ev.get("net_session"):
        # SPEC §138.2: the exfiltration guard's request; the Code screen also
        # offers «Consenti internet per questa sessione»
        body += " " + t("approval_net_hint")
    try:
        res = await approvals.create_custom(
            p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "tool",
            reason, f"{label}: {args.splitlines()[0] if args else ''}",
            payload, card_title, body, "eri-code",
            open_link=f"brain://code/{r['id']}", expires_in=life)
    except Exception as e:  # noqa: BLE001
        log.exception("code: approval not created")
        res = {"status": "error", "error": type(e).__name__}
    st = res.get("status")
    if st in ("created", "duplicate") and res.get("row"):
        maps = json.loads(r.get("approvals") or "{}")
        maps[rid] = res["row"]["id"]
        update(r["id"], approvals=json.dumps(maps))
        if st == "created":
            # SPEC §144: the chat that started the session learns it waits
            from ..tools import code_task
            await code_task.on_approval(r, reason, args)
        return
    if st == "too_many":
        # SPEC §171: never silent — the agent reads why nothing reached the
        # phone, the session pauses, the person hears it once per window
        await _approval_limited(r, p, rid, res)
        return
    # no phone...: deny now instead of letting the agent wait
    await _answer_runner(r["id"], rid, False, f"approval not possible ({st})")


# SPEC §171: person -> until when the «limit reached» push was already sent;
# session -> until when its run's end is covered by that push
_LIMIT_NOTIFIED: Dict[str, float] = {}


_LIMIT_PUSHED: Dict[str, float] = {}


def limit_pushed(sid: str) -> bool:
    """The session's «approval limit, session paused» push still covers it."""
    return _LIMIT_PUSHED.pop(sid, 0.0) > time.time()


def limit_reason(res: Dict[str, Any]) -> str:
    """The runner's (and the agent's) reason for a `too_many` approval result."""
    n = int(res.get("max") or 0)
    if res.get("limit") == "window":
        mins = max(1, round(float(res.get("window_s") or approvals.WINDOW_S) / 60))
        wait = max(1, round(float(res.get("retry_after_s") or 0) / 60))
        return (f"approval not possible (too_many: the approval rate limit of {n} requests per {mins} min "
                f"was reached; the next one is possible in about {wait} min)")
    return f"approval not possible (too_many: {n} approval requests are already waiting for the person)"


async def _approval_limited(r: Dict[str, Any], p: Principal, rid: str, res: Dict[str, Any]) -> None:
    retry = float(res.get("retry_after_s") or 0) if res.get("limit") == "window" else 0.0
    await _answer_runner(r["id"], rid, False, limit_reason(res), retry_after_s=retry)
    if res.get("limit") != "window":
        return
    from .. import spaces
    notify_to = spaces.person(p) if r.get("space_id") else r["owner"]
    now = time.time()
    _LIMIT_PUSHED[r["id"]] = now + retry      # the run's end needs no push of its own
    if _LIMIT_NOTIFIED.get(notify_to, 0.0) > now:
        return                         # one push per window
    _LIMIT_NOTIFIED[notify_to] = now + retry
    mins = max(1, round(float(res.get("window_s") or approvals.WINDOW_S) / 60))
    try:
        await notify.notify(notify_to, {"title": t("approval_limit_title", assistant=assistant(notify_to),
                                                   n=int(res.get("max") or 0), mins=mins),
                                        "body": t("approval_limit_body", title=r.get("title") or "",
                                                  wait=max(1, round(retry / 60))),
                                        "deep_link": f"brain://code/{r['id']}"}, category="job",
                            source="eri-code", **({"space": spaces.notify_space(p)} if r.get("space_id") else {}))
    except Exception:  # noqa: BLE001 - the agent was told already
        log.exception("code: approval-limit notification for %s", r["id"])


async def _answer_runner(sid: str, rid: str, approved: bool, reason: str = "", remember: bool = False,
                         by: str = "", retry_after_s: float = 0.0) -> bool:
    try:
        body: Dict[str, Any] = {"approved": approved, "reason": reason}
        if retry_after_s > 0:
            body["retry_after_s"] = round(retry_after_s, 1)   # SPEC §171: the session pauses until then
        if remember:
            body["remember"] = True
        if by:
            body["by"] = by[:100]           # SPEC §138.2: who allowed internet for the session
        await runner_client.runner("POST", f"/sessions/{sid}/approvals/{rid}", body)
        return True
    except ApiError as e:
        log.warning("code: approval answer for %s/%s not delivered: %s", sid, rid, e.message)
        return False


async def _on_done(r: Dict[str, Any], ev: Dict[str, Any], buf: List[Dict[str, Any]]) -> bool:
    status = str(ev.get("status") or "error")
    text = str(ev.get("text") or "").strip()
    files = ev.get("files") or []
    body = text or (f"({status})" if status != "ok" else "")
    meta = {"steps": steps_of(buf), "code": {"status": status, "usage": ev.get("usage") or {},
                                             "files": [{k: f.get(k) for k in ("path", "added", "removed",
                                                                              "status")} for f in files[:50]]}}
    if ev.get("error_code"):
        meta["code"]["error_code"] = ev["error_code"]
    if ev.get("plan"):
        meta["code"]["plan"] = {k: ev["plan"].get(k) for k in ("state", "change", "done", "total", "error",
                                                              "archived_as")}
    # Get risky actions from runner's done event
    risky_list = list(ev.get("risky") or [])
    history_add(r.get("conversation_id"), "assistant", body or "(nessuna risposta)", meta)
    # Add risky actions summary if non-empty
    if risky_list:
        risky_lines = []
        for item in risky_list:
            category = str(item.get("category") or "")
            what = str(item.get("what") or "")
            safety = item.get("safety") or {}
            # Get human-readable category label (fallback to the raw category if text not found)
            try:
                category_label = t(f"risky_cat_{category}")
            except KeyError:
                category_label = category
            if safety.get("backup"):
                backup_label = safety.get("backup_tag") or safety.get("backup")
                line = t("risky_action_with_backup", category=category_label, what=what, backup=backup_label)
            elif safety.get("ref"):
                line = t("risky_action_with_snapshot", category=category_label, what=what, ref=safety["ref"])
            else:
                line = t("risky_action_line", category=category_label, what=what)
            risky_lines.append(line)
        risky_summary = t("risky_actions_summary", n=len(risky_list)) + "\n" + "\n".join(risky_lines)
        history_add(r.get("conversation_id"), "assistant", risky_summary,
                   {"code": {"risky": risky_list}})

    if not ev.get("more"):
        from ..crews import code_slot       # SPEC §854: a crew's coding slot may be waiting for this run
        await code_slot.on_run_done(r, {**ev, "check": _last_check(buf)})
    if r.get("ticket_id") and not ev.get("more"):
        # SPEC §85: ERI replies in its ticket, once per finished run
        from ..tickets import eri_work
        await eri_work.on_run_done(r, ev)
    # SPEC §144: a session started from the chat reports there (its push replaces this one)
    reported = False
    if not ev.get("more"):
        from ..tools import code_task
        reported = await code_task.on_run_done(r, ev, _last_check(buf))
    if not ev.get("more") and limit_pushed(r["id"]):
        reported = True                # SPEC §171: one push per window, already sent
    if r.get("space_id"):
        return await _on_done_work(r, ev, buf, status, push=not reported)
    # an Auto cap and paused status always reach the phone (the owner let it run unattended)
    if reported or ev.get("more") or (attached(r["id"]) and status not in ("cap", "paused")):
        return False
    await notify.notify(r["owner"], done_notification(r, ev, _last_check(buf)), category="job",
                        source="eri-code")
    return False


async def _on_done_work(r: Dict[str, Any], ev: Dict[str, Any], buf: List[Dict[str, Any]],
                        status: str, push: bool = True) -> bool:
    """End of a run of a work session: the push goes to the PERSON who drove
    it, with the space (never the work scope, never WhatsApp). A person who
    left gets nothing, and a queued follow-up of theirs does not run.
    True = the session was stopped."""
    from .. import spaces
    try:
        p = await acting(r)
    except ApiError as e:
        if e.code not in GONE:
            log.warning("code: %s not pushed (%s)", r["id"], e.code)
            return False
        if ev.get("more"):
            await stop_gone(r, e.code)
            return True
        return False
    if not push or ev.get("more") or (attached(r["id"]) and status not in ("cap", "paused")):
        return False
    await notify.notify(spaces.person(p), done_notification(r, ev, _last_check(buf)), category="job",
                        source="eri-code", space=spaces.notify_space(p))
    return False


async def stop_gone(r: Dict[str, Any], why: str) -> None:
    """SPEC §55: the person driving a work session left the space (or lost
    ERI Code in the project): their pending approvals go, the run stops, the
    conversation says so. The session stays the project's: another member
    can resume it."""
    who = r.get("driver") or r.get("author") or "?"
    log.info("code: %s stopped, %s (%s)", r["id"], why, who)
    for rid, aid in json.loads(r.get("approvals") or "{}").items():
        if rid not in SESSION_APPROVALS:
            approvals.cancel(aid, "member gone")
    try:
        await runner_client.runner("POST", f"/sessions/{r['id']}/abort")
    except ApiError as e:
        log.warning("code: abort of %s failed (%s)", r["id"], e.code)
    history_add(r.get("conversation_id"), "assistant", t("member_gone", who=who, assistant=assistant(r.get("owner"))),
                {"code": {"stopped": why}})
    update(r["id"], status="idle")
