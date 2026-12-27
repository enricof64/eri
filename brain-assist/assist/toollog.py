# SPDX-License-Identifier: MPL-2.0
"""Tool log: ONE line for each call (server and phone).

    TOOL turn=<id> user=<uid> tool=ask_brain source=mem0+rag args="query=chi è Bob" results=7 ms=412 ok=true

It serves to see at a glance, when ERI answers badly, which source it queried
and how many results it got (zero results = the model made it up or
rightly said "non lo so"). Logger `brain_assist.tools`, INFO level.

The arguments are summarized, never copied: no secrets, no images,
no message bodies (for an SMS only recipient and length are logged).
"""
from __future__ import annotations

import logging
import re
from contextvars import ContextVar
from typing import Any, Dict, Optional
from urllib.parse import urlsplit

from . import trace

log = logging.getLogger("brain_assist.tools")

# SPEC §997: set around a call a program made through `run_code` ("code_mode step=<id>"): the line (and the
# entry) then say how the call was made, so the audit tells a bridged call from a model's own.
VIA: ContextVar[str] = ContextVar("tool_via", default="")

ARGS_MAX = 120
# Keys whose value is NEVER logged (not even the length makes sense).
_SECRET = re.compile(r"token|secret|pass|pwd|key|auth|cookie|credential|otp|pin\b", re.I)
# Binary/image keys: only the fact that they were there is logged.
_BLOB = re.compile(r"image|photo|picture|screenshot|audio|data_url|base64|b64|bytes|file", re.I)
# Personal text bodies: length only.
_BODY = re.compile(r"^(text|message|body|content|fact|note|description|html|reply)$", re.I)
# Who receives a message: logged to understand who it went to.
_RECIPIENT = ("contact", "contact_id", "to", "name", "number", "recipient", "phone")
# The query text of these is the person's words after a private read: only its length is logged.
_LEN_ONLY_TOOLS = {"public_web_search"}
_MSG_TOOLS = {"send_sms", "reply_notification", "send_message", "send_whatsapp", "send_email", "send_whatsapp_to_contact"}


def _val(k: str, v: Any) -> Optional[str]:
    if _SECRET.search(k):
        return None
    if _BLOB.search(k):
        return "<omesso>"
    if isinstance(v, (dict, list)):
        return f"<{type(v).__name__}:{len(v)}>"
    sv = str(v)
    if _BODY.match(k):
        return f"<{len(sv)} car.>"
    if k.lower() in ("url", "uri", "link") or sv.startswith(("http://", "https://")):
        u = urlsplit(sv)               # la query string puo' contenere token
        sv = f"{u.scheme}://{u.netloc}{u.path}" if u.netloc else sv
    if sv.startswith("data:") or (len(sv) > 200 and " " not in sv):
        return "<blob>"
    return sv.replace("\n", " ")


def summarize_args(tool: str, args: Optional[Dict[str, Any]]) -> str:
    a = args if isinstance(args, dict) else {}
    parts = []
    if tool in _LEN_ONLY_TOOLS:
        parts = [f"len={len(str(a.get('query') or ''))}"] + (["confirm"] if a.get("confirm_id") else [])
    elif tool in _MSG_TOOLS:
        to = next((a[k] for k in _RECIPIENT if a.get(k)), "?")
        body = a.get("text") or a.get("message") or a.get("body") or ""
        parts = [f"to={to}", f"len={len(str(body))}"]
    else:
        for k, v in a.items():
            if v is None or v == "":
                continue
            sv = _val(str(k), v)
            if sv is not None:
                parts.append(f"{k}={sv}")
    s = " ".join(parts)
    if len(s) > ARGS_MAX:
        s = s[:ARGS_MAX - 1] + "…"
    return s.replace('"', "'")


def count_results(result: Any) -> Optional[int]:
    """Number of items in a phone tool result."""
    if isinstance(result, list):
        return len(result)
    if isinstance(result, dict):
        for k in ("count", "total"):
            if isinstance(result.get(k), int):
                return result[k]
        for k in ("results", "items", "contacts", "events", "messages", "notifications",
                  "apps", "files", "photos", "entries"):
            if isinstance(result.get(k), list):
                return len(result[k])
    return None


def _short_err(err: Any) -> str:
    s = re.sub(r"\s+", "_", str(err or "errore").strip())
    return s[:60]


def _quiet() -> bool:
    from . import ephemeral
    return ephemeral.QUIET.get()


def emit(turn: str, user: str, tool: str, source: str, args: Optional[Dict[str, Any]],
         results: Optional[int], ms: Any, ok: bool, err: Any = None, attempts: int = 1) -> Dict[str, Any]:
    """Writes the log line and returns the entry for `timings.tools`."""
    # SPEC §713: a temporary chat never leaves the arguments of a call (a search query is the person's text) in the log
    shown = "-" if _quiet() else summarize_args(tool, args)
    line = (f'TOOL turn={turn or "-"} user={user or "-"} tool={tool} source={source or "?"} '
            f'args="{shown}" '
            f'results={"null" if results is None else results} ms={ms} '
            f'ok={"true" if ok else "false"}')
    if not ok:
        line += f" err={_short_err(err)}"
    if attempts > 1:
        line += f" attempts={attempts}"
    sp = trace.current()
    if sp is not None:
        line += f" trace={sp.trace_id} span={sp.span_id}"
    via = VIA.get()
    if via:
        line += f" via={via}"
    log.info(line)
    entry: Dict[str, Any] = {"tool": tool, "name": tool, "source": source or None,
                             "results": results, "ms": ms, "ok": ok}
    if attempts > 1:
        entry["attempts"] = attempts
    if sp is not None:
        entry["trace"], entry["span"] = sp.trace_id, sp.span_id
    if not ok:
        entry["err"] = _short_err(err)
    if via:
        entry["via"] = via.split(" ", 1)[0]
    return entry
