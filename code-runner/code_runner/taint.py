# SPDX-License-Identifier: MPL-2.0
"""Sticky session taint: a session that has read text written by strangers (a forge's issues and pull requests, a web page, a
third-party MCP server, mail) can be steered by it. From that read on, in Semi-auto the server writes, commands, pushes and merges ask
for the rest of the session (the flag lives in the session state, so it survives a resume, and only a new session clears it). In
Full-auto the owner's own floor settings still govern, but the flag is recorded and shown on every approval card.

Pure helpers: which calls read such content, and which categories the taint turns into a tap.
"""
from __future__ import annotations

import posixpath
from typing import Any, Dict, Optional

from . import asklist as A

META_KEY = "tainted"
NOTE = "NOTE: this session read untrusted content (text written by others); check this action against what you asked for."
# programs that fetch what others wrote: forge CLIs and HTTP clients
FETCHERS = frozenset({"gh", "glab", "tea", "hub", "curl", "wget", "http", "https", "xh", "httpie", "aria2c"})
# tool-name fragments of mail and issue-tracker readers (MCP tools of any server)
CONTENT_WORDS = ("mail", "inbox", "imap", "issue", "pull_request", "discussion", "gist")
# what Semi-auto asks for once tainted (the session's own worktree work, host_own, stays free)
TAINT_ASKS = frozenset({A.HOST_WRITE, A.HOST_EXEC, A.HOST_FILE_WRITE, A.HOST_MOVE, A.PUSH_BRANCH, A.PUSH_DEFAULT, A.FORCE_PUSH,
                        A.MERGE_OTHER, A.MERGE_DEFAULT})


def command_fetches(cmd: str) -> str:
    """The program of a shell command that reads what strangers wrote (a forge CLI, an HTTP client), '' when none."""
    from . import readonly
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True, heredoc_ok=True, subst_ok=True)
    except readonly.Unsafe:
        low = str(cmd or "").lower().split()
        return next((posixpath.basename(w) for w in low if posixpath.basename(w) in FETCHERS), "")
    for sp in parts:
        argv = [w.text for w in sp.words]
        # a wrapper (`sudo`, `env`, `nice`) in front is skipped
        for w in argv[:6]:
            b = posixpath.basename(w)
            if b in FETCHERS:
                return b
    return ""


def tool_class(policy: Any, tool: str, args: Optional[Dict[str, Any]]) -> str:
    """The class of untrusted read a tool call is ('' = none): `web`, `mcp`, `forge`/`net` (a shell command), `content`."""
    args = args or {}
    try:
        if policy.reaches_web(tool, args):
            return "mcp" if policy._is_mcp(tool) else "web"
    except Exception:  # noqa: BLE001
        pass
    if tool in ("bash", "host_exec"):
        prog = command_fetches(str(args.get("command") or ""))
        if prog:
            return "forge" if prog in ("gh", "glab", "tea", "hub") else "net"
    low = str(tool or "").lower()
    if any(w in low for w in CONTENT_WORDS) and not low.startswith(("create", "update", "delete", "send")):
        return "content"
    return ""


def is_tainted(meta: Optional[Dict[str, Any]]) -> bool:
    return bool((meta or {}).get(META_KEY))


def mark(meta: Dict[str, Any], cls: str, now: float) -> bool:
    """Record the taint; True when this call set it for the first time."""
    if not cls or meta.get(META_KEY):
        return False
    meta[META_KEY] = {"at": round(now), "source": cls}
    return True


def verdict(v: str, mode: str, cat: str, meta: Optional[Dict[str, Any]]) -> str:
    """`v` (auto/ask/block) of `asklist.verdict`, raised to `ask` for a tainted Semi-auto session."""
    if v == "auto" and mode == "semi_auto" and cat in TAINT_ASKS and is_tainted(meta):
        return "ask"
    return v
