# SPDX-License-Identifier: AGPL-3.0-only
"""Google Drive tools for ERI, READ ONLY (SPEC §862): `drive_search` and `drive_read`.

The person's OWN Drive only: the account comes from the caller's identity (`drive_api.accounts_of`), never from an
argument that names somebody else, and only in a private conversation of a person profile. Names and text of files are
somebody's data and come back inside an untrusted block. Nothing here changes anything in Drive: there is no write door
in `drive_api` to call.

`drive_read` returns the text of Google Docs, Slides and Sheets (the first sheet, as CSV) and of plain-text files;
for anything else (PDF, images, Office files) it returns the metadata and the link, because those files are indexed
by the ingest for questions, not downloaded into a chat.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .. import drive_api, mailboxes
from ..untrusted import wrap_untrusted
from . import ServerTool, ToolContext, clip, register, report
from . import files as ftools

log = logging.getLogger("brain-assist.drive")

SEARCH_DEFAULT, SEARCH_MAX = 15, 40
READ_CHARS = 3500
NO_DRIVE = ("Google Drive is not connected for this user. They add it in Settings > Connections > Google "
            "(«Allow ERI to read this Drive»).")


def _check(ctx: ToolContext) -> Optional[str]:
    if not ftools.allowed(ctx) or not mailboxes.private_context(ctx):
        return "Google Drive is not available from this profile."
    return None


async def _account(ctx: ToolContext, args: Dict[str, Any]):
    """The caller's account: the one asked for (by id or address) among THEIR OWN, else the only/first one."""
    accs = [a for a in await drive_api.accounts_of(ctx.principal.user_id) if not a.get("needs_reauth")]
    if not accs:
        again = await drive_api.accounts_of(ctx.principal.user_id)
        return None, ("Google no longer accepts the connection: the user reconnects it in Settings > Connections > Google."
                      if again else NO_DRIVE)
    want = str(args.get("account") or "").strip().lower()
    if want:
        hit = [a for a in accs if want in (str(a["id"]).lower(), str(a.get("email") or "").lower())]
        if not hit:
            return None, "That Google account is not connected for Drive (available: " + ", ".join(
                str(a.get("email") or a["id"]) for a in accs) + ")."
        return hit[0], ""
    return accs[0], ""


def _kind(f: Dict[str, Any]) -> str:
    return drive_api.KIND.get(str(f.get("mimeType") or ""), str(f.get("mimeType") or "file").split("/")[-1][:24])


def _size(f: Dict[str, Any]) -> str:
    try:
        n = int(f.get("size") or 0)
    except (TypeError, ValueError):
        return ""
    return "" if n <= 0 else (f"{n / 1_048_576:.1f} MB" if n >= 1_048_576 else f"{max(1, n // 1024)} KB")


def _line(f: Dict[str, Any]) -> str:
    owner = ((f.get("owners") or [{}])[0] or {}).get("displayName") or ""
    bits = [_kind(f), (f.get("modifiedTime") or "")[:10], owner[:40], _size(f)]
    from ..attachment_gate import _label
    return f"{f['id']} | {_label(str(f.get('name') or ''), 90)} | " + " · ".join(b for b in bits if b)


def _err(e: drive_api.DriveError) -> str:
    report(source="google_drive", err=e.code)
    return f"Google Drive: {e}"


# ── drive_search ────────────────────────────────────────────────────────────

async def _search(ctx: ToolContext, args: Dict[str, Any]) -> str:
    bad = _check(ctx)
    if bad:
        return bad
    acc, why = await _account(ctx, args)
    if acc is None:
        return why
    try:
        limit = max(1, min(int(args.get("limit") or SEARCH_DEFAULT), SEARCH_MAX))
    except (TypeError, ValueError):
        limit = SEARCH_DEFAULT
    kind = str(args.get("kind") or "").strip().lower()
    q = drive_api.search_query(str(args.get("query") or ""), kind=kind)
    try:
        rows = await drive_api.DriveReadClient(ctx.principal.user_id, str(acc["id"])).list(q, limit)
    except drive_api.DriveError as e:
        return _err(e)
    report(source="google_drive", results=len(rows))
    if not rows:
        return "No Drive file matches."
    body = "id | name | type · modified · owner · size\n" + "\n".join(_line(f) for f in rows)
    return wrap_untrusted("google drive files", clip(body, 3800)) + "\nRead one with drive_read(file_id)."


# ── drive_read ──────────────────────────────────────────────────────────────

async def _read(ctx: ToolContext, args: Dict[str, Any]) -> str:
    bad = _check(ctx)
    if bad:
        return bad
    fid = str(args.get("file_id") or args.get("id") or "").strip()
    if not drive_api.ID_RX.match(fid):
        return "Give the file's id (drive_search lists it)."
    acc, why = await _account(ctx, args)
    if acc is None:
        return why
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    cl = drive_api.DriveReadClient(ctx.principal.user_id, str(acc["id"]))
    try:
        meta = await cl.meta(fid)
        mime = str(meta.get("mimeType") or "")
        head = _line(meta) + (f"\nLink: {meta['webViewLink']}" if meta.get("webViewLink") else "")
        text: Optional[str] = None
        if mime == drive_api.FOLDER:
            return wrap_untrusted("google drive file", head) + "\nThis is a folder: list it with drive_search(kind=\"folder\") or open the link."
        if mime in drive_api.EXPORT:
            text = await cl.export_text(fid, drive_api.EXPORT[mime])
        elif mime.startswith("text/") or mime in ("application/json", "application/xml"):
            text = await cl.media_text(fid)
    except drive_api.DriveError as e:
        return _err(e)
    report(source="google_drive", results=1)
    if text is None:
        return (wrap_untrusted("google drive file", head)
                + "\nNot a text file: only its details are shown. Its text, if it has any, is searched through the "
                  "documents ERI indexed from the linked folders (ask_brain / search).")
    total = len(text)
    chunk = text[offset:offset + READ_CHARS]
    more = (f"\n[{total - offset - len(chunk)} more characters: call again with offset={offset + len(chunk)}]"
            if offset + len(chunk) < total else "")
    if offset and not chunk:
        return "Nothing after that offset."
    return wrap_untrusted("google drive file", head + "\n\n" + chunk) + more


_ACCOUNT = {"type": "string", "description": "only when the user has several Google accounts: the address"}

TOOLS = [
    ServerTool("drive_search",
               "Search the user's own Google Drive (read-only) by name or content. query = words; kind = doc, sheet, "
               "slides, pdf or folder (optional); limit up to 40. Returns id, name, type, date, owner. Then drive_read.",
               {"type": "object", "properties": {"query": {"type": "string"}, "kind": {"type": "string"},
                                                  "limit": {"type": "integer"}, "account": _ACCOUNT}},
               _search, timeout_s=60, source="google_drive", idempotency="natural", allow=drive_api.offered_to,
               ability="search and read the user's Google Drive files"),
    ServerTool("drive_read",
               "Read a file of the user's own Google Drive (read-only): the text of a Doc, Slides, a Sheet (first sheet, "
               "CSV) or a text file; for PDFs, images and Office files only the details and the link. Long files: call "
               "again with offset. file_id comes from drive_search.",
               {"type": "object", "properties": {"file_id": {"type": "string"}, "offset": {"type": "integer"},
                                                  "account": _ACCOUNT}, "required": ["file_id"]},
               _read, timeout_s=90, source="google_drive", idempotency="natural", allow=drive_api.offered_to),
]
DRIVE_TOOL_NAMES = [t.name for t in TOOLS]


def register_all() -> None:
    for t in TOOLS:
        register(t)


register_all()
