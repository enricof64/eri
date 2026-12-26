# SPDX-License-Identifier: MPL-2.0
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
HOST_PROTECTED_WRITE = "host_protected_write"  # a write to a protected file: keys, CLI settings, shell/cron/boot/unit files, ERI control files, git hooks (`protectedwrite.py`)
EXFIL_KNOWN = "exfil_known"            # after a private read: to a host of the owner / a registry
EXFIL_UNKNOWN = "exfil_unknown"        # after a private read: anywhere else
DEPENDENCY = "dependency"              # stop/recreate/delete a container ERI Code depends on
HOST_SERVICE = "host_service"          # stop/restart/kill/up of a service that is not a dependency (SPEC §744)
HOST_DATA = "host_data"                # a write to a database through its CLI (SPEC §744)
HOST_MOVE = "host_move"                # mv/cp that moves or overwrites in a service folder (SPEC §744)
HOST_NET_WRITE = "host_net_write"      # a server command that sends data out, publishes or installs machine-wide (curl -X POST, scp, npm publish, pip install, gh pr merge…)
HOST_FILE_WRITE = "host_file_write"    # a server command that writes a file outside the session's worktree and /tmp (sed -i, tee, >, chmod…): no .bak, no undo
MCP_CODE_WRITE = "mcp_code_write"      # a write through the coding MCP (tickets, session journal): the code world, not personal data
HOST_OWN_REWRITE = "host_own_rewrite"  # rm / git reset --hard / checkout -- … confined to the session's OWN worktree: snapshotted first, undone from refs/eri/snapshots
# SPEC §855: the work Classic no longer interrupts. All four are auto in every mode (they are not in any ask list).
SANDBOX_LOCAL = "sandbox_local"        # a package install / one-shot runner / inline interpreter in the sandbox (no private read armed)
NET_READ = "net_read"                  # a plain GET (curl/wget) to a host the owner knows, no body, no upload
FORGE_READ = "forge_read"              # `gh pr view`, `gh issue list`…: a forge CLI that only reads
HOST_OWN = "host_own"                  # a server command or write confined to the session's OWN worktree (tests, build, lint, git add/commit)

CATEGORIES = (LOCAL, SANDBOX, CHILD_AGENT, MCP_WRITE, DELETE_OUTSIDE, GIT_REWRITE, PUSH_BRANCH, PUSH_DEFAULT,
              FORCE_PUSH, MERGE_DEFAULT, MERGE_OTHER, HOST_WRITE, HOST_EXEC, HOST_DESTRUCTIVE, HOST_UNCHECKED,
              HOST_BOOT, HOST_PROTECTED_READ, EXFIL_KNOWN, EXFIL_UNKNOWN, DEPENDENCY,
              HOST_PROTECTED_WRITE,
              HOST_SERVICE, HOST_DATA, HOST_MOVE, HOST_NET_WRITE, HOST_FILE_WRITE, MCP_CODE_WRITE, HOST_OWN_REWRITE, SANDBOX_LOCAL, NET_READ, FORGE_READ,
              HOST_OWN)
# SPEC §855: what Classic does without asking. Reads, work inside the session's own sandbox/worktree, and a git history
# rewrite (the worktree is snapshotted first, so it can be undone). Everything that leaves the worktree, changes a shared or
# production system, publishes, merges, spends or is hard to reverse still asks.
CLASSIC_FREE = frozenset({LOCAL, SANDBOX_LOCAL, NET_READ, FORGE_READ, HOST_OWN, GIT_REWRITE})
# what goes into the end-of-run summary when it ran without a tap (a read or the session's own work is not news)
RISKY = frozenset(CATEGORIES) - {LOCAL, NET_READ, FORGE_READ, HOST_OWN}

# ── the ask lists ──────────────────────────────────────────────────────────
ASK = {
    # every risky action; never reads / the session's own work / read-only commands / fetch (SPEC §855)
    "classic": frozenset(CATEGORIES) - CLASSIC_FREE,
    # the high-impact subset
    "semi_auto": frozenset({PUSH_DEFAULT, FORCE_PUSH, MERGE_DEFAULT, HOST_DESTRUCTIVE, HOST_UNCHECKED, HOST_BOOT,
                            HOST_PROTECTED_READ, HOST_PROTECTED_WRITE, EXFIL_UNKNOWN, DEPENDENCY, HOST_SERVICE, HOST_EXEC, HOST_DATA, HOST_MOVE,
                            HOST_NET_WRITE, HOST_FILE_WRITE, MCP_WRITE}),
    # nothing but data leaving towards an unknown host
    "full_auto": frozenset({EXFIL_UNKNOWN}),
}
BLOCK = {"full_auto": frozenset({DEPENDENCY})}
# Plan once its plan is approved (and the read-only flavour never gets here
# for writes: they are denied before) asks like Classic
ASK["plan"] = ASK["classic"]


RELAXED = frozenset({SANDBOX_LOCAL, NET_READ, FORGE_READ, HOST_OWN, GIT_REWRITE})


def relaxed() -> bool:
    """SPEC §855/§856: Classic's relaxation is on unless the operator (`CODE_CLASSIC_RELAXED=0`) or the person's own setting
    (`classic_params.relaxed`, for the session being decided) turns it off. Either one off = the old Classic."""
    import os
    from . import classic_params
    return (os.environ.get("CODE_CLASSIC_RELAXED", "1").strip().lower() not in ("0", "false", "no", "off")
            and classic_params.current().relaxed)


def verdict(mode: str, category: str) -> str:
    """auto | ask | block: the system default (`verdict_default`) under the person's own policy and ALWAYS under the floor
    (`approval_policy`): a category on the floor never runs without a tap for anyone, in any mode, policy or no policy."""
    from . import approval_policy
    pol = approval_policy.current()
    m = "classic" if mode == "plan" else mode          # Plan, once approved, asks like Classic
    if pol.invalid:
        # a policy that is in the session but not valid: no override, no admin; everything but a read asks (or stays blocked)
        base = verdict_default(mode, category)
        if base == "auto" and category not in approval_policy.NEVER_ASK_IN_AUTO and category not in CLASSIC_FREE:
            return "ask"
        return base
    if m in approval_policy.MODES:
        return {"allow": "auto", "ask": "ask", "deny": "block"}[
            approval_policy.effective_level(m, category, pol.overrides, pol.admin)]
    return verdict_default(mode, category)


def verdict_default(mode: str, category: str) -> str:
    if category in BLOCK.get(mode, ()):
        return "block"
    if category in RELAXED and mode in ("classic", "plan") and not relaxed():
        return "ask"
    return "ask" if category in ASK.get(mode, ASK["classic"]) else "auto"


def asks(mode: str) -> List[str]:
    """The ask list of a mode, in a stable order (the clients show it)."""
    return [c for c in CATEGORIES if verdict_default(mode, c) != "auto"]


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


# ── what a sandbox command does (SPEC §855) ─────────────────────────────
_NET_PROGRAMS = ("curl", "wget")
# anything that sends a body, uploads, changes the method, writes a file elsewhere or follows a proxy is not a plain GET
_NET_NOT_PLAIN = re.compile(
    r"(?i)(^|\s)(-X|--request|-d|--data[\w-]*|-F|--form|-T|--upload-file|--json|-m?POST|-I|--head|-o|-O|--output|--proxy|-x|-K|--config"
    r"|--post\d*|--method|--body-data|--body-file)(\s|=|$)|[;&|`$<>]")


def net_read_only(cmd: str, known: Iterable[str]) -> bool:
    """A single `curl URL` / `wget -qO- URL` that only fetches pages from hosts the owner knows (the forges, the registries,
    CODE_KNOWN_HOSTS): no body, no upload, no other method, no redirection, no chaining. Anything else asks."""
    c = str(cmd or "").strip()
    w = c.split()
    if not w or w[0] not in _NET_PROGRAMS or _NET_NOT_PLAIN.search(c.replace("-sSL", "").replace("-fsSL", "")):
        return False
    if REDIRECT_RX.search(c):
        return False
    hosts = hosts_in(c)
    if not hosts:
        return False
    known = list(known) + list(REGISTRIES) + list(FORGES)
    return all(known_host(h, known) for h in hosts)


_GH_READ = re.compile(
    r"^gh\s+(?:(?:pr|issue|run|release|workflow|repo|label|gist|cache|ruleset)\s+(?:view|list|status|diff|checks|watch)"
    r"|auth\s+status|--version|version)(?:\s+[\w./#:=@,-]+)*$")


def forge_read_only(cmd: str) -> bool:
    """`gh pr view 12`, `gh issue list --label x`: a forge CLI call that only reads. `gh api`, anything that creates, edits,
    merges, closes, comments or deletes, and any chaining or substitution asks."""
    c = str(cmd or "").strip()
    return bool(_GH_READ.match(c)) and not re.search(r"[;&|`$<>(){}\\]", c)
