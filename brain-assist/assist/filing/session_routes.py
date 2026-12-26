# SPDX-License-Identifier: MPL-2.0
"""The weekly «sistemiamo» session and the stop switch (SPEC §999.5, §999.7, §999.9). Person-only, off with `FILING_MODE`.

  GET  /v1/filing/session                      what is waiting (counts) and, if a session is open, its next step or its closure
  POST /v1/filing/session/start                begin the five minutes (the timer is the person's `weekly_session.minutes`)
  POST /v1/filing/session/{sid}/answer         {step, action: yes|no|skip|stop, items?: [{id, fp}]}
  POST /v1/filing/stop                         «smetti di archiviare»: the filer is turned off from the person's own client; nothing is undone
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, Request

from .. import strong_caller
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..files_port import FilesError
from ..server_texts import t
from . import backlog as BL, cards as C, executor as X, policy as P, proposer as PR, routes as R, session as SS, store as S

log = logging.getLogger("brain-assist.filing")
router = APIRouter()
STOP_PHRASES = ("smetti di archiviare", "stop filing", "arrête de ranger", "arrete de ranger")


def is_stop_phrase(text: str) -> bool:
    """The chat or voice phrase that turns the filer off (SPEC §999.7). The chat layer asks the person for a one-line confirmation, then calls the route."""
    low = " ".join((text or "").casefold().split()).strip(" .!?")
    return any(low == p or low.endswith(" " + p) for p in STOP_PHRASES)


def _lang(p: Principal) -> str:
    from ..lang import person_language
    return person_language(p.user_id)[:2]


async def _ctx(who: str, store: C.CardStore):
    allowed = sorted(k for k, v in S.settings_of(who)["spaces"].items() if v.get("allow"))
    port = R._delegated_port(who, allowed)
    ctx = await PR.load_context(port, who, store.log, with_samples=False)
    return ctx, X.Executor(port, store.log, who, inbox_of=ctx.inbox.get)


@router.get("/v1/filing/session")
async def get_session(p: Principal = Depends(require_principal)):
    who = R._person(p)
    st = C.CardStore(log=R._log())
    out: Dict[str, Any] = {"waiting": {**SS.waiting(st, who), "backlog": BL.Backlog(log=st.log).counts(who).get("open", 0)}, "minutes": S.settings_of(who)["weekly_session"]["minutes"], "session": None}
    sess = SS.open_session(st, who)
    if sess:
        ctx, _ex = await _ctx(who, st)
        out["session"] = SS.next_step(st, ctx, who, sess, lang=_lang(p))
    return out


@router.post("/v1/filing/session/start")
async def start_session(p: Principal = Depends(require_principal)):
    who = R._person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "start the weekly session")
    st = C.CardStore(log=R._log())
    sess = SS.start(st, who, int(S.settings_of(who)["weekly_session"]["minutes"]))
    ctx, _ex = await _ctx(who, st)
    return {"session": SS.next_step(st, ctx, who, sess, lang=_lang(p))}


def _writer(request: Request, p: Principal):
    """The write of a learned rule into the space policy: the person's OWN session, and only the space owner (the Files server enforces it too)."""
    async def write(cand: Dict[str, Any], person: str) -> None:
        port = R._port(request, p)
        sp = await R._space(port, cand["space"])
        if not sp.get("manage"):
            raise ApiError(403, "filing.owner_only", "only the owner of the space changes its filing policy: ask them, or keep it as a habit")
        try:
            got = await port.get(cand["space"], None, P.FILE_NAME)
            if got is None:
                raise ApiError(409, "filing.no_policy", "this space has no filing policy yet")
            pol = P.parse(got[0])
        except FilesError as e:
            raise R._files(e) from None
        except P.PolicyError:
            raise ApiError(409, "filing.invalid_policy", "the space's filing policy is not valid: the owner fixes it first") from None
        pol = dict(pol)
        pol["rules"] = list(pol["rules"]) + [SS.learned_rule(cand, person, cand["folder"], time.strftime("%Y-%m-%d", time.gmtime()), [r["id"] for r in pol["rules"]])]
        pol["version"] = int(pol.get("version", 0)) + 1
        try:
            data = P.dump(pol)
            await port.put(cand["space"], "", P.FILE_NAME, data, f"learned-{cand['domain']}-{cand['doc_type']}-{pol['version']}"[:60], if_match=got[1])
        except P.PolicyError as e:
            raise ApiError(422, e.code, "the rule could not be written") from None
        except FilesError as e:
            raise R._files(e) from None
    return write


@router.post("/v1/filing/session/{sid}/answer")
async def answer_session(sid: str, request: Request, body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    who = R._person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "answer the weekly session")
    if set(body) - {"step", "action", "items", "anyway"} or body.get("action") not in ("yes", "no", "skip", "stop") or not isinstance(body.get("step"), str):
        raise ApiError(422, "filing.body", "body: {step, action: yes|no|skip|stop, items?: [{id, fp}], anyway?}")
    items = body.get("items") or []
    if not isinstance(items, list) or len(items) > 50 or not all(isinstance(i, dict) and isinstance(i.get("id"), str) and isinstance(i.get("fp"), str) for i in items):
        raise ApiError(422, "filing.body", "items: at most 50 of {id, fp}")
    st = C.CardStore(log=R._log())
    sess = SS._sess_row(st, who, sid)
    if sess is None:
        raise ApiError(404, "filing.no_such_session", "no such session")
    ctx, ex = await _ctx(who, st)
    out = await SS.answer(st, ctx, ex, who, sess, body["step"], body["action"], {i["id"]: i["fp"] for i in items}, rule_writer=_writer(request, p),
                          anyway=body.get("anyway") is True)
    fresh = SS._sess_row(st, who, sid)
    return {"done": out.done, "refused": out.refused, "detail": out.detail, "session": SS.next_step(st, ctx, who, fresh, lang=_lang(p)) if fresh else None}   # type: ignore[arg-type]


async def stop_now(who: str) -> None:
    """The kill switch itself, shared by the route and by the chat/voice phrase: `enabled: false` and any open session closed. Nothing is undone."""
    await S.put(who, {"enabled": False}, "stop")
    SS.stop(C.CardStore(log=R._log()), who)
    log.info("filing stopped by the person person=%s", who)


@router.post("/v1/filing/stop")
async def stop_filing(p: Principal = Depends(require_principal)):
    """«Smetti di archiviare»: `enabled: false`, any open session closed. It never undoes what was filed (that is the log's one-tap undo)."""
    who = R._person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "stop the filing assistant")
    await stop_now(who)
    return {"ok": True, "enabled": False, "message": t("filing_stop_done", _lang(p))}
