# SPDX-License-Identifier: MPL-2.0
"""Google Workspace through Google's official remote MCP servers, READ ONLY, for the agent-facing tools (SPEC §866).

From 2027-02-01 Google wants AI agents and similar tools to reach Workspace data through its MCP servers (or the
Workspace CLI) instead of calling the REST APIs, and agent traffic on the REST APIs falls under Standard-tier quotas.
This module is the one door the agent tools (`drive_search`, `drive_read`, `mail_search`, `mail_read` on a
Google-connected mailbox) use, with `GOOGLE_ACCESS` choosing the road:

    rest   (default)  the REST clients, exactly as before
    auto              the MCP server first; on a connection, authorization or «not enabled» failure a clear log line
                      and the REST client, so turning it on before the Cloud steps are done costs nothing
    mcp               the MCP server only; a failure is told to the person, there is no REST fallback

What does NOT change: the OAuth token (the same per-person access token the REST clients get from eri-brain-api, sent only
in the `Authorization` header, never logged, never given to the model), the return SHAPES (MCP results are mapped to
the dicts / `himalaya.Envelope` / `himalaya.Message` the tools already format, so the text the model sees is the same),
and the untrusted wrapping (done by the tools, as before).

Read only, enforced twice: the allow-lists below (a tool not on them is refused before the network, `google_mcp_client`), and a
test that fails if a write tool name appears in this file. Approval prompts (form elicitation) are declined; the person
is told that Google asked for an approval ERI cannot give. In `auto` an approval refusal is NOT retried over REST:
the gate is Google's, not ours to route around.

Not routed here, on purpose (they stay REST): attachment bytes (the Gmail MCP has no download tool), `history.list`,
and the bulk metadata scans of mail triage (one request per message would be thousands of MCP calls); and the
background Drive indexing of eri-brain-ingest, which has its own switch (`GOOGLE_INGEST_ACCESS`).
"""
from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime, timezone
from email.utils import getaddresses
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple, TypeVar

from . import drive_api, gmail_errors, gmail_token, himalaya
from .google_mcp_client import (McpApprovalRefused, McpAuthError, McpClient, McpError, McpNotEnabled, McpToolError,
                         McpUnavailable)

log = logging.getLogger("brain-assist.google-access")
T = TypeVar("T")

MODES = ("rest", "mcp", "auto")
HOSTS = {"drive": "drivemcp.googleapis.com", "gmail": "gmailmcp.googleapis.com"}
#: the ONLY tools this process may call: all of them read-only (readOnlyHint in Google's own `tools/list`)
READ_TOOLS = {"drive": frozenset({"search_files", "read_file_content", "get_file_metadata"}),
              "gmail": frozenset({"search_threads", "get_thread", "get_message", "list_labels"})}
MAX_TEXT_CHARS = 1_000_000            # a file's text is clipped here (the tools page through it 3,500 characters a time)
MAX_BODY_CHARS = 200_000
FILE_MIME = {"doc": "application/vnd.google-apps.document", "sheet": "application/vnd.google-apps.spreadsheet",
             "slides": "application/vnd.google-apps.presentation", "pdf": "application/pdf",
             "folder": drive_api.FOLDER}
SYSTEM_FOLDERS = {"inbox": "in:inbox", "spam": "in:spam", "sent": "in:sent", "starred": "is:starred",
                  "important": "is:important", "unread": "is:unread", "drafts": "in:drafts", "trash": "in:trash"}

#: last MCP outcome per product, for the diagnostic (memory only; never holds a token)
STATE: Dict[str, Dict[str, Any]] = {"drive": {}, "gmail": {}}


def mode() -> str:
    v = (os.getenv("GOOGLE_ACCESS") or "rest").strip().lower()
    return v if v in MODES else "rest"


def variant() -> str:
    """`v1self` (default): the endpoint for hosts WITHOUT form elicitation, which is what this client is."""
    return "v1" if (os.getenv("GOOGLE_MCP_VARIANT") or "").strip().lower() == "v1" else "v1self"


def endpoint(product: str) -> str:
    return f"https://{HOSTS[product]}/mcp/{variant()}"


def client(product: str) -> McpClient:
    return McpClient(endpoint(product), READ_TOOLS[product])


def reset() -> None:
    STATE["drive"].clear()
    STATE["gmail"].clear()


# ── the three roads ──────────────────────────────────────────────────────────

def fallbackable(e: McpError) -> bool:
    """Failures that say «MCP is not usable here yet»: REST may still work. A refused approval is not one."""
    return isinstance(e, (McpUnavailable, McpAuthError, McpNotEnabled))


def _note(product: str, e: Optional[McpError]) -> None:
    s = STATE[product]
    s["at"] = int(time.time())
    if e is None:
        s["ok"], s["error"] = True, ""
    else:
        s["ok"], s["error"], s["code"] = False, str(e), e.code


def _product_error(product: str, e: McpError) -> Exception:
    """The tool-facing error: the same classes the tools already catch, with a message a person can act on."""
    if isinstance(e, McpNotEnabled):
        msg = (f"the Google {product.title()} MCP service is not enabled in the Google Cloud project of this install: the "
               "operator must enable it (docs/operate/google-drive.md)")
    elif isinstance(e, McpAuthError):
        msg = (f"Google refused the {product.title()} MCP call: the operator must tick «Use this client for an AI-powered "
               "agent» on the OAuth client and check the scopes (docs/operate/google-drive.md)")
    elif isinstance(e, McpApprovalRefused):
        msg = str(e)
    else:
        msg = f"Google {product.title()} (MCP): {e}"
    if product == "drive":
        err = drive_api.DriveError(msg)
        err.code = f"drive.{e.code}"
        return err
    err2 = gmail_errors.GmailError(msg)
    err2.code = f"gmail.{e.code}"
    return err2


async def via(product: str, mcp: Callable[[], Awaitable[T]], rest: Callable[[], Awaitable[T]]) -> T:
    """Run an operation by the configured road."""
    m = mode()
    if m == "rest":
        return await rest()
    try:
        out = await mcp()
        _note(product, None)
        return out
    except McpError as e:
        _note(product, e)
        if m == "auto" and fallbackable(e):
            log.warning("google-access: %s over MCP failed (%s: %s): falling back to REST (GOOGLE_ACCESS=auto)",
                        product, e.code, e)
            return await rest()
        log.warning("google-access: %s over MCP failed (%s: %s)", product, e.code, e)
        raise _product_error(product, e) from None


async def _call(product: str, user: str, account_id: str, tool: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """One tool call with the person's own access token; a refused token is renewed once."""
    fetch, forget = ((drive_api.fetch_token, drive_api.forget_token) if product == "drive"
                     else (gmail_token.fetch_token, gmail_token.forget_token))
    cl = client(product)
    tok = await fetch(user, account_id)
    try:
        return await cl.call_tool(tool, args, tok)
    except McpAuthError:
        forget(user, account_id)
        return await cl.call_tool(tool, args, await fetch(user, account_id, fresh=True))


# ── Drive ────────────────────────────────────────────────────────────────────

def drive_query(text: str, *, kind: str = "") -> str:
    """The MCP `search_files` query: the words in the title or the body, never in the trash. Same escaping as REST."""
    t = drive_api.escape_q(text)
    parts = ["trashed = false"]
    if t:
        parts.append(f"fullText contains '{t}'")
    if kind in FILE_MIME:
        parts.append(f"mimeType = '{FILE_MIME[kind]}'")
    return " and ".join(parts)


def drive_file(f: Dict[str, Any]) -> Dict[str, Any]:
    """An MCP file → the REST dict `tools/drive.py` formats."""
    owner = str(f.get("ownerName") or f.get("owner") or "")
    return {"id": f.get("id"), "name": f.get("title") or f.get("name") or "", "mimeType": f.get("mimeType") or "",
            "modifiedTime": f.get("modifiedTime") or "", "webViewLink": f.get("viewUrl") or "",
            "size": f.get("fileSize") or "", "owners": [{"displayName": owner}] if owner else [],
            "trashed": bool(f.get("trashed")), "description": f.get("description") or ""}


class DriveAccess:
    """What `drive_search` / `drive_read` need, by the configured road. Replaces `DriveReadClient` in the tools."""

    def __init__(self, user: str, account_id: str):
        self.user, self.account_id = user, account_id
        self.rest = drive_api.DriveReadClient(user, account_id)

    async def search(self, text: str, kind: str, limit: int) -> List[Dict[str, Any]]:
        async def mcp() -> List[Dict[str, Any]]:
            d = await _call("drive", self.user, self.account_id, "search_files",
                            {"query": drive_query(text, kind=kind), "pageSize": max(1, min(int(limit), 50)),
                             "orderBy": "modifiedTime desc", "excludeContentSnippets": True,
                             "includeRichMetadata": True})
            return [drive_file(f) for f in d.get("files") or [] if isinstance(f, dict) and f.get("id")
                    and not f.get("trashed")][:limit]

        async def rest() -> List[Dict[str, Any]]:
            return await self.rest.list(drive_api.search_query(text, kind=kind), limit)
        return await via("drive", mcp, rest)

    async def meta(self, fid: str) -> Dict[str, Any]:
        async def mcp() -> Dict[str, Any]:
            d = await _call("drive", self.user, self.account_id, "get_file_metadata",
                            {"fileId": fid, "excludeContentSnippets": True, "includeRichMetadata": True})
            if not d.get("id"):
                raise McpToolError("get_file_metadata returned no file")
            return drive_file(d)
        return await via("drive", mcp, lambda: self.rest.meta(fid))

    async def text(self, fid: str, mime: str) -> Optional[str]:
        """The text of a Google-native or plain-text file, None for any other type (the tool then shows details only,
        as over REST: PDFs and Office files are searched through the ingest, not downloaded into a chat)."""
        if mime in drive_api.EXPORT:
            rest_call: Callable[[], Awaitable[Optional[str]]] = lambda: self.rest.export_text(fid, drive_api.EXPORT[mime])
        elif mime.startswith("text/") or mime in ("application/json", "application/xml"):
            rest_call = lambda: self.rest.media_text(fid)  # noqa: E731
        else:
            return None

        async def mcp() -> Optional[str]:
            d = await _call("drive", self.user, self.account_id, "read_file_content", {"fileId": fid})
            t = d.get("fileContent")
            if t is None:
                t = d.get("text")
            return str(t or "")[:MAX_TEXT_CHARS]
        return await via("drive", mcp, rest_call)


# ── Gmail ────────────────────────────────────────────────────────────────────

def folder_query(folder: str) -> str:
    """A folder name (`INBOX`, `SPAM`, `all`, or one of the person's labels) as Gmail search words."""
    f = (folder or "").strip()
    if f.lower() in ("", "all", "all mail", "tutti", "*"):
        return ""
    if f.lower() in SYSTEM_FOLDERS:
        return SYSTEM_FOLDERS[f.lower()]
    name = re.sub(r"[\x00-\x1f\x7f\"\\]", " ", f)[:100].strip()
    return f'label:"{name}"' if name else ""


def _iso_ms(ms: Any) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    except (TypeError, ValueError, OverflowError):
        return ""


def envelope_from_mcp(m: Dict[str, Any]) -> himalaya.Envelope:
    (name, addr), = (getaddresses([str(m.get("sender") or "")])[:1] or [("", "")])
    ids = {str(x) for x in (m.get("labelIds") or [])}
    atts = m.get("attachments") or m.get("attachmentIds") or []
    return himalaya.Envelope(id=str(m.get("id") or ""), subject=str(m.get("subject") or ""), from_name=name,
                             from_addr=addr.lower(), date=_iso_ms(m.get("internalDate")) or str(m.get("date") or ""),
                             flags=[] if "UNREAD" in ids else ["seen"], has_attachment=bool(atts))


def message_from_mcp(m: Dict[str, Any]) -> himalaya.Message:
    """get_message → headers (lower-cased names), a text body and attachment NAMES. Reading downloads nothing."""
    h: Dict[str, str] = {"from": str(m.get("sender") or ""), "to": ", ".join(str(x) for x in m.get("toRecipients") or []),
                         "cc": ", ".join(str(x) for x in m.get("ccRecipients") or []),
                         "date": str(m.get("date") or ""), "subject": str(m.get("subject") or ""),
                         "message-id": str(m.get("originalMessageId") or "")}
    body = str(m.get("plaintextBody") or "").strip()
    if not body and m.get("htmlBody"):
        body = himalaya.html_to_text(str(m["htmlBody"])).strip()
    body = (body or str(m.get("snippet") or ""))[:MAX_BODY_CHARS]
    names = [str(a.get("filename"))[:120] for a in m.get("attachments") or [] if isinstance(a, dict) and a.get("filename")]
    return himalaya.Message(headers={k: v for k, v in h.items() if v}, body=body, attachments=names)


async def gmail_envelopes(user: str, account_id: str, *, folder: str, q: str, limit: int) -> List[himalaya.Envelope]:
    query = " ".join(x for x in (folder_query(folder), q) if x)
    out: Dict[str, himalaya.Envelope] = {}
    token = ""
    for _ in range(6):
        args: Dict[str, Any] = {"query": query, "pageSize": max(1, min(50, limit - len(out))),
                                "view": "THREAD_VIEW_MINIMAL", "includeTrash": folder.strip().lower() == "trash"}
        if token:
            args["pageToken"] = token
        d = await _call("gmail", user, account_id, "search_threads", args)
        for t in d.get("threads") or []:
            for m in (t.get("messages") if isinstance(t, dict) else None) or []:
                if isinstance(m, dict) and m.get("id") and str(m["id"]) not in out:
                    out[str(m["id"])] = envelope_from_mcp(m)
        token = str(d.get("nextPageToken") or "")
        if len(out) >= limit or not token:
            break
    return sorted(out.values(), key=lambda e: e.date, reverse=True)[:limit]


async def gmail_read(user: str, account_id: str, mid: str) -> himalaya.Message:
    d = await _call("gmail", user, account_id, "get_message", {"messageId": mid, "messageFormat": "PLAIN_TEXT"})
    if not d.get("id"):
        raise McpToolError("get_message returned no message")
    return message_from_mcp(d)


# ── diagnostic ───────────────────────────────────────────────────────────────

async def _probe(product: str, user: str, account_id: str) -> Dict[str, Any]:
    tool, args = (("search_files", {"pageSize": 1, "excludeContentSnippets": True, "query": "trashed = false"})
                  if product == "drive" else ("list_labels", {}))
    try:
        await _call(product, user, account_id, tool, args)
        return {"ok": True}
    except McpError as e:
        return {"ok": False, "code": e.code, "error": str(e)}
    except (drive_api.DriveError, gmail_errors.GmailError) as e:
        return {"ok": False, "code": getattr(e, "code", "error"), "error": str(e)}


async def diagnose(user: str, *, probe: bool = True) -> Dict[str, Any]:
    """Mode, whether `tools/list` answers (no token needed: it only proves the endpoint is up), the allow-listed tools
    found, and, with `probe`, ONE authenticated read of the caller's own account: that is what proves the MCP service is
    enabled in the Cloud project and the OAuth client is marked «AI-powered agent». First error wins."""
    out: Dict[str, Any] = {"access_mode": mode(), "variant": variant(), "products": {}, "first_error": ""}
    accounts: Dict[str, Optional[str]] = {"drive": None, "gmail": None}
    if probe:
        try:
            accs = [a for a in await drive_api.accounts_of(user) if not a.get("needs_reauth")]
            accounts["drive"] = str(accs[0]["id"]) if accs else None
            from . import mailboxes
            g = [a for a in await mailboxes.for_user(user) if a.source == "google" and a.ref]
            accounts["gmail"] = str(g[0].ref) if g else None
        except Exception as e:  # noqa: BLE001 - a diagnostic never fails on a lookup
            out["first_error"] = f"accounts lookup failed ({type(e).__name__})"
    for product in ("drive", "gmail"):
        row: Dict[str, Any] = {"endpoint": endpoint(product), "tools_list": False, "tools_missing": [],
                               "last": dict(STATE[product])}
        try:
            names = {str(t["name"]) for t in await client(product).list_tools()}
            row["tools_list"] = True
            row["tools_missing"] = sorted(READ_TOOLS[product] - names)
        except McpError as e:
            row["tools_list_error"] = str(e)
            out["first_error"] = out["first_error"] or f"{product}: {e}"
        if probe:
            acc = accounts[product]
            if acc is None:
                row["probe"] = {"ok": None, "skipped": "no connected Google account with this access"}
            else:
                row["probe"] = await _probe(product, user, acc)
                if row["probe"].get("ok") is False:
                    out["first_error"] = out["first_error"] or f"{product}: {row['probe'].get('error')}"
        out["products"][product] = row
    return out
