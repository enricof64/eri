# SPDX-License-Identifier: MPL-2.0
"""A crew's coding slot (SPEC §854.1): an ERI Code session in a worktree of the crew's project, behind `CREWS_CODE_SLOTS`.

Everything is ERI Code's own: `code_task.checkout` (the project's checkout and §55 permissions) and `croutes.create`
(code permission, model rules, approvals to the person's phone). The slot only chooses the mode, from ERI Code's own
list (`classic` by default; `semi_auto`/`full_auto` need `auto_confirmed`, and `full_auto` still asks its own approval).
The run ends with the watcher's «run done» event (`on_run_done`, called from `code/watcher.py`)."""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

from ..errors import ApiError

log = logging.getLogger("brain-assist.crews.code")
_WAIT: Dict[str, "asyncio.Future[Dict[str, Any]]"] = {}
_DONE: Dict[str, Dict[str, Any]] = {}          # a run that ended before the runner started waiting (bounded)


def enabled() -> bool:
    return os.getenv("CREWS_CODE_SLOTS", "").strip().lower() in ("1", "true", "yes", "on")


def timeout_s() -> float:
    try:
        return max(60.0, min(14400.0, float(os.getenv("CREWS_CODE_TIMEOUT_S", "1800"))))
    except ValueError:
        return 1800.0


async def on_run_done(r: Dict[str, Any], ev: Dict[str, Any]) -> bool:
    """Called by the watcher when a session's run ended (no follow-up queued). True = a crew slot was waiting."""
    sid = str(r.get("id") or "")
    if ev.get("more") or not sid:
        return False
    fut = _WAIT.get(sid)
    if fut is not None and not fut.done():
        fut.set_result(ev)
        return True
    if sid in _WAIT:
        return False
    if len(_DONE) > 64:
        _DONE.clear()
    _DONE[sid] = ev
    return False


def _proofs(out: List[Dict[str, Any]], sid: str, ev: Dict[str, Any], pr: Optional[str]) -> None:
    """Evidence for the blind verifier from the run's end event: the session's last check (a MACHINE signal: its `ok` is the
    exit status the runner measured) and the PR. Nothing here is text an agent wrote about itself."""
    from .. import blind_verify
    chk = ev.get("check") if isinstance(ev.get("check"), dict) else None
    if chk and isinstance(chk.get("ok"), bool):
        e = blind_verify.evidence("check:" + "".join(c for c in sid if c.isalnum() or c in "_-")[:24],
                                  str(chk.get("cmd") or chk.get("tail") or "")[:400], machine=True, passed=chk["ok"])
        if e:
            out.append(e)
    n = (pr or "").rstrip("/").rsplit("/", 1)[-1]
    if n.isdigit():
        e = blind_verify.evidence("pr:" + n[:12])
        if e:
            out.append(e)


async def run(p: Any, crew: Dict[str, Any], slot: Dict[str, Any], text: str, proofs: Optional[List[Dict[str, Any]]] = None) -> str:
    if not enabled():
        raise ApiError(409, "crews.code_slots_off", "coding slots are not enabled on this server (CREWS_CODE_SLOTS)")
    from ..tools import code_task
    pid = crew.get("project_id")
    if not pid:
        raise ApiError(422, "crews.no_project", "a coding slot needs the crew to be attached to a project")
    cands = await code_task.candidates(p)
    c = next((x for x in cands if x.get("id") == pid), None)
    if c is None:
        raise ApiError(404, "crews.project_not_found", "the crew's project is not available to you")
    claim_ans, claim_for = None, None
    from .. import ledger_auto, spaces
    if ledger_auto.claims_enabled() and c.get("slug") and spaces.space_id(p) is None:
        # advisory only (SPEC §854 parallel slots): tell the ledger this crew works on the project, and tell the slot
        # when another run already does. Never blocks; the lease runs out by itself.
        claim_for = (str(p.user_id), str(c.get("slug")))
        claim_ans = await ledger_auto.claim(*claim_for, "topic:code-session", agent=f"crew:{crew.get('id')}:{slot.get('id')}",
                                            run_id=str(crew.get("id")), note="a crew coding slot is running")
        note = ledger_auto.overlap_note(claim_ans)
        text = text + ("\n\n" + note if note else "")
    try:
        return await _run_slot(p, crew, slot, text, c, proofs)
    finally:
        if claim_ans and claim_for:
            await ledger_auto.release(*claim_for, claim_ans.get("id"))


async def _run_slot(p: Any, crew: Dict[str, Any], slot: Dict[str, Any], text: str, c: Dict[str, Any],
                    proofs: Optional[List[Dict[str, Any]]] = None) -> str:
    from ..code import routes as croutes
    from ..tickets import eri_work
    from ..tools import code_task
    pw, how, reason = await code_task.checkout(p, c)
    if reason is not None:
        raise ApiError(409, f"crews.code_{reason}", code_task.REASONS[reason])
    from . import model
    mode = model.effective(crew, slot)
    # the crew's one-time confirmation (checked by `runner.preflight`) is the `auto_confirmed` ERI Code asks for
    body = croutes.CreateIn(task=text, title=(f"{crew['name']} · {slot['id']}")[:80], code_mode=mode,
                            auto_confirmed=mode in ("semi_auto", "full_auto"), openspec_init=mode == "plan", host_off=True,
                            project_id=None if c.get("personal") else c.get("id"), **how)
    out = await croutes.create(body, pw)
    sid = str(out.get("id") or "")
    fut: "asyncio.Future[Dict[str, Any]]" = asyncio.get_running_loop().create_future()
    _WAIT[sid] = fut
    try:
        ev = _DONE.pop(sid, None) or await asyncio.wait_for(fut, timeout=timeout_s())
    except asyncio.TimeoutError:
        raise ApiError(504, "crews.code_timeout", "the coding session did not finish in time (it keeps running in ERI Code)")
    finally:
        _WAIT.pop(sid, None)
    pr = str(ev.get("pr_url") or "") or None
    if proofs is not None:
        _proofs(proofs, sid, ev, pr)
    return eri_work._summary(ev, pr)
