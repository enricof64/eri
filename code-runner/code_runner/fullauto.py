# SPDX-License-Identifier: MPL-2.0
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
- HOST_SERVICE / HOST_DATA / HOST_MOVE (SPEC §744), what a plain command still
  does to the server's state: stop/restart/kill/up of a service, a write
  through a database CLI, a `mv`/`cp` that moves or overwrites in a service
  folder. They ask in Semi-auto and Classic (Full-auto never stops);
- HOST_EXEC: everything else.

The session's SCRATCH folder `/tmp/eri-code/<session>/` (0700, made by
code-hostd) is the one place where `rm` and `mv` need no tap: a file the
session made itself.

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
import shlex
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


SCRATCH_ROOT = "/tmp/eri-code"
_SID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def scratch_dir(session: str) -> str:
    """The session's scratch folder on the server ('' for an id that is not a plain name)."""
    sid = str(session or "")
    return f"{SCRATCH_ROOT}/{sid}" if _SID.match(sid) and ".." not in sid else ""


def _in_scratch(p: str, scratch: str) -> bool:
    n = _norm(p)
    return bool(scratch) and n.startswith("/") and (n == scratch or n.startswith(scratch + "/"))


def _scratch_only(operands: List[str], scratch: str, real: Optional[Callable[[str], str]]) -> bool:
    """Every operand is a path inside the scratch folder (the folder itself counts).
    A glob only in the last component; with `real` (code-hostd: the symlink-free
    path) the parent folder must really be inside it too."""
    if not scratch or not operands:
        return False
    if real and real(scratch) != scratch:
        return False                           # the folder itself became a link: nothing in it is the scratch
    for o in operands:
        if ".." in o.split("/") or not _in_scratch(o, scratch):
            return False                       # `link/..` is not what its text says once `link` is a symlink
        n = _norm(o)
        if re.search(r"[*?\[]", posixpath.dirname(n)):
            return False
        if real and n != scratch:
            parent = real(posixpath.dirname(n))
            if not (parent == scratch or parent.startswith(scratch + "/")):
                return False
    return True


def _operands(args: List[str], allowed: str) -> Optional[List[str]]:
    """The operands of `args` when every option is a cluster of the letters `allowed` (or `--`), else None."""
    ops: List[str] = []
    done = False
    for a in args:
        if done or not a.startswith("-") or a == "-":
            ops.append(a)
        elif a == "--":
            done = True
        elif a.startswith("--") or not set(a[1:]) <= set(allowed):
            return None
    return ops


def _under_boot(p: str) -> bool:
    n = _norm(p.strip())
    return n == BOOT or n.startswith(BOOT + "/")


def host_write_risk(path: str) -> str:
    """Why Full-auto must still ask for a host_write of `path` ('' = it need not).
    `path`: the server path or its resolved runner form (`/host/boot/…`)."""
    if path and _under_boot(hostops._server_path(str(path))):
        return "a write under /boot (the server's boot device)"
    return ""


def _simple_risk(words: List[str], writes: List[str], depth: int, env: Optional["_Env"] = None) -> str:
    """A wrapper (`sudo -u x nice -n 5 rm …`) is checked at every word after
    it: the options of the wrappers are not modelled, so any later word that
    names a risky program counts (a false «ask» costs a tap)."""
    if words and posixpath.basename(words[0]) in WRAPPERS:
        for j in range(1, len(words)):
            why = _plain_risk(words[j:], [], depth, env)
            if why:
                return why
    return _plain_risk(words, writes, depth, env)


class _Env:
    """What a check knows beyond the command: the session's scratch folder and, in
    code-hostd, a `real` that resolves symlinks."""

    def __init__(self, scratch: str = "", real: Optional[Callable[[str], str]] = None) -> None:
        self.scratch, self.real = scratch, real


def _simple_readonly(argv: List[str]) -> bool:
    """One simple command of a compound is a plain read (the host classifier says so)."""
    try:
        return bool(readonly.classify(shlex.join(argv), host=True, cwd="/"))
    except Exception:  # noqa: BLE001 - not provable: not a read
        return False


def _plain_risk(words: List[str], writes: List[str], depth: int, env: Optional["_Env"] = None) -> str:
    if not words:
        return ""
    env = env or _Env()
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
    if prog in ("rm", "rmdir", "unlink"):
        # the session's own scratch folder: its files may go without a tap (SPEC §744)
        ops = _operands(args, "frRvi")
        if ops and _scratch_only(ops, env.scratch, env.real):
            return ""
    if prog in DESTRUCTIVE_PROGS or prog.startswith(DESTRUCTIVE_PREFIXES):
        return f"a destructive command on the server ({prog})"
    reads_only = None
    for a in argv:
        if a.startswith("/") or a.startswith("~") or a.startswith("."):
            if _under_boot(a):
                if reads_only is None:
                    reads_only = _simple_readonly(argv)       # a look at /boot is not a change of it (SPEC §744)
                if reads_only:
                    continue
                return "a command on /boot (the server's boot device)"
            if hostops.deny_reason(a) and a not in (".", "..", "/dev/null"):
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
        inner = _exec_inner(args)
        if inner:
            # `docker exec app sh -c 'rm -rf /data'` is the command INSIDE: judged like one typed on the server
            if posixpath.basename(inner[0]) in SHELLS and "-c" in inner[1:] and inner.index("-c") + 1 < len(inner):
                return host_exec_risk(inner[inner.index("-c") + 1], depth + 1, env)
            return _simple_risk(inner, [], depth + 1, env)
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
            return host_exec_risk(args[i + 1], depth + 1, env)
        if not [a for a in args if not a.startswith("-")]:
            return "a shell reading its commands from the input (cannot be checked)"
    if prog in ("awk", "gawk", "mawk"):
        if any(readonly._AWK_BAD_HOST.search(a) for a in args):
            return "awk running commands or writing files (cannot be checked)"
    elif prog in INTERPRETERS or re.match(r"^python3\.\d+$", prog):
        inline = any(a in INLINE_LONG or (a.startswith("-") and not a.startswith("--")
                                           and set(a[1:]) & INLINE_LETTERS) for a in args)
        if inline or not [a for a in args if not a.startswith("-")]:
            return f"inline {prog} code (cannot be checked)"
    return ""


_EXEC_VALUE_OPTS = {"-u", "--user", "-w", "--workdir", "-e", "--env", "--env-file", "--detach-keys"}


def _exec_inner(args: List[str]) -> List[str]:
    """The command `docker [container] exec [options] CONTAINER COMMAND…` runs inside, [] when `args` is no exec."""
    k = 0
    while k < len(args) and args[k].startswith("-"):
        k += 2 if args[k] in ("-H", "--host", "-c", "--context", "--config", "--log-level") else 1
    if k < len(args) and args[k] in ("container", "compose"):
        k += 1
        while k < len(args) and args[k].startswith("-"):
            k += 2 if args[k] in ("-f", "--file", "-p", "--project-name", "--profile", "--env-file") else 1
    if k >= len(args) or args[k] != "exec":
        return []
    k += 1
    while k < len(args) and args[k].startswith("-"):
        k += 2 if args[k] in _EXEC_VALUE_OPTS else 1
    return args[k + 1:]            # args[k] is the container


def host_exec_risk(cmd: str, depth: int = 0, env: Optional[_Env] = None) -> str:
    """Why Full-auto must still ask for this server command ('' = it need not)."""
    if depth > MAX_DEPTH:
        return "nested shells (cannot be checked)"
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe as e:
        return f"cannot be checked ({e})"
    for simple in parts:
        why = _simple_risk([w.text for w in simple.words], simple.writes, depth, env)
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
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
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


# ── what a plain command still does to the server (SPEC §744) ──────────────
# service folders: what a service keeps its state in (a move there is not undone by `mv` back)
SERVICE_DIRS = re.compile(r"^/(?:mnt/[^/]+/appdata|mnt/[^/]+/system|srv/appdata|var/lib|etc|opt)(?:/|$)")
BACKUP_NAME = re.compile(r"(?i)\.(?:bak|backup|orig|old|save)(?:[.-]|$)|[-_.]\d{8}")
SERVICE_VERBS = {"stop", "restart", "kill", "pause", "up", "create", "recreate", "--force-recreate", "rename",
                 "update", "down"}
SYSTEMCTL_VERBS = {"stop", "restart", "kill", "disable", "mask", "reload", "try-restart", "reload-or-restart"}
KILLERS = {"kill", "pkill", "killall"}
_DOCKER_VALUE_OPTS = {"-f", "-p", "-H", "-c", "--file", "--project-name", "--context", "--env-file", "--profile",
                      "--host", "--project-directory"}
DML = re.compile(r"(?i)\b(?:insert|update|delete|drop|alter|create|truncate|replace\s+into|grant|revoke|vacuum|"
                 r"attach|reindex|copy|merge|upsert|rename)\b")
DB_CLIS = {"sqlite3", "psql", "mysql", "mariadb", "mongosh", "mongo", "redis-cli", "pg_restore"}
SQLITE_DOT_OK = {".tables", ".schema", ".headers", ".mode", ".databases", ".indexes", ".dbinfo", ".timer",
                 ".width", ".help", ".quit", ".separator", ".print", ".show", ".fullschema", ".header"}
REDIS_READ = {"GET", "MGET", "KEYS", "SCAN", "INFO", "TTL", "PTTL", "EXISTS", "TYPE", "LLEN", "LRANGE", "HGET",
              "HGETALL", "HLEN", "HKEYS", "SMEMBERS", "SCARD", "ZRANGE", "ZCARD", "DBSIZE", "PING", "STRLEN"}


# subcommands that never stop or start a service, whatever the words after them
_DOCKER_OTHER = {"exec", "run", "logs", "inspect", "ps", "images", "image", "pull", "build", "buildx", "cp", "top",
                 "stats", "events", "info", "version", "config", "ls", "port", "diff", "history", "save", "load",
                 "login", "logout", "search", "tag", "push", "import", "export", "commit", "wait", "attach",
                 "network", "volume", "system", "plugin", "secret", "stack", "swarm", "service", "node", "context",
                 "manifest", "trust", "scout", "convert", "watch"}


def _docker_verb(args: List[str]) -> str:
    """The first service verb of `docker [opts] [container|compose [opts]] VERB …`, unless an
    unrelated subcommand (exec, run, logs…) comes first. Option values are not modelled: a verb is any word
    of the list, so `--log-level debug stop x` and `compose --ansi never up` are found."""
    for a in args:
        if a.startswith("-"):
            continue
        if a in _DOCKER_OTHER:
            return ""
        if a in SERVICE_VERBS:
            return a
    return ""


def _service_risk(argv: List[str]) -> str:
    prog = posixpath.basename(argv[0])
    args = argv[1:]
    if prog in CONTAINER_PROGS or prog == "compose":
        verb = _docker_verb(args)
        if verb in SERVICE_VERBS:
            return f"{prog} {verb} (changes a running service)"
    elif prog == "systemctl" and any(a in SYSTEMCTL_VERBS for a in args):
        return "systemctl stop/restart/… of a service"
    elif prog == "service" and args and args[-1] in ("stop", "restart", "reload", "force-reload"):
        return "service stop/restart"
    elif prog in KILLERS and not any(a in ("-l", "-L", "-0", "-s0") for a in args):
        return f"{prog} (ends a process)"
    return ""


def _cli_data_risk(argv: List[str]) -> str:
    """`argv[0]` is a database CLI: does this call write (or can it, as far as we can see)?"""
    cli = posixpath.basename(argv[0])
    args = argv[1:]
    text = " ".join(args)
    if cli == "sqlite3":
        if "-readonly" not in args and "--readonly" not in args:
            return "sqlite3 without -readonly"
        pos = [a for a in args if not a.startswith("-")]
        if any(a.lstrip("-") in ("init", "cmd") for a in args):
            return "sqlite3 with -init/-cmd"             # its value is a dot-command or a script
        if len(pos) < 2 or DML.search(text):
            return "sqlite3 that writes or reads its commands from the input"
        if any(a.startswith(".") and a.split()[0] not in SQLITE_DOT_OK for a in pos[1:]):
            return "sqlite3 dot-command"
        return ""
    if cli == "psql":
        cmds = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-c", "--command")]
        cmds += [a.split("=", 1)[1] for a in args if a.startswith("--command=")]
        cmds += [a[2:] for a in args if a.startswith("-c") and len(a) > 2 and not a.startswith("--")]
        if not cmds or any(a in ("-f", "--file") or a.startswith("--file=") for a in args) \
                or any(DML.search(c) or "\\" in c or ";" in c.rstrip().rstrip(";") for c in cmds):
            return "psql that writes, runs a file or reads its commands from the input"
        return ""
    if cli in ("mysql", "mariadb"):
        cmds = [args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-e", "--execute")]
        if not cmds or any(DML.search(c) or "\\" in c or re.search(r"(?i)\bsource\b", c) for c in cmds):
            return f"{cli} that writes or reads its commands from the input"
        return ""
    if cli in ("mongosh", "mongo"):
        ev = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "--eval"]
        if not ev or any(re.search(r"(?i)\b(?:insert\w*|update\w*|delete\w*|drop\w*|remove|save|create\w*|"
                                   r"rename\w*|bulkWrite|replaceOne)\b", c) for c in ev):
            return f"{cli} that writes or runs a script"
        return ""
    if cli == "redis-cli":
        skip, cmd = False, ""
        for a in args:
            if skip:
                skip = False
            elif a in ("-h", "-p", "-a", "-n", "-u", "--user", "--pass"):
                skip = True
            elif not a.startswith("-"):
                cmd = a
                break
        if cmd.upper() not in REDIS_READ:
            return "redis-cli command that is not a plain read"
        return ""
    return f"{cli} (restores data)"


def _data_risk(argv: List[str], depth: int = 0) -> str:
    for k, w in enumerate(argv):
        if posixpath.basename(w) in DB_CLIS:
            return _cli_data_risk(argv[k:])
        if depth < 2 and " " in w:                       # `docker exec db sh -c "psql … -c '…'"`
            try:
                inner = shlex.split(w)
            except ValueError:
                inner = []
            if inner:
                why = _data_risk(inner, depth + 1)
                if why:
                    return why
    return ""


# ── what leaves the server, or cannot be taken back (policy review 2026-12) ─────────────────────────
# curl, parsed with its own option semantics (a short option may carry its value attached, `-d@file`; a cluster may hide one,
# `-sd x`; a long option may be abbreviated, `--data-b`). What is not recognised ASKS: it is on the floor (`host_net_write`).
_CURL_SEND_SHORT = set("dFT")               # data, form, upload: a body leaves the machine
_CURL_CRED_SHORT = set("uUEKxcb")           # credentials, certificates, a config file, a proxy, cookie jars: input the check cannot read
_CURL_VALUE_OK_SHORT = set("mHAeXorw")         # options that take a value and are harmless here (-X and -o are checked below)
_CURL_FLAG_OK_SHORT = set("sSfLkiIvg46NRq#")  # `-q`: no ~/.curlrc (the runner puts it first, see `harden_curl`); no -n (netrc), -G, -O
_CURL_SEND_LONG = ("data", "data-ascii", "data-binary", "data-raw", "data-urlencode", "form", "form-string", "upload-file", "json",
                   "post301", "post302", "post303", "get")
_CURL_CRED_LONG = ("user", "proxy-user", "cert", "key", "config", "proxy", "preproxy", "cookie", "cookie-jar", "netrc", "netrc-file",
                   "oauth2-bearer", "aws-sigv4", "pass", "cacert", "capath", "crlfile", "unix-socket", "connect-to", "resolve",
                   "interface", "dns-servers", "doh-url", "ftp-account", "variable", "expand-url")
_CURL_OK_LONG = ("silent", "show-error", "fail", "location", "insecure", "head", "include", "verbose", "compressed", "max-time",
                 "connect-timeout", "header", "request", "write-out", "output", "user-agent", "referer", "retry", "range",
                 "no-progress-meter", "fail-with-body", "ipv4", "ipv6", "globoff", "no-buffer", "http1.1", "http2", "limit-rate",
                 "proto", "proto-redir", "disable")
_CURL_LONG_VALUE = {"max-time", "connect-timeout", "header", "request", "write-out", "output", "user-agent", "referer", "retry",
                    "range", "limit-rate", "proto", "proto-redir"}
# what the runner puts right after `curl` before it signs the command: no default config file (`-q` must be the FIRST argument),
# and neither the transfer nor a redirect may leave http(s) (file:, gopher:, ftp:, …). code-hostd refuses an automatic id whose
# command is not in this form.
CURL_HARDEN = " -q --proto =http,https --proto-redir =http,https"
_CURL_HARDEN_WORDS = CURL_HARDEN.split()
_CURL_PROTO_OK = {"=http,https", "=https,http", "=http", "=https"}
_CURL_HOST_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")      # a bare name (a container on the network), never a number or a guess
_SAFE_OUT = ("/dev/null", "/tmp/")
_WGET_SEND = re.compile(r"^--(?:post-data|post-file|body-data|body-file|method)(?:=.*)?$")
_REMOTE_PROGS = {"ssh", "scp", "sftp", "rsync", "nc", "ncat", "netcat", "socat", "telnet", "ftp", "lftp", "rclone"}
_GH_WRITE = {("pr", "merge"), ("pr", "create"), ("pr", "close"), ("pr", "edit"), ("pr", "comment"), ("pr", "review"),
             ("issue", "create"), ("issue", "close"), ("issue", "edit"), ("issue", "comment"), ("issue", "delete"),
             ("release", "create"), ("release", "delete"), ("release", "edit"), ("release", "upload"),
             ("repo", "create"), ("repo", "delete"), ("repo", "edit"), ("repo", "fork"), ("workflow", "run"),
             ("secret", "set"), ("secret", "delete"), ("variable", "set")}


_LAN_RX = re.compile(r"^(localhost|127(\.\d{1,3}){3}|192\.168\.\d{1,3}\.\d{1,3}|10(\.\d{1,3}){3}|172\.(1[6-9]|2\d|3[01])(\.\d{1,3}){2})$")


def _lan_or_known(host: str) -> bool:
    from . import asklist
    return bool(_LAN_RX.match(host)) or asklist.known_host(host, list(asklist.REGISTRIES) + list(asklist.FORGES))


_FILE_WRITERS = {"tee", "chmod", "chown", "chgrp", "install", "ln", "touch", "mkdir", "setfacl", "chattr"}
_SCRATCH_OK = ("/tmp/", "/var/tmp/", "/dev/null", "/dev/stdout", "/dev/stderr")


def _file_write_risk(argv: List[str], writes: List[str], env: "_Env") -> str:
    """A command that changes a server file outside the session's own worktree (checked before: HOST_OWN) and outside /tmp, with
    no `.bak` and no undo (`host_write` makes a `.bak`; a command does not): `sed -i`, `tee`, `chmod`, a redirection `>`."""
    for w in writes:
        if not w.startswith(_SCRATCH_OK) and not _in_scratch(w, env.scratch):
            return f"a redirection to {w} (a file change without a backup)"
    prog = posixpath.basename(argv[0])
    args = argv[1:]
    ops = [a for a in args if not a.startswith("-")]
    if prog == "sed" and any(a == "-i" or a.startswith("-i") or (a.startswith("-") and not a.startswith("--") and "i" in a[1:])
                             or a.startswith("--in-place") for a in args):
        targets = [a for a in ops[1:]] or ops
    elif prog in _FILE_WRITERS:
        targets = ops
    else:
        return ""
    bad = [t for t in targets if t.startswith("/") and not t.startswith(_SCRATCH_OK) and not _in_scratch(t, env.scratch)]
    if bad or (targets and any(not t.startswith("/") for t in targets)):
        return f"{prog} on {(bad or targets)[0]} (a file change without a backup)"
    return ""


def _long_match(name: str, table: Tuple[str, ...]) -> Optional[str]:
    """The curl long option `name` (exact or an unambiguous abbreviation across ALL known options) in `table`, else None."""
    known = _CURL_SEND_LONG + _CURL_CRED_LONG + _CURL_OK_LONG
    if name in known:
        return name if name in table else None
    hits = [k for k in known if k.startswith(name)] if name else []
    if len(hits) == 1:
        return hits[0] if hits[0] in table else None
    if hits and all(h in table for h in hits):
        return hits[0]
    if hits and any(h in table for h in hits):
        return "ambiguous"
    return None


def _curl_url_risk(u: str) -> str:
    """Why this curl operand is not a plain http(s) URL to a host that is the LAN, a registry or a forge ('' = it is). Curl guesses
    a protocol from the host name when there is no scheme (`ftp.`, `dict.`, `ldap.` …) and takes `file:` / `gopher:` / URL
    globbing (`{a,b}`, `[1-9]`) at face value, so only an explicit, literal http(s) URL passes."""
    from urllib.parse import urlsplit
    if not re.match(r"(?i)^https?://", u) or re.search(r"[{}\\\[\]\s\x00-\x1f\x7f]", u):
        return f"curl {u[:50]} (not a literal http(s) URL)"
    try:
        sp = urlsplit(u)
        host, _port = (sp.hostname or "").lower(), sp.port
    except ValueError:
        return "curl: a URL the check cannot read"
    if not host or "@" in sp.netloc:
        return "curl: a URL with credentials or without a host"
    if not (_lan_or_known(host) or _CURL_HOST_NAME.match(host)):
        return f"curl to {host} (data towards a host that is not on the LAN, a registry or a forge)"
    return ""


def _curl_risk(args: List[str]) -> str:
    """'' when the curl call is a structured http(s) GET/HEAD: literal http(s) URLs to the LAN, a registry or a forge, no body, no
    credential or file-backed input, no file written (but /dev/null); else why. (The runner also hardens the command: `harden_curl`.)"""
    out_files: List[str] = []
    urls: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            urls.extend(args[i:])
            break
        if a.startswith("--"):
            name, eq, val = a[2:].partition("=")
            if _long_match(name, _CURL_SEND_LONG):
                return f"curl --{name} (sends a body)"
            if _long_match(name, _CURL_CRED_LONG):
                return f"curl --{name} (credentials, a config file, a proxy or a redirect the check cannot read)"
            full = _long_match(name, _CURL_OK_LONG)
            if not full or full == "ambiguous":
                return f"curl --{name} (an option the check does not know)"
            if full in _CURL_LONG_VALUE:
                if not eq:
                    if i >= len(args):
                        return "curl: an option without its value"
                    val, i = args[i], i + 1
                if val.startswith("@"):
                    return f"curl --{full} @file (a value read from a file)"
                if full == "write-out" and "%output" in val.lower():
                    return "curl --write-out %output{…} (writes a file)"
                if full == "request" and val.upper() not in ("GET", "HEAD"):
                    return f"curl --request {val[:20]} (a write to another system)"
                if full in ("proto", "proto-redir") and val not in _CURL_PROTO_OK:
                    return f"curl --{full} {val[:30]} (a protocol other than http(s))"
                if full == "output":
                    out_files.append(val)
                if full == "header" and val.startswith("@"):
                    return "curl --header @file (headers read from a file)"
            continue
        if a.startswith("-") and a != "-":
            cluster = a[1:]
            for k, ch in enumerate(cluster):
                rest = cluster[k + 1:]
                if ch in _CURL_SEND_SHORT:
                    return f"curl -{ch} (sends a body or a file)"
                if ch in _CURL_CRED_SHORT:
                    return f"curl -{ch} (credentials, a config file, a proxy or cookies the check cannot read)"
                if ch in _CURL_VALUE_OK_SHORT:
                    val = rest
                    if not val:
                        if i >= len(args):
                            return "curl: an option without its value"
                        val, i = args[i], i + 1
                    if val.startswith("@"):
                        return f"curl -{ch} @file (a value read from a file)"
                    if ch == "w" and "%output" in val.lower():
                        return "curl -w %output{…} (writes a file)"
                    if ch == "X" and val.upper() not in ("GET", "HEAD"):
                        return f"curl -X {val[:20]} (a write to another system)"
                    if ch == "o":
                        out_files.append(val)
                    break
                if ch in _CURL_FLAG_OK_SHORT:
                    continue
                return f"curl -{ch} (an option the check does not know)"
            continue
        urls.append(a)
    if not urls:
        return "curl without a URL"
    for u in urls:
        why = _curl_url_risk(u)
        if why:
            return why
    for o in out_files:
        if o != "/dev/null":                   # a path in /tmp can be a link planted to a file elsewhere: only the null device is free
            return f"curl -o {o[:60]} (writes a file)"
    return ""


def harden_curl(cmd: str) -> str:
    """The command with `CURL_HARDEN` right after every `curl` that starts a simple command (idempotent). Anything that cannot be
    tokenised is returned unchanged (it is classified as «cannot be checked» and never runs by itself)."""
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe:
        return str(cmd or "")
    ins: List[int] = []
    for simple in parts:
        w = simple.words
        if w and w[0].text == "curl" and [x.text for x in w[1:1 + len(_CURL_HARDEN_WORDS)]] != _CURL_HARDEN_WORDS:
            ins.append(w[0].end)
    out = str(cmd or "")
    for off in sorted(ins, reverse=True):
        out = out[:off] + CURL_HARDEN + out[off:]
    return out


def _net_write_risk(argv: List[str], hardened: bool = True) -> str:
    """A command that sends data out, publishes, or installs for the whole machine; '' when it does not (as far as seen).
    `hardened`: the runner could put `CURL_HARDEN` in front of this word (a curl behind a wrapper or inside `sh -c '…'` could not
    be: it is a risk, so it asks)."""
    prog = posixpath.basename(argv[0])
    args = argv[1:]
    if prog == "curl":
        if not hardened or posixpath.basename(argv[0]) != argv[0]:
            return "curl where it cannot be hardened (behind a wrapper, a path or a nested shell)"
        return _curl_risk(args)
    if prog in ("curl", "wget", "wget2"):
        # the exfiltration guard does not look at the server's own commands: a GET to a host that is not the LAN, a registry or
        # a forge can carry what an earlier read printed (`?k=…`), so it asks like a write
        for a in args:
            if a.startswith("-"):
                continue
            host = re.sub(r"^[a-z][a-z0-9+.-]*://", "", a, flags=re.I).split("/")[0].split("?")[0].rsplit("@", 1)[-1].split(":")[0].lower()
            if host and ("." in host or host == "localhost") and not _lan_or_known(host):
                return f"{prog} to {host} (data towards a host that is not on the LAN, a registry or a forge)"
    if prog in ("wget", "wget2") and any(_WGET_SEND.match(a) for a in args):
        return "wget that sends data (a write to another system)"
    if prog in _REMOTE_PROGS:
        return f"{prog} (data to or a command on another machine)"
    if prog == "gh":
        pos = [a for a in args if not a.startswith("-")]
        if tuple(pos[:2]) in _GH_WRITE:
            return f"gh {pos[0]} {pos[1]} (changes the forge)"
        if pos[:1] == ["api"] and any(a in ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input") for a in args):
            return "gh api that writes (changes the forge)"
        return ""
    if prog == "docker" and [a for a in args if not a.startswith("-")][:1] == ["push"]:
        return "docker push (publishes an image)"
    if prog in ("npm", "pnpm", "yarn", "bun"):
        pos = [a for a in args if not a.startswith("-")]
        if pos[:1] == ["publish"]:
            return f"{prog} publish (publishes a package)"
        if pos[:1] in (["install"], ["i"], ["add"]) and any(a in ("-g", "--global") for a in args):
            return f"{prog} install -g (changes the whole machine)"
    if prog in ("pip", "pip3", "uv") or re.match(r"^python3?(\.\d+)?$", prog):
        pos = [a for a in args if not a.startswith("-")]
        if prog.startswith("python"):
            if args[:2] == ["-m", "pip"] and "install" in args and "--target" not in args:
                return "pip install for the whole machine"
            if args[:2] == ["-m", "twine"]:
                return "twine (publishes a package)"
        elif pos[:1] == ["install"] and not any(a in ("--target", "-t", "-r", "--dry-run") or a.startswith("--target")
                                                for a in args) and "VIRTUAL_ENV" not in " ".join(args):
            return f"{prog} install (outside a virtual environment, changes the whole machine)"
    if prog in ("twine", "cargo") and (args[:1] == ["upload"] or args[:1] == ["publish"]):
        return f"{prog} {args[0]} (publishes a package)"
    if prog in ("apt", "apt-get", "apk", "dnf", "yum", "pacman", "brew") and any(a in ("install", "add", "-S", "upgrade", "remove") for a in args):
        return f"{prog} (changes the packages of the machine)"
    return ""


def _abs_in(p: str, cwd: Optional[str]) -> str:
    """The operand as an absolute path; a relative one with an unknown cwd stays relative."""
    if p.startswith("/"):
        return _norm(p)
    return _norm(posixpath.join(cwd, p)) if cwd else p


def _move_risk(argv: List[str], env: _Env, cwd: Optional[str] = "/") -> str:
    prog = posixpath.basename(argv[0])
    args = argv[1:]
    if prog not in ("mv", "cp"):
        return ""
    ops, tdir = [], ""
    skip = False
    for k, a in enumerate(args):
        if skip:
            skip = False
            tdir = a
        elif a in ("-t", "--target-directory"):
            skip = True
        elif a.startswith("--target-directory="):
            tdir = a.split("=", 1)[1]
        elif a.startswith("-") and a != "-":
            continue
        else:
            ops.append(a)
    if not ops:
        return ""
    paths = [_abs_in(p, cwd) for p in ops + ([tdir] if tdir else [])]
    unknown = [p for p in paths if not p.startswith("/")]
    if _scratch_only(paths, env.scratch, env.real):
        return ""
    def service(p: str) -> bool:
        """In a service folder, as written or once symlinks are resolved (code-hostd)."""
        return bool(SERVICE_DIRS.match(p) or (env.real and p.startswith("/") and SERVICE_DIRS.match(env.real(p))))

    if prog == "mv":
        hit = next((p for p in paths if service(p)), "")
        if hit:
            return f"mv in a service folder ({hit})"
        return "mv from a folder that is not known (after a relative cd)" if unknown else ""
    dest = _abs_in(tdir, cwd) if tdir else (_abs_in(ops[-1], cwd) if len(ops) > 1 else "")
    if not dest or not (service(dest) or not dest.startswith("/")):
        return ""
    if any(a in ("-n", "--no-clobber") or a.startswith("--update=none") for a in args):
        return ""
    if BACKUP_NAME.search(posixpath.basename(_norm(dest))):
        return ""
    return f"cp over a file in a service folder ({dest})"


def _state_class(cmd: str, env: _Env, depth: int = 0, cwd: Optional[str] = "/", top: bool = True) -> Tuple[str, str]:
    """(HOST_SERVICE | HOST_DATA | HOST_MOVE, why) of a command that passed the other checks, else ('', '')."""
    from . import asklist
    if depth > MAX_DEPTH:
        return "", ""
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe:
        return "", ""
    for simple in parts:
        words = [w.text for w in simple.words]
        starts = [0]
        if words and posixpath.basename(words[0]) in WRAPPERS:
            starts = list(range(len(words)))
        for j in starts:
            argv = words[j:]
            if not argv:
                continue
            prog = posixpath.basename(argv[0])
            if prog in SHELLS and "-c" in argv[1:] and argv.index("-c") + 1 < len(argv):
                cat, why = _state_class(argv[argv.index("-c") + 1], env, depth + 1, cwd, False)
                if cat:
                    return cat, why
            if prog == "cd":
                cargs = argv[1:]
                if len(cargs) == 1 and cargs[0].startswith("/"):
                    cwd = _norm(cargs[0])
                elif len(cargs) == 1 and cwd and not cargs[0].startswith(("-", "~", "$")):
                    cwd = _norm(posixpath.join(cwd, cargs[0]))
                else:
                    cwd = None                       # an unknown folder: a relative operand is not provably safe
                continue
            why = _data_risk(argv)
            if why:
                return asklist.HOST_DATA, why
            why = _net_write_risk(argv, hardened=top and j == 0)
            if why:
                return asklist.HOST_NET_WRITE, why
            why = _file_write_risk(argv, list(simple.writes) if j == 0 else [], env)
            if why:
                return asklist.HOST_FILE_WRITE, why
            inner = _exec_inner(argv[1:]) if prog in CONTAINER_PROGS or prog == "compose" else []
            if inner:
                # what runs INSIDE a container is judged like a command on the server (`docker exec app sh -c 'kill 1'`)
                text = inner[inner.index("-c") + 1] if (posixpath.basename(inner[0]) in SHELLS and "-c" in inner[1:]
                                                          and inner.index("-c") + 1 < len(inner)) else shlex.join(inner)
                cat, why = _state_class(text, env, depth + 1, "/", False)    # a container's own curl cannot be hardened by us: it asks
                if cat:
                    return cat, why
            why = _service_risk(argv)
            if why:
                return asklist.HOST_SERVICE, why
            why = _move_risk(argv, env, cwd)
            if why:
                return asklist.HOST_MOVE, why
    return "", ""


_SCRIPT_RUNNERS = re.compile(r"^(?:python[0-9.]*|bash|sh|dash|zsh|ash|ksh|node|nodejs|deno|bun|perl|ruby|php|lua|tclsh|Rscript|pwsh)$")
_WRITABLE_BY_AGENT = ("/tmp/", "/var/tmp/", "/dev/shm/")


def _scratch_script_risk(cmd: str, env: "_Env", cwd: str = "/", depth: int = 0) -> str:
    """The command RUNS a file from a folder the agent can fill (`python3 /tmp/x.py`, `/tmp/x`, `bash /var/tmp/x.sh`, a file in the
    session's scratch, a RELATIVE operand when the working directory is one of those, inside `sh -c '…'` too): whatever the script
    does is not in the command, so it is as unclassifiable as inline code. A working directory that is not known stays safe only
    when the operand is absolute."""
    if depth > MAX_DEPTH:
        return "nested shells (cannot be checked)"
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe:
        return ""
    here: Optional[str] = _norm(cwd) if cwd and cwd.startswith("/") else None

    def risky(path: str) -> bool:
        if path.startswith("/"):
            p = _norm(path)
        elif here is not None and not path.startswith(("~", "$")):
            p = _norm(posixpath.join(here, path))
        else:
            return False
        return (p + "/").startswith(_WRITABLE_BY_AGENT) or _in_scratch(p, env.scratch)

    for simple in parts:
        words = [w.text for w in simple.words]
        starts = [0]
        if words and posixpath.basename(words[0]) in WRAPPERS:
            starts += [j for j in range(1, len(words))
                       if posixpath.basename(words[j - 1]) in WRAPPERS or words[j - 1].startswith("-") or words[j - 1].isdigit()
                       or readonly._ASSIGN_RX.match(words[j - 1]) or (j >= 2 and words[j - 2].startswith("-"))]
        for j in starts:
            argv = words[j:]
            if not argv:
                continue
            prog = posixpath.basename(argv[0])
            if prog == "cd" and len(argv) == 2:
                here = _norm(argv[1] if argv[1].startswith("/") else posixpath.join(here, argv[1])) \
                    if (argv[1].startswith("/") or here is not None) and not argv[1].startswith(("-", "~", "$")) else None
                continue
            if prog in SHELLS and "-c" in argv[1:] and argv.index("-c") + 1 < len(argv):
                why = _scratch_script_risk(argv[argv.index("-c") + 1], env, here or "", depth + 1)
                if why:
                    return why
            cands = [argv[0]] if "/" in argv[0] else []              # a path invoked as a command (`./x`, `/tmp/x`); a bare name is PATH's
            if _SCRIPT_RUNNERS.match(prog):
                # EVERY operand, whatever it looks like (`python3 -W ignore /tmp/x`, `python3 -m pytest /tmp/x.py`, `bash x` in /tmp): the
                # interpreter's options and where its script starts are not modelled, so a doubt asks
                dd = False
                for a in argv[1:]:
                    if a == "--" and not dd:
                        dd = True                      # after `--` a dash-prefixed word is a FILE (`bash -- -job`)
                    elif dd or not a.startswith("-"):
                        cands.append(a)
            if any(risky(c) for c in cands):
                return "runs a file from a folder the agent writes (cannot be checked)"
    return ""


_ENV_DUMPERS = {"printenv", "export", "declare", "typeset", "set", "env"}


def _secret_read_risk(cmd: str, cwd: str = "") -> str:
    """A command that is not read-only, so it ran as plain `host_exec`, but whose output is a SECRET the docs promise asks: the
    environment of the process (`env`, `printenv`, `export -p`, `declare -p`, a bare `set`) or a word that names a path/pattern of the
    secrets denylist (`grep -r token /mnt/user/appdata`, `cat x < .env`). The read-only classifier refuses these (so they are not
    `readonly`); without this they fell through to HOST_EXEC and ran with no tap in Semi-auto. '' = nothing found."""
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True)
    except readonly.Unsafe:
        return ""
    base = _norm(cwd) if cwd and cwd.startswith("/") else "/"
    for sp in parts:
        argv = [w.text for w in sp.words]
        if not argv:
            continue
        prog = posixpath.basename(argv[0])
        rest = [a for a in argv[1:] if not readonly._ASSIGN_RX.match(a)]
        if prog in _ENV_DUMPERS and (prog != "env" or not [a for a in rest if not a.startswith("-")]) \
                and (prog != "set" or not rest):
            return "prints the process environment (a protected path: secrets)"
        if prog in ("rm", "rmdir", "unlink", "mv", "shred", "touch", "mkdir"):
            continue                               # removing / creating a file is not READING it (its own class decides)
        for t in argv[1:] + sp.reads:
            for cand in (t, t.split("=", 1)[1] if "=" in t else ""):
                if cand in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/stdin", "/dev/zero", "/dev/urandom"):
                    continue
                if cand and hostops.deny_reason(cand if cand.startswith("/") else posixpath.join(base, cand)) or \
                        cand and hostops.deny_reason(cand):
                    return f"{cand[:60]}: a protected path (secrets denylist)"
    return ""


def _protected_write_risk(cmd: str, cwd: str, real: Optional[Callable[[str], str]], protected: Sequence[str]) -> str:
    from . import protectedwrite
    return protectedwrite.exec_reason(cmd, cwd, real, protected)


def host_exec_class(cmd: str, protected: Sequence[str] = DEFAULT_PROTECTED,
                    resolve: Optional[Resolver] = None, session: str = "",
                    real: Optional[Callable[[str], str]] = None, cwd: str = "") -> Tuple[str, str]:
    """(category of `asklist`, why) of a server command that is not read-only.
    `session`: the scratch folder's owner; `real`: code-hostd's symlink resolver."""
    from . import asklist
    why = dependency_risk(cmd, protected, resolve)
    if why:
        return asklist.DEPENDENCY, why
    env = _Env(scratch_dir(session), real)
    why = host_exec_risk(cmd, 0, env)
    if not why:
        pwhy = _protected_write_risk(cmd, cwd, real, protected)
        if pwhy:
            return asklist.HOST_PROTECTED_WRITE, f"a protected file: {pwhy}"
        cat, swhy = _state_class(cmd, env, 0, _norm(cwd) if cwd and cwd.startswith("/") else "/")
        if cat:
            return cat, swhy
        why = _scratch_script_risk(cmd, env, cwd)
        if why:
            return asklist.HOST_UNCHECKED, why
        why = _secret_read_risk(cmd, cwd)
        return (asklist.HOST_PROTECTED_READ, why) if why else (asklist.HOST_EXEC, "")
    if "/boot" in why:
        return asklist.HOST_BOOT, why
    if "protected path" in why:
        return asklist.HOST_PROTECTED_READ, why
    if "cannot be checked" in why or "without its command" in why:
        return asklist.HOST_UNCHECKED, why
    return asklist.HOST_DESTRUCTIVE, why


# ── «approve for this session» of a command the check cannot see through ──
_NEVER_REMEMBER = re.compile(
    r"(?i)\b(?:rm|rmdir|dd|mkfs\w*|kill|pkill|killall|shred|truncate|reboot|shutdown|systemctl|service|docker|"
    r"podman|compose|git\s+push|find\b.*-delete|mv|cp|tee|install|ln|chmod|chown|rsync|sed\s+-\w*i\w*|"
    r"sqlite3?|psql|mysql|mariadb|mongosh?|redis-cli|pg_restore|pg_dump|ssh|scp|wget|nc|ncat)\b|/boot\b|"
    r"(?<![0-9&])>(?!&)(?!\s*/dev/null)")


def exec_signature(cmd: str) -> str:
    """What «approve for this session» of a server command covers: that very command
    (whitespace aside), as many times as the session repeats it."""
    import hashlib
    text = " ".join(str(cmd or "").split())              # the whole command, whitespace normalised: a code body
    progs = []                                           # that differs by one word is another command
    for seg in re.split(r"[;&|\n]+", text):
        w = seg.strip().split(None, 1)
        if w:
            progs.append(posixpath.basename(w[0]))
    h = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
    return f"{'+'.join(progs)[:60]}:{h}"


def rememberable(cmd: str) -> bool:
    """May the owner approve this command for the rest of the session (never something
    that deletes, kills, restarts or touches /boot, however it is written)?"""
    return not _NEVER_REMEMBER.search(str(cmd or ""))


def plain_read(cmd: str) -> bool:
    """A server command that, although the read-only classifier does not take it, only
    reads as far as can be seen: every simple command is a plain read or a database CLI
    that reads (`sqlite3 -readonly db 'select …'`). Such a command that ran by itself is not
    news in the end-of-run summary."""
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=False, status_ok=True)
    except readonly.Unsafe:
        return False
    for simple in parts:
        argv = [w.text for w in simple.words]
        if not argv:
            return False
        if posixpath.basename(argv[0]) in DB_CLIS:
            if _cli_data_risk(argv):
                return False
        elif not _simple_readonly(argv):
            return False
    return True
