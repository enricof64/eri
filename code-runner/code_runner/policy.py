# SPDX-License-Identifier: MPL-2.0
"""Tool-call policy: allow, ask (phone approval) or deny.

The engine's hook (Pi `tool_call`, see apps/eri-cli/core/src/runner/gate.ts) asks the runner
before EVERY tool call; the decision is taken here, in Python, from a
configurable pattern list (`CODE_POLICY_FILE`, JSON). String matching is
defence in depth, not the boundary: the agent controls the shell, so a
regex over a command line can always be dodged. The boundary is elsewhere:
the sandbox holds no credential (its only secret is the session's short-lived
egress token; the MCP bearer is added by the egress proxy, SPEC §83.3), only
its workspace is mounted, and push/PR happen only in the runner.

Two network regimes (SPEC §25.3, §83):

- default: the sandbox network is `internal` (no gateway); the matrix below
  is unchanged from before;
- full access (`CODE_FULL_ACCESS=1`): the sandbox reaches the internet. The
  matrix then keeps every RISKY action behind the owner's phone: git remote
  ops, forges, package installs, autonomous child agents (pi-worker*) and
  every MCP WRITE tool ask; `git push` is performed by the RUNNER after the
  tap (the sandbox has no GitHub credential). Read-only commands that an
  `ask` rule catches are still auto-approved when the read-only classifier
  proves they only read (ADR 0004, SPEC §25.17) — except network commands
  once the session has read private data (below);
- private data + open internet (SPEC §83.2): once a session has read the
  owner's private data (the brain / coding / agentmemory MCP servers, host
  files), every outbound request that can CARRY data — `fetch_content`, a
  network command, inline interpreter code, installs, git remote — asks the
  phone, read-only or not. Plain `web_search` stays free.

Policy file format (every key optional, values replace the defaults):

    {"deny": [{"pattern": "<regex>", "reason": "..."}],
     "ask":  [{"pattern": "<regex>", "reason": "...", "scope": "workspace|external"}],
     "workspace": "/work", "writable_extra": ["/tmp"]}

`scope` of an ask rule (session modes, SPEC §25.16, §25.17): `workspace` = the
action only affects the sandbox / the session workspace (an Auto session
approves it by itself); `destructive` = it destroys work inside the workspace
(reset --hard, clean -f, rebase: Auto asks); `external` (the default, also for
custom rules without a scope) = it reaches outside (push, PR, publish, deletes
outside the workspace, MCP writes, child agents): a phone approval in every
mode but Bypass.
"""
from __future__ import annotations

import json
import os
import re
import shlex
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from . import autorules
from .config import settings
from .engine import ADVISOR_TOOL, ARTIFACT_TOOLS, BOARD_PLAN_TOOLS, BOARD_TOOLS, FORGE_TOOLS, GRAPH_TOOLS, HOST_ENABLE_TOOL, HOST_TOOLS
from .sandbox import AGENT_DIR

WORKSPACE = "/work"

DEFAULT_DENY: List[Tuple[str, str]] = [
    (r"\b(docker|podman|nsenter|chroot|mount|umount)\b", "container/host control"),
    (r"\b(sudo|su|doas)\b", "privilege escalation"),
    (r"\b(ssh|scp|sftp|rsync)\b", "remote shell"),
    (r"/var/run/docker\.sock|/proc/1/", "host access"),
]
WORKSPACE_SCOPE = "workspace"
EXTERNAL_SCOPE = "external"
# destroys work inside the workspace (uncommitted changes, history): Auto asks
# for it like an external action (SPEC §25.17); custom rules may use it too
DESTRUCTIVE_SCOPE = "destructive"
SCOPES = (WORKSPACE_SCOPE, EXTERNAL_SCOPE, DESTRUCTIVE_SCOPE)
# (pattern, reason, scope). Order matters: the first match wins, so the
# external rules (publish, remote git) come before the broader workspace ones.
# Installs and network tools are `workspace`-scoped in the default regime
# (the sandbox is internal; an Auto session may install through the egress
# registry, SPEC §25.16) and become `external` (phone) in full access, where
# they reach the real internet (SPEC §83). `git commit` is a plain local
# write and never asks (push stays external).
# Remote git in ANY form (`git push`, `git -C /x push`, `git --git-dir=... push`…):
# the verb may follow flags and their arguments, so look for it anywhere in
# the same shell segment. `git stash push` (a local op) is excluded in decide().
GIT_REMOTE_RX = re.compile(r"\bgit\b[^;&|]*\b(push|pull|fetch|clone|remote|submodule)\b")
GIT_STASH_PUSH_RX = re.compile(r"\bgit\s+stash\s+push\b")
GIT_PUSH_RX = re.compile(r"\bgit\b[^;&|]*\bpush\b")
# a command that is ONLY a `git push` (what the runner performs in its stead)
GIT_PUSH_ALONE_RX = re.compile(r"^\s*git\s[^;&|`$()<>\n]*\bpush\b[^;&|`$()<>\n]*$")


def _default_ask(full_access: bool) -> List[Tuple[str, str, str]]:
    inst = EXTERNAL_SCOPE if full_access else WORKSPACE_SCOPE
    net = EXTERNAL_SCOPE if full_access else WORKSPACE_SCOPE
    return [
        (r"\b(npm|pnpm|yarn|bun)\s+(publish|unpublish|deprecate|owner|dist-tag|login|adduser|token)\b"
         r"|\b(twine|flit)\s+(upload|publish)\b|\b(poetry|cargo|uv)\s+publish\b|\bgem\s+push\b",
         "package publish", EXTERNAL_SCOPE),
        (r"\b(gh|hub|glab)\b", "forge CLI", EXTERNAL_SCOPE),
        (r"\bgit\s+(reset\s+--hard|clean\s+-[a-zA-Z]*f[a-zA-Z]*|checkout\s+--\s|rebase|filter-branch)\b",
         "git history/destructive", DESTRUCTIVE_SCOPE),
        (r"\b(pip3?|pipx|uv|poetry|npm|pnpm|yarn|bun|apt|apt-get|apk|gem|cargo|go)\s+"
         r"(install|add|i|get|sync|ci)\b", "package install", inst),
        # one-shot runners execute arbitrary code: a phone tap in full access,
        # workspace-scoped in the default (internal) regime
        (r"\bnpx\b|\bbunx\b|\bpnpm\s+dlx\b", "one-shot package runner", inst),
        # interpreters running inline code (`python3 -c`, `node -e`, …) can do
        # anything, including networking, without a named network tool
        (r"\b(python3?|node|ruby|perl|lua|php|deno)\s+(?:-+\w[\w-]*\s+)*-+(?:e|c|eval)\b",
         "inline interpreter code", net),
        (r"\b(curl|wget|nc|ncat|netcat|telnet|ftp|http|httpie|aria2c)\b|/dev/(?:tcp|udp)/", "network tool", net),
        (r"\bpython3?\s+-m\s+(pip|http\.server|urllib)\b", "network/package via python", net),
    ]


DEFAULT_ASK = _default_ask(False)

RM_RX = re.compile(r"(?:^|[;&|(]\s*|\s)rm\s+([^;&|]*)")

# ── config files of the per-session agent dir (SPEC §83) ──────────────────
# An EXTRA layer only: they hold no real credential (the session egress token
# in models.json / mcp-adapter.json / pip.conf / npmrc is short-lived and only
# valid at the egress proxy; no GitHub or MCP credential is ever written
# there). A `token` in a file name is denied in the agent dir only.
AGENT_SECRET_NAMES = ("models.json", "settings.json", "mcp-adapter.json",
                      "gitconfig", "pip.conf", "npmrc", ".netrc",
                      ".git-credentials", ".git-creds", ".npmrc")
# the only agent-dir files the agent's own `read` tool may open: its own
# instructions and the ERI skills it was told to use (SPEC §42.10)
AGENT_READ_SAFE = ("AGENTS.md", "INDEX.md", "SKILL.md")
AGENT_SKILLS_SUBDIR = "eri-skills"
# how a command may name the agent dir (HOME=/home/agent in the sandbox)
AGENT_DIR_REFS = (re.escape(AGENT_DIR), r"\$HOME/\.pi/agent", r"~/\.pi/agent")


def _agent_dir_ref_rx() -> "re.Pattern[str]":
    """ANY bash reference to the agent dir (all three spellings): reads, writes,
    globs, bare dirs, `cd` + relative names — all denied. The dir holds the
    session config and every credential (models.json, mcp-adapter.json,
    .git-creds, gitconfig); the agent never has a legitimate reason to touch
    it from bash (its own `read` tool has a narrow allowlist instead)."""
    return re.compile(r"(?:" + "|".join(AGENT_DIR_REFS) + r")\b")


# ── built-in tools of the full toolset (SPEC §83) ──────────────────────────
# Read-only web research and local session UI: safe in every regime.
WEB_READ_TOOLS = ("web_search", "fetch_content", "source_check", "get_search_content",
                  "todo", "ask_user_question", "list_peers",
                  "board_plan", "board_add", "board_done", "board_block", "board_note", "board_status")
# Tools whose arguments (a URL, a search query) travel to a third party, so
# data can ride in them: free until the session reads private data, then a
# phone tap (SPEC §83.2). `web_search` was missing until 2026-12-02 (V2-C2):
# its `query` is an outbound channel exactly like a URL.
EGRESS_TOOLS = ("fetch_content", "source_check", "web_search", "get_search_content")
# bash `ask` reasons whose command can reach the network
EGRESS_REASONS = ("network tool", "inline interpreter code", "one-shot package runner",
                  "network/package via python", "package install", "git remote operation",
                  "git push (performed by the runner)", "forge CLI", "package publish")
# Autonomous child agents and mesh messaging: a phone tap in every mode.
# An injection must earn the owner's approval before a second agent or
# another peer runs — the sandbox stays strictly safer than Pi Web.
ASK_TOOLS: Dict[str, str] = {
    "pi-worker": "autonomous child agent",
    "pi-worker-search": "web child agent",
    "pi-worker-fetch": "web child agent",
    "pi-worker-docs": "docs child agent",
    "agent_send": "mesh message to another agent",
    "agent_request": "mesh request to another agent",
}

# ── MCP tools (SPEC §83) ───────────────────────────────────────────────────
# Direct tools: <server>_<tool> (eri-brain_search_memories, …). Namespace
# proxies and the gateway: `mcp` / `mcp__<server>`, where the real call is
# args.tool. Default for MCP: ASK (it writes outside the sandbox); only a
# tool whose name carries a read verb passes without a tap.
MCP_GATEWAY = "mcp"
MCP_SERVERS = ("eri-brain", "eri-coding", "agentmemory", "context7", "codegraph")
MCP_READ_VERBS = {
    "search", "list", "get", "query", "explain", "path", "affected", "recall",
    "verify", "timeline", "profile", "audit", "diagnose", "frontier", "next",
    "feed", "sessions", "report", "repos", "health", "commits", "lookup",
    "history", "patterns", "relations", "ask", "explore", "where", "how",
    "read", "status", "instructions", "describe", "resolve",
}
# servers that return the owner's PRIVATE data (SPEC §83.2)
PRIVATE_MCP_SERVERS = ("eri-brain", "eri-coding", "agentmemory")
LOCAL_MCP_SERVERS = ("codegraph",)          # answers from the worktree itself: no third-party text
MCP_WRITE_ACTIONS = ("install", "auth-start", "auth-complete")
# gateway actions that only look around (safe to allow); anything else without
# a tool name is a phone tap (fail closed)
MCP_READ_ACTIONS = ("search", "describe", "status", "instructions", "list")
# a WRITE verb anywhere in the tool name wins over any read verb
# (`delete_search_history` is a delete, not a search)
MCP_WRITE_VERBS = {
    "add", "create", "update", "delete", "remove", "drop", "write", "set", "put",
    "log", "save", "send", "share", "install", "auth", "exec", "run", "act",
    "merge", "push", "clear", "reset", "cancel", "trigger", "tag", "lease",
    "heal", "consolidate", "crystallize", "promote", "snapshot", "start",
    "stop", "sync", "connect",
}


@dataclass(frozen=True)
class Decision:
    action: str                 # allow | ask | deny
    reason: str = ""
    scope: str = EXTERNAL_SCOPE  # ask only: workspace (Auto may approve) | external (phone)
    no_auto: bool = False        # ask only: never auto-approved as read-only (exfil guard)
    runner: str = ""             # ask only: the runner performs it after the tap (git_push)

    def as_dict(self) -> Dict[str, Any]:
        return {"action": self.action, "reason": self.reason, "scope": self.scope}


# ── «provably local» bash (exfiltration guard, V2-C2) ─────────────────────
# After a private read only these run without a tap: commands the read-only
# classifier proves only read, plus a few plain workspace file operations whose
# arguments are validated here. Anything else (an interpreter, a script, a
# build/test tool, `./x`, `env`, `xargs`, `tar`…) executes code the agent
# wrote and can open a socket: it asks.
_LOCAL_FLAGS = {"mkdir": "pv", "touch": "", "mv": "fnv", "cp": "fnvpRra", "rm": "rRfv"}
_SEQ_OPS = {"&&", ";", "||", "|"}


def _local_simple(seg: List[str], workspace: str = WORKSPACE) -> bool:
    from . import readonly
    if seg[0] in ("git", "cd"):
        return False                    # `cd .git && cp x config`: hooks/config run code
    try:
        if readonly.classify(shlex.join(seg)).readonly:
            return True
    except Exception:  # noqa: BLE001 - a classifier bug must fail closed
        return False
    prog, args = seg[0], seg[1:]
    allowed = _LOCAL_FLAGS.get(prog)
    if allowed is None:                 # not listed (`ln` is deliberately not allowed either)
        return False
    if any(".git" in re.split(r"[/]+", a) or a.endswith(".git") or ".." in re.split(r"[/]+", a)
           for a in args):
        return False                    # hooks/config of a repository run code: never a plain file op
    if any(a.startswith("/") and not any(os.path.normpath(a) == r or os.path.normpath(a).startswith(r + "/")
                                          for r in (workspace, "/tmp")) for a in args if not a.startswith("-")):
        return False                    # only the workspace and /tmp
    pos = []
    for a in args:
        if a == "--" or (a.startswith("-") and len(a) > 1):
            if a == "--" or not re.fullmatch(r"-[%s]+" % re.escape(allowed or "!"), a):
                return False
        else:
            pos.append(a)
    return len(pos) >= (2 if prog in ("mv", "cp") else 1)


def local_only(cmd: str, workspace: str = WORKSPACE) -> bool:
    """Is `cmd` provably local-only (it cannot run workspace code or reach
    the network)? Conservative: any doubt is False (= ask the phone)."""
    c = str(cmd or "")
    if c.strip() and len(c) <= 2000 and not re.search(r"\bgit\b", c):
        # `git status|diff|log|add` run repository-configured programs (core.fsmonitor,
        # textconv, filter drivers) that the agent can plant: never «provably local»
        from . import readonly
        try:
            if readonly.classify(c).readonly:
                return True
        except Exception:  # noqa: BLE001
            return False
    if not c.strip() or len(c) > 2000 or any(ch in c for ch in "\n$`<>\\*?[]{}~!"):
        return False
    segs = autorules._segments(c)
    if not segs:
        return False
    expect_cmd = True
    for seg in segs:
        if len(seg) == 1 and seg[0] in _SEQ_OPS:
            if expect_cmd:
                return False
            expect_cmd = True
            continue
        if len(seg) == 1 and all(ch in "();<>|&" for ch in seg[0]):
            return False                        # subshell, background, `|&`…
        if not _local_simple(seg, workspace):
            return False
        expect_cmd = False
    return not expect_cmd


class Policy:
    def __init__(self, deny: List[Tuple[str, str]], ask: List[Tuple[str, ...]],
                 workspace: str = WORKSPACE, writable_extra: Tuple[str, ...] = ("/tmp",),
                 full_access: bool = False):
        self.deny = [(re.compile(p), r) for p, r in deny]
        self.ask = [(re.compile(a[0]), a[1], a[2] if len(a) > 2 and a[2] in SCOPES
                     else EXTERNAL_SCOPE) for a in ask]
        self.workspace = workspace.rstrip("/")
        self.writable = (self.workspace,) + tuple(x.rstrip("/") for x in writable_extra)
        self.agent_dir = AGENT_DIR
        self.full_access = full_access
        self._agent_dir_ref_rx = _agent_dir_ref_rx()

    @staticmethod
    def load(path: Optional[str] = None, full_access: Optional[bool] = None) -> "Policy":
        path = path if path is not None else settings().policy_file
        if full_access is None:
            full_access = bool(settings().full_access)
        deny, ask = list(DEFAULT_DENY), _default_ask(full_access)
        extra: Dict[str, Any] = {}
        if path:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            if "deny" in data:
                deny = [(str(x["pattern"]), str(x.get("reason") or "denied")) for x in data["deny"]]
            if "ask" in data:
                ask = [(str(x["pattern"]), str(x.get("reason") or "needs approval"),
                        str(x.get("scope") or EXTERNAL_SCOPE)) for x in data["ask"]]
            extra = data
        return Policy(deny, ask, extra.get("workspace", WORKSPACE),
                      tuple(extra.get("writable_extra", ["/tmp"])),
                      full_access=full_access)

    # ── paths ───────────────────────────────────────────────────────────────
    def _inside(self, p: str, roots: Tuple[str, ...]) -> bool:
        p = os.path.normpath(p if p.startswith("/") else os.path.join(self.workspace, p))
        return any(p == r or p.startswith(r + "/") for r in roots)

    def _rm_outside(self, cmd: str) -> bool:
        """`rm` of something outside the workspace (or of the workspace itself)."""
        for m in RM_RX.finditer(cmd):
            try:
                args = shlex.split(m.group(1))
            except ValueError:
                return True
            for a in args:
                if a.startswith("-"):
                    continue
                if "$" in a or "`" in a or a.startswith("~"):
                    return True
                norm = os.path.normpath(a if a.startswith("/") else os.path.join(self.workspace, a))
                if norm in ("/", self.workspace) or not self._inside(norm, self.writable):
                    return True
        return False

    # ── credential files ────────────────────────────────────────────────────
    def _secret_path(self, p: str) -> bool:
        """An agent-dir config file: by name, or a `token` in its name. Only
        the agent dir: `src/token.ts` in the workspace is ordinary code."""
        if not p:
            return False
        norm = os.path.normpath(p if p.startswith("/") else os.path.join(self.workspace, p))
        if not norm.startswith(self.agent_dir + "/"):
            return False
        b = os.path.basename(norm).lower()
        return bool(re.search(r"(?<![a-z0-9])token(?![a-z0-9])", b)) \
            or b in {n.lower() for n in AGENT_SECRET_NAMES}

    # ── MCP ─────────────────────────────────────────────────────────────────
    def _mcp_tool_part(self, tool: str) -> Optional[str]:
        """The tool part of a DIRECT mcp tool (`server_tool`), else None."""
        if tool == MCP_GATEWAY or tool.startswith("mcp__"):
            return None
        for pref in MCP_SERVERS:
            for sep in ("_", "__"):
                if tool.startswith(pref + sep):
                    return tool[len(pref) + len(sep):]
        return None

    def _is_mcp(self, tool: str) -> bool:
        return tool == MCP_GATEWAY or tool.startswith("mcp__") or self._mcp_tool_part(tool) is not None

    @staticmethod
    def _mcp_read(name: str) -> bool:
        # tool names mix separators (agentmemory: memory_search;
        # context7: get-library-docs) — split on both. A write verb in ANY
        # segment disqualifies the name (fail closed), then a read verb
        # admits it.
        segs = [s for s in re.split(r"[_\-]+", str(name or "").lower()) if s]
        if any(seg in MCP_WRITE_VERBS for seg in segs):
            return False
        return any(seg in MCP_READ_VERBS for seg in segs)

    def _mcp_call(self, name: str) -> Decision:
        if self._mcp_read(name):
            return Decision("allow")
        return Decision("ask", f"MCP write: {name or 'unknown tool'}", EXTERNAL_SCOPE)

    def _mcp_decision(self, tool: str, args: Dict[str, Any]) -> Decision:
        a = args if isinstance(args, dict) else {}
        if tool == MCP_GATEWAY:
            t = str(a.get("tool") or "")
            if t:
                return self._mcp_call(t)
            action = str(a.get("action") or "")
            if action in MCP_WRITE_ACTIONS:
                return Decision("ask", f"mcp {action}", EXTERNAL_SCOPE)
            if action in MCP_READ_ACTIONS or not action:
                return Decision("allow")   # status / server list / search / describe
            return Decision("ask", f"mcp unknown action: {action}", EXTERNAL_SCOPE)
        if tool.startswith("mcp__"):
            t = str(a.get("tool") or "")
            if not t:
                return Decision("ask", "mcp namespace call (no tool name)", EXTERNAL_SCOPE)
            return self._mcp_call(t)
        return self._mcp_call(self._mcp_tool_part(tool) or "")

    # ── private data (SPEC §83.2) ───────────────────────────────────────────
    def _mcp_server(self, tool: str, args: Dict[str, Any]) -> str:
        """The MCP server a call goes to ("" = no tool call, "?" = unknown)."""
        a = args if isinstance(args, dict) else {}
        if tool == MCP_GATEWAY or tool.startswith("mcp__"):
            t = str(a.get("tool") or "")
            if not t:
                return ""
            srv = str(a.get("server") or "") or (tool[len("mcp__"):] if tool.startswith("mcp__") else "")
            if srv:
                return srv
            for pref in MCP_SERVERS:
                if t.startswith(pref + "_"):
                    return pref
            return "?"
        for pref in MCP_SERVERS:
            if tool.startswith(pref + "_"):
                return pref
        return ""

    def reads_private(self, tool: str, args: Optional[Dict[str, Any]]) -> bool:
        """The call returns the owner's PRIVATE data: the brain / coding /
        agentmemory MCP servers (an unknown server counts: fail closed), the
        host tools and the project's artifacts (SPEC §145). Workspace files,
        context7 and codegraph do not."""
        if tool.startswith("host_"):
            return True
        if tool in ARTIFACT_TOOLS:
            # SPEC §145: the person's own documents, private for the guard
            return True
        if not self._is_mcp(tool):
            return False
        srv = self._mcp_server(tool, args or {})
        return bool(srv) and (srv in PRIVATE_MCP_SERVERS or srv not in MCP_SERVERS)

    def reaches_web(self, tool: str, args: Optional[Dict[str, Any]]) -> bool:
        """The call pulls text from OUTSIDE (the web, or an MCP server that is neither private nor local: its answer is written
        by third parties, so it can carry an injection). Used to keep such tools away from a Full-auto session that also holds
        the server's own tools."""
        if tool in EGRESS_TOOLS:
            return True
        if not self._is_mcp(tool):
            return False
        srv = self._mcp_server(tool, args or {})
        return bool(srv) and srv not in PRIVATE_MCP_SERVERS and srv not in LOCAL_MCP_SERVERS

    def _exfil_guard(self, tool: str, d: Decision, args: Optional[Dict[str, Any]] = None) -> Decision:
        """After a private read: outbound requests that can carry data ask.
        A plain `git fetch|pull` only downloads from the remote (it cannot carry
        the session's data out): it keeps its normal decision (SPEC §97.2)."""
        why = "this session has read private data (exfiltration guard)"
        if tool in EGRESS_TOOLS:
            return Decision("ask", f"{tool}: {why}", EXTERNAL_SCOPE, no_auto=True)
        if (tool == "bash" and d.reason == "git remote operation"
                and autorules.git_fetch_only(str((args or {}).get("command") or ""))):
            return d
        if tool == "bash" and d.action == "ask" and d.reason in EGRESS_REASONS:
            return Decision("ask", f"{d.reason}: {why}", EXTERNAL_SCOPE, no_auto=True, runner=d.runner)
        cmd = str((args or {}).get("command") or "")
        if tool == "bash" and cmd.strip() and not local_only(cmd, self.workspace):
            # V2-C2: a regex over bash is not a barrier. The agent can write
            # `/work/x.py` (write is allowed there) and run it, chain `tar
            # --checkpoint-action=exec`, … So after a private read ANY command
            # that is not provably local (read-only, or a plain file op with
            # validated arguments) asks, whatever the rules above matched.
            # an ask that was already there keeps its reason but is never auto-approved
            # (`rm ../x && python3 exfil.py` must not ride a mode's auto category)
            what = d.reason if d.action == "ask" else "shell command that may reach the network"
            return Decision("ask", f"{what}: {why}", EXTERNAL_SCOPE, no_auto=True, runner=d.runner)
        return d

    # ── decision ────────────────────────────────────────────────────────────
    def decide(self, tool: str, args: Optional[Dict[str, Any]],
               private_read: bool = False) -> Decision:
        """`private_read`: the session already read private data (full access
        only): outbound requests that can carry data then ask the phone."""
        d = self._decide(tool, args)
        if self.full_access and private_read and d.action != "deny":
            return self._exfil_guard(tool, d, args)
        return d

    def _decide(self, tool: str, args: Optional[Dict[str, Any]]) -> Decision:
        args = args or {}
        if tool in ("write", "edit"):
            p = str(args.get("path") or args.get("file_path") or "")
            if not p or not self._inside(p, self.writable):
                return Decision("deny", f"{tool} outside the workspace")
            if "/.git/" in "/" + os.path.normpath(p).lstrip("/") + "/":
                return Decision("deny", "direct writes into .git")
            return Decision("allow")
        p = str(args.get("path") or args.get("file_path") or "")
        if p and self._secret_path(p):
            return Decision("deny", "credential file (agent dir)")
        if tool != "bash":
            if tool in WEB_READ_TOOLS:
                return Decision("allow")
            if tool in ASK_TOOLS:
                return Decision("ask", ASK_TOOLS[tool], EXTERNAL_SCOPE)
            if self._is_mcp(tool):
                return self._mcp_decision(tool, args)
            if tool in ("read", "grep", "find", "ls"):
                return self._read_tool(tool, p)
            if tool == ADVISOR_TOOL:
                # SPEC §193: the person turned it on and picked its API model; it only reads the transcript
                return Decision("allow")
            if tool in GRAPH_TOOLS or tool in HOST_TOOLS or tool == HOST_ENABLE_TOOL or tool in FORGE_TOOLS \
                    or tool in BOARD_TOOLS or tool in BOARD_PLAN_TOOLS:
                # answered by the runner itself: graph = read-only, host_* =
                # gated in Manager._host (own previews + phone for write/exec),
                # merge_pr = always the phone in Manager._forge (SPEC §97)
                return Decision("allow")
            if self.full_access:
                # full access runs Pi's whole default toolset: anything not
                # recognised above is a phone tap (fail closed), not a pass
                return Decision("ask", f"unrecognised tool: {tool}", EXTERNAL_SCOPE)
            return Decision("allow")
        cmd = str(args.get("command") or "")
        for rx, why in self.deny:
            if rx.search(cmd):
                return Decision("deny", why)
        if self._agent_dir_ref_rx.search(cmd):
            return Decision("deny", "protected agent configuration directory")
        if self._rm_outside(cmd):
            return Decision("ask", "delete outside the workspace", EXTERNAL_SCOPE)
        if self.full_access and GIT_PUSH_RX.search(cmd) and not GIT_STASH_PUSH_RX.search(cmd):
            # no GitHub credential in the sandbox: the runner pushes after the tap
            return Decision("ask", "git push (performed by the runner)", EXTERNAL_SCOPE,
                            runner="git_push")
        if GIT_REMOTE_RX.search(cmd) and not GIT_STASH_PUSH_RX.search(cmd):
            return Decision("ask", "git remote operation", EXTERNAL_SCOPE)
        for rx, why, scope in self.ask:
            if rx.search(cmd):
                return Decision("ask", why, scope)
        return Decision("allow")

    def _in_agent_dir(self, p: str) -> bool:
        if not p:
            return False
        norm = os.path.normpath(p if p.startswith("/") else os.path.join(self.workspace, p))
        return norm.startswith(self.agent_dir + "/") or norm == self.agent_dir

    def _read_tool(self, tool: str, p: str) -> Decision:
        """The built-in local read tools (read/grep/find/ls): they only read.
        `grep` can dump file CONTENTS, so the agent dir is denied outright;
        `read` may open only its own instructions and the ERI skills (the
        credential/config files of the agent dir are denied); any other path
        outside the workspace is a phone tap in full access (the default
        regime keeps its historical pass-through: the sandbox is internal)."""
        if tool == "grep" and self._in_agent_dir(p):
            return Decision("deny", "protected agent configuration directory")
        if tool == "read":
            if p and self._in_agent_dir(p):
                norm = os.path.normpath(p if p.startswith("/") else os.path.join(self.workspace, p))
                rel = os.path.relpath(norm, self.agent_dir)
                if rel in AGENT_READ_SAFE or rel.startswith(AGENT_SKILLS_SUBDIR + os.sep):
                    return Decision("allow")
                return Decision("deny", "agent configuration file")
            if p and not self._inside(p, self.writable) and self.full_access:
                return Decision("ask", "read outside the workspace", EXTERNAL_SCOPE)
        return Decision("allow")
