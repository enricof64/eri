# SPDX-License-Identifier: MPL-2.0
"""Getting a pending request in front of the person: the push to the right app, the in-chat card,
the reminder and the hand-over when a viewer leaves."""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict, Optional

from .. import notify, notify_owner
from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal
from .rules import log


REMIND_AFTER_S = 300.0        # a pending push nobody answered gets ONE reminder (SPEC §225)
REMIND_MIN_LEFT_S = 120.0


async def remind(now: Optional[float] = None) -> int:
    """One reminder push for a request that is still pending after
    REMIND_AFTER_S, was pushed (not shown in a chat) and has time left."""
    now = now if now is not None else time.time()
    n = 0
    for r in _ap._rows("SELECT * FROM approvals WHERE status='pending' AND pushed=1 AND inline=0 "
                   "AND created<=? AND expires>?", (now - REMIND_AFTER_S, now + REMIND_MIN_LEFT_S)):
        meta = _ap._meta(r)
        if meta.get("reminded") or (r.get("kind") == "code" and _code_viewers(r)):
            continue
        meta["reminded"] = True
        if _ap._write("UPDATE approvals SET params=? WHERE id=? AND status='pending'",
                  (json.dumps(meta, ensure_ascii=False), r["id"])) != 1:
            continue
        r = {**r, "title": "Ancora in attesa: " + str(r.get("title") or _ap._text(r))}
        try:
            res = await _ap._push_request(r, "reminder")
            n += 1 if res.delivered else 0
        except Exception:  # noqa: BLE001 - a reminder never breaks the sweeper
            log.exception("APPROVAZIONE %s: reminder failed", r["id"])
    return n


def _approver_app(owner: str, app: str) -> str:
    """`app` if a phone of that app is registered with an approver token
    (else its Approva would get a 403), otherwise Second Brain."""
    if app == "brain":
        return app
    from .. import ops_devices, push
    try:
        regs = [r for r in push.store().load() if r.get("user_id") == owner
                and push.app_of(r) == app and not r.get("stale")]
    except Exception:  # noqa: BLE001
        return "brain"
    for r in regs:
        pr = Principal(user_id=owner, scopes=(owner,), token_name=r.get("token_name") or "",
                       declared_scope=owner)
        if ops_devices.has(pr, "approve"):
            return app
    return "brain"


PUSH_BODY_MAX = 1000          # what a push carries (`notify._clean_payload` cuts anything longer)


def push_body(body: str) -> tuple:
    """(text for the push, truncated). A card longer than the push limit says so, with how much is missing; the push never ends
    mid-sentence as if it were whole."""
    body = body or ""
    if len(body) <= PUSH_BODY_MAX:
        return body, False
    note = f"\n[truncated, {len(body)} characters in all: open the card to read it all / testo troncato: apri la scheda]"
    keep = PUSH_BODY_MAX - len(note)
    return body[:keep].rstrip() + note, True


async def _push_request(row: Dict[str, Any], source: str) -> "notify.DeliveryResult":
    """The push with Approva/Nega, to the request's app. A card whose text does not fit the push carries no nonce: the notification
    has no Approve/Deny action (a decision needs the whole text), only «Open»."""
    aid = row["id"]
    meta = _ap._meta(row)
    shown, truncated = push_body(row.get("body") or "")
    push = {
        "type": "approval",
        "title": row.get("title") or f"{_ap.assistant_name(_ap.target(row))} vuole {_ap._text(row)}",
        "body": shown,
        "deep_link": f"brain://approvals/{aid}",
        # Data for the Approve/Deny buttons. They do NOT end up in the notification
        # archive (the inbox records only title/body/link) nor on WhatsApp.
        "approval": {"id": aid, "nonce": row["nonce"], "verb": row["verb"], "arg": row["arg"],
                     "text": _ap._text(row), "requester": row["requester"], "expires": int(row["expires"])},
    }
    if truncated:
        push["approval"].pop("nonce", None)
        push["approval"]["truncated"] = True
    if meta.get("open_link"):
        # where «Apri» leads (e.g. the ERI Code session asking): the phone adds
        # it next to Approva/Nega (SPEC §25.14)
        push["approval"]["open_link"] = meta["open_link"]
    push["approval"].update(_ap._extras(row, meta))
    app = _approver_app(_ap.target(row), row.get("app") or notify_owner.approvals_app())
    res = await notify.notify(_ap.target(row), push, channel="push", category="approval",
                              source=source, app=app, **_ap._sp_kw(row))
    if res.delivered:
        _ap._write("UPDATE approvals SET notification_id=?, pushed=1 WHERE id=?", (res.notification_id, aid))
        if row.get("group_id"):
            # one push for the whole group (also for the members that join later)
            _ap._write("UPDATE approvals SET pushed=1 WHERE group_id=? AND status='pending'", (row["group_id"],))
    return res


# ── in-chat display (SPEC §26.3) ────────────────────────────────────────────

# Kinds a spoken yes may approve on a car connection (SPEC §170.3). Everything else (ops, credential,
# finance, mail, MCP, browser, code...) is decided on the phone: a voice in a car cannot be told from a
# passenger or the radio, and the server cannot tell the decision from a biometric one.
CAR_VOICE_KINDS = frozenset({"graph_refresh"})


def conn_is_car(conn: Any) -> bool:
    """True for a connection that declared `mode: car` (Android Auto)."""
    ctx = getattr(conn, "context", None)
    return isinstance(ctx, dict) and str(ctx.get("mode") or "").strip().lower() == "car"


def conn_can_approve(row: Dict[str, Any], conn: Any) -> bool:
    return viewer_can_approve(row, getattr(conn, "p", None), car=conn_is_car(conn))


def viewer_can_approve(row: Dict[str, Any], p: Optional[Principal], car: bool = False) -> bool:
    if car and (row.get("kind") or "ops") not in CAR_VOICE_KINDS:
        return False
    if not _ap.mine(row, p):
        return False
    pp = _ap._as_person(p)
    if (row.get("kind") or "ops") == "ops":
        return _ap.can_approve(pp)
    if (row.get("kind") or "") == "credential":
        # SPEC §232: only the owner's phone; the web login never (the key is on the phone)
        return _ap.can_approve(pp) and not _ap.web_approver(pp)
    if _ap.phone_only_kind(row.get("kind")):
        # ERI Finance: the phone app only (its unlock / biometric); the web login sees the card as «approve on your phone»
        return _ap.phone_approver(pp)
    return _ap.is_approver_token(pp) or _ap.web_approver(pp)


def card(row: Dict[str, Any], p: Optional[Principal] = None, car: bool = False) -> Dict[str, Any]:
    """What a chat client shows: the request, texts, parameters, and — only
    for a client whose token can approve — the nonce."""
    meta = _ap._meta(row)
    d = _ap.public(row)
    d.update({"title": row.get("title") or "", "body": row.get("body") or "",
              "agent": row.get("agent") or _ap.assistant_name(row.get("owner")), "params": meta.get("params") or {},
              "params_text": _ap.params_text(meta.get("params") or {}),
              "conversation_id": row.get("conversation_id"), "can_approve": False})
    if meta.get("open_link"):
        d["open_link"] = meta["open_link"]
    d.update(_ap._extras(row, meta))
    if row["status"] == "pending" and not viewer_can_approve(row, p, car=car) and _ap.phone_only_kind(row.get("kind")):
        d["approve_on_phone"] = True        # no nonce: the client shows «approve on your phone»
    if row["status"] == "pending" and viewer_can_approve(row, p, car=car):
        d["can_approve"] = True
        d["nonce"] = row["nonce"]
        if row.get("fp"):
            d["fingerprint"] = row["fp"]
    if row.get("group_id"):
        d["group_title"] = str(meta.get("batch_title") or "")[:120]
    return d


def _viewers(row: Dict[str, Any]) -> list:
    from .. import turns
    return turns.viewers(row["owner"], row.get("conversation_id"), row.get("session_id"))


def _code_session(row: Dict[str, Any]) -> Optional[str]:
    """The ERI Code session a `code` request belongs to (None otherwise, or gc)."""
    if (row.get("kind") or "") != "code":
        return None
    try:
        d = json.loads(row.get("payload") or "{}")
    except ValueError:
        return None
    if not isinstance(d, dict) or d.get("action") == "gc":
        return None
    sid = d.get("session_id")
    return str(sid) if sid else None


def _code_viewers(row: Dict[str, Any]) -> list:
    """Principals with the request's Code session on screen (SSE view=1):
    that screen shows the card itself (SPEC §26.3)."""
    sid = _code_session(row)
    if not sid:
        return []
    from ..code import service as code_svc
    return code_svc.viewers_of(sid)


async def show_inline(row: Dict[str, Any]) -> bool:
    """Send the card to the clients viewing the conversation the request
    comes from. True if at least one of them can approve (push not needed)."""
    if not row or row.get("status") != "pending":
        return False
    approver = False
    viewers = _viewers(row)
    for conn in viewers:
        c = card(row, getattr(conn, "p", None), car=conn_is_car(conn))
        try:
            await conn.send({"type": "approval_request", "conversation_id": row.get("conversation_id"),
                             "approval": c})
        except Exception:  # noqa: BLE001 — a dead socket is not a viewer
            continue
        if c["can_approve"]:
            approver = True
            shown = getattr(conn, "shown_approvals", None)
            if isinstance(shown, set):
                shown.add(row["id"])
    if not approver and any(viewer_can_approve(row, p) for p in _code_viewers(row)):
        approver = True        # the Code screen shows the card (it reads it on `approval_pending`)
    from .. import turns
    mine = [c for c in list(turns._CONNS) if getattr(getattr(c, "p", None), "user_id", None) == row["owner"]]
    log.info("APPROVAZIONE %s: show_inline approver=%s viewers=%d sockets=%d not_viewing=%d", row["id"], approver,
             len(viewers), len(mine), sum(1 for c in mine if not getattr(c, "viewing", True)))
    return approver


async def replay_pending(conn: Any, cid: Optional[str] = None) -> None:
    """A client (re)opened a conversation: show its requests still pending."""
    p = getattr(conn, "p", None)
    cid = cid or getattr(conn, "conversation_id", None)
    if p is None or not cid or not _ap.available():
        return
    _ap.expire_old()
    rows = _ap._rows("SELECT * FROM approvals WHERE owner=? AND conversation_id=? AND status='pending'",
                 (p.user_id, cid))
    for r in rows:
        c = card(r, p, car=conn_is_car(conn))
        try:
            await conn.send({"type": "approval_request", "conversation_id": cid, "approval": c,
                             "replay": True})
        except Exception:  # noqa: BLE001
            return
        if c["can_approve"] and cid == getattr(conn, "conversation_id", None):
            conn.shown_approvals.add(r["id"])


async def viewer_changed(conn: Any) -> None:
    """A client closed, went to background or left the conversation: the
    requests it was showing (and nobody else who can approve is showing) now
    go to the phone as a push."""
    shown = getattr(conn, "shown_approvals", None)
    if not shown:
        return
    from .. import turns
    for aid in list(shown):
        r = _ap.get(aid)
        if r is None or r["status"] != "pending" or r.get("pushed"):
            shown.discard(aid)
            continue
        if conn in _viewers(r) and turns.is_live(conn):
            continue                                   # still looking at it
        shown.discard(aid)
        if any(conn_can_approve(r, v) for v in _viewers(r) if v is not conn):
            continue
        if any(viewer_can_approve(r, q) for q in _code_viewers(r)):
            continue
        res = await _ap._push_request(r, "approval_deferred")
        log.info("APPROVAZIONE %s: chi la vedeva in chat se n'e' andato, push %s", aid,
                 "inviato" if res.delivered else "NON consegnato")


async def code_viewer_gone(sid: str) -> int:
    """The Code screen of session `sid` closed or went to background: its
    requests shown only there (inline, never pushed) go to the phone now,
    once, unless another approving viewer still shows them. Returns how
    many were pushed."""
    if not _ap.available():
        return 0
    _ap.expire_old()
    n = 0
    for r in _ap._rows("SELECT * FROM approvals WHERE kind='code' AND status='pending' AND inline=1 "
                   "AND pushed=0", ()):
        if _code_session(r) != sid:
            continue
        if any(viewer_can_approve(r, q) for q in _code_viewers(r)):
            continue
        if any(conn_can_approve(r, v) for v in _viewers(r)):
            continue
        res = await _ap._push_request(r, "approval_deferred")
        n += 1 if res.delivered else 0
        log.info("APPROVAZIONE %s: la schermata Code non e' piu' aperta, push %s", r["id"],
                 "inviato" if res.delivered else "NON consegnato")
    return n


# ── the client that asked shows it first (ERI Code, 19/12) ─────────────────

def code_hold_seconds() -> float:
    """`CODE_APPROVAL_HOLD_S` (default 30, 0 = off): how long a Code request asked from a client that can
    approve waits for that client's screen (a `view=1` stream of the session) before the push goes out."""
    try:
        return max(0.0, min(float(os.getenv("CODE_APPROVAL_HOLD_S", "30")), 300.0))
    except ValueError:
        return 30.0


def hold_for_viewer(row: Dict[str, Any], p: Optional[Principal]) -> bool:
    """A Code request asked by `p` right now (e.g. Full-auto when a session is created from the computer):
    the session's screen is not open yet, so nobody is a viewer and the push would go to the phone at once.
    When `p` can approve it, the request is marked shown in line (`inline=1`, not pushed) with a deadline
    (`hold_until`); `release_code_holds` pushes it once if no approving screen showed up by then. The
    phone's approval list has it all along. False = no hold (another kind, `p` cannot approve, hold off)."""
    hold = code_hold_seconds()
    if hold <= 0 or not row or (row.get("kind") or "") != "code" or not _code_session(row):
        return False
    # the computer (web or desktop app, a real login): the phone app shows its own request at once anyway
    if not viewer_can_approve(row, p) or not _ap.web_approver(_ap._as_person(p)):
        return False
    meta = _ap._meta(row)
    meta["hold_until"] = time.time() + hold
    n = _ap._write("UPDATE approvals SET inline=1, params=? WHERE id=? AND status='pending' AND pushed=0",
                   (json.dumps(meta, ensure_ascii=False), row["id"]))
    return n == 1


def code_web_fallback_seconds() -> float:
    """`CODE_APPROVAL_WEB_FALLBACK_S` (default 120, 0 = never): a Code request shown only on computer screens
    (web / desktop logins) goes to the phone after this long anyway. A tab left visible on an unattended PC
    still counts as «on screen» (a locked screen does not always hide the page), so without it the request
    would wait there until it expires. Capped at half the request's life (`release_code_holds`)."""
    try:
        return max(0.0, min(float(os.getenv("CODE_APPROVAL_WEB_FALLBACK_S", "120")), 3600.0))
    except ValueError:
        return 120.0


async def release_code_holds(now: Optional[float] = None) -> int:
    """Code requests shown in line and never pushed that should reach the phone now, once (the sweeper runs
    it, so a restart loses none):
    - held for the screen that asked (`hold_until`) and no approving screen showed up by then;
    - shown only on computer screens (no phone app viewing) for `code_web_fallback_seconds()`;
    - shown in line but nobody is viewing any more (a missed hand-over) for that same time.
    An app viewer (approver token) showing it keeps it off the phone, as before."""
    now = now if now is not None else time.time()
    fallback = code_web_fallback_seconds()
    n = 0
    for r in _ap._rows("SELECT * FROM approvals WHERE kind='code' AND status='pending' AND inline=1 AND pushed=0", ()):
        until = _ap._meta(r).get("hold_until")
        created = float(r.get("created") or now)
        # never more than half the request's life: a tool call's 2-minute request leaves the phone a minute
        wait = min(fallback, max(15.0, (float(r.get("expires") or created) - created) / 2))
        late = fallback > 0 and now >= created + wait
        approving = [q for q in _code_viewers(r) if viewer_can_approve(r, q)]
        approving += [getattr(v, "p", None) for v in _viewers(r) if conn_can_approve(r, v)]
        if approving:
            if any(not _ap.web_approver(_ap._as_person(q)) for q in approving):
                continue                               # the phone app shows it: no push (SPEC §26.3)
            if not late:
                continue                               # a computer shows it: give the person time there
        elif isinstance(until, (int, float)):
            if until > now:
                continue                               # still waiting for the screen that asked
        elif not late:
            continue                                   # the viewer-gone hand-over normally pushes these
        res = await _ap._push_request(r, "approval_deferred")
        n += 1 if res.delivered else 0
        log.info("APPROVAZIONE %s: non decisa sullo schermo del computer, push %s", r["id"],
                 "inviato" if res.delivered else "NON consegnato")
    return n
