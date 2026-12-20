# SPDX-License-Identifier: MPL-2.0
"""server_files: find and read a file in the server folders, without a project link.

`project_files` reads the server folders (`PROJECT_FOLDER_LOCAL_ROOTS`, the `local` provider of
project_local.py) only in a conversation linked to a project that names them. Asked «trova il piano X
sul server» in a plain chat, ERI had no file tool at all and handed the request to an infrastructure
agent whose host tools return ~3800 characters per call: six calls to read one plan, then the
consult's step budget ran out and the agent asked the person «shall I go on?».

This tool is the same data, the same people and the same rules, reachable from any of their chats:

- who: only the people in `PROJECT_FOLDER_LOCAL_USERS`, from a person's profile (no shared account,
  no secretary, no channel token, no non-owner channel role) — exactly `project_local.allowed`;
- where: only the roots of `PROJECT_FOLDER_LOCAL_ROOTS` (read-only mounts), every path resolved
  with realpath and kept inside its root; secrets, VCS and dependency folders are never listed nor
  read; obvious tokens are redacted; nothing here writes;
- what: `find` (by name: words in any order, or a glob), `grep` (by content), `list`, `read`.

`read` returns a large window (`SERVER_FILES_READ_CHARS`, default 24000 characters, ~6k tokens) in
ONE call, so a normal plan or README arrives whole. A longer file comes with a short outline (its
headings, each with its first line and the offset where it starts) and the offset to continue; the
model is told to go on by itself, never to ask the person.
"""
from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Dict, List, Tuple

from .. import attachments
from .. import project_local as local
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from ..untrusted import wrap_untrusted

TOOL_NAME = "server_files"
FIND_MAX = 40
LIST_MAX = 150
OUTLINE_MAX = 40          # headings in the outline of a long file
OUTLINE_LINE = 100        # characters of a heading's first line


def read_chars() -> int:
    try:
        n = int(os.getenv("SERVER_FILES_READ_CHARS", "") or 24000)
    except ValueError:
        n = 24000
    return max(2000, min(n, 60000))


def usable(user_id: str) -> bool:
    uid = (user_id or "").strip().lower()
    return bool(uid) and local.allowed(uid, uid)


def allowed(ctx: ToolContext) -> bool:
    """A person's profile of someone in PROJECT_FOLDER_LOCAL_USERS (like the project folders)."""
    p = ctx.principal
    if p is None or not p.user_id or p.user_id in ("family", "secretary"):
        return False
    if str(p.token_name or "").startswith("channel:"):
        return False
    if (ctx.channel or {}).get("role") not in (None, "", "owner", "partner"):
        return False
    return usable(p.user_id)


def _principal_ok(p: Any) -> bool:
    return (p is not None and bool(getattr(p, "user_id", "")) and p.user_id not in ("family", "secretary")
            and not str(getattr(p, "token_name", "") or "").startswith("channel:") and usable(p.user_id))


def _where() -> str:
    return ", ".join(f"/{n}" for n in sorted(local.roots())) or "(none)"


def outline(text: str) -> List[Tuple[int, int, str, str]]:
    """(line, offset, heading, first line under it) of the Markdown/RST-like headings of a text."""
    out: List[Tuple[int, int, str, str]] = []
    off = 0
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        s = line.strip()
        if re.match(r"^#{1,4}\s+\S", s):
            nxt = next((x.strip() for x in lines[i + 1:i + 8] if x.strip() and not x.lstrip().startswith("#")), "")
            out.append((i + 1, off, s[:120], nxt[:OUTLINE_LINE]))
        off += len(line)
    return out


def outline_text(text: str) -> str:
    rows = outline(text)
    if not rows:
        return ""
    shown = rows[:OUTLINE_MAX]
    body = "\n".join(f"- {h}  (line {ln}, offset {off})" + (f": {first}" if first else "")
                     for ln, off, h, first in shown)
    more = f"\n- … {len(rows) - OUTLINE_MAX} more headings" if len(rows) > OUTLINE_MAX else ""
    return body + more


async def _find(path: str, q: str) -> str:
    if len(q.strip()) < 2:
        return "find needs `query` (2+ characters): words of the file name, or a glob like *.md."
    hits, cut = await asyncio.to_thread(local.find_files, path, q, FIND_MAX)
    report(source=local.PROVIDER, results=len(hits))
    if not hits:
        return (f"No file or folder named like «{q}» below {path}. Try fewer words, a glob (*rust*plan*), "
                "or action=grep to search inside the files.")
    rows = [f"- {e.path}{'/' if e.is_dir else ''}" + ("" if e.is_dir else f" ({attachments.human_size(e.size)}, "
                                                        f"{e.modified[:10]})") for e in hits]
    return (f"Matches for «{q}» below {path}:\n" + "\n".join(rows)
            + ("\n[more matches not shown: narrow the folder or the name]" if cut else "")
            + "\nRead one with action=read and its path.")


async def _grep(path: str, q: str) -> str:
    if len(q.strip()) < 2:
        return "grep needs `query` (2+ characters)."
    hits, cut = await asyncio.to_thread(local.grep, [path], q)
    report(source=local.PROVIDER, results=len(hits))
    if not hits:
        return f"«{q}» not found in the text files below {path}."
    rows = [f"- {p}" + (f":{n}: {s}" if n else f" {s}") for p, n, s in hits]
    return (f"Lines with «{q}» below {path}:\n" + wrap_untrusted("server files (search)", "\n".join(rows))
            + ("\n[results truncated: narrow the folder or the query]" if cut else ""))


async def _list(path: str) -> str:
    kids = await asyncio.to_thread(local.children, path)
    report(source=local.PROVIDER, results=len(kids))
    if not kids:
        return f"{path} is empty."
    rows = [f"- {e.name}{'/' if e.is_dir else ''}" + ("" if e.is_dir else f" ({attachments.human_size(e.size)})")
            for e in kids[:LIST_MAX]]
    more = f"\n… and {len(kids) - LIST_MAX} more" if len(kids) > LIST_MAX else ""
    return f"{path} ({len(kids)} entries):\n" + "\n".join(rows) + more


def read_part(name: str, mime: str, text: str, offset: int, window: int) -> Tuple[str, str]:
    """(model text, step detail) of one read: up to `window` characters from `offset`, with the outline
    on the first part of a long file and the offset to continue. Pure."""
    total = len(text)
    offset = max(0, min(offset, total))
    part = text[offset:offset + window]
    end = offset + len(part)
    more = end < total
    long_file = total > window
    head = f"«{name}» ({mime or 'text'}; {total} characters"
    if long_file:
        k, n = offset // window + 1, -(-total // window)
        head += f"; part {k}/{n}, characters {offset}-{end}"
        detail = f"{k}/{n}"
    else:
        detail = ""
    head += ")"
    pieces = [head]
    if long_file and offset == 0:
        ol = outline_text(text)
        pieces.append("Outline of the whole file (headings, where they start):\n" + ol if ol
                      else f"Long file without headings: {text.count(chr(10)) + 1} lines.")
    pieces.append("Content:\n" + (wrap_untrusted(f"server file: {name}", part) or "(empty)"))
    if more:
        pieces.append(f"[More to read: call server_files action=read with the same path and offset={end}. "
                      "Keep reading by yourself until you have what the request needs (or jump to a heading's "
                      "offset); do NOT ask the user whether to continue.]")
    return "\n".join(pieces), detail


async def _read(path: str, offset: int) -> str:
    try:
        e, text = await asyncio.to_thread(local.text_of, path)
    except ApiError:
        return f"{path} is too large to read."
    if text is None:
        return (f"«{e.name}» ({attachments.human_size(e.size)}): binary, too large or an unsupported format; "
                "only text, PDF and DOCX are read.")
    out, detail = read_part(e.name, e.mime, text, offset, read_chars())
    report(source=local.PROVIDER, results=1, detail=detail or None)
    return out


async def _server_files(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not allowed(ctx):
        return "Server folders are not available from this profile."
    action = str(args.get("action") or "").strip().lower()
    raw = str(args.get("path") or "").strip()
    q = str(args.get("query") or "").strip()
    if not action:
        action = "find" if q else "list"
    path = local.logical_path(raw) if raw else "/"
    try:
        offset = max(0, int(args.get("offset") or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        if action == "find":
            return await _find(path, q)
        if action == "grep":
            return await _grep(path, q)
        if action == "list":
            return await _list(path)
        if action == "read":
            if path == "/":
                return "read needs the file's path (find it first with action=find)."
            return await _read(path, offset)
        return "Unknown action: use find, grep, list or read."
    except local.LocalError:
        report(source=local.PROVIDER, err="server_files.not_found")
        return (f"{raw or path} not found, hidden (secrets, .git, dependencies) or outside the server folders "
                f"({_where()}). Use action=find with words of its name.")


TOOL = register(ServerTool(
    TOOL_NAME,
    "Find and read files in the server folders the owner shared with ERI (read-only; secrets are never "
    "shown). action=find: files/folders whose NAME has all the words of `query` (any order) or matches a "
    "glob like *.md; action=grep: lines containing `query`; action=list: a folder; action=read: a text, "
    "Markdown, PDF or DOCX file, a large part per call (`offset` continues; long files come with an "
    "outline). `path`: a folder or file, as `/<root>/...` or the host path the user gave; empty = everywhere. "
    "Find first, then read: never ask the user to confirm continuing a read.",
    {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["find", "grep", "list", "read"]},
        "path": {"type": "string"},
        "query": {"type": "string"},
        "offset": {"type": "integer"}}, "required": ["action"]},
    _server_files, timeout_s=30, source=local.PROVIDER, allow=_principal_ok,
    max_chars=read_chars() + 6000,     # the window, the outline and the wrapper: the central cap (6000) would cut it again
    ability="find and read files in the server folders",
    hint="A file «on the server», a plan, notes or a path the user names: server_files (find, then read) before "
         "asking an agent; read the whole file yourself, part after part, without asking to continue.",
    idempotency="natural"))
