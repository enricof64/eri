# SPDX-License-Identifier: MPL-2.0
"""The `send_file` server tool (SPEC §867): hand the person an EXISTING file, as a card in the chat.

`send_file(files=[...])` takes REFERENCES to files the person can already read, never bytes:

- `nextcloud:/path` (their own Nextcloud), `paperless:<id>` (a document the Brain lets them read),
- `chat:<id>` / `chat:all` (a file attached to this conversation, kept 10 minutes),
- `artifact:<id>` (a file or document ERI made earlier; a text artifact is sent as a plain file),
- `folder:/<root>/path` (a file of a server folder linked to the chat's project, `local` provider only).

Each one is stored as a binary artifact of the conversation (`file`, or `pdf`/`docx`/`xlsx`/`pptx` when the bytes are
one of those), with its ORIGINAL name and its sniffed MIME, so the clients' artifact card (icon, name, size, a preview
when there is one, Preview and Download) and `GET /v1/artifacts/{id}/download` work as they do for `convert_file`.

What is checked, at the moment of sending (not when the model asked, not when it was listed):

1. the reference resolves through the share-link resolvers (`tools/share.py`): the file exists, is a file, is readable by
   THIS person, and does not carry the `nobrain` tag; a folder path goes through `project_local.resolve` (realpath
   inside its root, no symlink out, no `.git`, no secret-looking name);
2. the size is within `SEND_FILE_MAX_MB` (default 25) per file, at most 10 files and four times the cap per call;
3. a file from OUTSIDE the conversation (Nextcloud, Paperless, a server folder) goes through the attachment gate
   (`channel="share"`: only a `delivered` verdict passes, a gate that is off refuses those sources, never the others);
4. the type is sniffed from the bytes (the name and the source's label are never trusted) and a name is cleaned
   (`spec.clean_filename`); a file a browser could render (html, svg, xml...) is stored and served as an opaque byte
   stream, always an attachment, and its card image is a re-encoded raster, never the file.

Nothing is written outside ERI: the result is a card the person opens. Partial success is fine: what could not be sent is
named, with the reason, and the model says so.
"""
from __future__ import annotations

import asyncio
import logging
import re
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from . import attachment_files as af
from . import attachment_gate, attachments, docstores, user_texts
from .artifacts import spec
from .artifacts import tool as artifact_tool
from .artifacts.store import store
from .errors import ApiError
from .tool_core import ServerTool, ToolContext, register, report
from .tools import files as ftools

log = logging.getLogger("brain-assist.send_file")

NAME = "send_file"
MAX_FILES = 10
TOTAL_FACTOR = 4                       # a call may carry at most this many times the per-file cap
PREVIEW_MAX_BYTES = 1_500_000
REF = re.compile(r"^(nextcloud|file|chat|attachment|paperless|artifact|folder|project):(.+)$", re.I | re.S)   # `file:` = the person's file provider (alias of `nextcloud:`, SPEC §784)
ART_ID = re.compile(r"^art_[0-9a-f]{6,32}$")
OUTSIDE = ("nextcloud", "paperless", "folder")       # sources the attachment gate must have cleared
OFFICE_TYPES = {spec.MIME["docx"]: "docx", spec.MIME["xlsx"]: "xlsx", spec.MIME["pptx"]: "pptx"}

DESCRIPTION = (
    "Hand the user an EXISTING file as a downloadable card in the chat (icon, name, size, a preview when there is one, "
    "Preview and Download buttons). Use it whenever the user asks for, wants or should get a file: «send me», "
    "«give me the file», «I need the PDF», «download». Pass REFERENCES, never content: nextcloud:/path (their "
    "Nextcloud; nextcloud_list finds it), paperless:<id> (a Paperless document), chat:<id> or chat:all (a file "
    "attached to this chat), artifact:<id> (a file or artifact made earlier in a conversation), folder:/path "
    "(a file of the project's server folder). Several files at once are fine (at most 10). NEVER paste or retype a "
    "file's content to deliver it, and never write a download link: the card is the delivery. To make a NEW "
    "PDF/Word/Excel/PowerPoint use convert_file or create_office_file instead. Afterwards say in ONE sentence what "
    "was sent; do not repeat its content.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "files": {"type": "array", "items": {"type": "string"},
                  "description": "references: nextcloud:/path, paperless:<id>, chat:<id>|chat:all, artifact:<id>, folder:/path"},
    },
    "required": ["files"],
}


def _lab(s: Any, n: int = 60) -> str:
    return attachment_gate.name_label(str(s or ""), n) or "file"


def _offered(principal: Any) -> bool:
    """A person's own conversation (the profiles the file tools are for): not the secretary, not a `family` token, not a
    channel token."""
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    return bool(uid) and uid not in ("family", "secretary") and not str(getattr(principal, "token_name", "")).startswith("channel:")


class Problem(Exception):
    """A file that cannot be sent: the text is for the model (English, no file content)."""


# ── resolving one reference into {src, ref, name, size} ─────────────────────

def _split(raw: str) -> Tuple[str, str]:
    """(kind, value) of a reference. A bare `art_…` id is an artifact, a bare `/path` a Nextcloud path."""
    raw = str(raw or "").strip()
    m = REF.match(raw)
    if m:
        kind = m.group(1).lower()
        return ("folder" if kind == "project" else "chat" if kind == "attachment"
                else "nextcloud" if kind == "file" else kind), m.group(2).strip()
    if ART_ID.match(raw):
        return "artifact", raw
    if raw.startswith("/"):
        return "nextcloud", raw
    return "", raw


async def _artifact_item(ctx: ToolContext, ref: str) -> Dict[str, Any]:
    from .artifacts.routes import visible
    from .artifacts.store import store_for
    try:
        art = await visible(ref, ctx.principal)            # the conversation's own readability rule
    except ApiError:
        raise Problem(f"Artifact «{_lab(ref, 40)}» is not available to this user.")
    v = store_for(art["id"]).version(art["id"]) or {}
    if spec.is_mail_view(v.get("content")):
        raise Problem("An e-mail shown to the person is not a file: it cannot be sent this way.")
    size = len(v["data"]) if v.get("data") is not None else len(str(v.get("content") or "").encode())
    if size <= 0:
        raise Problem(f"«{_lab(art.get('title'), 50)}» is empty.")
    return {"src": "artifact", "ref": art["id"], "name": spec.file_name(v, art), "size": size,
            "here": art["conversation_id"] == (ctx.conversation or {}).get("id") and v.get("data") is not None}


def _folder_item(ctx: ToolContext, raw: str) -> Dict[str, Any]:
    from . import project_folders as pf
    from . import project_local as local
    tf = getattr(ctx, "project", None)
    if tf is None:
        raise Problem("This conversation is not linked to a project folder (folder: needs one).")
    if not pf.tool_allowed(ctx):
        raise Problem("Project folders are not accessible from this profile.")
    hit = pf._resolve_tool_path(tf, raw)
    if hit is None or hit[0].get("provider") != pf.LOCAL:
        raise Problem("folder: works only for a server folder linked to this project; a Nextcloud path needs nextcloud:/path.")
    path = hit[1]
    if not local.allowed(tf.owner, ctx.principal.user_id):       # server folders: only the allowed person, in their OWN project
        raise Problem("Server folders are not available to this user.")
    try:
        e = local.stat(path)
    except local.LocalError:
        raise Problem(f"«{_lab(path, 60)}» was not found, or it is not readable.")
    if e.is_dir:
        raise Problem(f"«{_lab(e.name)}» is a folder: send its files one by one.")
    return {"src": "folder", "ref": path, "name": spec.clean_filename(e.name), "size": int(e.size or 0)}


async def resolve(ctx: ToolContext, refs: List[str]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """([items], [problems]). Reuses the share-link resolvers: same readability, `nobrain` and access rules."""
    from .tools import share
    items: List[Dict[str, Any]] = []
    problems: List[str] = []
    uid = ctx.principal.user_id
    for raw in refs[:MAX_FILES * 3]:
        kind, val = _split(raw)
        try:
            if kind == "nextcloud":
                conf = await docstores.files_conf(uid)
                if conf is None:
                    raise Problem(ftools.NC_NOT_LINKED)
                it, why = await share._resolve_nextcloud(ctx, conf, val)
                if it is None:
                    raise Problem(why)
                items.append(dict(it))
            elif kind == "chat":
                got, why = share._resolve_attachment(ctx, val)
                if why:
                    raise Problem(why)
                items.extend(dict(g) for g in got)
            elif kind == "paperless":
                it, why = await share._resolve_paperless(ctx, val)
                if it is None:
                    raise Problem(why)
                items.append(dict(it))
            elif kind == "artifact":
                items.append(await _artifact_item(ctx, val))
            elif kind == "folder":
                items.append(_folder_item(ctx, val))
            else:
                raise Problem(f"«{_lab(raw, 40)}»: use nextcloud:/path, paperless:<id>, chat:<id>, artifact:<id> or folder:/path.")
        except Problem as e:
            problems.append(str(e))
        except docstores.StoreError as e:
            problems.append(f"Could not read «{_lab(val, 40)}»: {_lab(e, 80)}")
    seen, uniq = set(), []
    for it in items:                    # the same file named twice is one file
        k = (it["src"], it["ref"])
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    return uniq, problems


# ── fetching, again, at the moment of sending ───────────────────────────────

async def _fetch(ctx: ToolContext, it: Dict[str, Any], cap: int) -> bytes:
    from . import brain, doc_files, project_folders, project_local as local
    from .tools import nextcloud as nct
    uid = ctx.principal.user_id
    try:
        if it["src"] == "nextcloud":
            conf = await docstores.files_conf(uid)
            if conf is None:
                raise Problem("Nextcloud is not linked")
            if await nct.tagged_nobrain(conf, it["ref"]):
                raise Problem("now carries the «nobrain» tag")
            return (await project_folders.download(conf, it["ref"], cap))[1]
        if it["src"] == "paperless":
            doc = await brain.document(f"paperless:{it['ref']}", uid)          # the Brain's access check, again
            pconf = await docstores.paperless_conf()
            if not isinstance(doc, dict) or str(doc.get("source") or "").lower() != "paperless" or pconf is None:
                raise Problem("not available to this user any more")
            return await doc_files._get(f"{pconf.url}/api/documents/{it['ref']}/download/", cap=cap,
                                        params={"original": "true"}, headers={"Authorization": f"Token {pconf.token}"})
        if it["src"] == "attachment":
            a = attachments.find(ctx.session, it["ref"])
            if a is None:
                raise Problem("no longer attached to the conversation (files are kept 10 minutes)")
            return a.data
        if it["src"] == "artifact":
            from .artifacts.routes import visible
            from .artifacts.store import store_for
            art = await visible(it["ref"], ctx.principal)
            v = store_for(art["id"]).version(art["id"]) or {}
            return bytes(v["data"]) if v.get("data") is not None else str(v.get("content") or "").encode()
        _e, data = await asyncio.to_thread(local.read_bytes, it["ref"], cap)     # folder: realpath + secrets, again
        return data
    except local.LocalError:
        raise Problem("not found or not readable")
    except (docstores.StoreError, ApiError) as e:
        raise Problem(_lab(getattr(e, "message", None) or e, 80))


def _type_of(mime: str) -> str:
    if mime == "application/pdf":
        return "pdf"
    return OFFICE_TYPES.get(mime, "file")


async def _preview(ctx: ToolContext, it: Dict[str, Any], mime: str, data: bytes) -> Tuple[Optional[bytes], Optional[str]]:
    """A bounded raster for the card: an image re-encoded here, or the first page of a PDF (and office files) from the
    source's own renderer (Nextcloud's preview API, Paperless' thumbnail). Never the file itself; None = the type icon."""
    from . import share_card
    got: Optional[Tuple[bytes, str]] = None
    if mime.startswith("image/") and mime != "image/svg+xml":
        got = await asyncio.to_thread(share_card._reencode, data, share_card.PREVIEW_PX)
    if got is None and it["src"] in ("nextcloud", "paperless") and (
            mime == "application/pdf" or mime.startswith("image/") and mime != "image/svg+xml" or mime in OFFICE_TYPES):
        got = await share_card._remote_preview(SimpleNamespace(user_id=ctx.principal.user_id), it, share_card.PREVIEW_PX)
    if got is None or len(got[0]) > PREVIEW_MAX_BYTES or got[1] not in ("image/jpeg", "image/png"):
        return None, None
    return got


async def _send_one(ctx: ToolContext, cid: str, owner: str, it: Dict[str, Any], cap: int) -> Tuple[str, int]:
    """(the line for the model, bytes sent). Raises Problem."""
    uid = ctx.principal.user_id
    data = await _fetch(ctx, it, cap)
    if not data:
        raise Problem("is empty")
    if len(data) > cap:
        raise Problem(f"is {attachments.human_size(len(data))}, over the limit of {attachments.human_size(cap)}")
    if it["src"] in ("nextcloud", "folder") and it.get("size") and len(data) != int(it["size"]):
        raise Problem("changed while it was being sent: try again")
    if it["src"] in OUTSIDE:
        v = await asyncio.to_thread(attachment_gate.scan, uid, it["name"], data, sender="", channel="share")
        if v.verdict != "delivered":
            raise Problem(f"blocked by the scan ({_lab(v.reason or v.verdict, 30)})")
    mime = af.sniff(data, it["name"])
    type_ = _type_of(mime)
    name = spec.clean_filename(it["name"])
    if type_ != "file" and "." not in name:
        name += "." + spec.EXT[type_]
    pv, pv_mime = await _preview(ctx, it, mime, data)
    ext = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    kind = ext if 1 <= len(ext) <= 4 and ext.isalnum() else "File"
    summary = user_texts.t("file_summary", kind=kind, name=name, size=attachments.human_size(len(data)))
    out = await artifact_tool._store_new(
        ctx, cid, owner, type_, spec.clean_title(name) or "file", summary, None, data=data,
        file_meta={"filename": name, "mime": spec.MIME[type_] if type_ != "file" else mime, "preview": pv,
                   "preview_mime": pv_mime})
    if "ALREADY" in out:
        return f"«{_lab(name)}»: already sent in this turn.", 0
    return f"«{_lab(name)}» ({attachments.human_size(len(data))})", len(data)


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    if not cid or not owner:
        report(source="send_file", err="no_conversation")
        return "Sending files is not available here (no conversation to put them in)."
    if not ftools.allowed(ctx):
        report(source="send_file", err="not_allowed")
        return "Sending files is not available from this profile."
    raw = args.get("files", args.get("file"))
    refs = [str(x).strip() for x in ([raw] if isinstance(raw, str) else (raw or [])) if str(x).strip()]
    if not refs:
        return "Pass files: a list of references (nextcloud:/path, paperless:<id>, chat:<id>, artifact:<id>, folder:/path)."
    items, problems = await resolve(ctx, refs)
    cap = spec.send_max_bytes()
    st = store()
    lim = spec.limits()
    ok: List[Dict[str, Any]] = []
    for it in items:
        if it.get("here"):
            problems.append(f"«{_lab(it['name'])}» is already in this conversation as a file with a Download button "
                            f"({it['ref']}): do not send it again, tell the user where it is.")
        elif it["size"] and it["size"] > cap:
            problems.append(f"«{_lab(it['name'])}» is {attachments.human_size(it['size'])}; the limit is "
                            f"{attachments.human_size(cap)} per file.")
        elif it["src"] in OUTSIDE and not attachment_gate.enabled():
            problems.append(f"«{_lab(it['name'])}» cannot be sent: the attachment gate is not configured (a file from "
                            "outside the chat is never sent unscanned).")
        else:
            ok.append(it)
    if len(ok) > MAX_FILES:
        problems.append(f"At most {MAX_FILES} files per call: {len(ok) - MAX_FILES} left out, send them in another call.")
        ok = ok[:MAX_FILES]
    if sum(i["size"] for i in ok) > cap * TOTAL_FACTOR:
        report(source="send_file", err="too_large")
        return ("NOT SENT: together the files are too big for one call (limit "
                f"{attachments.human_size(cap * TOTAL_FACTOR)}). Send fewer files at a time.")
    room = lim["max_per_conversation"] - st.count_conversation(cid)
    if len(ok) > max(room, 0):
        problems.append("This conversation has too many artifacts: some files were left out.")
        ok = ok[:max(room, 0)]
    sent: List[str] = []
    total = 0
    for it in ok:
        try:
            line, n = await _send_one(ctx, cid, owner, it, cap)
            sent.append(line)
            total += n
        except Problem as e:
            problems.append(f"«{_lab(it['name'])}» not sent: {e}.")
    if sent:
        report(source="send_file", results=len(sent))
        log.info("send_file: %d file(s), %d bytes", len(sent), total)
    elif problems:
        report(source="send_file", err="failed")
    head = ""
    if sent:
        head = ("SENT: " + "; ".join(sent) + ". The user sees each file as a card in the chat with Preview and Download "
                "buttons. Say in ONE sentence what was sent; do not repeat the content or write a link. ")
    if problems:
        head += ("NOT SENT: " + " ".join(problems[:6]) + " Tell the user about these, do not retype any file instead.")
    return head.strip() or "Nothing to send."


TOOL = register(ServerTool(
    name=NAME, description=DESCRIPTION, parameters=PARAMETERS, handler=handle, source="send_file", timeout_s=240,
    allow=_offered, idempotency="natural", ability="hand the user a file from Nextcloud, Paperless, the chat or an earlier artifact as a downloadable card"))
