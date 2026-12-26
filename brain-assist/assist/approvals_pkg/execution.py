# SPDX-License-Identifier: MPL-2.0
"""Executing an approved request (broker or the registered executor) and the decision itself."""
from __future__ import annotations

import asyncio
import hmac
import time
from typing import Any, Dict, Tuple

from ..lazy_facade import lazy_module

_ap = lazy_module("assist.approvals")  # facade, read at call time: tests patch seams there (see lazy_facade.py)
from ..auth import Principal
from ..errors import ApiError
from .rules import log


def _explain(rc: int, out: bytes, err: bytes) -> Tuple[bool, str]:
    from ..tools import ops
    body = ops.shorten(ops.clean(out), tail=True, n=600)
    first = ops._first_line(err)
    if rc == 0:
        return True, body or "eseguito"
    if rc == 64:
        return False, f"rifiutato dal broker ({first or 'nessun dettaglio'})"
    if rc == 70:
        return False, f"eseguito ma fallito sull'host. {body}".strip()
    if rc == 75:
        return False, "il broker non riesce a scrivere l'audit e rifiuta tutto (fail-closed)"
    if rc == 255:
        return False, f"connessione SSH non riuscita ({first or 'nessun dettaglio'})"
    return False, f"errore inatteso (codice {rc}) {first}".strip()


async def execute(aid: str) -> Dict[str, Any]:
    """Run on the broker a request that is ALREADY approved (status `approved`)."""
    from ..tools import ops
    r = _ap.get(aid)
    if r is None or r["status"] != "approved":
        return r or {}
    if (r.get("kind") or "ops") != "ops":
        return await _execute_custom(r)
    spec = _ap.VERBS[r["verb"]]
    key = _ap.load_key()
    rc, ok, text = -1, False, ""
    if key is None:
        text = "chiave delle approvazioni non disponibile: nulla eseguito"
    else:
        cmd = _ap.broker_command(key, aid, r["verb"], r["arg"])
        try:
            rc, out, err = await ops.RUNNER(ops.ssh_argv(cmd), spec.timeout_s)
            ok, text = _explain(rc, out, err)
        except asyncio.TimeoutError:
            text = f"nessuna risposta dal broker in {spec.timeout_s:.0f} s: esito sconosciuto"
        except OSError as e:
            text = f"client SSH non disponibile ({type(e).__name__})"
        # In the log: id, verb, argument, outcome. Never the command (it carries the signature).
        log.info("APPROVAZIONE %s eseguita: %s %s rc=%s", aid, r["verb"], r["arg"], rc)
    status = "executed" if ok else "failed"
    _ap._write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           (status, time.time(), rc, text[:1000], _ap.summarize(text), aid))
    r = _ap.get(aid) or r
    what = _ap.describe(r["verb"], r["arg"])
    if ok:
        await _ap._outcome(r, f"Fatto: {spec.done} {r['arg']}", text[:600])
    else:
        await _ap._outcome(r, f"Non riuscito: {what}", text[:600])
    return r


async def _execute_custom(r: Dict[str, Any]) -> Dict[str, Any]:
    fn = _ap.EXECUTORS.get(r["kind"])
    ok, title, body = False, f"Non riuscito: {_ap._text(r)}", "executor not available: nothing executed"
    if fn is not None:
        try:
            ok, title, body = await fn(r)
        except Exception as e:  # noqa: BLE001 - the outcome must reach the phone
            log.exception("APPROVAZIONE %s: esecuzione %s fallita", r["id"], r["kind"])
            body = f"error ({type(e).__name__})"
    _ap._write("UPDATE approvals SET status=?, finished=?, rc=?, result=?, summary=? WHERE id=?",
           ("executed" if ok else "failed", time.time(), 0 if ok else 1, str(body)[:4000],
            _ap.summarize(body), r["id"]))
    log.info("APPROVAZIONE %s eseguita: %s %s ok=%s", r["id"], r["kind"], r["arg"], ok)
    if r["kind"] == "mcp":
        # SPEC §235: an approved MCP write is an effect too (same counts-only row, flag-gated);
        # one place for the single and the batch path
        try:
            from .. import undo_log
            undo_log.record_approved(r, ok)
        except Exception:  # noqa: BLE001 - the log never fails an execution
            log.exception("APPROVAZIONE %s: undo log not recorded", r["id"])
    r = _ap.get(r["id"]) or r
    await _ap._outcome(r, title, str(body)[:600])
    return r


async def decide(p: Principal, aid: str, decision: str, nonce: str, remember: bool = False,
                 batch_id: str = "") -> Dict[str, Any]:
    _ap._guard(p)
    r = _ap.get(aid)
    # Another owner's request = nonexistent (no hint).
    if r is None or not _ap.mine(r, p):
        raise ApiError(404, "approvals.not_found", "approval request not found")
    if (r.get("kind") or "") == "credential" and decision == "approve":
        # SPEC §232: the approval IS the sealed envelope (POST /v1/app/credentials/{id}/envelope)
        raise ApiError(409, "approvals.credential_relay", "a credential request is approved only with its sealed envelope")
    if (r.get("kind") or "ops") == "ops":
        if not _ap.configured():
            raise ApiError(503, "approvals.not_configured", "approvals are not configured on this server")
        if not _ap.can_approve(_ap._as_person(p)):
            raise ApiError(403, "approvals.forbidden", "this token cannot approve server actions")
    if _ap.phone_only_kind(r.get("kind")) and decision == "approve" and not _ap.phone_approver(_ap._as_person(p)):
        # ERI Finance: never from the web login or a dashboard, whatever the nonce (the list route no longer shows it there)
        raise ApiError(403, "approvals.phone_only", "this request is approved on the phone app only")
    if (r.get("kind") or "") == "architect" and decision == "approve":
        # SPEC §814.2: a builder change is approved where it is built (web or desktop login), not from a phone app
        from ..builder import gate as _bgate
        if not _bgate.surface_ok(p):
            raise ApiError(403, "builder.surface", _bgate.SURFACE_MESSAGE)
    if r.get("space_id") and decision == "approve":
        # SPEC §54.5: still a member NOW (space.member_gone otherwise)
        from .. import spaces
        await spaces.for_person(r.get("requested_by") or "", r["space_id"], p.token_name)
    if not hmac.compare_digest(str(r["nonce"]).encode(), str(nonce or "").encode()):
        bad = int(r.get("bad_nonce") or 0) + 1
        if bad >= _ap.MAX_BAD_NONCE and r["status"] == "pending":
            _ap._write("UPDATE approvals SET bad_nonce=?, status='cancelled', result=? WHERE id=?",
                   (bad, "troppi nonce errati", aid))
            log.warning("APPROVAZIONE %s annullata: %d nonce errati", aid, bad)
        else:
            _ap._write("UPDATE approvals SET bad_nonce=? WHERE id=?", (bad, aid))
        raise ApiError(403, "approvals.nonce", "wrong nonce for this approval request")
    now = time.time()
    if r["status"] == "pending" and now > r["expires"]:
        _ap._write("UPDATE approvals SET status='expired' WHERE id=? AND status='pending'", (aid,))
        raise ApiError(410, "approvals.expired", "approval request expired")
    if r["status"] != "pending":
        if r["status"] == "expired":
            raise ApiError(410, "approvals.expired", "approval request expired")
        raise ApiError(409, "approvals.decided", f"approval request already {r['status']}")
    new = "approved" if decision == "approve" else "denied"
    # ATOMIC transition: of two parallel "Approve" (notification + open app) only
    # one goes through. Single use here too, before the broker signature.
    n = _ap._write("UPDATE approvals SET status=?, decided_at=?, decided_by=?, batch_id=? "
               "WHERE id=? AND status='pending' AND expires>=?",
               (new, now, p.token_name, batch_id or None, aid, now))
    if n != 1:
        cur = _ap.get(aid) or r
        if cur["status"] == "expired" or now > cur["expires"]:
            raise ApiError(410, "approvals.expired", "approval request expired")
        raise ApiError(409, "approvals.decided", f"approval request already {cur['status']}")
    log.info("APPROVAZIONE %s %s da %s", aid, new, p.token_name)
    r = _ap.get(aid) or r
    if new == "approved" and remember and _ap._meta(r).get("remember"):
        # SPEC §157.3: «allow for this session/site» — recorded BEFORE the
        # execution, which may lead to the next request of the same kind
        fn = _ap.REMEMBER_HANDLERS.get(r.get("kind") or "ops")
        if fn is not None:
            try:
                fn(r)
            except Exception:  # noqa: BLE001 - the approval itself stands
                log.exception("APPROVAZIONE %s: remember handler %s", aid, r.get("kind"))
    if new == "approved":
        t = asyncio.create_task(_ap.execute(aid))
        _ap._TASKS.add(t)
        t.add_done_callback(_ap._TASKS.discard)
    else:
        handler = _ap.DENY_HANDLERS.get(r.get("kind") or "ops")
        if handler is not None:
            try:
                await handler(r)
            except Exception:  # noqa: BLE001 - the denial itself already stands
                log.exception("APPROVAZIONE %s: deny handler %s", aid, r.get("kind"))
        await _ap._outcome(r, f"Negato: {_ap._text(r)}",
                       "Non è stato eseguito nulla.")
    return _ap.public(r)
