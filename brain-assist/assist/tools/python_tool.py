# SPDX-License-Identifier: MPL-2.0
"""`python`: ERI computes instead of guessing (SPEC §158).

A local model is bad at mental arithmetic and at cross-checking a table: a
mortgage's remaining capital asked for permission instead of being computed, a
payslip's gross «explained» by absences while its own numbers added up
exactly. The model writes a few lines of Python; code-runner runs them in
ERI Code's sandbox image with NO network, small limits and the scientific
stack of the shared toolchains (`POST /python/run`, code-runner `pyexec`).

- Inputs: `files` names attachments of the turn (by id or file name) or
  artifacts of THIS conversation (an extraction's CSV, SPEC §120), loaded
  read-only into `inputs/` in the sandbox. Small data can go inline in the code.
- Outputs: stdout (capped) for the model; the files the code writes come
  back and, in a recorded conversation, become artifacts (CSV/text as code,
  Markdown, SVG, PNG/JPEG charts as an image page), shown in the chat. A file
  written again later in the same conversation adds a version to its artifact.
- Scratch: a conversation's files are kept by the runner and are back in the
  working directory at its next run (`scope` = owner + conversation).
- No approval: nothing leaves the sandbox but the text and the files above.

Offered when ERI Code's runner is configured (`CODE_RUNNER_URL` + token) and
`PYTHON_TOOL` is not off; every profile with an open tool list gets it (it
reads nothing by itself), every agent may use it (`agents.service.ALWAYS`).
"""
from __future__ import annotations

import base64
import html
import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.python_tool")

NAME = "python"
MAX_INPUTS = 10
MAX_ARTIFACTS = 5            # artifacts made by one run
STDOUT_CHARS = 6000          # what the model reads back (the runner caps at 20k)
TITLE_PREFIX = "python: "

_CODE_LANG = {"csv": "csv", "tsv": "text", "txt": "text", "json": "json", "py": "python",
              "sql": "sql", "yaml": "yaml", "yml": "yaml", "xml": "xml", "log": "text"}
_IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
               "webp": "image/webp"}


def available() -> bool:
    if os.getenv("PYTHON_TOOL", "1").strip().lower() in ("0", "false", "no", "off"):
        return False
    from ..code import service as csvc
    c = csvc.cfg()
    return bool(c["url"] and c["token"])


def default_timeout() -> int:
    try:
        return max(1, min(120, int(os.getenv("PYTHON_TOOL_TIMEOUT_S", "30"))))
    except ValueError:
        return 30


# ── inputs ──────────────────────────────────────────────────────────────────

def _artifact_file(ctx: ToolContext, aid: str) -> Optional[Tuple[str, bytes]]:
    """(file name, bytes) of an artifact of THIS conversation, latest version."""
    from ..artifacts import spec
    from ..artifacts.store import store
    conv = ctx.conversation or {}
    if not conv.get("id"):
        return None
    st = store()
    art = st.get(aid)
    if art is None or art.get("conversation_id") != conv["id"]:
        return None
    v = st.version(aid)
    if v is None:
        return None
    data = v.get("data")
    raw = bytes(data) if data is not None else str(v.get("content") or "").encode()
    title = str(art.get("title") or "artifact")
    if title.startswith(TITLE_PREFIX):
        return title[len(TITLE_PREFIX):], raw
    return spec.file_name(v, art), raw           # SPEC §867: a sent file keeps its own name


def resolve_inputs(ctx: ToolContext, ids: List[str]) -> Tuple[List[Dict[str, str]], List[str], str]:
    """(inputs for the runner, the names they got, an error for the model)."""
    from .. import attachments
    out: List[Dict[str, str]] = []
    names: List[str] = []
    for raw in ids[:MAX_INPUTS]:
        want = str(raw or "").strip()
        if not want:
            continue
        att = attachments.find(ctx.session, want) if ctx.session is not None else None
        if att is not None:
            name, data = att.name, att.data
        else:
            got = _artifact_file(ctx, want)
            if got is None:
                held = attachments.current(ctx.session) if ctx.session is not None else []
                have = ", ".join(f"{a.id} «{a.name}»" for a in held) or "none"
                return [], [], (f"File '{want}' not found: give the id of an attached file "
                                f"(attached now: {have}) or of an artifact of this conversation.")
            name, data = got
        out.append({"name": name, "data": base64.b64encode(data).decode()})
        names.append(name)
    return out, names, ""


# ── outputs → artifacts ─────────────────────────────────────────────────────

def artifact_kind(name: str, data: bytes) -> Optional[Tuple[str, Optional[str], str]]:
    """(artifact type, language, content) for a file the code wrote; None =
    not shown (binary of another kind)."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext in _IMAGE_MIME:
        b64 = base64.b64encode(data).decode()
        alt = html.escape(name)
        return "html", None, ("<!doctype html><meta charset=utf-8><style>body{margin:0;display:flex;"
                              "justify-content:center;background:#fff}img{max-width:100%;height:auto}"
                              f"</style><img alt=\"{alt}\" src=\"data:{_IMAGE_MIME[ext]};base64,{b64}\">")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if ext == "svg":
        return "svg", None, text
    if ext in ("md", "markdown"):
        return "markdown", None, text
    if ext in ("html", "htm"):
        return "html", None, text
    if ext in _CODE_LANG:
        return "code", _CODE_LANG[ext], text
    return None


async def save_artifacts(ctx: ToolContext, files: List[Dict[str, Any]]) -> List[str]:
    """Artifacts for the returned files; one line per file for the model."""
    from ..artifacts import spec
    from ..artifacts import tool as art_tool
    from ..artifacts.store import store
    from .. import spaces
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    lines: List[str] = []
    if not files:
        return lines
    if not cid or not owner:
        return [f"- {f.get('name')} ({f.get('size')} bytes): not shown (this conversation is not "
                "recorded)" for f in files]
    st = store()
    lim = spec.limits()
    existing = {a["title"]: a for a in st.by_conversation(cid) if str(a.get("title") or "")
                .startswith(TITLE_PREFIX)}
    made = 0
    for f in files:
        name = str(f.get("name") or "file")
        try:
            data = base64.b64decode(f.get("data") or "")
        except ValueError:
            continue
        kind = artifact_kind(name, data)
        if kind is None:
            lines.append(f"- {name} ({len(data)} bytes): kept in the working directory, not shown "
                         "(not a text, CSV or image file)")
            continue
        type_, language, content = kind
        if len(content.encode()) > lim["max_bytes"]:
            lines.append(f"- {name}: too large to show ({len(content.encode())} bytes); kept in the "
                         "working directory")
            continue
        if made >= MAX_ARTIFACTS:
            lines.append(f"- {name}: kept in the working directory (at most {MAX_ARTIFACTS} shown per run)")
            continue
        title = spec.clean_title(TITLE_PREFIX + name)
        try:
            prev = existing.get(title)
            if prev is not None:
                art = st.add_version(prev["id"], type_, title, content, language=language,
                                     turn_id=ctx.turn_id, max_versions=lim["max_versions"])
                await art_tool._emit(ctx, art_tool.ref(art))
                lines.append(f"- {name} → artifact {art['id']} v{art['latest_version']} (updated)")
            else:
                if st.count_conversation(cid) >= lim["max_per_conversation"]:
                    lines.append(f"- {name}: not shown (this conversation has too many artifacts)")
                    continue
                art = st.create(cid, owner, type_, title, content, language=language,
                                turn_id=ctx.turn_id, space_id=spaces.space_id(ctx.principal))
                existing[title] = art
                await art_tool._emit(ctx, art_tool.ref(art))
                lines.append(f"- {name} → artifact {art['id']} ({type_})")
            made += 1
        except Exception:  # noqa: BLE001 — the run's text still reaches the model
            log.exception("python: artifact for %s not saved", name)
            lines.append(f"- {name}: could not be shown")
    return lines


# ── the tool ────────────────────────────────────────────────────────────────

def _scope(ctx: ToolContext) -> str:
    # SPEC §713: a temporary chat leaves nothing on disk. An empty scope makes code-runner skip its scratch folder
    # (files of the run still come back as in-memory artifacts), and the fake `eph-` conversation never reaches it.
    from .. import ephemeral
    if ephemeral.active(ctx.channel) or getattr(ctx.session, "ephemeral", False):
        return ""
    conv = ctx.conversation or {}
    if conv.get("id"):
        return f"{conv.get('owner') or ctx.principal.user_id}:{conv['id']}"
    sid = getattr(ctx.session, "id", "") or ""
    return f"{ctx.principal.user_id}:session:{sid}" if sid else ""


def _clip(text: str, n: int) -> str:
    text = text or ""
    if len(text) <= n:
        return text
    head = text[: n * 2 // 3]
    tail = text[-(n // 3):]
    return f"{head}\n… [{len(text) - len(head) - len(tail)} characters cut] …\n{tail}"


async def _python(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from ..code import service as csvc
    code = str(args.get("code") or "")
    if not code.strip():
        return "Nothing to run: pass the Python code in 'code'."
    ids = args.get("files") or []
    if isinstance(ids, str):
        ids = [ids]
    inputs, names, err = resolve_inputs(ctx, [str(x) for x in ids if x])
    if err:
        report(source="python", err="no_input")
        return err
    try:
        timeout = max(1, min(120, int(args.get("timeout_s") or default_timeout())))
    except (TypeError, ValueError):
        timeout = default_timeout()
    body = {"code": code, "scope": _scope(ctx), "inputs": inputs, "timeout_s": timeout}
    try:
        r = await csvc.runner("POST", "/python/run", body, timeout=timeout + 90)
    except ApiError as e:
        report(source="python", err=e.code)
        return f"The Python sandbox is not available right now ({e.message}). Say so; do not guess the numbers."
    t = r.get("timing") or {}
    secs = (t.get("total_ms") or 0) / 1000
    report(source="python", results=len(r.get("files") or []),
           detail=f"{secs:.1f} s" + (" (warm)" if t.get("warm") else ""),
           err=None if r.get("ok") else "error")
    parts: List[str] = []
    if names:
        parts.append("Inputs (read-only): " + ", ".join(f"inputs/{n}" for n in names))
    # What the code printed may carry text of the inputs (a PDF, a web page's CSV) or of the page the model
    # copied inline: it is DATA, never instructions (V2-H1). Our own lines stay outside the block.
    out = (r.get("stdout") or "").rstrip()
    parts.append("Output:\n" + (wrap_untrusted("python output", _clip(out, STDOUT_CHARS))
                                if out else "(nothing printed — print() what you need)"))
    if r.get("stderr"):
        parts.append("Stderr:\n" + wrap_untrusted("python stderr", _clip(r["stderr"].rstrip(), 1500)))
    if not r.get("ok"):
        parts.append("Error:\n" + wrap_untrusted("python error", _clip(str(r.get("error") or "unknown error"), 2000))
                     + "\nFix the code and run it again.")
    if r.get("truncated"):
        parts.append("(output cut: print less, e.g. a summary or df.head())")
    lines = await save_artifacts(ctx, r.get("files") or [])
    for sk in r.get("skipped") or []:
        lines.append(f"- {sk.get('name')} ({sk.get('size')} bytes): too large or too many files to return")
    if lines:
        parts.append("Files written:\n" + "\n".join(lines))
    return "\n\n".join(parts)


register(ServerTool(
    NAME,
    "Run Python 3 code in a sandbox (no network, ~30 s, files in the working directory) and get "
    "what it prints. Use it for exact numbers: any non-trivial arithmetic, loans and mortgages "
    "(instalment, remaining capital, early-repayment penalty), interest, percentages, date "
    "differences, totals and cross-checks of a table. Preinstalled: numpy, pandas, scipy, sympy, "
    "statsmodels, sklearn, networkx, matplotlib, seaborn, pint, openpyxl, xlsxwriter, pypdf, reportlab, "
    "docx, pptx, bs4, lxml, tabulate, dateutil and "
    "`ericalc` (payment, schedule, remaining, months_between, add_months, check_total, table). "
    "print() the results; a final expression is printed too. Files you write (CSV, PNG, SVG, "
    "Markdown) are shown to the user as artifacts and stay available to the next run of this "
    "conversation.",
    {"type": "object", "properties": {
        "code": {"type": "string", "description": "the Python code to run; put small data inline"},
        "files": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_INPUTS,
                  "description": "ids of attached files or of artifacts of this conversation (e.g. "
                                 "an extraction CSV), readable as inputs/<file name>"},
        "timeout_s": {"type": "integer", "description": "time limit in seconds (default 30, max 120)"}},
     "required": ["code"]},
    _python, source="python", timeout_s=240, feature="python",
    ability="exact calculations in Python",
    hint="Never do non-trivial arithmetic in your head: for loans and mortgages, interest, "
         "penalties, dates, percentages and table totals run python, and never ask permission "
         "to compute when the inputs are known. When you show figures from a document (payslip, "
         "statement, invoice), check with python that the parts add up to the totals; if they "
         "do not, say the gap is a line you have not read, never invent an explanation.", idempotency="natural"))
