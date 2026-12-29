# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…/filing` (SPEC §941.3.8): ERI proposes where an attachment belongs in the person's ERI Files, the person approves.
Person-only like every route of ERI Mail, and off (409 `mail.filing_off`) unless the operator set `MAIL_ATTACHMENT_FILING` and
`MAIL_FILING_FILES_URL`. Nothing is saved except by `approve`, one person's tap on one proposal. The Files server is asked with the
person's OWN short-lived session, so what it refuses to them it refuses here."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import attachment_gate, files_session
from ..auth import Principal, _bearer, require_principal
from ..errors import ApiError
from . import atext_run, backend as B, filing as F, service as V
from .routes_common import _box, _check_ref, _guard, _person, _rate

log = logging.getLogger("brain-assist.mailclient.filing")
router = APIRouter()
_LOCKS: Dict[str, asyncio.Lock] = {}


def _on() -> None:
    if not F.available():
        raise ApiError(409, "mail.filing_off", "filing attachments into ERI Files is not turned on on this server")


def _port(request: Request, p: Principal) -> F.FilesPort:
    tok = _bearer(request.headers)
    sess = files_session.mint(p, tok or "", time.time())["token"] if tok else ""
    if not sess:
        raise ApiError(403, "mail.filing_needs_app_token", "filing needs the person's own app or web session")
    if F.port_factory is not None:
        return F.port_factory(p.user_id, sess)
    return F.HttpFilesPort(F.files_url(), sess)


def _files(e: F.FilesError) -> ApiError:
    status = {"files_forbidden": 403, "files_conflict": 409}.get(e.code, 502)
    return ApiError(status, "mail." + e.code, "ERI Files did not accept this: " + e.code.replace("files_", "").replace("_", " "))


async def _files_guard(coro):
    try:
        return await coro
    except F.FilesError as e:
        raise _files(e) from None


def _view(doc: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": doc["id"], "state": doc["state"], "nonce": doc.get("nonce"), "attachment": doc["attachment"], "suggestions": doc.get("suggestions", []),
            "sensitive": doc.get("sensitive", "none"), "classifier": doc.get("classifier", "ok"), "saved": ({k: v for k, v in doc["saved"].items() if k != "sha256"} if doc.get("saved") else None)}


@router.get("/filing")
async def filing_state(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "list", 120)
    return {"operator": F.operator_on(), "files": bool(F.files_url()), "gate": attachment_gate.enabled(), "available": F.available()}


@router.get("/filing/tree")
async def filing_tree(request: Request, refresh: bool = False, p: Principal = Depends(require_principal)):
    """The person's writable folders as they are NOW, with the hint they wrote for each (for the hint editor)."""
    uid = _person(p)
    _on()
    _rate(uid, "filing", 30)
    tree = await _files_guard(F.load_tree(uid, _port(request, p), force=refresh))
    prefs = await asyncio.to_thread(F.load_prefs, uid)
    return {"folders": [{"id": f.uid, "space": f.space, "path": list(f.path), "own": f.own, "hint": F.clean_hint(prefs["hints"].get(f.uid))} for f in tree.folders],
            "truncated": tree.truncated}


class HintIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field("", max_length=400)
    off: bool = False
    sensitive_ok: bool = False


@router.put("/filing/hints/{folder}")
async def filing_hint(folder: str, req: HintIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "filing", 30)
    return {"hint": await _guard(asyncio.to_thread(F.set_hint, uid, _check_ref(folder), req.model_dump()))}


@router.get("/filing/rules")
async def filing_rules(request: Request, p: Principal = Depends(require_principal)):
    """What ERI learned from the person's choices: a sender domain and a file type for a folder. No document text."""
    uid = _person(p)
    _on()
    _rate(uid, "filing", 30)
    prefs = await asyncio.to_thread(F.load_prefs, uid)
    try:
        tree: Optional[F.Tree] = F._CACHE.get(uid, (0, None))[1]
    except Exception:  # noqa: BLE001
        tree = None
    out = []
    for r in prefs["rules"]:
        f = tree.by_uid(r.get("uid", "")) if tree else None
        out.append({"id": r.get("id"), "domain": r.get("domain"), "ext": r.get("ext"), "count": r.get("n"), "folder": r.get("uid"),
                    "path": list(f.path) if f else None, "stale": bool(tree and f is None)})
    return {"rules": out}


@router.delete("/filing/rules/{rule}")
async def filing_rule_delete(rule: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "filing", 30)
    return {"deleted": await _guard(asyncio.to_thread(F.delete_rule, uid, _check_ref(rule)))}


async def _text_for(box: V.Box, st: Any, mid: str, row: Optional[int], att: B.Attachment) -> str:
    """Words to classify by: the index's text when the person kept it, else one read through the gate (not stored)."""
    if row is not None and st.att_enabled():
        for aid, text in await asyncio.to_thread(st.att.texts_of, row):
            if aid == att.id:
                return text
    if not attachment_gate.enabled() or F._ext(att.name) in F.IMAGE_EXT:
        return ""
    try:
        _a, data = await V.attachment_bytes(box, mid, att.id, atext_run.max_bytes())
    except B.MailError:
        return ""
    v = await asyncio.to_thread(lambda: attachment_gate.scan(box.user, att.name, data, sender="", channel="mail_index", trust="unknown"))
    return v.extract if v.verdict == "delivered" else ""


@router.get("/mailboxes/{mailbox}/messages/{mid}/filing")
async def get_proposals(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "filing", 60)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    if st is None:
        return {"items": []}
    m = await _guard(V._message(box, _check_ref(mid)))
    pr = F.Proposals(st)
    items = []
    for a in m.attachments:
        d = await asyncio.to_thread(pr.get_for, mid, a.id) if os.path.exists(pr.path) else None
        if d:
            items.append(_view(d))
    return {"items": items}


@router.post("/mailboxes/{mailbox}/messages/{mid}/filing")
async def make_proposals(mailbox: str, mid: str, request: Request, p: Principal = Depends(require_principal)):
    """Compute (or refresh) the proposals of a message's useful attachments. Proposes only: nothing is saved."""
    uid = _person(p)
    _on()
    _rate(uid, "filing", 20)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    if st is None:
        raise ApiError(409, "mail.needs_index", "filing needs a mailbox kept in the index or full copy mode")
    mid = _check_ref(mid)
    m = await _guard(V._message(box, mid))
    port = _port(request, p)
    tree = await _files_guard(F.load_tree(uid, port))
    prefs = await asyncio.to_thread(F.load_prefs, uid)
    row = await asyncio.to_thread(lambda: (lambda r: int(r["row"]) if r else None)(st.meta.execute("SELECT row FROM message WHERE mid=?", (mid,)).fetchone()))
    pr = F.Proposals(st)
    items: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    junk = F.message_relevance(m.envelope, V.verdict_of(m.envelope, box)[0])         # the mail filter's own class of this message
    for att in m.attachments[:20]:
        why = junk or F.is_useful(att)
        if why:
            skipped.append({"id": att.id, "reason": why})
            continue
        old = await asyncio.to_thread(pr.get_for, mid, att.id) if os.path.exists(pr.path) else None
        if old and old["state"] in ("saved",):
            items.append(_view(old))
            continue
        text = await _text_for(box, st, mid, row, att)
        card = await F.propose(person=uid, tree=tree, prefs=prefs, attachment={"name": att.name}, subject=m.envelope.subject,
                               from_addr=m.envelope.from_addr, text=text, audience=box.audience)
        doc = dict(card, attachment={"id": att.id, "name": att.name, "size": att.size, "mime": att.mime}, nonce=(old or {}).get("nonce") or secrets.token_urlsafe(16),
                   from_domain=F.sender_domain(m.envelope.from_addr))
        pid = await asyncio.to_thread(pr.put, mid, att.id, "proposed", doc, (old or {}).get("id"))
        items.append(_view(dict(doc, id=pid, state="proposed")))
    log.info("mail filing proposals: attachments=%d proposed=%d skipped=%d", len(m.attachments), len(items), len(skipped))
    return {"items": items, "skipped": skipped, "tree": {"folders": len(tree.folders), "truncated": tree.truncated}}


class ActIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nonce: str = Field(..., max_length=80)
    folder: Optional[str] = Field(None, max_length=80)
    to_sort: bool = False        # no folder chosen: the «To sort» folder of the person's own space, where the filing agent proposes the place


async def _prop(uid: str, mailbox: str, pid: str, nonce: str):
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    doc = await asyncio.to_thread(F.Proposals(st).get, _check_ref(pid)) if st is not None else None
    if doc is None:
        raise ApiError(404, "mail.not_found", "not found")
    if not hmac.compare_digest(str(doc.get("nonce") or "").encode(), nonce.encode()):
        raise ApiError(403, "mail.filing_bad_nonce", "this proposal was refreshed: reload it")
    return box, st, doc


async def _inbox_folder(uid: str, port: F.FilesPort, tree: F.Tree) -> Optional[F.Folder]:
    """The `inbox` role folder of the person's own space (the policy says which; nothing is created and no name is assumed), or None."""
    from ..filing import proposer as PR
    try:
        ctx = await PR.load_context(port, uid, with_samples=False)
    except (F.FilesError, ApiError):
        return None
    own = [sp.name for sp in ctx.spaces if sp.own and sp.name in ctx.inbox]
    return tree.by_uid(ctx.inbox[own[0]]) if own else None


async def _origin(port: F.FilesPort, space: str, item: str, box: V.Box, mid: str) -> None:
    """Best effort: sender, date and subject on the saved file's document card (the owner's choice, SPEC §941.3.8). A failure never undoes the save."""
    try:
        m = await V._message(box, mid)
        await port.doc_patch(space, item, F.origin_fields(m.envelope))
    except Exception:  # noqa: BLE001
        log.info("mail filing: origin note not written")


@router.post("/mailboxes/{mailbox}/filing/{pid}/approve")
async def approve(mailbox: str, pid: str, req: ActIn, request: Request, p: Principal = Depends(require_principal)):
    """THE person's tap: save the attachment into the chosen folder (one of the suggestions, or any folder they can write)."""
    uid = _person(p)
    _on()
    _rate(uid, "filing", 20)
    if not req.folder and not req.to_sort:
        raise ApiError(422, "mail.filing_folder", "choose a folder")
    box, st, doc = await _prop(uid, mailbox, pid, req.nonce)
    lock = _LOCKS.setdefault(f"{uid}|{mailbox}|{pid}", asyncio.Lock())
    async with lock:
        doc = await asyncio.to_thread(F.Proposals(st).get, pid)
        if doc["state"] == "saved":
            return _view(doc)                                         # a second tap is the same file
        port = _port(request, p)
        tree = await _files_guard(F.load_tree(uid, port, force=True))            # the tree as it is now, writable spaces only
        if req.to_sort:
            folder = await _inbox_folder(uid, port, tree)
            if folder is None:
                raise ApiError(409, "mail.filing_no_inbox", "there is no «To sort» folder to save into: choose a folder")
        else:
            folder = tree.by_uid(req.folder)
        prefs = await asyncio.to_thread(F.load_prefs, uid)
        if folder is None:
            raise ApiError(409, "mail.filing_folder_gone", "that folder is not there or you cannot write to it: refresh the proposals")
        if (prefs["hints"].get(folder.uid) or {}).get("off"):
            raise ApiError(409, "mail.filing_folder_off", "you asked not to file into that folder")
        if not F.allowed_for(folder, doc.get("sensitive", "none"), prefs):
            raise ApiError(403, "mail.filing_sensitive_space", "this looks like a sensitive document: it goes only to your own space")
        if not attachment_gate.enabled():
            raise ApiError(409, "mail.filing_gate_needed", "attachments are saved only after the attachment gate has scanned them")
        att_id = doc["attachment"]["id"]
        _a, data = await _guard(V.attachment_bytes(box, doc["mid"], att_id, atext_run.max_bytes()))
        v = await asyncio.to_thread(lambda: attachment_gate.scan(uid, _a.name, data, sender="", channel="share"))
        if v.verdict != "delivered":
            raise ApiError(422, "mail.attachment_blocked", "this attachment was not let through: " + (v.reason or v.verdict)[:60])
        name = F.safe_name(_a.name)
        sha = hashlib.sha256(data).hexdigest()
        listing = await _files_guard(port.children(folder.space, folder.uid))
        items = listing.get("items") or []
        same = [i for i in items if not i.get("is_dir") and str(i.get("name", "")).casefold() == name.casefold()]
        twin = await asyncio.to_thread(F.Proposals(st).saved_with, sha, folder.uid)       # the same bytes saved from another message
        here = twin and next((i for i in items if i.get("id") == twin.get("id") and not i.get("is_dir")), None)
        fresh = False
        if same and int(same[0].get("size") or -1) == len(data):
            saved = {"id": same[0].get("id"), "name": same[0].get("name")}      # a lost answer last time: the file is there already
        elif here is not None:
            saved = {"id": here.get("id"), "name": here.get("name"), "adopted": True}   # the same content is in this folder already: not a second copy
        else:
            name = F.unique_name(name, [str(i.get("name", "")) for i in items])
            res = await _files_guard(port.put(folder.space, folder.uid, name, data, F.op_id(mailbox, doc["mid"], att_id, folder.uid)))
            saved = {"id": res.get("id"), "name": name}
            fresh = True
        if fresh and saved.get("id"):
            await _origin(port, folder.space, str(saved["id"]), box, doc["mid"])
        saved.update(space=folder.space, folder=folder.uid, at=int(time.time()), sha256=sha, to_sort=bool(req.to_sort))
        doc2 = {k: v for k, v in doc.items() if k not in ("id", "state", "mid", "aid")}
        doc2["saved"] = saved
        await asyncio.to_thread(F.Proposals(st).set_state, pid, "saved", doc2)
        await asyncio.to_thread(F.learn, uid, doc.get("from_domain", ""), F._ext(_a.name), folder.uid, folder.space)
        log.info("mail filing saved: proposal=%s", pid)
        return _view(dict(doc2, id=pid, state="saved"))


@router.post("/mailboxes/{mailbox}/filing/{pid}/dismiss")
async def dismiss(mailbox: str, pid: str, req: ActIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "filing", 60)
    _box_, st, doc = await _prop(uid, mailbox, pid, req.nonce)
    if doc["state"] == "saved":
        raise ApiError(409, "mail.filing_saved", "already saved: undo it first")
    doc2 = {k: v for k, v in doc.items() if k not in ("id", "state", "mid", "aid")}
    await asyncio.to_thread(F.Proposals(st).set_state, pid, "dismissed", doc2)
    return _view(dict(doc2, id=pid, state="dismissed"))


@router.post("/mailboxes/{mailbox}/filing/{pid}/undo")
async def undo(mailbox: str, pid: str, req: ActIn, request: Request, p: Principal = Depends(require_principal)):
    """Take the saved file out of the folder (it goes to the Files trash) and forget the habit it taught."""
    uid = _person(p)
    _on()
    _rate(uid, "filing", 20)
    box, st, doc = await _prop(uid, mailbox, pid, req.nonce)
    if doc["state"] != "saved" or not doc.get("saved"):
        raise ApiError(409, "mail.filing_not_saved", "nothing was saved from this proposal")
    s = doc["saved"]
    port = _port(request, p)
    listing = await _files_guard(port.children(s["space"], s["folder"]))
    here = next((i for i in listing.get("items") or [] if str(i.get("name", "")) == s["name"] and (not s.get("id") or i.get("id") == s["id"])), None)
    if here is not None and not s.get("adopted"):               # the file the person replaced or already removed is not touched; one another proposal saved is not ours to delete
        await _files_guard(port.delete(s["space"], s["folder"], s["name"], F.op_id(mailbox, doc["mid"], doc["aid"], "undo-" + s["folder"])))
    doc2 = {k: v for k, v in doc.items() if k not in ("id", "state", "mid", "aid", "saved")}
    await asyncio.to_thread(F.Proposals(st).set_state, pid, "undone", doc2)
    await asyncio.to_thread(F.learn, uid, doc.get("from_domain", ""), F._ext(doc["attachment"]["name"]), s["folder"], s["space"], -1)
    return _view(dict(doc2, id=pid, state="undone"))
