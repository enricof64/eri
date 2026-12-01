# SPDX-License-Identifier: AGPL-3.0-only
"""The `convert_file` server tool (SPEC §81).

`convert_file(attachment_id | artifact_id, to="pdf")` converts the ORIGINAL
bytes of a file the person attached (or an artifact of this conversation) and
stores the result as a binary `pdf` artifact of the conversation: the chat
clients show it in the artifact panel with a Download button
(`GET /v1/artifacts/{id}/download`). The model passes an id, never content.

Offered with `artifact` (same chat clients, right after it) and only when a
converter is configured (`CONVERT_URL`): the set is fixed per client and
server, so the cached prompt prefix is unchanged turn after turn.
"""
from __future__ import annotations

import base64
import html as _html
import logging
from typing import Any, Dict, Optional, Tuple

from .. import attachments, user_texts
from ..artifacts import render, spec
from ..artifacts import tool as artifact_tool
from ..artifacts.store import store
from ..tools import ServerTool, ToolContext, register, report
from . import engine

log = logging.getLogger("brain-assist.convert")

NAME = "convert_file"

DESCRIPTION = (
    "Convert a file to PDF and put it in the chat as a downloadable artifact. Pass the "
    "attachment_id of a file the user attached (HTML, Markdown, text/code, images, Word/"
    "LibreOffice/Excel/PowerPoint documents) or the artifact_id of an artifact of this "
    "conversation. The tool reads the original file itself: NEVER paste or retype the content. "
    "Afterwards say in one sentence that the PDF is ready to download.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "attachment_id": {"type": "string", "description": "id of a file the user attached"},
        "artifact_id": {"type": "string", "description": "id of an artifact of this conversation"},
        "to": {"type": "string", "enum": ["pdf"], "description": "target format (pdf)"},
        "title": {"type": "string", "description": "optional title of the PDF"},
    },
}

IMAGE_MIMES = ("image/jpeg", "image/png", "image/webp", "image/gif")
# Mermaid and charts draw after load: give the page a moment before printing.
WAIT_MS = {"mermaid": 1500, "chart": 500, "markdown": 300}


def offered() -> bool:
    return engine.enabled()


def _image_page(name: str, mime: str, raw: bytes) -> bytes:
    data = base64.b64encode(raw).decode()
    return ("<!doctype html><html><head><meta charset='utf-8'><style>"
            "@page{margin:12mm}html,body{margin:0}img{display:block;max-width:100%;"
            "max-height:270mm;margin:0 auto;object-fit:contain}</style></head><body>"
            f"<img alt='{_html.escape(name)}' src='data:{mime};base64,{data}'></body></html>"
            ).encode()


def _rendered(type_: str, title: str, content: str, language: Optional[str] = None) -> bytes:
    """A text artifact type rendered by our own viewer (same look as the
    panel, light theme), as one page for Chromium."""
    doc, _nonce = render.document({"type": type_, "title": title},
                                  {"type": type_, "title": title, "content": content,
                                   "language": language}, theme="light",
                                  lang=user_texts.lang())
    return doc.encode()


async def _from_attachment(att: "attachments.Attachment") -> Tuple[bytes, str]:
    """(pdf bytes, how) of an attached file."""
    ext = att.name.rsplit(".", 1)[-1].lower() if "." in att.name else ""
    if att.size > engine.max_input_bytes():
        raise engine.ConvertError(f"«{att.name}» is too large to convert "
                                  f"({attachments.human_size(att.size)})")
    if att.mime == "application/pdf":
        return att.data, "already a PDF"
    if ext in engine.OFFICE_EXT or att.mime.startswith("application/vnd.") or \
            att.mime in ("application/msword", "application/rtf"):
        return await engine.office_to_pdf(att.name, att.data), "LibreOffice"
    if att.mime in IMAGE_MIMES:
        return await engine.html_to_pdf(_image_page(att.name, att.mime, att.data)), "Chromium"
    kind = artifact_tool.attachment_kind(att.name, att.mime)
    if kind is None:
        raise engine.ConvertError(f"«{att.name}» ({att.mime}) cannot be converted to PDF")
    type_, language = kind
    if type_ == "html":
        # the person's own page, as they wrote it (fonts and styles included)
        return await engine.html_to_pdf(att.data), "Chromium"
    text = attachments._decode_text(att.data)
    return (await engine.html_to_pdf(_rendered(type_, att.name, text, language),
                                     WAIT_MS.get(type_, 0)), "Chromium")


async def _from_artifact(art: Dict[str, Any]) -> Tuple[bytes, str, str]:
    v = store().version(art["id"]) or {}
    type_ = str(v.get("type") or art["type"])
    if spec.is_binary(type_):
        raise engine.ConvertError(f"{art['id']} is already a {type_.upper()}: nothing to convert")
    content = str(v.get("content") or "")
    pdf = await engine.html_to_pdf(
        content.encode() if type_ == "html" else
        _rendered(type_, str(v.get("title") or art["title"]), content, v.get("language")),
        WAIT_MS.get(type_, 0))
    return pdf, "Chromium", str(v.get("title") or art["title"])


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    if not cid or not owner:
        report(source="convert", err="no_conversation")
        return "Conversion is not available here (no conversation to put the file in)."
    if not engine.enabled():
        report(source="convert", err="not_configured")
        return "Conversion is not configured on this server: tell the user, do not retype the file."
    to = str(args.get("to") or "pdf").strip().lower()
    if to != "pdf":
        report(source="convert", err="format")
        return "Only to=pdf is supported."
    att_id = str(args.get("attachment_id") or "").strip()
    art_id = str(args.get("artifact_id") or "").strip()
    if not att_id and not art_id:
        held = attachments.current(ctx.session) if ctx.session is not None else []
        if len(held) == 1:
            att_id = held[0].id            # the only file attached: no doubt which one
        else:
            report(source="convert", err="no_source")
            return ("Pass attachment_id (a file the user attached) or artifact_id."
                    + (" Attached files: " + ", ".join(f"{a.id} «{a.name}»" for a in held)
                       if held else ""))
    try:
        if att_id:
            att = attachments.find(ctx.session, att_id)
            if att is None:
                held = attachments.current(ctx.session) if ctx.session is not None else []
                report(source="convert", err="no_attachment")
                if not held:
                    return ("NOT converted: no attached file is available any more (files are kept "
                            "10 minutes after upload). Ask the user to attach it again; do NOT "
                            "rewrite it from memory.")
                return (f"NOT converted: attachment '{att_id}' not found. Attached files: "
                        + ", ".join(f"{a.id} «{a.name}»" for a in held) + ".")
            pdf, how = await _from_attachment(att)
            source, default_title = att.name, att.name.rsplit(".", 1)[0] if "." in att.name \
                else att.name
        else:
            art = store().get(art_id)
            if art is None or art["conversation_id"] != cid:
                report(source="convert", err="no_artifact")
                return "NOT converted: artifact not found in this conversation (artifact action=list)."
            pdf, how, default_title = await _from_artifact(art)
            source = f"{art['id']} «{art['title']}»"
    except engine.ConvertError as e:
        report(source="convert", err="failed")
        return f"NOT converted: {e}."
    lim = spec.limits()
    if len(pdf) > lim["max_file_bytes"]:
        report(source="convert", err="too_large")
        return (f"NOT converted: the PDF is {attachments.human_size(len(pdf))}, over the limit "
                f"({attachments.human_size(lim['max_file_bytes'])}).")
    if store().count_conversation(cid) >= lim["max_per_conversation"]:
        report(source="convert", err="too_many")
        return "NOT converted: this conversation has too many artifacts."
    n = engine.page_count(pdf)
    pages = (user_texts.t("one_page") if n == 1 else user_texts.t("pages", n=n)) if n else ""
    if how == "already a PDF":
        summary = user_texts.t("file_summary", kind="PDF", name=source,
                               size=attachments.human_size(len(pdf)))
    else:
        summary = user_texts.t("converted_summary", size=attachments.human_size(len(pdf)),
                               pages=pages, source=source, engine=engine.ENGINE_NAME)
    title = spec.clean_title(args.get("title")) or spec.clean_title(default_title) or "PDF"
    out = await artifact_tool._store_new(ctx, cid, owner, "pdf", title, summary, None, data=pdf,
                                         note=f" — PDF{f', {n} pages' if n else ''} from {source}")
    if "ALREADY" not in out:
        report(source="convert", results=1)
    log.info("convert: %s -> pdf (%s, %d bytes)", "attachment" if att_id else "artifact", how,
             len(pdf))
    return out + " It has a Download button in the side panel."


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="convert", timeout_s=engine.timeout_s() + 15, ability="convert files to PDF", idempotency="natural"))
