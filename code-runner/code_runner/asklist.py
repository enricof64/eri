# SPDX-License-Identifier: AGPL-3.0-only
"""One capability set, a per-mode «ask list» (SPEC §25.22, ticket #42).

Classic, Semi-auto and Full-auto give the session the SAME capabilities
(the server tools, network, installs, MCP, push, PR, merge): the only
difference is which actions wait for the owner's tap. Every action that is
not plainly free (a read, local work, a read-only command) is first put in a
RISK CATEGORY by the runner (`sessions._decide`, `_host`, `_forge`), then
looked up here:

    verdict(mode, category) -> "auto" | "ask" | "block"

- `auto`: the runner approves it (logged as an `auto_approved` step, kept for
  the end-of-run summary when the category is risky); the automatic safety
  nets run first in every mode (a snapshot of the worktree before a history
  rewrite, a backup ref/tag before a force push, `.bak` + same inode for
  server config files).
- `ask`: the owner's phone.
- `block`: refused with «propose it instead» (Full-auto never stops, recreates
  or deletes the containers ERI Code itself depends on; in the other modes
  the owner may approve it on the phone).

Plan is read-only until its plan is approved (`modes.plan_decide`), then its
tasks run with Classic's list. Pure: no I/O.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence

# ── the categories ─────────────────────────────────────────────────────────
LOCAL = "local"                        # a sandbox-only effect (workspace-scoped ask rule)
SANDBOX = "sandbox_risky"              # installs / network / inline code / forge CLI / publish / unknown tool
CHILD_AGENT = "child_agent"            # pi-worker*, mesh messages
MCP_WRITE = "mcp_write"
DELETE_OUTSIDE = "delete_outside"      # rm outside /work (the sandbox's own files)
GIT_REWRITE = "git_rewrite"            # reset --hard, clean -f, checkout --, rebase (snapshot first)
PUSH_BRANCH = "push_branch"            # a branch that is not the default one
PUSH_DEFAULT = "push_default"          # the default branch (main/master)
FORCE_PUSH = "force_push"              # backup tag first
MERGE_DEFAULT = "merge_default"        # a PR into the default branch
MERGE_OTHER = "merge_other"
HOST_WRITE = "host_write"
HOST_EXEC = "host_exec"
HOST_DESTRUCTIVE = "host_destructive"  # rm, docker rm/volume rm/compose down, dd, mkfs, reboot…
HOST_UNCHECKED = "host_unchecked"      # a server command the check cannot see through
HOST_BOOT = "host_boot"                # a write / command under /boot
HOST_PROTECTED_READ = "host_protected_read"   # the secrets denylist of host_read/ls/exec
EXFIL_KNOWN = "exfil_known"            # after a private read: to a host of the owner / a registry
EXFIL_UNKNOWN = "exfil_unknown"        # after a private read: anywhere else
DEPENDENCY = "dependency"              # stop/recreate/delete a container ERI Code depends on
HOST_SERVICE = "host_service"          # stop/restart/kill/up of a service that is not a dependency (SPEC §744)
HOST_DATA = "host_data"                # a write to a database through its CLI (SPEC §744)
HOST_MOVE = "host_move"                # mv/cp that moves or overwrites in a service folder (SPEC §744)

CATEGORIES = (LOCAL, SANDBOX, CHILD_AGENT, MCP_WRITE, DELETE_OUTSIDE, GIT_REWRITE, PUSH_BRANCH, PUSH_DEFAULT,
              FORCE_PUSH, MERGE_DEFAULT, MERGE_OTHER, HOST_WRITE, HOST_EXEC, HOST_DESTRUCTIVE, HOST_UNCHECKED,
              HOST_BOOT, HOST_PROTECTED_READ, EXFIL_KNOWN, EXFIL_UNKNOWN, DEPENDENCY,
              HOST_SERVICE, HOST_DATA, HOST_MOVE)
# what goes into the end-of-run summary when it ran without a tap
RISKY = frozenset(CATEGORIES) - {LOCAL}

# ── the ask lists ──────────────────────────────────────────────────────────
ASK = {
    # every risky action; never reads / local work / read-only commands / fetch
    "classic": frozenset(CATEGORIES) - {LOCAL},
    # the high-impact subset
    "semi_auto": frozenset({PUSH_DEFAULT, FORCE_PUSH, MERGE_DEFAULT, HOST_DESTRUCTIVE, HOST_UNCHECKED, HOST_BOOT,
                            HOST_PROTECTED_READ, EXFIL_UNKNOWN, DEPENDENCY, HOST_SERVICE, HOST_DATA, HOST_MOVE}),
    # nothing but data leaving towards an unknown host
    "full_auto": frozenset({EXFIL_UNKNOWN}),
}
BLOCK = {"full_auto": frozenset({DEPENDENCY})}
# Plan once its plan is approved (and the read-only flavour never gets here
# for writes: they are denied before) asks like Classic
ASK["plan"] = ASK["classic"]


def verdict(mode: str, category: str) -> str:
    if category in BLOCK.get(mode, ()):
        return "block"
    return "ask" if category in ASK.get(mode, ASK["classic"]) else "auto"


def asks(mode: str) -> List[str]:
    """The ask list of a mode, in a stable order (the clients show it)."""
    return [c for c in CATEGORIES if verdict(mode, c) != "auto"]


# ── push targets ───────────────────────────────────────────────────────────
_FORCE = re.compile(r"^(-f|--force|--force-with-lease(=.*)?|--force-if-includes|-[a-zA-Z]*f[a-zA-Z]*)$")
_OPTS_OK = {"-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "--progress", "--no-progress",
            "--porcelain", "--no-verify"}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")


def push_target(words: Sequence[str], session_branch: str) -> Optional[tuple]:
    """(branch, force) of a plain `git push [opts] [origin] [refspec]`: the one
    branch the runner pushes HEAD to. None = anything else (several refs,
    tags, deletes, another remote, a source other than HEAD/the branch)."""
    w = list(words)
    if len(w) < 2 or w[0] != "git" or w[1] != "push":
        return None
    force, pos = False, []
    for a in w[2:]:
        if _FORCE.match(a):
            force = True
            continue
        if a.startswith("-"):
            if a not in _OPTS_OK:
                return None
            continue
        pos.append(a)
    if len(pos) > 2 or (pos and pos[0] != "origin"):
        return None
    if len(pos) < 2:
        return (session_branch, force) if session_branch else None
    ref = pos[1]
    if ref.startswith("+"):
        force, ref = True, ref[1:]
    src, _, dst = ref.partition(":")
    dst = dst or src
    if dst == "HEAD":                        # `git push origin HEAD`: the current (session) branch
        dst = session_branch
    if dst.startswith("refs/heads/"):
        dst = dst[len("refs/heads/"):]
    if src not in ("HEAD", session_branch, f"refs/heads/{session_branch}") or not _NAME.match(dst) \
            or ".." in dst or dst.startswith("refs/"):
        return None
    return dst, force


def push_category(target: Optional[tuple], default_branch: str) -> str:
    if target is None:
        return PUSH_DEFAULT                  # not understood: as high-impact as it gets
    branch, force = target
    if force:
        return FORCE_PUSH
    if branch in ("main", "master", (default_branch or "").strip()):
        return PUSH_DEFAULT
    return PUSH_BRANCH


# ── known destinations (the exfiltration guard of Semi-/Full-auto) ─────────
URL_RX = re.compile(r"(?i)\b(?:https?|wss?|ftp|git|ssh)://(?:[^@/\s'\"]+@)?([A-Za-z0-9.-]+)")
SCP_RX = re.compile(r"(?:^|\s)[A-Za-z0-9._-]+@([A-Za-z0-9.-]+):")
REDIRECT_RX = re.compile(r"(?i)proxy|--resolve|--connect-to|--dns-servers|--interface|\bhosts\b|\$|`")
REGISTRIES = ("pypi.org", "files.pythonhosted.org", "registry.npmjs.org")
FORGES = ("github.com", "api.github.com", "codeload.github.com", "objects.githubusercontent.com",
          "raw.githubusercontent.com")


def hosts_in(text: str) -> List[str]:
    t = str(text or "")
    return sorted({h.lower().rstrip(".") for h in URL_RX.findall(t) + SCP_RX.findall(t)})


def known_host(host: str, known: Iterable[str]) -> bool:
    h = (host or "").lower().rstrip(".")
    for k in known:
        k = (k or "").strip().lower().lstrip("*").lstrip(".")
        if k and (h == k or h.endswith("." + k)):
            return True
    return False


def exfil_category(reason: str, text: str, known: Iterable[str]) -> str:
    """After a private read: is this outbound request headed for a host the
    owner knows (their forge, a registry, CODE_KNOWN_HOSTS)? A request whose
    destination cannot be read from it (inline code, `nc host`) is unknown;
    an install without a URL goes to the registries."""
    known = list(known) + list(REGISTRIES) + list(FORGES)
    if REDIRECT_RX.search(str(text or "")):
        return EXFIL_UNKNOWN                 # a proxy / --resolve / --connect-to can send it anywhere
    hosts = hosts_in(text)
    if not hosts:
        return EXFIL_KNOWN if reason.startswith(("package install", "git push")) else EXFIL_UNKNOWN
    return EXFIL_KNOWN if all(known_host(h, known) for h in hosts) else EXFIL_UNKNOWN
