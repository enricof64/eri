# SPDX-License-Identifier: MPL-2.0
"""Nextcloud file tools for ERI (SPEC §859): the person's OWN account, through the WebDAV code that already exists.

Reads are free: `nextcloud_list`, `nextcloud_read`. Every write goes through the same two-step draft as
`nextcloud_upload` (`tools/files.py`): the first call changes nothing and returns a summary, the change is made only
by a call with `confirm_id` in a LATER turn whose user text is a yes. The model cannot confirm by itself.

- `nextcloud_mkdir`, `nextcloud_write_text` (never overwrites unless the person says so: the draft then says
  «replaces»), `nextcloud_move` (move or rename; never replaces a file), `nextcloud_delete` (Nextcloud's own trash
  bin keeps it, so it can be restored from the Files app).
- Sharing links are NOT offered: nothing in ERI creates one today and a link leaves the person's account.
- The `nobrain` system tag (set on a file or a folder in Nextcloud) keeps its content out of ERI: `nextcloud_read`
  refuses a file that carries it or sits under a folder that does, like the ingest does.
- File names and text are somebody's data: the tools return them inside an untrusted block.

Who: the profiles of a PERSON (`files.allowed`), always on the caller's own Nextcloud account (or the fallback
folder an operator gave them), never one named by an argument.
"""
from __future__ import annotations

import logging
import unicodedata
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET

from .. import attachments, docstores, idempotency
from ..docstores import StoreError
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, clip, register, report
from . import files as ftools

log = logging.getLogger("brain-assist.nextcloud")

LIST_MAX = 100
READ_CHARS = 4000
NOBRAIN_LEVELS = 10
NOBRAIN_TAG = "nobrain"
_NC = "http://nextcloud.org/ns"
_TAGS_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns">'
                  b'<d:prop><nc:system-tags/></d:prop></d:propfind>')


# ── shared helpers ──────────────────────────────────────────────────────────

def norm_path(raw: Any) -> str:
    """`/A/B` (the root is `/`) from what the model gave; refuses `..`, control characters, long names."""
    segs = docstores._segments(unicodedata.normalize("NFC", str(raw or "")))
    return "/" + "/".join(segs)


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] or "/"


def _leaf(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def _check(ctx: ToolContext, write: bool) -> Optional[str]:
    if not ftools.allowed(ctx):
        return "Nextcloud files are not available from this profile."
    if write and (ctx.session is None or not getattr(ctx.session, "id", "")):
        return "Not available here: changing files needs a conversation with the user."
    return None


async def _conf(ctx: ToolContext) -> Tuple[Optional[docstores.NextcloudConf], str]:
    conf = await docstores.nextcloud_conf(ctx.principal.user_id)
    if conf is None:
        report(source="nextcloud", err="nextcloud.not_configured")
        return None, ftools.NC_NOT_LINKED
    return conf, ""


def _label(s: str, n: int = 120) -> str:
    """A name the model will pass back in a path: shown exactly as stored (see `attachment_gate.name_label`)."""
    from ..attachment_gate import name_label
    return name_label(s, n)


async def tagged_nobrain(conf: docstores.NextcloudConf, path: str) -> bool:
    """True when `path` or one of its folders carries the `nobrain` system tag."""
    cur = norm_path(path)
    for _ in range(NOBRAIN_LEVELS):
        if cur == "/":
            return False
        r = await docstores._dav(conf, "PROPFIND", conf.dav(cur), headers={"Depth": "0"}, content=_TAGS_PROPFIND)
        if r.status_code == 207:
            try:
                root = ET.fromstring(r.content)
            except ET.ParseError:
                raise StoreError("Nextcloud: unreadable WebDAV answer.")
            if any((t.text or "").strip().lower() == NOBRAIN_TAG for t in root.iter(f"{{{_NC}}}system-tag")):
                return True
        elif r.status_code != 404:
            raise StoreError(f"Nextcloud: tag check failed (HTTP {r.status_code}).")
        cur = _parent(cur)
    return False


async def _entry(conf: docstores.NextcloudConf, path: str):
    from .. import project_folders
    return await project_folders.stat(conf, path)


def _size(n: int) -> str:
    return attachments.human_size(n)


# ── nextcloud_list ──────────────────────────────────────────────────────────

async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx, False)
    if err:
        return err
    conf, why = await _conf(ctx)
    if conf is None:
        return why
    from .. import project_folders
    try:
        path = norm_path(args.get("path") or args.get("folder"))
        try:
            limit = max(1, min(int(args.get("limit") or 50), LIST_MAX))
        except (TypeError, ValueError):
            limit = 50
        kids = await project_folders.children(conf, path)
        if kids is None:
            m = await docstores.resolve_folder(conf, path)      # «lavoro» → «Lavoro»; else suggestions
            if not m.missing and m.path:
                path = "/" + m.path
                kids = await project_folders.children(conf, path)
            if kids is None:
                near = f" Similar folders: {', '.join(m.suggestions)}." if m.suggestions else ""
                return f"Folder {conf.display(path)} does not exist.{near}"
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Nextcloud: {e}"
    report(source="nextcloud", results=len(kids))
    rows = []
    for e in kids[:limit]:
        if e.is_dir:
            rows.append(f"[folder] {_label(e.name)}/")
        else:
            rows.append(f"{_label(e.name)} ({_size(e.size)}, {(e.modified or '?')[5:16]})")
    more = f"\n… and {len(kids) - limit} more (raise limit, up to {LIST_MAX})." if len(kids) > limit else ""
    head = f"{conf.display(path)}: {len(kids)} items" + ("" if rows else " (empty folder)")
    return clip(head + ("\n" + wrap_untrusted("nextcloud listing", "\n".join(rows)) if rows else "") + more, 4000)


async def _existing_file(conf: docstores.NextcloudConf, path: str) -> str:
    """`path` as it exists on the server when the model's spelling differs only in case, accents (NFD vs NFC),
    or the apostrophe style; else `path` unchanged (the read then says «not found»)."""
    from .. import project_folders
    if await project_folders.stat(conf, path) is not None:
        return path
    m = await docstores.resolve_folder(conf, _parent(path))
    if m.missing:
        return path
    parent = "/" + m.path if m.path else "/"
    kids = await project_folders.children(conf, parent) or []
    want = docstores._fold(_leaf(path))
    hit = next((k for k in kids if docstores._fold(k.name) == want), None)
    return hit.path if hit is not None else path


# ── nextcloud_read ──────────────────────────────────────────────────────────

async def _read(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx, False)
    if err:
        return err
    conf, why = await _conf(ctx)
    if conf is None:
        return why
    from .. import project_folders
    try:
        path = norm_path(args.get("path"))
        if path == "/":
            return "Give the file's path (use nextcloud_list to find it)."
        try:
            offset = max(0, int(args.get("offset") or 0))
        except (TypeError, ValueError):
            offset = 0
        path = await _existing_file(conf, path)
        if await tagged_nobrain(conf, path):
            return ("Not read: this file or its folder carries the «nobrain» tag in Nextcloud, which keeps it "
                    "out of ERI. Tell the user; do not try to get around it.")
        ft = await project_folders.file_text(conf, ctx.principal.user_id, path, offset + READ_CHARS + 1)
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Nextcloud: {e}"
    e, text = ft.entry, ft.text
    meta = (f"«{_label(e.name)}» in {conf.display(_parent(path))} — {ft.mime or e.mime or 'unknown type'}, "
            f"{_size(ft.size or e.size)}, modified {e.modified or '?'}")
    report(source="nextcloud", results=1)
    if not text:
        return meta + ". No readable text (image, scan not indexed yet, file too big or unsupported format)."
    part = text[offset:offset + READ_CHARS]
    more = len(text) > offset + READ_CHARS
    tail = f"\n[more: call again with offset={offset + READ_CHARS}]" if more else ""
    return meta + ":\n" + (wrap_untrusted(f"nextcloud file {_label(e.name, 60)}", part) or "(empty)") + tail


# ── the writes: draft, then the person's yes ────────────────────────────────

async def _write_tool(ctx: ToolContext, args: Dict[str, Any], tool: str, plan, do) -> str:
    """`plan(conf, args) -> (params, summary)` or a refusal string; `do(conf, params) -> text`."""
    err = _check(ctx, True)
    if err:
        return err
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        d, why = ftools._take_draft(ctx, tool, cid)
        if d is None:
            return why
    conf, why = await _conf(ctx)
    if conf is None:
        return why
    try:
        if cid:
            out = await do(conf, d.params)
            report(source="nextcloud", results=1)
            return out
        res = await plan(conf, args)
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Nextcloud: {e}"
    if isinstance(res, str):
        return res
    params, summary = res
    return ftools._new_draft(ctx, tool, [], params, summary)


async def _folder_exists(conf, path: str) -> bool:
    e = await _entry(conf, path)
    return e is not None and e.is_dir


# nextcloud_mkdir

async def _plan_mkdir(conf, args):
    path = norm_path(args.get("path"))
    if path == "/":
        return "Give the folder's path."
    if await _folder_exists(conf, path):
        return f"{conf.display(path)} already exists: nothing to do."
    return {"path": path}, f"Create the Nextcloud folder {conf.display(path)}?"


async def _do_mkdir(conf, params):
    segs = [s for s in params["path"].split("/") if s]
    m = await docstores.resolve_folder(conf, "/".join(segs))
    if not m.missing:
        return f"{conf.display(params['path'])} already exists."
    await docstores.make_folders(conf, m.path, m.missing)
    return f"Created folder {conf.display(m.path)}."


async def _mkdir(ctx, args):
    return await _write_tool(ctx, args, "nextcloud_mkdir", _plan_mkdir, _do_mkdir)


# nextcloud_write_text

MAX_TEXT = 200_000
TEXT_EXT = ("txt", "md", "markdown", "csv", "json", "yaml", "yml", "html", "xml", "log", "ini", "toml")


async def _plan_write(conf, args):
    path = norm_path(args.get("path"))
    text = args.get("content")
    if path == "/" or not isinstance(text, str):
        return "Give the file's path and content."
    name = attachments.safe_filename(_leaf(path))
    if "." not in name:
        name += ".md"
    elif name.rsplit(".", 1)[-1].lower() not in TEXT_EXT:
        return f"Only text files can be written here ({', '.join(TEXT_EXT)}). Use nextcloud_upload for other files."
    if len(text.encode("utf-8")) > MAX_TEXT:
        return f"Content too long (at most {MAX_TEXT // 1000} KB)."
    folder = _parent(path)
    path = (folder.rstrip("/") + "/" + name)
    if not await _folder_exists(conf, folder) and folder != "/":
        return (f"The folder {conf.display(folder)} does not exist: create it first with nextcloud_mkdir, "
                "or choose another.")
    old = await _entry(conf, path)
    if old is not None and old.is_dir:
        return f"{conf.display(path)} is a folder."
    overwrite = bool(args.get("overwrite"))
    if old is not None and not overwrite:
        return (f"{conf.display(path)} already exists ({_size(old.size)}). Not overwritten: pick another name, or "
                "ask the user whether to replace it and call again with overwrite=true.")
    verb = f"REPLACE the existing file {conf.display(path)} (Nextcloud keeps the old version)" if old else \
        f"Create {conf.display(path)}"
    return ({"path": path, "content": text, "replace": old is not None},
            f"{verb} with {len(text)} characters of text?")


async def _do_write(conf, params):
    path, folder = params["path"], _parent(params["path"])
    name = _leaf(path)
    data = params["content"].encode("utf-8")
    mime = "text/markdown" if name.lower().endswith((".md", ".markdown")) else "text/plain"
    if params.get("replace"):
        await docstores.put_replace(conf, folder, name, data, mime)
        done = name
    else:
        done = await docstores.put_new(conf, folder, name, data, mime)       # never over a file that appeared meanwhile
    return f"Saved «{done}» in {conf.display(folder)} ({_size(len(data))})" + (" — replaced the old one." if params.get("replace") else ".")


async def _write(ctx, args):
    return await _write_tool(ctx, args, "nextcloud_write_text", _plan_write, _do_write)


# nextcloud_move

async def _plan_move(conf, args):
    src, dst = norm_path(args.get("path")), norm_path(args.get("to"))
    if src == "/" or dst == "/":
        return "Give both the file or folder path and its new path (`to`)."
    e = await _entry(conf, src)
    if e is None:
        return f"{conf.display(src)} does not exist."
    if await _folder_exists(conf, dst) and not e.is_dir:      # «move it into that folder»: keep the name
        dst = dst.rstrip("/") + "/" + _leaf(src)
    if dst == src:
        return "Source and destination are the same."
    if e.is_dir and (dst + "/").startswith(src + "/"):
        return "A folder cannot be moved into itself."
    if await _entry(conf, dst) is not None:
        return f"{conf.display(dst)} already exists: nothing is replaced. Choose another name."
    if not await _folder_exists(conf, _parent(dst)):
        return f"The destination folder {conf.display(_parent(dst))} does not exist (create it with nextcloud_mkdir)."
    what = "folder" if e.is_dir else "file"
    return {"path": src, "to": dst}, f"Move the {what} {conf.display(src)} to {conf.display(dst)}?"


async def _do_move(conf, params):
    src, dst = params["path"], params["to"]
    r = await docstores._dav(conf, "MOVE", conf.dav(src), headers={"Destination": conf.dav(dst), "Overwrite": "F"})
    if r.status_code in (201, 204):
        return f"Moved to {conf.display(dst)}."
    if r.status_code == 412:
        return f"Not moved: {conf.display(dst)} appeared in the meantime (nothing replaced)."
    raise StoreError(f"move failed (HTTP {r.status_code}).")


async def _move(ctx, args):
    return await _write_tool(ctx, args, "nextcloud_move", _plan_move, _do_move)


# nextcloud_delete

async def _plan_delete(conf, args):
    path = norm_path(args.get("path"))
    if path == "/":
        return "Give the path of what to delete."
    e = await _entry(conf, path)
    if e is None:
        return f"{conf.display(path)} does not exist."
    n = ""
    if e.is_dir:
        from .. import project_folders
        kids = await project_folders.children(conf, path) or []
        n = f" with {len(kids)} items inside" if kids else " (empty)"
    what = "folder" if e.is_dir else "file"
    return {"path": path}, (f"Delete the {what} {conf.display(path)}{n}? It goes to the Nextcloud trash bin, from "
                            "which the user can restore it.")


async def _do_delete(conf, params):
    r = await docstores._dav(conf, "DELETE", conf.dav(params["path"]))
    if r.status_code in (200, 204):
        return f"Deleted {conf.display(params['path'])} (it is in the Nextcloud trash bin)."
    if r.status_code == 404:
        return "Already gone."
    raise StoreError(f"delete failed (HTTP {r.status_code}).")


async def _delete(ctx, args):
    return await _write_tool(ctx, args, "nextcloud_delete", _plan_delete, _do_delete)


# ── registry ────────────────────────────────────────────────────────────────

_PATH = {"type": "string", "description": "path in the user's Nextcloud, e.g. «Documenti/Casa» or «/Lavoro/nota.md»"}
_CID = {"type": "string", "description": "only after the user's yes to the summary of the first call"}
_TWO_STEP = ("Changes nothing on the first call: it returns a summary to read to the user; only if their NEXT "
             "message is a yes, call again with confirm_id.")
_W = dict(source="nextcloud", idempotency="key", idem_when=idempotency.unconfirmed)

TOOLS = [
    ServerTool("nextcloud_list",
               "List a folder of the user's Nextcloud (read-only): names, sizes, dates. path empty = the top. "
               "limit up to 100.",
               {"type": "object", "properties": {"path": _PATH, "limit": {"type": "integer"}}},
               _list, timeout_s=30, source="nextcloud", idempotency="natural",
               ability="browse and read the user's Nextcloud files"),
    ServerTool("nextcloud_read",
               "Read a file of the user's Nextcloud as text (read-only; text files, PDFs with text, DOCX, or the "
               "text ERI already indexed from a scan). Long files: call again with offset. Refuses files tagged "
               "«nobrain». To list folders use nextcloud_list.",
               {"type": "object", "properties": {"path": _PATH, "offset": {"type": "integer"}},
                "required": ["path"]},
               _read, timeout_s=60, source="nextcloud", idempotency="natural"),
    ServerTool("nextcloud_mkdir", "Create a folder in the user's Nextcloud. " + _TWO_STEP,
               {"type": "object", "properties": {"path": _PATH, "confirm_id": _CID}},
               _mkdir, timeout_s=60, idem_fields=("path",), ability="create, write, move and delete Nextcloud files",
               **_W),
    ServerTool("nextcloud_write_text",
               "Create a text or markdown file in an EXISTING folder of the user's Nextcloud. Never replaces a file: "
               "if the name exists it says so; pass overwrite=true only when the user asked to replace it. "
               + _TWO_STEP,
               {"type": "object", "properties": {
                   "path": _PATH, "content": {"type": "string"}, "overwrite": {"type": "boolean"},
                   "confirm_id": _CID}},
               _write, timeout_s=90, idem_fields=("path", "overwrite"), **_W),
    ServerTool("nextcloud_move",
               "Move or rename a file or folder in the user's Nextcloud (path → to). Never replaces anything. "
               + _TWO_STEP,
               {"type": "object", "properties": {
                   "path": _PATH, "to": {"type": "string", "description": "new path or, for a file, an existing folder"},
                   "confirm_id": _CID}},
               _move, timeout_s=60, idem_fields=("path", "to"), **_W),
    ServerTool("nextcloud_delete",
               "Delete a file or folder of the user's Nextcloud (goes to the Nextcloud trash bin). Only when the "
               "user asks. " + _TWO_STEP,
               {"type": "object", "properties": {"path": _PATH, "confirm_id": _CID}},
               _delete, timeout_s=60, idem_fields=("path",), **_W),
]
NEXTCLOUD_TOOL_NAMES = [t.name for t in TOOLS]
WRITE_TOOL_NAMES = [n for n in NEXTCLOUD_TOOL_NAMES if n not in ("nextcloud_list", "nextcloud_read")]

for _t in TOOLS:
    register(_t)
