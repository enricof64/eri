# SPDX-License-Identifier: MPL-2.0
"""«Condividi con ERI» (Share with ERI) tools: `paperless_upload`, `nextcloud_upload`.

They act on the files attached to the turn (or to the previous turn, for 10 minutes:
`attachments.current`). They write outside the Brain, so two locks in
CODE, like `mail_send`:

1. **explicit order**: the user's message of THIS turn must
   contain an archiving verb (aggiungi, metti, carica, salva,
   archivia, sposta, upload…). The model uploads nothing on its own initiative;
2. **confirmation** when the destination was not stated in full
   by the user: Paperless not named, folder not named, folder that
   does not exist (it is created only after the yes). The first call prepares a DRAFT
   (10 min, bound to user, token, session) and returns the summary; the
   upload starts with `confirm_id` in a LATER turn whose text is
   a yes (`mail_rules.is_confirmation`). Same turn = refusal.

Never overwrite: on Nextcloud a taken name becomes «nome (2).ext»
(check first + `If-None-Match: *` on the PUT).

Who sees them: the profiles of a PERSON (owner and partner, app and WhatsApp DMs).
Not the couple group (they are not in `COUPLE_TOOLS`: a group does not attach
files and would write into a person's account), not the secretary, not a
`family`-only token (no «family» Nextcloud account; the shared
archive remains Paperless, reachable from the personal profiles).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .. import attachments, docstores, idempotency, mail_rules
from ..attachments import Attachment
from ..docstores import StoreError
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.files")

DRAFT_TTL_S = 600.0
PAPERLESS_WAIT_S = 8.0               # wait within the turn (OCR of one page measured: ~5 s); beyond that, notify
PAPERLESS_BG_WAIT_S = 600.0

# Archiving verbs (it/fr/en), with the enclitic forms («mettilo», «caricala»).
STORE_ORDER = re.compile(
    r"(?<![a-zà-ù])(?:aggiung\w*|mett\w*|carica\w*|salva\w*|archivia\w*|sposta\w*|"
    r"conserva\w*|metti\w*|manda\w*|invia\w*|butta\w*|copia\w*|upload\w*|add|put|save|"
    r"store|file it|archive|ajoute\w*|mets|met[sz]?-le|enregistre\w*|range\w*|classe\w*)",
    re.I)
PAPERLESS_WORD = re.compile(r"paperless", re.I)
NEXTCLOUD_WORD = re.compile(r"next\s*cloud|(?<![a-z])cloud|cartell|folder|dossier|répertoire",
                            re.I)

DENIED = "Uploading files is not available from this profile."
NO_FILE = ("No file is attached to this conversation (or it expired after 10 minutes): "
           "ask the user to share it again.")


def allowed(ctx: ToolContext) -> bool:
    p = ctx.principal
    if p is None or not p.user_id or p.user_id in ("family", "secretary"):
        return False
    if p.token_name.startswith("channel:"):
        return False
    role = (ctx.channel or {}).get("role")
    return role in (None, "", "owner", "partner")


def _pick(ctx: ToolContext, args: Dict[str, Any]) -> List[Attachment]:
    atts = attachments.current(ctx.session) if ctx.session is not None else []
    want = str(args.get("file") or args.get("filename_in") or "").strip().lower()
    if want and len(atts) > 1:
        sel = [a for a in atts if want in a.name.lower() or a.id == want]
        return sel or atts
    return atts


def _fold(s: str) -> str:
    return docstores._fold(s)


@dataclass
class Draft:
    id: str
    tool: str
    user_id: str
    token_name: str
    session_id: str
    turn_id: str
    files: List[Attachment]
    params: Dict[str, Any]
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def _new_draft(ctx: ToolContext, tool: str, files: List[Attachment], params: Dict[str, Any],
               summary: str) -> str:
    p = ctx.principal
    d = Draft(id=uuid.uuid4().hex[:8], tool=tool, user_id=p.user_id, token_name=p.token_name,
              session_id=ctx.session.id, turn_id=ctx.turn_id, files=list(files), params=params)
    DRAFTS[d.id] = d
    # confirmation card in the app (the response's `confirm` field): Sì / No
    ctx.confirm = {"id": d.id, "tool": tool, "text": summary}
    report(results=0, source=f"{tool}:draft")
    return (f"NOT DONE YET — needs the user's confirmation.\n{summary}\n"
            f"Ask the user whether to proceed. Only if their NEXT message is a yes, "
            f"call {tool} with confirm_id=\"{d.id}\" (valid 10 minutes). If they want to change "
            "something, call the tool again with the new parameters.")


def _take_draft(ctx: ToolContext, tool: str, cid: str):
    """(draft, None) if the confirmation is valid, otherwise (None, message)."""
    _purge()
    d = DRAFTS.get(cid)
    p = ctx.principal
    if d is None:
        # The model sometimes passes another id (e.g. the mail id) as confirm_id. If this conversation has exactly
        # ONE live request of this tool, it is the one the user just confirmed (the checks below still apply).
        mine = [x for x in DRAFTS.values() if x.tool == tool and x.user_id == p.user_id
                and x.token_name == p.token_name and x.session_id == getattr(ctx.session, "id", None)]
        if len(mine) == 1:
            d, cid = mine[0], mine[0].id
    if (d is None or d.tool != tool or d.user_id != p.user_id or d.token_name != p.token_name
            or d.session_id != getattr(ctx.session, "id", None)):
        return None, "Unknown or expired request (10 minutes): prepare a new one."
    if d.turn_id == ctx.turn_id:
        return None, ("Not done: the confirmation must come from the user in their NEXT "
                      "message. Read them the summary and ask whether to proceed.")
    if not mail_rules.is_confirmation(ctx.user_text):
        return None, ("Not done: the user's message is not an explicit confirmation (yes). "
                      "If they want changes, call the tool again; otherwise ask again.")
    DRAFTS.pop(cid, None)                 # one request, one execution
    return d, None


def _common_checks(ctx: ToolContext) -> Optional[str]:
    if not allowed(ctx):
        return DENIED
    if ctx.session is None or not getattr(ctx.session, "id", ""):
        return "Upload not available here: it needs a conversation with the user."
    return None


def _names(files: List[Attachment]) -> str:
    return ", ".join(f"«{a.name}»" for a in files)


# ── paperless_upload ────────────────────────────────────────────────────────

def _tags(v: Any) -> List[str]:
    if isinstance(v, str):
        v = re.split(r"[,;]+", v)
    return [str(x).strip() for x in (v or []) if str(x).strip()]


async def _paperless_do(ctx: ToolContext, files: List[Attachment], params: Dict[str, Any]) -> str:
    conf = await docstores.paperless_conf()
    if conf is None:
        report(source="paperless", err="paperless.not_configured")
        return "Paperless is not configured on the server (connector without URL or token)."
    uid = ctx.principal.user_id
    tags = _tags(params.get("tags"))
    route_tag = docstores.paperless_user_tag(uid)
    if route_tag and _fold(route_tag) not in {_fold(t) for t in tags}:
        tags.append(route_tag)
    try:
        tag_ids, used, created = await docstores.paperless_tag_ids(conf, tags)
        corr_id = None
        corr_note = ""
        corr = str(params.get("correspondent") or "").strip()
        if corr:
            hit = await docstores.paperless_find(conf, "correspondents", corr)
            if hit:
                corr_id, corr_note = hit[0], f", correspondent {hit[1]}"
            else:
                corr_note = f" (correspondent «{corr[:40]}» not found: left empty)"
        title = re.sub(r"[\r\n]+", " ", str(params.get("title") or "")).strip()
        tasks = []
        for a in files:
            t = title if (title and len(files) == 1) else (f"{title} — {a.name}" if title else "")
            tasks.append((a, await docstores.paperless_upload(conf, a.data, a.name, a.mime, t,
                                                              tag_ids, corr_id)))
    except StoreError as e:
        report(source="paperless", err="paperless.error")
        return f"Paperless: {e}"
    report(source="paperless", results=len(tasks))
    log.info("PAPERLESS caricati user=%s file=%d byte=%d tag=%d", uid, len(tasks),
             sum(a.size for a, _ in tasks), len(tag_ids))
    # short wait for consumption (OCR) to give the link right away
    lines = []
    pending = []
    for a, tid in tasks:
        st = await docstores.paperless_wait(conf, tid, PAPERLESS_WAIT_S) if tid else {"status": "UNKNOWN"}
        if st.get("status") == "SUCCESS" and st.get("document_id"):
            link = docstores.paperless_link(st["document_id"])
            lines.append(f"- «{a.name}»: filed, document {st['document_id']}"
                         + (f" — {link}" if link else ""))
        elif st.get("status") == "FAILURE":
            res = st.get("result") or ""
            why = "duplicate of an existing document" if "duplicate" in res.lower() else res[:160]
            lines.append(f"- «{a.name}»: Paperless rejected it ({why}).")
        else:
            lines.append(f"- «{a.name}»: received, processing (task {tid[:8]}…); "
                         "a notification with the link will follow when it is ready.")
            pending.append((a.name, tid))
    if pending:
        ctx.background.append(asyncio.create_task(_paperless_follow(uid, conf, pending)))
    head = f"Paperless — tags: {', '.join(used) or 'none'}{corr_note}"
    if created:
        head += f" (new tags created: {', '.join(created)})"
    return head + "\n" + "\n".join(lines)


async def _paperless_follow(user_id: str, conf: "docstores.PaperlessConf", pending) -> None:
    """After the turn: waits for consumption and notifies with the link (notify)."""
    from .. import notify
    for name, tid in pending:
        try:
            st = await docstores.paperless_wait(conf, tid, PAPERLESS_BG_WAIT_S)
        except Exception:  # noqa: BLE001
            log.exception("paperless: attesa del task fallita")
            continue
        if st.get("status") == "SUCCESS" and st.get("document_id"):
            link = docstores.paperless_link(st["document_id"])
            body = f"«{name}» è in Paperless (documento {st['document_id']})."
        elif st.get("status") == "FAILURE":
            link = None
            body = f"Paperless ha rifiutato «{name}»: {(st.get('result') or '')[:160]}"
        else:
            link = None
            body = f"«{name}» è ancora in elaborazione in Paperless dopo 10 minuti."
        payload = {"title": "Paperless", "body": body, "category": "job"}
        if link:
            payload["deep_link"] = link
        try:
            await notify.notify(user_id, payload, category="job", source="paperless_upload")
        except Exception:  # noqa: BLE001
            log.exception("paperless: notifica non consegnata")


async def _paperless_upload(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _common_checks(ctx)
    if err:
        return err
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        d, why = _take_draft(ctx, "paperless_upload", cid)
        if d is None:
            return why
        return await _paperless_do(ctx, d.files, d.params)
    if not STORE_ORDER.search(ctx.user_text or ""):
        return ("Not uploaded: files are filed only when the user asks for it in this message. "
                "You may offer to.")
    files = _pick(ctx, args)
    if not files:
        return NO_FILE
    params = {"title": args.get("title"), "tags": args.get("tags"),
              "correspondent": args.get("correspondent")}
    if PAPERLESS_WORD.search(ctx.user_text or ""):
        return await _paperless_do(ctx, files, params)       # destinazione detta dall'utente
    bits = [f"Carico in Paperless {_names(files)}"]
    if params["title"]:
        bits.append(f"titolo «{str(params['title'])[:80]}»")
    if _tags(params["tags"]):
        bits.append(f"tag {', '.join(_tags(params['tags']))}")
    if params["correspondent"]:
        bits.append(f"corrispondente {str(params['correspondent'])[:40]}")
    return _new_draft(ctx, "paperless_upload", files, params, ", ".join(bits) + "?")


# ── nextcloud_upload ────────────────────────────────────────────────────────

async def _nextcloud_do(ctx: ToolContext, files: List[Attachment], params: Dict[str, Any],
                        conf: "docstores.FilesConf") -> str:
    folder = params["folder"]
    try:
        if params.get("missing"):
            await docstores.make_folders(conf, folder, params["missing"])
            listing: Optional[List[str]] = []
        else:
            kids = await docstores.list_dir(conf, folder)
            listing = [n for n, _d in (kids or [])]
        out = []
        for i, a in enumerate(files):
            want = attachments.safe_filename(params.get("filename") if (params.get("filename")
                                                                       and len(files) == 1) else a.name)
            if "." not in want and "." in a.name:
                want += "." + a.name.rsplit(".", 1)[-1]
            name = await docstores.free_name(conf, folder, want, known=listing)
            name = await docstores.put_new(conf, folder, name, a.data, a.mime)
            if listing is not None:
                listing.append(name)
            renamed = f" («{want}» already existed: saved as «{name}»)" if name != want else ""
            link = docstores.nextcloud_link(conf, folder, name)
            out.append(f"- «{name}» in {conf.display(folder)}{renamed}" + (f" — {link}" if link else ""))
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"{conf.store.where}: {e}"
    report(source="nextcloud", results=len(out))
    log.info("NEXTCLOUD caricati user=%s file=%d byte=%d cartella_nuova=%s", ctx.principal.user_id,
             len(out), sum(a.size for a in files), bool(params.get("missing")))
    created = f"Created folder {conf.display(folder)}. " if params.get("missing") else ""
    return created + f"Uploaded to {conf.store.where} (no file overwritten):\n" + "\n".join(out)


def _named_in(text: str, seg: str) -> bool:
    return bool(seg) and _fold(seg) in _fold(text or "")


NC_NOT_LINKED = ("Cloud storage is not linked for this user (tell them: ERI Brain settings → "
                 "«I miei collegamenti» → Nextcloud, or any WebDAV server).")


async def _nc_conf(ctx: ToolContext, owner: Optional[str]) -> Optional["docstores.FilesConf"]:
    """The caller's file provider (Nextcloud, WebDAV or a writable server folder), or — for the default folder of a
    project (SPEC §21.4) — the project owner's account (already checked when the turn bound the conversation)."""
    conf = await docstores.files_conf(owner if owner and owner != ctx.principal.user_id else ctx.principal.user_id)
    if conf is not None and not conf.caps.write:
        return None                     # a read-only folder cannot receive an upload
    return conf


async def _nextcloud_upload(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _common_checks(ctx)
    if err:
        return err
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        d, why = _take_draft(ctx, "nextcloud_upload", cid)
        if d is None:
            return why
        conf = await _nc_conf(ctx, d.params.get("conf_owner"))
        if conf is None:
            report(source="nextcloud", err="nextcloud.not_configured")
            return NC_NOT_LINKED
        return await _nextcloud_do(ctx, d.files, d.params, conf)
    folder_in = str(args.get("folder") or "").strip().strip("/")
    proj = getattr(ctx, "project", None)
    conf_owner = None
    nc_folders = getattr(proj, "nc_folders", None) if proj is not None else None
    if not folder_in and nc_folders:
        # SPEC §21.4: in a project with folders the default is its first
        # Nextcloud folder (server folders are read-only)
        folder_in, conf_owner = nc_folders[0]["path"].strip("/"), proj.owner
    conf = await _nc_conf(ctx, conf_owner)
    if conf is None:
        report(source="nextcloud", err="nextcloud.not_configured")
        return NC_NOT_LINKED
    if not STORE_ORDER.search(ctx.user_text or ""):
        return ("Not uploaded: files go to the cloud storage only when the user asks for it in this "
                "message. You may offer to.")
    files = _pick(ctx, args)
    if not files:
        return NO_FILE
    if not folder_in:
        return ("Which cloud folder? Ask the user (e.g. «Lavoro», "
                "«Documenti/Casa»).")
    try:
        m = await docstores.resolve_folder(conf, folder_in)
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"{conf.store.where}: {e}"
    params = {"folder": m.path, "missing": m.missing, "filename": args.get("filename"),
              "conf_owner": conf_owner}
    segs = [s for s in m.path.split("/") if s]
    # «Exact» destination: the folder exists and the user named it
    # (the last segment appears in their message). Otherwise confirm.
    exact = not m.missing and segs and _named_in(ctx.user_text, segs[-1])
    if exact:
        return await _nextcloud_do(ctx, files, params, conf)
    where = conf.display(m.path)
    if m.missing:
        summary = f"La cartella {where} non esiste: la creo e ci metto {_names(files)}?"
        if m.suggestions:
            summary += f" (Esistono già: {', '.join(m.suggestions)} — forse intendeva una di queste.)"
    else:
        summary = f"Metto {_names(files)} in {conf.store.where}, cartella {where}?"
    if params["filename"] and len(files) == 1:
        summary = summary[:-1] + f", col nome «{attachments.safe_filename(params['filename'])}»?"
    return _new_draft(ctx, "nextcloud_upload", files, params, summary)


# ── registro ────────────────────────────────────────────────────────────────

_FILE = {"type": "string", "description": "name of attached file, if there's more than one (default: all)"}

TOOLS = [
    ServerTool("paperless_upload",
               "Archive to Paperless the file the user attached/shared, ONLY if asked. "
               "title, tags (list or comma-separated), correspondent: optional. If user didn't mention "
               "Paperless, prepares a request for confirmation: call with confirm_id after their yes.",
               {"type": "object", "properties": {
                   "title": {"type": "string"},
                   "tags": {"type": "string", "description": "e.g. «casa, bollette»"},
                   "correspondent": {"type": "string"}, "file": _FILE,
                   "confirm_id": {"type": "string"}}},
               _paperless_upload, timeout_s=150, source="paperless",
               ability="filing attachments in Paperless", idempotency="key", idem_fields=("title", "correspondent"), idem_when=idempotency.unconfirmed),
    ServerTool("nextcloud_upload",
               "Save to the user's cloud storage the file they attached/shared, ONLY if asked. "
               "folder: folder name (e.g. «Lavoro», «Documenti/Casa»; case insensitive). Never overwrites. "
               "If folder doesn't exist or they didn't name it, prepares a request for confirmation: "
               "call with confirm_id after their yes.",
               {"type": "object", "properties": {
                   "folder": {"type": "string"},
                   "filename": {"type": "string", "description": "new name, optional"},
                   "file": _FILE, "confirm_id": {"type": "string"}}},
               _nextcloud_upload, timeout_s=150, source="nextcloud",
               ability="saving attachments to the cloud storage", idempotency="key", idem_fields=("folder", "filename"), idem_when=idempotency.unconfirmed),
]
FILE_TOOL_NAMES = [t.name for t in TOOLS]

for _t in TOOLS:
    register(_t)
