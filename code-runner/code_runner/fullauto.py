"""The risk categories of a server command (SPEC §25.22, ticket #42).

`host_exec_class(cmd)` puts a `host_exec` that is not read-only in one of the
`asklist` categories; the session's mode then decides whether it asks:

- DEPENDENCY: stop / restart / recreate / delete one of the containers ERI
  Code runs on (`CODE_PROTECTED_CONTAINERS`): Full-auto refuses it («propose
  it instead»), the other modes ask;
- HOST_BOOT: anything under `/boot` (the server's boot device);
- HOST_PROTECTED_READ: a path of the secrets denylist in the command;
- HOST_UNCHECKED: what the check cannot see through — a command or process
  substitution, `$VAR`, a here-document, `eval`/`source`/`xargs`, inline
  interpreter code, a shell reading its script from a pipe;
- HOST_DESTRUCTIVE: `rm`/`rmdir`/`unlink`/`shred`/`truncate`, `find
  -delete|-exec`, `dd`/`mkfs`/partitioning, `reboot`/`shutdown`, `git
  clean|reset --hard|push…` on the server, `docker`/`podman`/`docker-compose`
  `rm`/`rmi`/`down`/`prune` (`volume rm`, `compose down`), a redirection to a
  device;
- HOST_EXEC: everything else.

`host_write_risk(path)`: a write under `/boot`. This is a guard against
MISTAKES and the obvious prompt injections, not a sandbox (an approved
shell can always obfuscate; a script the agent writes and runs is not read).
code-hostd runs the same check again for the approval ids `semiauto:…` /
`fullauto:…` (`hostd.handle`). Pure: no I/O (code-hostd passes a `resolve`
callback that asks Docker who a container reference is).
"""
from __future__ import annotations

import posixpath
import re
from typing import Callable, Iterable, List, Optional, Sequence, Tuple

from . import hostops, readonly

# programs that destroy data or stop the server
DESTRUCTIVE_PROGS = {
    "rm", "rmdir", "unlink", "shred", "srm", "wipe", "truncate",
    "dd", "mkfs", "mke2fs", "mkswap", "wipefs", "fdisk", "sfdisk", "gdisk", "sgdisk", "cfdisk", "parted",
    "blkdiscard", "lvremove", "vgremove", "pvremove",
    "reboot", "shutdown", "poweroff", "halt", "init", "telinit", "kexec",
}
# programs destructive only with some verbs
VERB_DESTRUCTIVE = {
    "zpool": {"destroy", "remove", "detach", "offline", "labelclear", "export", "split", "replace"},
    "zfs": {"destroy", "rollback", "rename", "promote"},
    "mdadm": {"--stop", "-S", "--remove", "-r", "--fail", "-f", "--zero-superblock", "--create", "-C"},
    "systemctl": {"reboot", "poweroff", "halt", "kexec", "rescue", "emergency", "suspend", "hibernate"},
}
DESTRUCTIVE_PREFIXES = ("mkfs.", "mkfs-")
CONTAINER_PROGS = {"docker", "podman", "docker-compose", "podman-compose", "nerdctl"}
CONTAINER_DESTRUCTIVE = {"rm", "rmi", "down", "prune"}
FIND_DESTRUCTIVE = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}
# git on the server: always destructive / outward subcommands, and those that
# are only with some arguments
GIT_ALWAYS = {"clean", "restore", "filter-branch", "filter-repo", "push", "prune"}
GIT_WITH = {
    "reset": {"--hard", "--merge", "--keep"},
    "checkout": {"--", "-f", "--force", ".", "-B"},
    "switch": {"-f", "--force", "--discard-changes", "-C"},
    "branch": {"-D", "-d", "--delete", "-M", "-f", "--force"},
    "stash": {"drop", "clear"},
    "worktree": {"remove", "prune"},
    "reflog": {"expire", "delete"},
    "gc": {"--prune", "--aggressive"},
    "update-ref": {"-d", "--stdin"},
    "tag": {"-d", "--delete", "-f", "--force"},
    "remote": {"remove", "rm", "set-url", "add"},
}
SHELLS = {"sh", "bash", "dash", "zsh", "ash", "ksh", "busybox"}
OPAQUE = {"eval", "source", ".", "exec", "xargs", "parallel", "watch", "su", "script", "expect"}
INTERPRETERS = {"python", "python3", "python2", "perl", "ruby", "node", "nodejs", "php", "lua", "deno", "bun"}
# `python -c`, `perl -pie`, `node -e|-p`, `php -r`: code on the command line
INLINE_LETTERS = set("ceEpr")
INLINE_LONG = {"--eval", "--print", "--command", "--run"}
# wrappers whose remaining words are the real command
WRAPPERS = {"sudo", "doas", "nohup", "nice", "ionice", "time", "stdbuf", "setsid", "env", "timeout", "chrt",
            "taskset", "flock", "unbuffer", "command", "builtin"}
BOOT = "/boot"
MAX_DEPTH = 3


def _norm(p: str) -> str:
    return posixpath.normpath(p) if p.startswith("/") else p


def _under_boot(p: str) -> bool:
    n = _norm(p.strip())
    return n == BOOT or n.startswith(BOOT + "/")


def host_write_risk(path: str) -> str:
    """Why Full-auto must still ask for a host_write of `path` ('' = it need not).
    `path`: the server path or its resolved runner form (`/host/boot/…`)."""
    if path and _under_boot(hostops._server_path(str(path))):
        return "a write under /boot (the server's boot device)"
    return ""


def _simple_risk(words: List[str], writes: List[str], depth: int) -> str:
    """A wrapper (`sudo -u x nice -n 5 rm …`) is checked at every word after
    it: the options of the wrappers are not modelled, so any later word that
    names a risky program counts (a false «ask» costs a tap)."""
    if words and posixpath.basename(words[0]) in WRAPPERS:
        for j in range(1, len(words)):
            why = _plain_risk(words[j:], [], depth)
            if why:
                return why
    return _plain_risk(words, writes, depth)


def _plain_risk(words: List[str], writes: List[str], depth: int) -> str:
    if not words:
        return ""
    for w in writes:
        if _under_boot(w):
            return "a write under /boot (the server's boot device)"
        if w.startswith("/dev/") and w not in ("/dev/null", "/dev/stdout", "/dev/stderr"):
            return f"a redirection to a device ({w})"
        if hostops.deny_reason(w):
            return "a write to a protected path (secrets denylist)"
    if readonly._ASSIGN_RX.match(words[0]):
        return "a variable assignment in front of the command (cannot be checked)"
    argv = words
    prog = posixpath.basename(argv[0])
    args = argv[1:]
    if prog in DESTRUCTIVE_PROGS or prog.startswith(DESTRUCTIVE_PREFIXES):
        return f"a destructive command on the server ({prog})"
    for a in argv:
        if a.startswith("/") or a.startswith("~") or a.startswith("."):
            if _under_boot(a):
                return "a command on /boot (the server's boot device)"
            if hostops.deny_reason(a) and a not in (".", ".."):
                return "a protected path (secrets denylist)"
    if prog in VERB_DESTRUCTIVE and any(a in VERB_DESTRUCTIVE[prog] for a in args):
        return f"a destructive command on the server ({prog})"
    if prog in OPAQUE:
        return f"{prog} runs a command that cannot be checked"
    if prog == "find" and any(a in FIND_DESTRUCTIVE for a in args):
        return "find with -delete/-exec on the server"
    if prog in CONTAINER_PROGS or (prog == "compose"):
        if any(a in CONTAINER_DESTRUCTIVE for a in args):
            return f"{prog} rm/rmi/down/prune (removes containers, images, volumes or networks)"
    if prog == "git":
        # the subcommand: the first word that is not an option (or the value of -C/-c)
        sub, i = "", 0
        while i < len(args):
            if args[i] in ("-C", "-c", "--git-dir", "--work-tree", "--namespace"):
                i += 2
                continue
            if not args[i].startswith("-"):
                sub = args[i]
                break
            i += 1
        rest = args[i + 1:] if sub else []
        if sub in GIT_ALWAYS or (sub in GIT_WITH and any(a in GIT_WITH[sub] for a in rest)):
            return f"git {sub} on the server"
    if prog in SHELLS:
        if prog == "busybox" and args:
            return _plain_risk(args, [], depth)
        if "-c" in args:
            i = args.index("-c")
            if i + 1 >= len(args):
                return "a shell without its command"
            return host_exec_risk(args[i + 1], depth + 1)
        if not [a for a in args if not a.startswith("-")]:
            return "a shell reading its commands from the input (cannot be checked)"
    if prog in ("awk", "gawk", "mawk"):
        if any(readonly._AWK_BAD.search(a) for a in args):
            return "awk running commands or writing files (cannot be checked)"
    elif prog in INTERPRETERS or re.match(r"^python3\.\d+$", prog):
        inline = any(a in INLINE_LONG or (a.startswith("-") and not a.startswith("--")
                                           and set(a[1:]) & INLINE_LETTERS) for a in args)
        if inline or not [a for a in args if not a.startswith("-")]:
            return f"inline {prog} code (cannot be checked)"
    return ""


def host_exec_risk(cmd: str, depth: int = 0) -> str:
    """Why Full-auto must still ask for this server command ('' = it need not)."""
    if depth > MAX_DEPTH:
        return "nested shells (cannot be checked)"
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True)
    except readonly.Unsafe as e:
        return f"cannot be checked ({e})"
    for simple in parts:
        why = _simple_risk([w.text for w in simple.words], simple.writes, depth)
        if why:
            return why
    return ""


# ── ERI Code's own dependencies (SPEC §25.22) ──────────────────────────────
# Stopping, recreating or deleting one of these mid-session cuts the branch
# ERI Code sits on: Full-auto refuses it («propose it instead»), the other
# modes ask. `CODE_PROTECTED_CONTAINERS` overrides the default names. A name
# is a container name OR a compose service: without `container_name` Compose
# calls the container `<project>-<service>-1`, which the name match covers
# (substring), and a reference by id or by another name is resolved through
# `resolve` (code-hostd: `docker inspect`, label com.docker.compose.service).
DEFAULT_PROTECTED = ("code-runner", "code-hostd", "code-egress", "code-docker-proxy", "brain-assist",
                     "llama-swap", "litellm")
DEP_VERBS = {"stop", "kill", "rm", "restart", "down", "pause", "rename", "recreate", "up", "create", "update",
             "--force-recreate", "disable", "mask"}
MAX_RESOLVE = 8                       # container references looked up per command
_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

Resolver = Callable[[str], Iterable[str]]


def _refs(words: List[str]) -> List[str]:
    """The words of a docker command that may name a container (not the
    program, not a verb, not an option)."""
    out = []
    for w in words:
        b = posixpath.basename(w)
        if b in CONTAINER_PROGS or w in DEP_VERBS or w.startswith("-") or w in ("compose", "container"):
            continue
        if _REF.match(w):
            out.append(w)
    return out


def dependency_risk(cmd: str, protected: Sequence[str] = DEFAULT_PROTECTED,
                    resolve: Optional[Resolver] = None) -> str:
    """Why this server command touches a container ERI Code depends on ('' = it does not).

    `resolve(ref)` returns the identities of a container reference (its name
    and its compose service label); without it only the names are matched."""
    names = [p.strip().lower() for p in protected if p and p.strip()]
    if not names:
        return ""
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True)
        simples = [[w.text for w in sp.words] for sp in parts]
    except readonly.Unsafe:
        simples = [str(cmd or "").split()]
    looked = 0
    for words in simples:
        low = [w.lower() for w in words]
        progs = {posixpath.basename(w) for w in low}
        if not progs & (CONTAINER_PROGS | {"compose", "systemctl", "service"}):
            continue
        if not set(low) & DEP_VERBS:
            continue
        hit = next((n for n in names for w in low if n in w), "")
        if hit:
            return f"{hit} is one of the services ERI Code runs on"
        if resolve is None or not progs & CONTAINER_PROGS:
            continue
        for ref in _refs(words):
            if looked >= MAX_RESOLVE:
                break
            looked += 1
            try:
                ids = {str(x).strip().lower().lstrip("/") for x in (resolve(ref) or ()) if x}
            except Exception:  # noqa: BLE001 - a lookup that fails matches nothing
                ids = set()
            hit = next((n for n in names if n in ids), "")
            if hit:
                return f"{ref} is {hit}, one of the services ERI Code runs on"
    return ""


def host_exec_class(cmd: str, protected: Sequence[str] = DEFAULT_PROTECTED,
                    resolve: Optional[Resolver] = None) -> Tuple[str, str]:
    """(category of `asklist`, why) of a server command that is not read-only."""
    from . import asklist
    why = dependency_risk(cmd, protected, resolve)
    if why:
        return asklist.DEPENDENCY, why
    why = host_exec_risk(cmd)
    if not why:
        return asklist.HOST_EXEC, ""
    if "/boot" in why:
        return asklist.HOST_BOOT, why
    if "protected path" in why:
        return asklist.HOST_PROTECTED_READ, why
    if "cannot be checked" in why or "without its command" in why:
        return asklist.HOST_UNCHECKED, why
    return asklist.HOST_DESTRUCTIVE, why
