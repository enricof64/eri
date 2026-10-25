"""Fewer phone taps in the sandbox (SPEC §97.2): pure rules over a policy decision.

`policy.py` is the matrix shared with the `eri` CLI (rules.json, golden
vectors): on a person's own machine an install or `python -c` must keep
asking. The relaxations below exist only because the session runs in the
sandbox (no credential, only its workspace mounted, the runner pushes), so
they live here and are applied by the runner (`Manager._decide`), never by
the CLI:

- `git fetch` / `git pull` of a NAMED remote (or none): no approval in Ask
  and Auto. A URL, a `-c`/`--upload-pack` style option, `ext::` transports or
  anything chained make it ask as before.
- in Auto, `package install` (only when the registry egress is on,
  `CODE_AUTO_REGISTRY_EGRESS=1`) and `inline interpreter code` (`python -c`,
  `node -e`): a file `x.py` run by `python x.py` never asked anyway.
- in Auto, `git push` (performed by the runner) of the SESSION branch of a
  worktree session: no approval. Never the default branch, never a force
  push, never another branch or refspec.

None of them applies to a decision marked `no_auto` (the exfiltration guard
after a private read, SPEC §83.2): those keep asking.
"""
from __future__ import annotations

import re
import shlex
from typing import List, Optional

# options of fetch/pull that only change WHAT is fetched or how it is merged
_FETCH_OPTS = {
    "--all", "--prune", "-p", "--prune-tags", "-P", "--tags", "-t", "--no-tags", "-n", "--quiet", "-q",
    "--verbose", "-v", "--progress", "--no-progress", "--unshallow", "--update-shallow", "--force", "-f",
    "--ff-only", "--ff", "--no-ff", "--no-rebase",
    "--no-edit", "--stat", "--no-stat", "--set-upstream", "--dry-run", "--keep", "-k", "--append", "-a",
    "--multiple", "--jobs", "-j", "--depth", "--deepen", "--shallow-since",
}
_FETCH_VALUE_RX = re.compile(r"^--(depth|deepen|jobs|shallow-since)=[A-Za-z0-9:._-]{1,40}$")
# a remote or branch NAME: no URL (`://`, `host:path`, `user@`), no transport
_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_SHELL_META = set(";&|`$()<>\n\\'\"*?[]{}~!#")


def _words(cmd: str) -> Optional[List[str]]:
    """The words of ONE plain command (no shell syntax at all), else None."""
    if not cmd or any(ch in _SHELL_META for ch in cmd):
        return None
    try:
        return shlex.split(cmd)
    except ValueError:
        return None


def git_fetch_only(cmd: str) -> bool:
    """`git fetch|pull [options] [remote [branch...]]` and nothing else."""
    w = _words(cmd)
    if not w or len(w) < 2 or w[0] != "git" or w[1] not in ("fetch", "pull"):
        return False
    pending_value = False
    for a in w[2:]:
        if pending_value:
            if not re.match(r"^[A-Za-z0-9:._-]{1,40}$", a):
                return False
            pending_value = False
            continue
        if a.startswith("-"):
            if a in ("--jobs", "-j", "--depth", "--deepen", "--shallow-since"):
                pending_value = True
                continue
            if a not in _FETCH_OPTS and not _FETCH_VALUE_RX.match(a):
                return False
            continue
        if not _NAME_RX.match(a) or ".." in a or "::" in a or ":" in a or "@" in a:
            return False
    return not pending_value


_FORCE_RX = re.compile(r"^(-f|--force|--force-with-lease(=.*)?|--force-if-includes|--mirror|--all|--tags|"
                       r"--delete|-d|--prune|--follow-tags)$")
_PUSH_OPTS = {"-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "--progress", "--no-progress",
              "--porcelain", "--dry-run", "-n"}


def session_push_only(cmd: str, session_branch: str, default_branch: str) -> bool:
    """A `git push` that can only mean «push this session's branch»:
    no force, no other branch, no delete, a session branch that is not the
    default one. (The runner pushes HEAD to the session branch whatever the
    command says; this decides only whether it may do so without the phone.)"""
    br = (session_branch or "").strip()
    if not br or br in ("main", "master", (default_branch or "").strip()) or not _NAME_RX.match(br):
        return False
    w = _words(cmd)
    if not w or len(w) < 2 or w[0] != "git" or w[1] != "push":
        return False
    pos: List[str] = []
    for a in w[2:]:
        if _FORCE_RX.match(a):
            return False
        if a.startswith("-"):
            if a not in _PUSH_OPTS:
                return False
            continue
        pos.append(a)
    if len(pos) > 2:
        return False
    if pos and pos[0] != "origin":
        return False
    if len(pos) == 2:
        ref = pos[1]
        if ref.startswith("+"):
            return False
        ok = {br, "HEAD", f"HEAD:{br}", f"HEAD:refs/heads/{br}", f"{br}:{br}", f"refs/heads/{br}"}
        if ref not in ok:
            return False
    return True


# `ask` reasons of policy.py that an Auto session approves in the sandbox
AUTO_SANDBOX_REASONS = ("inline interpreter code",)
REGISTRY_REASONS = ("package install",)


def auto_sandbox_ok(reason: str, registries: bool) -> bool:
    """An `ask` decision Auto may approve by itself in the sandbox, also in
    full access (where policy.py scopes it `external`)."""
    return reason in AUTO_SANDBOX_REASONS or (registries and reason in REGISTRY_REASONS)
