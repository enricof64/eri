# SPDX-License-Identifier: MPL-2.0
"""The filing routes of SPEC §999.9 that exist in the first slice: the person's settings and the policy of one Files space.

  GET/PUT /v1/app/settings/filing          the person's own settings (modes, thresholds, digest, router, accessibility)
  GET/PUT /v1/filing/policy/{space}        `.eri-filing.json` of a space, read and written with the person's OWN Files session
  GET  /v1/filing/log                      the person's own rows of the move log (ids, evidence codes, states: no names, no text)
  POST /v1/filing/log/{id}/undo            one tap, no confirmation; done by the filer's delegated session (journal actor `filing:<person>`)
  GET  /v1/filing/status                   mode, whether the filer is on, the gate, the counts

Both are person-only (the person's own client: `mail_card.require_person` + `strong_caller`), audited without content, and off while
`FILING_MODE` is `off` (409 `filing.off`). Nothing here files, moves or reads a document: it is the data the filer will apply.

Who may change a space's policy: the space's OWNER (the Files server's `manage`), not every `write` member (owner decision 2026-12-24);
the Files server enforces the same on the `.eri-*` names, so this check is not the only door. Two writers: the PUT carries the revision
(`etag`) the editor read; a stale one is `409 filing.policy_conflict` and the editor re-reads.
"""
from __future__ import annotations

import hashlib
import logging
import time
from typing import Any, Callable, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Request

from .. import files_session, mail_card, strong_caller
from ..auth import Principal, _bearer, require_principal
from ..errors import ApiError
from ..files_port import FilesError, FilesPort, HttpFilesPort
from . import executor as X, log as LOG, policy as P, store as S

log = logging.getLogger("brain-assist.filing")
router = APIRouter()
port_factory: Optional[Callable[..., FilesPort]] = None            # tests: `lambda person, token: fake`
LIVE_CALLS = 40                                                      # at most this many folder listings to refresh names


def _on() -> None:
    if S.mode() == "off":
        raise ApiError(409, "filing.off", "the filing assistant is not turned on on this server")


def _person(p: Principal) -> str:
    _on()
    return mail_card.require_person(p)


def _kind(p: Principal) -> str:
    return "web" if (p.token_name or "").lower().startswith("web:") else "app"


@router.get("/v1/app/settings/filing")
async def get_settings(p: Principal = Depends(require_principal)):
    return S.view(_person(p))


@router.put("/v1/app/settings/filing")
async def put_settings(body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    who = _person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "change the filing settings")
    out = await S.put(who, body, _kind(p))
    log.info("filing settings changed person=%s", who)                # the person, never a value
    return out


# ── the policy of a space ───────────────────────────────────────────────────

def _port(request: Request, p: Principal) -> FilesPort:
    if not S.files_url():
        raise ApiError(409, "filing.files_off", "ERI Files is not configured for the filing assistant")
    tok = _bearer(request.headers)
    sess = files_session.mint(p, tok or "", time.time())["token"] if tok else ""
    if not sess:
        raise ApiError(403, "filing.needs_app_token", "the policy is read and written with the person's own app or web session")
    if port_factory is not None:
        return port_factory(p.user_id, sess)
    return HttpFilesPort(S.files_url(), sess)


def _files(e: FilesError) -> ApiError:
    if e.code == "files_conflict":
        return ApiError(409, "filing.policy_conflict", "the policy changed since you read it: reload it and apply your change again")
    status = {"files_forbidden": 403}.get(e.code, 502)
    return ApiError(status, "filing." + e.code, "ERI Files did not accept this: " + e.code.replace("files_", "").replace("_", " "))


async def _space(port: FilesPort, name: str) -> Dict[str, Any]:
    try:
        spaces = await port.spaces()
    except FilesError as e:
        raise _files(e) from None
    for sp in spaces:
        if str(sp.get("name")) == name and sp.get("role") != "folder":
            return sp
    raise ApiError(404, "filing.no_space", "no such space")


async def _live_names(port: FilesPort, space: str, root: Optional[str], pol: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """uid -> live folder name for the folders the policy binds, from at most `LIVE_CALLS` listings; None when Files cannot answer
    (then names are shown as stored and no drift is reported: an unreachable server is not a vanished folder)."""
    want: Dict[str, bool] = {u: True for u in P._uids(pol) if u}
    if not want or not root:
        return {}
    live: Dict[str, str] = {}
    queue, calls = [root], 0
    try:
        while queue and calls < LIVE_CALLS and not want.keys() <= live.keys():
            cur = queue.pop(0)
            calls += 1
            page = await port.children(space, cur, None)
            for it in page.get("items") or []:
                if it.get("is_dir") and it.get("id"):
                    live[str(it["id"]).lower()] = str(it.get("name") or "")
                    queue.append(str(it["id"]))
    except FilesError:
        return None
    if calls >= LIVE_CALLS and not want.keys() <= live.keys():
        return None                                              # a very large tree: say nothing rather than a wrong «gone»
    return live


def _view(sp: Dict[str, Any], state: str, pol: Optional[Dict[str, Any]], etag: str, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = {"space": {"name": sp.get("name"), "role": sp.get("role"), "owner": bool(sp.get("manage"))}, "state": state, "etag": etag or None,
           "policy": pol, "rules": P.rules_in_words(pol) if pol else [], "file": P.FILE_NAME, "limits": {"max_depth": P.MAX_DEPTH_LIMIT, "max_rules": P.MAX_RULES}}
    out.update(extra or {})
    return out


@router.get("/v1/filing/policy/{space}")
async def get_policy(space: str, request: Request, p: Principal = Depends(require_principal)):
    who = _person(p)
    port = _port(request, p)
    sp = await _space(port, space)
    try:
        got = await port.get(space, None, P.FILE_NAME)
    except FilesError as e:
        raise _files(e) from None
    label = str(sp.get("name") or "Space")
    if got is None:
        return _view(sp, "missing", P.default(label, "en", [who]), "")
    data, etag = got
    try:
        pol = P.parse(data)
    except P.PolicyError as e:
        # fail closed: the filer does nothing for this space; the owner is told which field is wrong, never its value
        return _view(sp, "invalid", None, etag, {"error": {"code": e.code, "path": e.path}})
    live = await _live_names(port, space, sp.get("root"), pol)
    gone: List[str] = []
    if live is not None:
        pol, gone = P.refresh_names(pol, live)
    return _view(sp, "ok", pol, etag, {"drift": gone})


@router.put("/v1/filing/policy/{space}")
async def put_policy(space: str, request: Request, body: Dict[str, Any] = Body(...), p: Principal = Depends(require_principal)):
    who = _person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "change a filing policy")
    if set(body) - {"policy", "etag"} or not isinstance(body.get("policy"), dict):
        raise ApiError(422, "filing.body", "body: {policy, etag}")
    etag = body.get("etag")
    if etag is not None and (not isinstance(etag, str) or not etag or len(etag) > 200):
        raise ApiError(422, "filing.etag", "etag: the revision you read, or null to create")
    port = _port(request, p)
    sp = await _space(port, space)
    if not sp.get("manage"):
        raise ApiError(403, "filing.owner_only", "only the owner of the space changes its filing policy")
    try:
        got = await port.get(space, None, P.FILE_NAME)
    except FilesError as e:
        raise _files(e) from None
    prev_version = 0
    if got is not None:
        try:
            prev_version = int(P.parse(got[0]).get("version", 0))
        except P.PolicyError:
            prev_version = 0                                      # a broken file is replaced by the owner's valid one, at their revision
    cand = dict(body["policy"])
    cand["version"] = prev_version + 1                            # the server counts, the client cannot rewind it
    try:
        data = P.dump(cand)
    except P.PolicyError as e:
        raise ApiError(422, e.code, f"the policy is not valid at {e.path or 'the top level'}") from None
    if (got is None) != (etag is None) or (got is not None and etag != got[1]):
        raise ApiError(409, "filing.policy_conflict", "the policy changed since you read it: reload it and apply your change again")
    op = hashlib.sha256(f"{who}\0{space}\0{etag}\0".encode() + data).hexdigest()[:32]
    try:
        await port.put(space, "", P.FILE_NAME, data, op, if_match=etag)
        fresh = await port.get(space, None, P.FILE_NAME)
    except FilesError as e:
        raise _files(e) from None
    log.info("filing policy written person=%s space=%s version=%s", who, space, cand["version"])
    new_etag = fresh[1] if fresh else ""
    return _view(sp, "ok", P.parse(data), new_etag)


# ── the move log, undo and status ───────────────────────────────────────────

def _log() -> LOG.FilingLog:
    return LOG.FilingLog()


def _delegated_port(who: str, spaces: List[str]) -> FilesPort:
    """The filer's own narrowed session, minted for exactly these spaces (the person's `allow` list is checked by the mint)."""
    tok = files_session.mint_delegated(who, spaces, time.time())["token"]
    if not S.files_url():
        raise ApiError(409, "filing.files_off", "ERI Files is not configured for the filing assistant")
    return port_factory(who, tok) if port_factory is not None else HttpFilesPort(S.files_url(), tok)


@router.get("/v1/filing/log")
async def get_log(limit: int = 50, p: Principal = Depends(require_principal)):
    who = _person(p)
    return {"rows": _log().rows(who, limit)}


@router.post("/v1/filing/log/{rid}/undo")
async def undo(rid: str, p: Principal = Depends(require_principal)):
    who = _person(p)
    strong_caller.names_ok(p, "filing.not_allowed", "undo a filing")
    row = _log().get(rid)
    if row is None or row["person"] != who:
        raise ApiError(404, "filing.no_such_row", "no such entry")
    spaces = sorted({x for x in (row["space_to"], row["space_from"]) if x})
    ex = X.Executor(_delegated_port(who, spaces), _log(), who)
    res = await ex.undo(rid)
    if not res.ok:
        status = 409 if res.code in ("moved_by_person", "not_undoable") else 502
        raise ApiError(status, f"filing.{res.code}", res.detail or "this cannot be undone")
    return {"ok": True, "undo_id": res.log_id}


@router.get("/v1/filing/status")
async def get_status(p: Principal = Depends(require_principal)):
    who = _person(p)
    st = S.settings_of(who)
    t = time.time()
    lg = _log()
    return {"mode": S.mode(), "enabled": st["enabled"], "spaces": sorted(k for k, v in st["spaces"].items() if v.get("allow")),
            "gate": {"passed": (lambda g: bool(g) and all(x["passed"] for x in g))(S.gates(who)), "spaces": S.gates(who)}, "counts": {"last_24h": lg.count_since(who, t - 86400), "last_7d": lg.count_since(who, t - 7 * 86400)}}
