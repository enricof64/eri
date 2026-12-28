# SPDX-License-Identifier: MPL-2.0
"""Files attached to an e-mail card (SPEC §865).

A card stores REFERENCES and metadata, never bytes: `{src, ref, name, size}` per file, where `src` is one of
`nextcloud` (a path), `attachment` (a file attached to the chat conversation, id), `paperless` (a document id) or
`artifact` (a PDF/Word/Excel/PowerPoint document ERI made, id). Every source is something the person can already read;
the same permission checks as the share-link tools apply (`tools/share.py` resolvers, the `nobrain` tag, the Brain's
own access check for Paperless, the conversation's access for artifacts).

Three moments, three checks:

1. `resolve` (the tool, when ERI prepares the card): the references exist and are readable, sizes known, caps respected.
2. the person's click (`mail_card.send`): the same caps on what is still ticked, and the attachment gate must be there.
3. `materialize` (at dispatch, after the undo window): every included file is fetched AGAIN, its size compared with the
   card's, its `nobrain` tag looked at again, and the bytes are passed through the attachment gate (`channel="share"`:
   only a `delivered` verdict counts). ONE bad file aborts the whole send, nothing leaves, and the card goes to `failed`
   (editable) with a per-file problem the person sees: they untick the file and send again.

Nothing here sends. The caps are the operator's: `MAIL_ATTACH_MAX_MB` (default 20 MB of raw files; base64 makes the
message about a third larger, so this stays under the usual 25 MB provider limit) and `MAIL_ATTACH_MAX_FILES` (10).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import time
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from . import attachment_gate, attachments
from .errors import ApiError

log = logging.getLogger("brain-assist.mail_attachments")

SOURCES = ("nextcloud", "attachment", "paperless", "artifact", "upload")
REF = re.compile(r"^(nextcloud|file|chat|attachment|paperless|artifact):(.+)$", re.I | re.S)
PROBLEMS = ("gone", "changed", "blocked", "nobrain", "unreadable", "too_large")


class AttachError(Exception):
    """A send must be aborted: the text is for the person (English, no file content)."""


def max_total_bytes() -> int:
    try:
        mb = float(os.getenv("MAIL_ATTACH_MAX_MB", "20") or 20)
    except ValueError:
        mb = 20.0
    return max(1, int(mb * 1024 * 1024))


def max_files() -> int:
    try:
        return max(1, min(int(os.getenv("MAIL_ATTACH_MAX_FILES", "10") or 10), 50))
    except ValueError:
        return 10


def limits() -> Dict[str, int]:
    return {"files": max_files(), "total_bytes": max_total_bytes()}


def _lab(s: Any, n: int = 60) -> str:
    return re.sub(r"[\r\n\x00-\x1f]+", " ", str(s or ""))[:n]


# ── files the person adds from the device (`src: upload`) ───────────────────
#
# The composer sends the bytes to `POST /v1/mail/cards/{id}/attachments`; they are scanned by the attachment gate AT THAT MOMENT
# (the person sees a refusal while composing, not after pressing Send) and again at dispatch like every other source. The bytes live
# in `MAIL_UPLOAD_DIR/<card id>/<ref>` next to the card store, owned by the card: the card's row is the only thing that names them,
# the ref is 32 hex characters we generated (never a client path), and a card that is discarded, sent or expired takes them along.

_UPREF = re.compile(r"^[0-9a-f]{32}$")
_CARD = re.compile(r"^mc_[0-9a-f]{32}$")
UPLOAD_TTL_S = 8 * 86400.0           # a little longer than the card's own 7 days: the sweep never beats the card


def upload_root() -> str:
    d = os.getenv("MAIL_UPLOAD_DIR", "").strip()
    if d:
        return d
    from . import mail_card
    return os.path.join(os.path.dirname(mail_card._store()) or ".", "mail_uploads")


def _upload_path(card_id: str, ref: str) -> str:
    if not _CARD.match(card_id or "") or not _UPREF.match(ref or ""):
        raise AttachError("unknown file")
    return os.path.join(upload_root(), card_id, ref)


def upload_bytes(card_id: str, ref: str) -> Optional[bytes]:
    try:
        with open(_upload_path(card_id, ref), "rb") as fh:
            return fh.read()
    except (OSError, AttachError):
        return None


def remove_upload(card_id: str, ref: str) -> None:
    try:
        os.unlink(_upload_path(card_id, ref))
    except (OSError, AttachError):
        pass


def purge_card(card_id: str) -> None:
    """Every uploaded file of one card (discarded, sent)."""
    if _CARD.match(card_id or ""):
        shutil.rmtree(os.path.join(upload_root(), card_id), ignore_errors=True)


def sweep(live_ids: "set[str]", now: Optional[float] = None) -> None:
    """Remove the folders of cards that no longer exist and the ones older than the TTL. Cheap: a listing of one directory."""
    now = now or time.time()
    root = upload_root()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for n in names:
        p = os.path.join(root, n)
        try:
            if n not in live_ids or now - os.path.getmtime(p) > UPLOAD_TTL_S:
                shutil.rmtree(p, ignore_errors=True)
        except OSError:
            continue


def add_upload(person: str, card_id: str, items: List[Dict[str, Any]], name: str, data: bytes) -> Dict[str, Any]:
    """Check, scan and store ONE file the person picked; returns the new item (the caller appends it to the card). Raises
    ApiError 413/422 with a message for the person. Blocking (the gate call): run it in a thread."""
    if not attachment_gate.enabled():
        raise ApiError(422, "mail.attach_gate", "attachments cannot be added: the attachment gate is not configured "
                                                "(a file is never sent unscanned)")
    lim = limits()
    nm = attachments.safe_filename(name, "file")
    if not data:
        raise ApiError(422, "mail.attach_empty", f"«{_lab(nm)}» is empty")
    if len(included(items)) >= lim["files"]:
        raise ApiError(422, "mail.attach_count", f"at most {lim['files']} attachments")
    total = sum(int(i["size"]) for i in included(items))
    if total + len(data) > lim["total_bytes"]:
        raise ApiError(413, "mail.attach_size", f"{attachments.human_size(total + len(data))} of attachments; the limit is "
                                                f"{attachments.human_size(lim['total_bytes'])} in all")
    v = attachment_gate.scan(person, nm, data, sender="", channel="share")
    if v.verdict != "delivered":
        if v.reason == "gate_unavailable":
            raise ApiError(503, "mail.attach_gate", "the file check is not available right now: try again in a moment")
        raise ApiError(422, "mail.attach_blocked", f"«{_lab(nm)}» was stopped by the file check and cannot be attached")
    ref = secrets.token_hex(16)
    path = _upload_path(card_id, ref)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    return {"src": "upload", "ref": ref, "name": nm, "size": len(data), "card": card_id}


# ── the stored list ─────────────────────────────────────────────────────────

def load(raw: Any) -> List[Dict[str, Any]]:
    try:
        v = json.loads(raw or "[]")
    except ValueError:
        return []
    return [x for x in v if isinstance(x, dict) and x.get("src") in SOURCES] if isinstance(v, list) else []


def dump(items: List[Dict[str, Any]]) -> str:
    return json.dumps(items, ensure_ascii=False)


def included(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [it for it in items if not it.get("off")]


def apply_keep(items: List[Dict[str, Any]], keep: Optional[List[int]]) -> List[Dict[str, Any]]:
    """The person's selection: indexes still ticked. None = unchanged. A client can only untick what the card already
    holds: an index outside the list is ignored, a reference is never added."""
    if keep is None:
        return items
    ok = {i for i in keep if isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(items)}
    out = []
    for i, it in enumerate(items):
        it = dict(it)
        if i in ok:
            it.pop("off", None)
        else:
            it["off"] = True
        out.append(it)
    return out


def _session_of(session_id: str):
    from .orchestration.state import SESSIONS
    return SESSIONS.get(session_id or "")


def _chat_gone(it: Dict[str, Any], session_id: str) -> bool:
    return attachments.find(_session_of(session_id), it["ref"]) is None


def view(items: List[Dict[str, Any]], session_id: str) -> Dict[str, Any]:
    """What a client draws. Metadata only: no remote call (the card is polled once a second during the window)."""
    from . import share_card
    rows = []
    for i, it in enumerate(items):
        problem = str(it.get("problem") or "")
        if not problem and it["src"] == "attachment" and not it.get("off") and _chat_gone(it, session_id):
            problem = "gone"
        rows.append({"i": i, "name": it["name"], "size": int(it["size"]), "source": it["src"],
                     "kind": share_card.kind_of(it["name"]), "include": not it.get("off"), "problem": problem})
    inc = [r for r in rows if r["include"]]
    total = sum(r["size"] for r in inc)
    lim = limits()
    over = ""
    if len(inc) > lim["files"]:
        over = "files"
    elif total > lim["total_bytes"]:
        over = "size"
    return {"files": rows, "count": len(inc), "total": total, "limits": lim, "over": over}


def validate(items: List[Dict[str, Any]], session_id: str, *, gate: bool = True) -> None:
    """The caps and the obvious problems of what is still ticked, or ApiError 422 (the person's click)."""
    inc = included(items)
    if not inc:
        return
    if gate and not attachment_gate.enabled():
        raise ApiError(422, "mail.attach_gate", "attachments cannot be sent: the attachment gate is not configured "
                                                "(a file is never sent unscanned). Untick the files to send without them")
    lim = limits()
    if len(inc) > lim["files"]:
        raise ApiError(422, "mail.attach_count", f"at most {lim['files']} attachments")
    total = sum(int(i["size"]) for i in inc)
    if total > lim["total_bytes"]:
        raise ApiError(422, "mail.attach_size", f"{attachments.human_size(total)} of attachments; the limit is "
                                                f"{attachments.human_size(lim['total_bytes'])} in all")
    for it in inc:
        if it["src"] == "attachment" and _chat_gone(it, session_id):
            raise ApiError(409, "mail.attach_gone", f"«{_lab(it['name'])}» is no longer attached to the chat "
                                                    "(files stay for 10 minutes): attach it again or untick it")


def touch_session(session_id: str) -> None:
    """The person is looking at the card: keep the chat's attached files for as long as they do."""
    s = _session_of(session_id)
    if s is not None and getattr(s, "attachments", None):
        s.attachments_at = time.time()


# ── resolving references (the tool) ─────────────────────────────────────────

async def _resolve_artifact(ctx: Any, ref: str) -> Tuple[Optional[Dict[str, Any]], str]:
    from .artifacts import spec
    from .artifacts.routes import visible
    from .artifacts.store import store_for
    ref = ref.strip()
    try:
        art = await visible(ref, ctx.principal)
    except ApiError:
        return None, f"Document «{_lab(ref, 40)}» is not available to this user."
    v = store_for(art["id"]).version(art["id"]) or {}
    if v.get("type") not in spec.FILE_TYPES:
        return None, (f"«{_lab(art.get('title'), 50)}» is not a finished file (PDF, Word, Excel or PowerPoint): "
                      "convert_file or create_office_file make one.")
    data = bytes(v.get("data") or b"")
    name = attachments.safe_filename(spec.file_name(v, art))       # SPEC §867: a sent file keeps its own name
    return {"src": "artifact", "ref": art["id"], "name": name, "size": len(data)}, ""


async def resolve(ctx: Any, refs: Any) -> Tuple[List[Dict[str, Any]], str]:
    """(items, "") or ([], why). Reuses the share-link resolvers: same readability and `nobrain` rules."""
    from . import docstores
    from .tools import files as ftools
    from .tools import share
    if isinstance(refs, str):
        refs = [refs]
    refs = [str(r).strip() for r in (refs or []) if str(r).strip()]
    if not refs:
        return [], ""
    if not attachment_gate.enabled():
        return [], ("Attachments are not available: the attachment gate is not configured (a file is never sent "
                    "unscanned). Offer to send the mail without them.")
    items: List[Dict[str, Any]] = []
    problems: List[str] = []
    for ref in refs[:60]:
        m = REF.match(ref)
        if not m:
            problems.append(f"«{_lab(ref, 40)}»: use nextcloud:/path, chat:<id>, paperless:<id> or artifact:<id>.")
            continue
        kind, val = m.group(1).lower(), m.group(2).strip()
        kind = "nextcloud" if kind == "file" else kind          # `file:` = the person's file provider (SPEC §784)
        try:
            if kind == "nextcloud":
                conf = await docstores.files_conf(ctx.principal.user_id)
                if conf is None:
                    problems.append(ftools.NC_NOT_LINKED)
                    continue
                it, why = await share._resolve_nextcloud(ctx, conf, val)
                items.append(dict(it)) if it else problems.append(why)
            elif kind in ("chat", "attachment"):
                got, why = share._resolve_attachment(ctx, val)
                items.extend(dict(g) for g in got)
                if why:
                    problems.append(why)
            elif kind == "paperless":
                it, why = await share._resolve_paperless(ctx, val)
                items.append(dict(it)) if it else problems.append(why)
            else:
                it, why = await _resolve_artifact(ctx, val)
                items.append(it) if it else problems.append(why)
        except docstores.StoreError as e:
            problems.append(f"Could not read «{_lab(val, 40)}»: {_lab(e, 80)}")
    if problems:
        return [], "Nothing attached. " + " ".join(problems[:6])
    seen, uniq = set(), []
    for it in items:
        k = (it["src"], it["ref"])
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    items = uniq
    for it in items:
        if int(it["size"]) <= 0:
            return [], f"«{_lab(it['name'])}» is empty or its size is unknown: it cannot be attached."
    lim = limits()
    if len(items) > lim["files"]:
        return [], f"At most {lim['files']} attachments per mail."
    total = sum(int(i["size"]) for i in items)
    if total > lim["total_bytes"]:
        return [], (f"{attachments.human_size(total)} of attachments; the limit is "
                    f"{attachments.human_size(lim['total_bytes'])} in all. Ask the user which files to leave out.")
    share._unique(items)
    return [{k: it[k] for k in ("src", "ref", "name", "size")} for it in items], ""


# ── fetching at send time ───────────────────────────────────────────────────

def shim(card_id: str, person: str, session_id: str, items: List[Dict[str, Any]]):
    """The few fields `share_card._original/_remote_preview/render` read from a share draft."""
    return SimpleNamespace(id=card_id, user_id=person, session_id=session_id, params={"items": items})


async def artifact_bytes(person: str, aid: str) -> Optional[bytes]:
    from .artifacts import spec
    from .artifacts.routes import visible
    from .artifacts.store import store_for
    from .auth import Principal
    try:
        art = await visible(aid, Principal(user_id=person, scopes=(person,), token_name="mail-card", declared_scope=person))
    except ApiError:
        return None
    v = store_for(art["id"]).version(art["id"]) or {}
    return bytes(v.get("data") or b"") if v.get("type") in spec.FILE_TYPES else None


async def _fetch(person: str, session_id: str, it: Dict[str, Any]) -> Tuple[Optional[bytes], str]:
    from . import docstores, share_card
    if it["src"] == "nextcloud":
        from .tools import nextcloud as nct
        conf = await docstores.files_conf(person)
        if conf is None:
            return None, "unreadable"
        try:
            if await nct.tagged_nobrain(conf, it["ref"]):
                return None, "nobrain"
        except docstores.StoreError:
            return None, "unreadable"
    if it["src"] == "upload":
        data = await asyncio.to_thread(upload_bytes, str(it.get("card") or ""), it["ref"])
        if data is None:
            return None, "gone"
        return (data, "") if len(data) == int(it["size"]) else (None, "changed")
    data = await share_card._original(shim("", person, session_id, [it]), it)
    if data is None:
        return None, "gone"
    if len(data) != int(it["size"]):
        return None, "changed"
    return data, ""


async def materialize(person: str, session_id: str, items: List[Dict[str, Any]]) -> List[Tuple[str, bytes]]:
    """[(name, bytes)] of everything still ticked, fetched again, re-checked and scanned. Any problem raises
    AttachError after setting `problem` on the offending items of `items` (the caller stores them)."""
    todo = included(items)
    for it in todo:
        it.pop("problem", None)
    out: List[Tuple[str, bytes]] = []
    bad: List[str] = []
    total = 0
    for it in todo:
        data, why = await _fetch(person, session_id, it)
        if data is None:
            it["problem"] = why
            bad.append(f"«{_lab(it['name'], 40)}» ({why})")
            continue
        total += len(data)
        v = await asyncio.to_thread(attachment_gate.scan, person, it["name"], data, sender="", channel="share")
        if v.verdict != "delivered":
            it["problem"] = "blocked"
            bad.append(f"«{_lab(it['name'], 40)}» (blocked by the scan: {_lab(v.reason or v.verdict, 30)})")
            continue
        out.append((it["name"], data))
    if not bad and total > max_total_bytes():
        for it in todo:
            it["problem"] = "too_large"
        raise AttachError(f"Problem: the attachments add up to {attachments.human_size(total)}, over the "
                          f"{attachments.human_size(max_total_bytes())} limit. Nothing was sent")
    if bad:
        raise AttachError("Problem with " + "; ".join(bad[:6]) + ". Nothing was sent")
    return out
