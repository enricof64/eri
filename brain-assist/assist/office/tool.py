# SPDX-License-Identifier: MPL-2.0
"""The `create_office_file` server tool (SPEC §435).

The model passes the CONTENT once, as a compact spec; the file is built here,
in memory, and stored as a binary artifact of the conversation (a download
card in the web chat and the apps, `GET /v1/artifacts/{id}/download`). The
bytes never go back into the model's context: it gets one line.

`convert_file` cannot do this: its converter (Gotenberg/LibreOffice) only
produces PDF. Native builders (python-docx, openpyxl, python-pptx, MIT) give
real tables, formulas and slides.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from .. import attachments, user_texts
from ..speaker import speaker_name
from ..artifacts import spec
from ..artifacts import tool as artifact_tool
from ..artifacts.store import store
from ..tool_core import ServerTool, ToolContext, register, report
from . import build

log = logging.getLogger("brain-assist.office")

NAME = "create_office_file"
BUILD_TIMEOUT_S = 30.0

DESCRIPTION = (
    "Create a Word (.docx), Excel (.xlsx) or PowerPoint (.pptx) file for the user and put it in "
    "the chat as a download. Pass the content ONCE; the file is built on the server and you only "
    "get a one-line result: do not repeat the content afterwards, say in one sentence what the "
    "file contains. format=docx: `markdown` with the whole document (# headings, paragraphs, "
    "- and 1. lists, **bold**, *italic*, | tables |, --- = page break). format=xlsx: `sheets` = "
    "[{name, rows: [[cell, ...], ...]}], row 1 is the header; a cell is text, a number, true/false "
    "or a formula string starting with '=' over the workbook's own cells (e.g. '=SUM(B2:B9)'); "
    "pass numbers as numbers, not as text. format=pptx: `slides` = [{title, bullets: [..], "
    "table: [[..]], notes}], or {title, subtitle} for a title slide; about 3-6 short bullets per "
    "slide. To get a PDF of an existing file use convert_file instead.")

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "format": {"type": "string", "enum": list(build.FORMATS), "description": "file type"},
        "title": {"type": "string", "description": "title of the file (also its file name)"},
        "markdown": {"type": "string", "description": "docx only: the document body in Markdown"},
        "sheets": {"type": "array", "description": "xlsx only: the sheets",
                   "items": {"type": "object", "properties": {
                       "name": {"type": "string"},
                       "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                       "header": {"type": "boolean", "description": "row 1 is a header (default true)"},
                   }, "required": ["rows"]}},
        "slides": {"type": "array", "description": "pptx only: the slides",
                   "items": {"type": "object", "properties": {
                       "title": {"type": "string"}, "subtitle": {"type": "string"},
                       "bullets": {"type": "array", "items": {"type": "string"}},
                       "table": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                       "notes": {"type": "string", "description": "speaker notes"}}}},
    },
    "required": ["format", "title"],
}


def _fail(err: str, msg: str) -> str:
    report(source="office", err=err)
    return f"NOT created: {msg}"


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    if not cid or not owner:
        return _fail("no_conversation", "there is no conversation to put the file in; tell the "
                                        "user this works from the chat only.")
    fmt = str(args.get("format") or "").strip().lower().lstrip(".")
    if fmt not in build.FORMATS:
        return _fail("format", f"format '{args.get('format')}' is not supported: use one of "
                               f"{', '.join(build.FORMATS)} (for PDF use convert_file).")
    title = spec.clean_title(args.get("title"))
    if not title:
        return _fail("title", "`title` is missing: pass a short title, it becomes the file name.")
    lim = spec.limits()
    if store().count_conversation(cid) >= lim["max_per_conversation"]:
        return _fail("too_many", "this conversation has too many artifacts; ask the user to start "
                                 "a new chat.")
    try:
        data = await asyncio.wait_for(asyncio.to_thread(build.build, fmt, title, args),
                                      timeout=BUILD_TIMEOUT_S)
    except build.OfficeInvalid as e:
        return _fail("invalid", f"{e}")
    except asyncio.TimeoutError:
        return _fail("timeout", f"building the file took over {int(BUILD_TIMEOUT_S)} s (content too "
                                "large?): send a smaller file or split it.")
    except Exception:  # noqa: BLE001
        log.warning("office: build failed", exc_info=True)
        return _fail("failed", "the file could not be built (unexpected error on the server): "
                               "try again once with simpler content, then tell the user.")
    if len(data) > lim["max_file_bytes"]:
        return _fail("too_large", f"the file is {attachments.human_size(len(data))}, over the limit "
                                  f"({attachments.human_size(lim['max_file_bytes'])}): send less content.")
    n = build.count(fmt, data)
    detail = ""
    if n is not None:
        key = "sheet" if fmt == "xlsx" else "slide"
        detail = ", " + (user_texts.t(f"one_{key}") if n == 1 else user_texts.t(f"n_{key}s", n=n))
    summary = user_texts.t("office_summary", kind=fmt.upper(), size=attachments.human_size(len(data)),
                           detail=detail, who=speaker_name(owner))
    out = await artifact_tool._store_new(ctx, cid, owner, fmt, title, summary, None, data=data,
                                         note=f" — {fmt.upper()} file{detail}")
    if "ALREADY" not in out:
        report(source="office", results=1)
    log.info("office: %s created (%d bytes)", fmt, len(data))
    return out + " It has a Download button in the side panel."


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="office", timeout_s=BUILD_TIMEOUT_S + 15,
                           ability="create Word, Excel and PowerPoint files to download",
                           idempotency="natural"))
