# SPDX-License-Identifier: MPL-2.0
"""MCP guard of the egress proxy (audit 25/12, F1): what a sandbox session may ask the owner's MCP servers.

The proxy used to relay any JSON-RPC for a valid session token. With the guard ON it parses what passes:

* methods: only the ones a harness needs (initialize, ping, tools/list, tools/call and the client notifications);
  everything else (resources, prompts, sampling, completion, logging, JSON-RPC responses) is refused;
* tools/call: a tool of the READ allowlist passes; any other tool passes only with a one-time GRANT minted by the
  runner after its approval gate said yes. A grant is an HMAC-signed message (key `CODE_MCP_PROOF_KEY`, held by the
  runner and the proxy, never by the sandbox) bound to session, server, tool and a hash of the arguments;
* usage: every call is counted per session (tool name and byte counts only, never content); a per-session cap on
  calls and on bytes returned trips an alert and, in enforce mode, refuses further calls;
* session token: may be bound to the first network peer that uses it (or to one the runner names) and revoked when
  the session ends.

Modes (`CODE_MCP_GUARD`): `off` (default: the proxy behaves exactly as before), `audit` (parse, count and log what
WOULD be refused, refuse nothing), `enforce`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger("code-runner.mcp-guard")

MODES = ("off", "audit", "enforce")

# Methods a harness needs. Server-to-client requests (sampling, roots, elicitation) have no business here.
ALLOWED_METHODS = frozenset({
    "initialize", "ping", "tools/list", "tools/call",
    "notifications/initialized", "notifications/cancelled", "notifications/progress",
})

# Read-only tools of the Brain and Coding MCP servers. Anything not listed is treated as outward/write.
DEFAULT_READ_TOOLS = frozenset({
    # brain
    "ask_brain", "count_documents", "explore_entity", "get_all_memories", "get_contact", "get_document",
    "get_journal", "how_this_brain_works", "list_contacts", "list_documents", "list_projects",
    "list_task_projects", "list_tasks", "search_documents", "search_knowledge", "search_memories",
    "where_am_i", "where_was_i",
    # coding
    "affected_by", "architecture_diagram", "explain_node", "get_graph_report", "get_project_doc",
    "get_ticket", "how_this_works", "list_repos", "list_tickets", "path_between", "query_graph",
    "read_offline_doc", "recall_coding_sessions", "search_coding_sessions", "search_offline_docs",
    "work_context", "ledger_preflight", "ledger_search", "ledger_claims",
})

_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.\-]")
GRANT_MAX_TTL_S = 600
GRANT_STORE_MAX = 2000


def safe_name(name: Any) -> str:
    """A tool name fit for a log line (the sandbox chooses it)."""
    return _SAFE_NAME.sub("?", str(name or ""))[:64]


def args_hash(args: Any) -> str:
    """Hash of tool arguments in a canonical form; a JSON string is parsed first (both ends agree)."""
    if isinstance(args, (str, bytes)):
        try:
            args = json.loads(args)
        except ValueError:
            pass
    if args is None:
        args = {}
    return hashlib.sha256(json.dumps(args, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode()).hexdigest()


# ── grants (the per-call proof) ─────────────────────────────────────────────
def sign(key: str, body: bytes) -> str:
    return hmac.new(key.encode(), b"mcp-grant\n" + body, hashlib.sha256).hexdigest()


def _pack(key: str, doc: Dict[str, Any], ttl_s: float, now: Optional[float]) -> Tuple[bytes, str]:
    if len(key) < 32:
        raise ValueError("proof key must be at least 32 characters")
    doc["exp"] = int((now or time.time()) + min(float(ttl_s), GRANT_MAX_TTL_S))
    body = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()
    return body, sign(key, body)


def make_grant(key: str, sid: str, server: str, tool: str, args: Any = None, ttl_s: float = 120,
               now: Optional[float] = None) -> Tuple[bytes, str]:
    """(body, signature) for POST /internal/mcp-ctl. Runner side only."""
    doc: Dict[str, Any] = {"op": "grant", "sid": sid, "server": server, "tool": tool}
    if args is not None:
        doc["ah"] = args_hash(args)
    return _pack(key, doc, ttl_s, now)


def make_revoke(key: str, sid: str, now: Optional[float] = None) -> Tuple[bytes, str]:
    return _pack(key, {"op": "revoke", "sid": sid}, 60, now)


def make_bind(key: str, sid: str, peer: str, now: Optional[float] = None) -> Tuple[bytes, str]:
    return _pack(key, {"op": "bind", "sid": sid, "peer": peer}, 60, now)


def open_signed(key: str, body: bytes, sig: str, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The message when the signature, the expiry and the shape are right; None otherwise."""
    if not key or len(key) < 32 or not sig:
        return None
    if not hmac.compare_digest(sign(key, body), sig):
        return None
    try:
        doc = json.loads(body)
    except ValueError:
        return None
    if not isinstance(doc, dict) or not isinstance(doc.get("sid"), str) or not doc["sid"]:
        return None
    if doc.get("op") == "grant" and not all(isinstance(doc.get(k), str) and doc.get(k) for k in ("server", "tool")):
        return None
    exp = int(doc.get("exp") or 0)
    t = int(now or time.time())
    if exp < t or exp > t + GRANT_MAX_TTL_S:
        return None
    return doc


class State:
    """In-memory state of one proxy process: grants, token bindings, revoked sessions, usage."""

    def __init__(self) -> None:
        self.grants: Dict[Tuple[str, str, str], List[Tuple[int, str]]] = {}
        self.bound: Dict[str, str] = {}
        self.revoked: Dict[str, float] = {}
        self.usage: Dict[str, Dict[str, Any]] = {}

    def add_grant(self, doc: Dict[str, Any]) -> bool:
        if sum(len(v) for v in self.grants.values()) >= GRANT_STORE_MAX:
            self.prune()
            if sum(len(v) for v in self.grants.values()) >= GRANT_STORE_MAX:
                return False
        self.grants.setdefault((doc["sid"], doc["server"], doc["tool"]), []).append(
            (int(doc["exp"]), str(doc.get("ah") or "")))
        return True

    def consume(self, sid: str, server: str, tool: str, ah: str, now: Optional[float] = None) -> bool:
        t = int(now or time.time())
        lst = self.grants.get((sid, server, tool)) or []
        for i, (exp, want) in enumerate(lst):
            if exp >= t and (not want or want == ah):
                del lst[i]
                return True
        return False

    def prune(self, now: Optional[float] = None) -> None:
        t = int(now or time.time())
        for k in list(self.grants):
            self.grants[k] = [g for g in self.grants[k] if g[0] >= t]
            if not self.grants[k]:
                del self.grants[k]
        for k in [k for k, at in self.revoked.items() if t - at > 86400]:
            del self.revoked[k]

    def revoke(self, sid: str) -> None:
        self.revoked[sid] = time.time()
        self.bound.pop(sid, None)
        for k in [k for k in self.grants if k[0] == sid]:
            del self.grants[k]

    def check_peer(self, sid: str, peer: str, bind: bool) -> str:
        """"" when fine, else a reason. A bound token works from one peer only (first use binds it)."""
        if sid in self.revoked:
            return "session ended"
        if not bind:
            return ""
        have = self.bound.setdefault(sid, peer) if peer else self.bound.get(sid, "")
        if have and peer and have != peer:
            return "token bound to another peer"
        return ""

    def use(self, sid: str) -> Dict[str, Any]:
        u = self.usage.setdefault(sid, {"calls": 0, "denied": 0, "bytes_in": 0, "bytes_out": 0,
                                        "tripped": False, "tools": {}})
        if len(self.usage) > 500:
            for k in list(self.usage)[:100]:
                if k != sid:
                    del self.usage[k]
        return u


# ── parsing ─────────────────────────────────────────────────────────────────
def parse(raw: bytes) -> Tuple[List[Dict[str, Any]], str]:
    """(messages, problem). Each message: {kind, method, tool, args}; a batch gives several."""
    try:
        doc = json.loads(raw)
    except ValueError:
        return [], "not JSON"
    items = doc if isinstance(doc, list) else [doc]
    if not items or len(items) > 32:
        return [], "empty or oversized batch"
    out: List[Dict[str, Any]] = []
    for it in items:
        if not isinstance(it, dict) or it.get("jsonrpc") != "2.0":
            return [], "not a JSON-RPC 2.0 message"
        method = it.get("method")
        if not isinstance(method, str):
            return [], "JSON-RPC response from the client"
        m: Dict[str, Any] = {"method": method, "tool": "", "args": None}
        if method == "tools/call":
            p = it.get("params")
            name = p.get("name") if isinstance(p, dict) else None
            if not isinstance(name, str) or not name:
                return [], "tools/call without a tool name"
            m["tool"] = name
            m["args"] = p.get("arguments") if isinstance(p, dict) else None
        out.append(m)
    return out, ""


def judge(msgs: List[Dict[str, Any]], sid: str, server: str, read_tools: frozenset, st: State,
          consume: bool = True) -> Tuple[str, str]:
    """("allow"|"deny", reason) for a parsed request. Grants are consumed only when `consume`."""
    for m in msgs:
        if m["method"] not in ALLOWED_METHODS:
            return "deny", f"method not allowed: {safe_name(m['method'])}"
    for m in msgs:
        if m["method"] == "tools/call" and m["tool"] not in read_tools:
            if not (consume and st.consume(sid, server, m["tool"], args_hash(m["args"]))):
                return "deny", f"tool needs the approval gate's proof: {safe_name(m['tool'])}"
    return "allow", ""
