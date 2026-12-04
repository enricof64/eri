# SPDX-License-Identifier: AGPL-3.0-only
"""«Non va» on an ERI answer → automatic diagnosis → internal ticket (SPEC §152).

1. The person who owns the conversation taps «Non va» on an assistant message
   (optional one-line note). A row is queued (`store.create`); a second tap
   on the same message returns the same row.
2. In the background (one at a time, the background LLM lane) the turn's
   trace is built (`trace.build`, bounded and redacted), the reasoning model
   writes the verdict (`diagnose.run`).
3. If the person chose a ticket project (ERI Chat preference
   `feedback_project` = ``ws_…/<project id>``), a `bug` ticket is created there
   AS THE PERSON through mem0-api's internal door (their membership and
   capabilities decide; no project, no right → no ticket, the verdict stays),
   linked to the conversation. Then the person gets a push.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, Optional, Tuple

from .. import notify, spaces
from ..errors import ApiError
from . import diagnose, store, trace

log = logging.getLogger("brain-assist.feedback")

NOTE_CHARS = 300
_SEM: Optional[asyncio.Semaphore] = None
_SEM_LOOP = None
_TASKS: set = set()


def daily_limit() -> int:
    try:
        return max(1, int(os.getenv("CHAT_FEEDBACK_DAILY_MAX", "30")))
    except ValueError:
        return 30


def autorun() -> bool:
    return os.getenv("CHAT_FEEDBACK_AUTORUN", "1").strip().lower() not in ("0", "false", "no", "off")


def enabled() -> bool:
    return os.getenv("CHAT_FEEDBACK_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def _sem() -> asyncio.Semaphore:
    global _SEM, _SEM_LOOP
    loop = asyncio.get_running_loop()
    if _SEM is None or _SEM_LOOP is not loop:
        _SEM, _SEM_LOOP = asyncio.Semaphore(1), loop
    return _SEM


def is_owner(conv: Dict[str, Any], acc: Any) -> bool:
    """Only the conversation's owner: in the personal space the person's own
    chat (not a shared account's), in a work space the chat's author."""
    if acc.space_id is not None:
        return bool(conv.get("author")) and conv.get("author") == acc.viewer
    return conv.get("owner") == acc.user_id


def public(r: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if r is None:
        return {"feedback": None}
    out: Dict[str, Any] = {"id": r["id"], "status": r["status"], "note": r.get("note") or "",
                           "message_id": r["message_id"], "conversation_id": r["conversation_id"],
                           "created_at": r["created"], "updated_at": r["updated"]}
    if r.get("verdict"):
        out["verdict"] = r["verdict"]
    t = r.get("ticket") or {}
    if t.get("key") or t.get("id"):
        out["ticket"] = {k: t[k] for k in ("key", "id", "space_id", "project_id") if t.get(k)}
    elif t.get("skipped"):
        out["ticket_skipped"] = t["skipped"]
    if r.get("error"):
        out["error"] = r["error"]
    return {"feedback": out}


async def submit(p: Any, cid: str, mid: str, note: str, share_text: bool = False) -> Dict[str, Any]:
    from ..history import service as hsvc
    if not enabled():
        raise ApiError(404, "feedback.disabled", "«Non va» is not enabled on this server")
    conv, acc = await hsvc.readable(cid, p)
    if not is_owner(conv, acc):
        raise ApiError(403, "feedback.forbidden", "only the conversation's owner can report an answer")
    msg = hsvc.store().get_message(mid)
    if msg is None or msg.get("conversation_id") != conv["id"] or msg.get("role") != "assistant":
        raise ApiError(404, "feedback.message_not_found", "no answer with this id in the conversation")
    person = spaces.person(p)
    note = " ".join(str(note or "").split())[:NOTE_CHARS]
    old = store.for_message(mid, person)
    if old is None and store.count_since(person, time.time() - 86400) >= daily_limit():
        raise ApiError(429, "feedback.too_many", "too many reports today")
    row = store.create(person=person, owner=conv["owner"], space_id=conv.get("space_id"),
                       conversation_id=conv["id"], message_id=mid, note=note,
                       principal=json.dumps({"space": spaces.notify_space(p), "share_text": bool(share_text)}))
    if row["status"] == "queued" and autorun():
        _spawn(row["id"])
    return public(row)


async def read(p: Any, cid: str, mid: str) -> Dict[str, Any]:
    from ..history import service as hsvc
    conv, acc = await hsvc.readable(cid, p)
    if not is_owner(conv, acc):
        raise ApiError(403, "feedback.forbidden", "only the conversation's owner can report an answer")
    r = store.for_message(mid, spaces.person(p))
    if r is not None and r["conversation_id"] != conv["id"]:
        r = None
    return public(r)


def _spawn(fid: str) -> None:
    try:
        task = asyncio.get_running_loop().create_task(run(fid))
    except RuntimeError:
        return
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


def recover() -> int:
    """At start-up: reports left queued or running by a restart run again."""
    if not enabled() or not autorun():
        return 0
    ids = store.pending()
    for fid in ids:
        store.requeue(fid)
        _spawn(fid)
    return len(ids)


def _target(person: str) -> Optional[Tuple[str, str]]:
    from .. import chat_prefs
    raw = chat_prefs.get(person).get("feedback_project") or ""
    if "/" not in raw:
        return None
    sid, pid = raw.split("/", 1)
    return (sid, pid) if sid and pid else None


async def _ticket(r: Dict[str, Any], verdict: Dict[str, Any], tr: Dict[str, Any]) -> Dict[str, Any]:
    from ..tickets import client as tclient
    tgt = _target(r["person"])
    if tgt is None:
        return {"skipped": "no_project"}
    sid, pid = tgt
    link = f"brain://chat/{r['conversation_id']}"
    # Audit P-15: the project's members read this ticket. The question, the answer, the note and the diagnosis'
    # wording go in only when the person said so when they reported (`share_text`); the default is the structure.
    try:
        share = bool((json.loads(r.get("principal") or "{}") or {}).get("share_text"))
    except ValueError:
        share = False
    body = {"title": diagnose.title(verdict, share), "body": diagnose.ticket_body(verdict, tr, link, share),
            "type": "bug", "priority": {"high": "high", "medium": "medium", "low": "low"}.get(
                verdict.get("severity"), "medium"),
            "labels": ["eri-feedback", str(verdict.get("category") or "reasoning")]}
    try:
        t = await tclient.call("POST", tclient.space_path(sid, "projects", pid, "tickets"),
                               as_user=r["person"], via="eri:feedback", json=body,
                               headers={"Idempotency-Key": "eri-" + r["id"]})
    except tclient.TicketError as e:
        log.warning("feedback %s: ticket not created (%s)", r["id"], e.code)
        return {"skipped": e.code}
    out = {"key": t.get("key"), "id": t.get("id"), "space_id": sid, "project_id": pid}
    try:
        await tclient.call("POST", tclient.space_path(sid, "tickets", t["id"], "links"),
                           as_user=r["person"], via="eri:feedback",
                           json={"kind": "conversation", "ref": r["conversation_id"],
                                 "meta": {"message_id": r["message_id"]}})
    except (tclient.TicketError, KeyError) as e:
        log.info("feedback %s: conversation link not added (%s)", r["id"], getattr(e, "code", e))
    return out


async def run(fid: str) -> Optional[Dict[str, Any]]:
    """Diagnose one queued report; never raises (a failure is stored)."""
    from ..history import service as hsvc
    async with _sem():
        if not store.claim(fid):
            return store.get(fid)
        r = store.get(fid) or {}
        verdict = None
        try:
            st = hsvc.store()
            conv = st.get_conversation(r["conversation_id"])
            msg = st.get_message(r["message_id"])
            if conv is None or msg is None:
                raise ApiError(404, "feedback.gone", "the conversation or the answer no longer exists")
            tr = trace.build(st, conv, msg, r.get("note") or "")
            verdict = await diagnose.run(tr)
            # SPEC §159: the procedures the answer used, and a fix that is a way of working
            from ..skills import learn
            sk = learn.after_feedback(r["person"], msg, verdict, space_id=r.get("space_id"),
                                      ctx={"conversation_id": r["conversation_id"], "report_id": fid})
            if sk and sk.get("action") in ("created", "updated"):
                verdict["skill"] = sk
            ticket = await _ticket(r, verdict, tr)
            store.finish(fid, "done", trace=tr, verdict=verdict, ticket=ticket)
        except ApiError as e:
            log.warning("feedback %s: diagnosis failed (%s)", fid, e.code)
            store.finish(fid, "failed", error=e.code)
        except Exception as e:  # noqa: BLE001 — stored as failed, the person can retry
            log.exception("feedback %s: diagnosis failed", fid)
            store.finish(fid, "failed", error=type(e).__name__)
        await _notify(store.get(fid) or r, verdict)
        return store.get(fid)


async def _notify(r: Dict[str, Any], verdict: Optional[Dict[str, Any]]) -> None:
    try:
        space = (json.loads(r.get("principal") or "{}") or {}).get("space")
    except ValueError:
        space = None
    key = ((r.get("ticket") or {}).get("key") or "") if isinstance(r.get("ticket"), dict) else ""
    payload = {**diagnose.notification(verdict, key),
               "deep_link": f"brain://chat/{r.get('conversation_id')}",
               "conversation_id": r.get("conversation_id"), "type": "chat_feedback"}
    try:
        await notify.notify(r["person"], payload, "push", category="job", source="chat_feedback",
                            app="chat", **({"space": space} if space else {}))
    except Exception:  # noqa: BLE001 — the verdict is stored either way
        log.warning("feedback %s: notification not sent", r.get("id"))
