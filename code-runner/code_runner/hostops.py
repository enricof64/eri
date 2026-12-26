# SPDX-License-Identifier: MPL-2.0
"""Host operations: the runner-side execution of the sandbox's host_* tools.

The sandbox sees only /work. The host side (code-hostd in production, the
runner itself in the legacy layout: see "Where it runs" below) sees the whole
server through HOST_ROOT.

    host_ls     list a directory on the server          (no approval; denylisted paths: approval)
    host_read   read a file on the server               (no approval; denylisted paths: approval)
    host_write  write a file on the server              (phone approval)
    host_exec   run a command on the server             (phone approval)

Approval happens in sessions._host (the same flow as the policy `ask`
decision: brain-assist forwards it to the phone, one biometric tap, single
use). This module executes, and builds what the approval card shows
(`approval_preview`: the diff of a write, the whole command of an exec).

Full root access through an APPROVED host_write / host_exec is intentional
(the owner runs root sessions on the server from ERI Code): nothing here
narrows what an approved op can do. The hardening is on the INSTANT,
no-approval reads (host_ls / host_read):

- Paths are resolved symlink by symlink INSIDE HOST_ROOT (`_resolve`):
  absolute link targets are re-rooted under HOST_ROOT (they mean the server's
  `/`, not the runner container's), `..` never climbs above HOST_ROOT. The
  denylist applies to the requested path AND the resolved one, so a symlink
  the sandbox plants in its /work (= a host folder) cannot launder a secret.
- Files are then opened component by component with O_NOFOLLOW from a
  HOST_ROOT directory fd (`_walk_open`), so a symlink swapped in after the
  check makes the op fail instead of being followed.
- /proc, /sys and /dev are not readable without approval (bind mounts are
  recursive: /host/proc/<pid>/environ is every container's environment).

The read denylist (DENY_* below, `deny_reason` is the single check) is
defence in depth against a prompt-injected model skimming credentials: what
host_read returns goes into the chat/step timeline, i.e. the conversation
store and the phone. It is a heuristic list, not a guarantee — a config file
with an inline password that matches none of the patterns IS readable.

Where it runs (SPEC §27.7). Two deployments of the same code:

- `nsenter` (production): this module runs inside `code-hostd`, a small
  privileged broker with `pid: host` and NO bind mount of `/`. File ops use
  HOST_ROOT=/proc/1/root (the host's root as seen by PID 1, in the host's own
  mount namespace: no private copies of the host's data mounts are pinned,
  so e.g. an Unraid array stop is not blocked), and a command runs through `nsenter -t 1 -m -u -i -n -p`
  i.e. in the host's namespaces with REAL paths (/etc/hosts, /srv/...),
  the host network and the host's docker CLI/socket. The runner talks to it
  over a unix socket (`hostd.py`) and holds no host access itself.
- `local` (legacy/dev): the runner itself with the server root bind-mounted
  at HOST_ROOT=/host; a command runs inside the runner container, so the
  server's /etc/hosts is /host/etc/hosts, and DOCKER_HOST is the real socket
  mounted at /run/host-docker.sock.

Either way the command gets a minimal environment (PATH, HOME=/root, LANG,
TERM, DOCKER_HOST), not the caller's own (which holds its tokens), and a
timed-out command is killed with its whole process group.
"""
from __future__ import annotations

import difflib
import errno
import os
import re
import signal
import stat
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

from . import hostplatform

# The server's `/` as seen by this process: /host (runner, legacy bind) or
# /proc/1/root (code-hostd). NOT `CODE_HOST_ROOT`: that is config.host_root
# (the projects dir on the Docker host), a different thing.
HOST_ROOT = os.environ.get("CODE_SERVER_ROOT", "/host").rstrip("/") or "/"
# How host_exec runs: `local` (sh -c in this container, server root at
# HOST_ROOT) or `nsenter` (in the host's namespaces, real paths; needs
# `pid: host` + privileged, i.e. code-hostd).
EXEC_MODE = (os.environ.get("CODE_HOST_EXEC", "local").strip().lower() or "local")
NSENTER = ("nsenter", "--target", "1", "--mount", "--uts", "--ipc", "--net", "--pid", "--")
# `cd` inside the host's mount namespace (nsenter -w resolves the directory
# BEFORE entering it), cwd and command passed as positional args: no quoting.
NSENTER_WRAP = 'cd -- "$1" || exit 125; shift; exec /bin/sh -c "$1"'
MAX_READ = 60000        # max bytes returned by host_read
MAX_LIST = 800          # max entries returned by host_ls
MAX_OUT = 24000         # stdout clipped (tail) per exec
MAX_ERR = 6000          # stderr clipped (tail) per exec
EXEC_TIMEOUT = 600      # hard cap (s) for host_exec
DEFAULT_TIMEOUT = 120   # default (s) for host_exec
MAX_LINKS = 40          # symlinks followed while resolving one path (like the kernel's ELOOP)

# approval card (brain-assist stores the push body clipped at 1000 chars)
PREVIEW_LINES = 40      # diff / new-file lines shown
PREVIEW_CHARS = 700     # total characters of the preview
PREVIEW_LINE_CHARS = 200
PREVIEW_MAX_FILE = 2_000_000   # bigger current files: no diff, sizes only
EXEC_PREVIEW_CHARS = 4000      # an exec's command is shown whole up to this (the tail is where a payload sits)
REASON_CHARS = 160

PATH_ENV = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Compose file pattern: docker-compose.yml, compose.yaml, docker-compose.prod.yml, etc.
COMPOSE_RX = re.compile(r"^(docker-)?compose(\.[A-Za-z0-9_-]+)?\.ya?ml$", re.I)
# SPEC §25.22: every server CONFIG file gets the automatic `.bak-<date>` too
# (compose files since §27, now also configs), in every mode
CONFIG_RX = re.compile(r"(\.(ya?ml|json|jsonc|toml|ini|conf|cfg|cnf|env|properties|xml|service|timer|rules|"
                       r"cron|plist)|^(Caddyfile|Dockerfile|nginx\.conf|crontab|\.env(\..+)?))$", re.I)


def backed_up(name: str) -> bool:
    """The file gets a `.bak-<date>` copy before a host_write changes it."""
    return bool(COMPOSE_RX.match(name) or CONFIG_RX.search(name))

# Forbidden exec commands: guard rails against mistakes and prompt injection, not a sandbox
# (an approved shell can always obfuscate, but we prevent the obvious ones).
FORBIDDEN_EXEC = [
    (re.compile(r"\bdocker\b[^\n;|&(`$]*\bprune\b"),
     "docker prune is never run from ERI Code (it deletes images, volumes or caches of every project)"),
    # Match mount/umount/losetup only as command words: at start or after command separators (with proper boundaries)
    (re.compile(r"(?:^|;|&&|\||&|\(|`|\$\()[\s]*(?:sudo[\s]+)?(?:u?mount|losetup)(?:[\s]|;|&&|\||&|\)|`|$)"),
     "mount/umount/losetup are never run from ERI Code"),
]


def forbidden_reason(cmd: str) -> str:
    """Why a command is forbidden to exec, or '' if allowed."""
    for regex, reason in FORBIDDEN_EXEC:
        if regex.search(cmd):
            return reason
    return ""


# ── read denylist (host_ls / host_read without approval) ──────────────────
# Matching is case-insensitive, on the server path (no HOST_ROOT prefix),
# applied to the requested path AND to its symlink-resolved form.
# Whole trees (the path itself or anything below).
# Core (/proc, /sys, /dev) + the host platform profile (ERI_HOST_PLATFORM,
# apps/eri-cli/core/policy/platforms.json): e.g. the host's SSH and TLS keys.
DENY_TREES = hostplatform.PROFILE.read_deny_trees
# Path components (exact match) anywhere in the path.
DENY_COMPONENTS = (".ssh", "secrets", ".aws", ".docker", ".gnupg", ".password-store",
                   "credentials", "wireguard",
                   # per-user tool state: CLIs keep their sign-in (an OAuth token, an API key) in a dotted config or data
                   # directory of the home, whatever the tool is called, so the whole directory is protected, not a list of tools
                   ".config", ".local", ".kube", ".azure", ".cargo", ".npm", ".claude", ".codex", ".pi", ".cursor")
# File-name suffixes (last component).
DENY_SUFFIXES = (".env", ".pem", ".key", ".crt", ".p12", ".pfx", ".gpg", ".kdbx", ".jks",
                 ".keystore")
# File-name prefixes (last component): .env, .env.local, .envrc, id_rsa.pub, ...
DENY_NAME_PREFIXES = (".env", "id_rsa", "id_ed", "id_ecdsa", "id_dsa", "authorized_keys",
                      "known_hosts")
# Substrings of the file name (last component): litellm-eri-token, client_secret.json,
# smbpasswd, passwd, .htpasswd, credentials.json, ... (also blocks e.g. tokens.py:
# read source code through the sandbox's /work, or with an approved host_exec).
DENY_NAME_SUBSTRINGS = ("token", "secret", "passw", "credential")
# File names (last component, exact).
DENY_NAMES = ("shadow", "gshadow", "master.passwd", ".dockerenv", "rclone.conf", ".netrc",
              ".git-credentials", ".pgpass", "acme.json", "env_file",
              # tool configuration that carries a sign-in or an API key: package registries, a CLI's own state file,
              # the settings file of a media/download app (an API key in plain XML), a proxy's provider configuration
              ".npmrc", ".pypirc", ".yarnrc", ".claude.json", "config.xml")
# (directory component, file name) pairs: a file that is harmless elsewhere but holds provider keys in this tool's folder
DENY_PAIRS = (("litellm", "config.yaml"), ("litellm", "config.yml"))
# database files and ssh folders of the assistant's OWN state (sessions, tokens, personal data) are protected in its folder; a service's database
# elsewhere stays readable on purpose (the read-only sqlite forms of `pyreadonly`, `cp x.db x.db.bak`). The general answer for a
# file nobody listed is the allowlist of read roots (`CODE_HOST_READ_ROOTS`).
DENY_DB_DIRS = ("brain-assist", "eri-brain", "eri-code", "code-runner")
DB_SUFFIXES = (".db", ".db3", ".sqlite", ".sqlite3", "-wal", "-shm", "-journal")
# Writes (even approved) are refused here: device/kernel filesystems (unchanged
# since §27; now also checked on the symlink-resolved target).
WRITE_DENY_TREES = ("/dev", "/proc", "/sys")


class HostPathError(Exception):
    """A path that cannot be resolved/opened safely (message for the model)."""


class ProtectedPath(HostPathError):
    """A read of a denylisted path: possible only with the owner's approval
    (SPEC §27.8; the runner asks, then calls again with `approved`)."""


def _parts(p: str) -> List[str]:
    return [c for c in p.split("/") if c and c != "."]


def _under(p: str, trees: Tuple[str, ...]) -> str:
    low = ("/" + "/".join(_parts(p))).lower()
    for t in trees:
        if low == t or low.startswith(t + "/"):
            return t
    return ""


# Kernel files that only describe the machine (memory, load, cpu): READING them is a read like any other. Read path only
# (`read_deny_reason`): the write checks keep `deny_reason`. NOT `environ`, `cmdline`, `mem`, `kcore`, `maps`, `fd/`,
# per-pid anything, nothing writable (`/proc/sys/*`, pressure triggers), `/sys` firmware or keys.
SAFE_KERNEL_FILES = frozenset({
    "/proc/meminfo", "/proc/cpuinfo", "/proc/loadavg", "/proc/uptime", "/proc/version", "/proc/vmstat", "/proc/stat",
    "/proc/diskstats", "/proc/swaps", "/proc/partitions", "/proc/filesystems"})


def read_roots() -> Tuple[str, ...]:
    """The OPTIONAL allowlist of read roots (`CODE_HOST_READ_ROOTS`, comma-separated absolute paths). Empty = off (the denylist
    alone decides). When set, a path outside every root needs the owner's approval, whatever the denylist says: the fail-closed
    design for a file nobody has listed yet."""
    out = []
    for r in os.environ.get("CODE_HOST_READ_ROOTS", "").split(","):
        r = r.strip()
        if r.startswith("/"):
            out.append(("/" + "/".join(_parts(r))).lower())
    return tuple(out)


def read_deny_reason(p: str) -> str:
    """`deny_reason` for a path that is only going to be READ."""
    if ".." not in _parts(p) and "/" + "/".join(_parts(p)).lower() in SAFE_KERNEL_FILES:
        return ""
    why = deny_reason(p)
    roots = read_roots()
    if not why and roots and not _under(p, roots):
        return "outside the allowed read roots"
    return why


def deny_reason(p: str) -> str:
    """Why a server path is not readable without approval ('' = readable)."""
    t = _under(p, DENY_TREES)
    if t:
        return t
    low = [x.lower() for x in _parts(p)]
    if not low:
        return ""
    name = low[-1]
    for c in DENY_COMPONENTS:
        if c in low:
            return c
    for comp, fname in DENY_PAIRS:
        if name == fname and comp in low[:-1]:
            return f"{comp}/{fname}"
    if name in DENY_NAMES:
        return name
    if any(c in low[:-1] for c in DENY_DB_DIRS):
        if name.endswith(DB_SUFFIXES):
            return "assistant database"
        if "ssh" in low[:-1]:
            return "assistant ssh folder"
    for sfx in DENY_SUFFIXES:
        if name.endswith(sfx):
            return sfx
    for pre in DENY_NAME_PREFIXES:
        if name.startswith(pre):
            return pre
    for sub in DENY_NAME_SUBSTRINGS:
        if sub in name:
            return sub
    return ""


def _server_path(p: str) -> str:
    """The path on the SERVER (no HOST_ROOT prefix). Accepts both forms:
    the bare server path (/etc/...) and the runner path (/host/etc/...)."""
    p = "/" + (p or "/").strip().lstrip("/")
    p = "/" + os.path.normpath(p).lstrip("/")
    if HOST_ROOT != "/" and (p == HOST_ROOT or p.startswith(HOST_ROOT + "/")):
        p = p[len(HOST_ROOT):] or "/"
    return p


def _on_host(sp: str) -> str:
    """Runner path of a server path (a pure string join)."""
    rel = "/".join(_parts(sp))
    if HOST_ROOT == "/":
        return "/" + rel
    return HOST_ROOT + ("/" + rel if rel else "")


def _resolve(sp: str, strict: bool = True) -> str:
    """Resolve every symlink of a server path INSIDE HOST_ROOT.

    Walks the components with lstat: a relative link target continues from
    the link's directory, an absolute one restarts from the server root
    (HOST_ROOT), `..` at the root stays at the root — the result never
    leaves HOST_ROOT. `strict=False` lets the tail not exist (writes): missing
    components are kept literally. Returns a symlink-free server path (as of
    now: `_walk_open` re-checks at open time)."""
    todo = _parts(sp)
    out: List[str] = []
    links = 0
    while todo:
        c = todo.pop(0)
        if c == "..":
            if out:
                out.pop()
            continue
        cand = _on_host("/" + "/".join(out + [c]))
        try:
            st = os.lstat(cand)
        except FileNotFoundError:
            if strict:
                raise HostPathError(f"no such file or directory on the server: {sp}")
            out.append(c)
            continue
        except NotADirectoryError:
            raise HostPathError(f"not a directory on the server: /{'/'.join(out)}")
        if stat.S_ISLNK(st.st_mode):
            links += 1
            if links > MAX_LINKS:
                raise HostPathError(f"too many levels of symbolic links: {sp}")
            tgt = os.readlink(cand)
            if tgt.startswith("/"):
                out = []                 # absolute: the SERVER's root, re-rooted
            todo = _parts(tgt) + todo
            continue
        out.append(c)
    return "/" + "/".join(out)


def _walk_open(rp: str, flags: Optional[int] = None, mkdirs: bool = False,
               mode: int = 0o666) -> int:
    """Open a resolved server path from a HOST_ROOT dir fd, one component at
    a time, never following a symlink. `flags=None` opens it as a directory.
    Returns an fd (the caller closes it). FileNotFoundError/PermissionError
    propagate; a component that is (now) a symlink raises HostPathError."""
    parts = _parts(rp)
    if flags is not None and not parts:
        raise HostPathError("the server root is a directory")
    dflags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(HOST_ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for c in (parts if flags is None else parts[:-1]):
            try:
                nfd = os.open(c, dflags, dir_fd=fd)
            except FileNotFoundError:
                if not mkdirs:
                    raise
                try:
                    os.mkdir(c, 0o777, dir_fd=fd)
                except FileExistsError:
                    pass
                nfd = os.open(c, dflags, dir_fd=fd)
            os.close(fd)
            fd = nfd
        if flags is None:
            ret, fd = fd, -1
            return ret
        return os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_CLOEXEC, mode, dir_fd=fd)
    except OSError as e:
        if e.errno in (errno.ELOOP, errno.ENOTDIR):
            raise HostPathError(f"{rp}: a path component is a symlink or not a directory "
                                "(changed while being accessed?); refused") from e
        raise
    finally:
        if fd >= 0:
            os.close(fd)


def _readable(p: str, approved: bool = False) -> Tuple[str, str]:
    """(server path, resolved server path) for a read, or ProtectedPath when
    the requested or the resolved path is denied and the read was not
    approved by the owner."""
    sp = _server_path(p)
    bad = read_deny_reason(sp)
    if bad and not approved:
        raise ProtectedPath(f"read blocked: {p} matches the secrets denylist ({bad!r}); "
                            "it needs the owner's approval")
    rp = _resolve(sp)
    bad = read_deny_reason(rp)
    if bad and not approved:
        raise ProtectedPath(f"read blocked: {p} resolves to {rp}, which matches the secrets "
                            f"denylist ({bad!r}); it needs the owner's approval")
    return sp, rp


def op_ls(req: Dict[str, Any], approved: bool = False) -> Dict[str, Any]:
    p = str(req.get("path") or "/")
    try:
        sp, rp = _readable(p, approved)
        dfd = _walk_open(rp)
    except ProtectedPath as e:
        return {"ok": False, "error": str(e), "protected": True}
    except HostPathError as e:
        msg = str(e)
        return {"ok": False, "error": f"no such directory on the server: {p}"
                if msg.startswith("no such") else msg}
    except FileNotFoundError:
        return {"ok": False, "error": f"no such directory on the server: {p}"}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except OSError as e:
        return {"ok": False, "error": f"{p}: {e}"}
    try:
        lines: List[str] = []
        total = 0
        with os.scandir(dfd) as it:
            for e in it:
                total += 1
                if len(lines) >= MAX_LIST:
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        lines.append(f"d  {e.name}/")
                    elif e.is_symlink():
                        lines.append(f"l  {e.name} -> {os.readlink(e.name, dir_fd=dfd)[:120]}")
                    else:
                        lines.append(f"-  {e.stat(follow_symlinks=False).st_size:>10}  {e.name}")
                except OSError:
                    lines.append(f"?  {e.name}")
        where = p + (f" (-> {rp})" if rp != sp else "")
        head = f"{total} entries in {where}" + (f" (showing first {MAX_LIST})" if total > MAX_LIST else "")
        return {"ok": True, "output": head + ("\n" + "\n".join(lines) if lines else "")}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except OSError as e:
        return {"ok": False, "error": f"{p}: {e}"}
    finally:
        os.close(dfd)


def op_read(req: Dict[str, Any], approved: bool = False) -> Dict[str, Any]:
    p = str(req.get("path") or "")
    if not p:
        return {"ok": False, "error": "path is required"}
    try:
        offset = max(0, int(req.get("offset") or 0))
    except (TypeError, ValueError):
        return {"ok": False, "error": "offset must be an integer"}
    try:
        _sp, rp = _readable(p, approved)
        # O_NONBLOCK: opening a FIFO must not hang; regular files ignore it
        fd = _walk_open(rp, os.O_RDONLY | os.O_NONBLOCK)
    except ProtectedPath as e:
        return {"ok": False, "error": str(e), "protected": True}
    except HostPathError as e:
        msg = str(e)
        return {"ok": False, "error": f"no such file on the server: {p}"
                if msg.startswith("no such") else msg}
    except FileNotFoundError:
        return {"ok": False, "error": f"no such file on the server: {p}"}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except OSError as e:
        return {"ok": False, "error": f"{p}: {e}"}
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            return {"ok": False, "error": f"{p} is a directory: use host_ls"}
        if not stat.S_ISREG(st.st_mode):
            return {"ok": False, "error": f"{p} is not a regular file (use host_exec to run it)"}
        os.lseek(fd, offset, os.SEEK_SET)
        chunks, want = [], MAX_READ
        while want > 0:
            b = os.read(fd, want)
            if not b:
                break
            chunks.append(b)
            want -= len(b)
        data = b"".join(chunks)
        text = data.decode("utf-8", "replace")
        left = st.st_size - offset - len(data)
        out = (f"[offset {offset}]\n" if offset else "") + text
        if left > 0:
            out += f"\n[truncated: {left} more bytes; call host_read with offset={offset + len(data)} to continue]"
        return {"ok": True, "output": out}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except (OSError, ValueError) as e:
        return {"ok": False, "error": f"{p}: {e}"}
    finally:
        os.close(fd)


def _write_target(p: str) -> Tuple[str, str]:
    """(server path, resolved server path) of a write, or HostPathError for
    device/kernel filesystems."""
    sp = _server_path(p)
    if _under(sp, WRITE_DENY_TREES):
        raise HostPathError(f"write refused: {p} is on a device/kernel filesystem")
    rp = _resolve(sp, strict=False)
    if _under(rp, WRITE_DENY_TREES):
        raise HostPathError(f"write refused: {p} resolves to {rp}, on a device/kernel filesystem")
    return sp, rp


def op_write(req: Dict[str, Any]) -> Dict[str, Any]:
    p = str(req.get("path") or "")
    content = req.get("content")
    if not p:
        return {"ok": False, "error": "path is required"}
    if not isinstance(content, str):
        return {"ok": False, "error": "content (a string) is required"}
    try:
        sp, rp = _write_target(p)
        approved = req.get("_approved_target")
        if approved is not None and approved != rp:
            return {"ok": False, "error": f"write refused: {p} now resolves to {rp}, not to the "
                                          f"approved {approved} (a symlink changed after approval)"}

        # Backup compose files before editing. Check resolved path and its basename.
        basename = os.path.basename(rp)
        if backed_up(basename):
            try:
                # Try to read the current content (file must exist and be regular)
                current_bytes = None
                try:
                    fd_read = _walk_open(rp, os.O_RDONLY | os.O_NONBLOCK)
                    try:
                        st = os.fstat(fd_read)
                        if stat.S_ISREG(st.st_mode):
                            chunks = []
                            while True:
                                b = os.read(fd_read, 1 << 20)
                                if not b:
                                    break
                                chunks.append(b)
                            current_bytes = b"".join(chunks)
                    finally:
                        os.close(fd_read)
                except FileNotFoundError:
                    # New file, no backup needed
                    pass

                # If we have current content, back it up
                if current_bytes is not None:
                    timestamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
                    backup_name = f"{rp}.bak-{timestamp}"
                    # Try numbered suffixes if the timestamped name exists
                    for attempt in range(10):
                        try:
                            fd_bak = _walk_open(backup_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                                               mkdirs=True, mode=0o600)
                            try:
                                os.write(fd_bak, current_bytes)
                                os.fsync(fd_bak)
                            finally:
                                os.close(fd_bak)
                            break  # Successfully created
                        except FileExistsError:
                            if attempt < 9:
                                # Try with a suffix
                                backup_name = f"{rp}.bak-{timestamp}-{attempt + 1}"
                            else:
                                raise
                    # Record which backup we created
                    backup_path = backup_name
                else:
                    backup_path = None
            except (HostPathError, OSError) as e:
                return {"ok": False, "error": f"write refused: could not back up {p} first ({e})"}
        else:
            backup_path = None

        # Open for writing. Use O_WRONLY|O_CREAT|O_TRUNC to write in place (same inode),
        # which is essential for files bind-mounted into containers (they keep pointing
        # at the old inode after a rename, so a temp+rename pattern breaks the binding).
        fd = _walk_open(rp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mkdirs=True)
    except HostPathError as e:
        return {"ok": False, "error": str(e)}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except OSError as e:
        return {"ok": False, "error": f"{p}: {e}"}
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        msg = f"wrote {len(content)} chars to {p}"
        if rp != sp:
            msg += f" (-> {rp})"
        if backup_path:
            msg += f" (backup: {backup_path})"
        return {"ok": True, "output": msg}
    except PermissionError:
        return {"ok": False, "error": f"permission denied: {p}"}
    except OSError as e:
        return {"ok": False, "error": f"{p}: {e}"}


def exec_env() -> Dict[str, str]:
    """The minimal environment of a host_exec: a normal root shell plus the
    real docker socket, none of the runner's own variables (tokens...)."""
    return {
        "PATH": PATH_ENV,
        "HOME": "/root",
        "LANG": os.environ.get("LANG") or "C.UTF-8",
        "TERM": os.environ.get("TERM") or "dumb",
        "DOCKER_HOST": os.environ.get("CODE_HOST_DOCKER_HOST") or (
            "unix:///var/run/docker.sock" if EXEC_MODE == "nsenter" else "unix:///run/host-docker.sock"),
    }


def _exec_cwd(cwd: Any) -> str:
    """The SERVER path of an exec's cwd (symlinks re-rooted under HOST_ROOT,
    like the reads); '/' when missing or not a directory."""
    if not cwd:
        return "/"
    try:
        sp = _resolve(_server_path(str(cwd)))
    except (HostPathError, OSError):
        return "/"
    return sp if os.path.isdir(_on_host(sp)) else "/"


def exec_argv(cmd: str, server_cwd: str) -> Tuple[List[str], Optional[str]]:
    """(argv, cwd for Popen) of a host_exec in the configured EXEC_MODE."""
    if EXEC_MODE == "nsenter":
        return [*NSENTER, "/bin/sh", "-c", NSENTER_WRAP, "sh", server_cwd, cmd], None
    return ["sh", "-c", cmd], _on_host(server_cwd)


def container_identity(ref: str, timeout: float = 5.0) -> List[str]:
    """[name, compose service] of a container reference (name or id), asked
    to the host's Docker; [] when it is not a container or Docker does not
    answer. Used by the protected-containers check (fullauto.dependency_risk)."""
    ref = str(ref or "")
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$", ref):
        return []
    fmt = '{{.Name}}|{{index .Config.Labels "com.docker.compose.service"}}'
    cmd = f"docker inspect --type container --format '{fmt}' {ref}"
    argv, popen_cwd = exec_argv(cmd, "/")
    try:
        r = subprocess.run(argv, cwd=popen_cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           errors="replace", env=exec_env(), timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if r.returncode != 0:
        return []
    line = (r.stdout or "").strip().splitlines()[:1]
    if not line:
        return []
    name, _, service = line[0].partition("|")
    return [x for x in (name.strip().lstrip("/"), service.strip()) if x and x != "<no value>"]


def _kill_group(proc: "subprocess.Popen[str]") -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def op_exec(req: Dict[str, Any]) -> Dict[str, Any]:
    cmd = str(req.get("command") or "")
    if not cmd.strip():
        return {"ok": False, "error": "command is required"}
    # Guard against dangerous commands (docker prune, mount/umount/losetup).
    # Not a sandbox — an approved shell can always obfuscate — but a guard rail
    # against mistakes and prompt injection.
    reason = forbidden_reason(cmd)
    if reason:
        return {"ok": False, "error": f"refused: {reason}"}
    try:
        timeout = min(max(5, int(req.get("timeout") or DEFAULT_TIMEOUT)), EXEC_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT
    argv, popen_cwd = exec_argv(cmd, _exec_cwd(req.get("cwd")))
    try:
        # own process group: a timeout kills the whole tree (nsenter forks
        # the command into the host's PID namespace; `docker logs -f`, pipes)
        proc = subprocess.Popen(argv, cwd=popen_cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                errors="replace", env=exec_env(), start_new_session=True)
    except OSError as e:
        return {"ok": False, "error": f"could not run command: {e}"}
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        return {"ok": False, "error": f"command timed out after {timeout}s "
                                      f"(raise `timeout`, max {EXEC_TIMEOUT}s)"}
    out = (stdout or "")[-MAX_OUT:]
    err = (stderr or "")[-MAX_ERR:]
    where = ("on the server (host namespaces, real paths)" if EXEC_MODE == "nsenter"
             else f"on the server (server root = {HOST_ROOT})")
    body = f"[exit {proc.returncode}] {where}"
    if out:
        body += f"\nstdout:\n{out}"
    if err:
        body += f"\nstderr:\n{err}"
    if not out and not err:
        body += "\n(no output)"
    return {"ok": proc.returncode == 0, "output": body}


# ── approval card ──────────────────────────────────────────────────────────
def _clip1(s: Any, n: int) -> str:
    t = " ".join(str(s if s is not None else "").split())
    return t if len(t) <= n else t[:n - 1] + "…"


def _fit(lines: List[str], head: str) -> str:
    """`head`, then at most PREVIEW_LINES lines / PREVIEW_CHARS chars of
    `lines`, then '(+N lines more)'."""
    out = [head]
    used = len(head)
    shown = 0
    for ln in lines:
        if len(ln) > PREVIEW_LINE_CHARS:
            ln = ln[:PREVIEW_LINE_CHARS - 1] + "…"
        if shown >= PREVIEW_LINES or used + len(ln) + 1 > PREVIEW_CHARS:
            break
        out.append(ln)
        used += len(ln) + 1
        shown += 1
    rest = len(lines) - shown
    if rest > 0:
        out.append(f"(+{rest} lines more)")
    return "\n".join(out)


def _current_text(rp: str) -> Tuple[Optional[str], str]:
    """(current text, note) of a write target; text None = nothing to diff
    (note 'new' = the file does not exist yet)."""
    try:
        fd = _walk_open(rp, os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, "new"
    except (HostPathError, OSError) as e:
        return None, f"(current content not readable: {e})"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, "(the target exists and is not a regular file)"
        if st.st_size > PREVIEW_MAX_FILE:
            return None, f"(current file is {st.st_size} bytes: no diff shown)"
        chunks = []
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            chunks.append(b)
        data = b"".join(chunks)
        try:
            return data.decode("utf-8"), ""
        except UnicodeDecodeError:
            return None, f"(current file is binary, {len(data)} bytes: it will be replaced)"
    except OSError as e:
        return None, f"(current content not readable: {e})"
    finally:
        os.close(fd)


def _write_preview(p: str, content: str) -> Tuple[str, Optional[str]]:
    try:
        sp, rp = _write_target(p)
    except (HostPathError, OSError) as e:
        return f"{p}\n({e})", None
    head = f"TARGET: {rp}" + (f"\n(asked for {sp})" if rp != sp else "")
    from . import protectedwrite
    prot = protectedwrite.write_reason(sp, rp)
    # the card leads with WHERE the write lands, in capitals, and says so when the place is protected
    if prot:
        head += f"\nPROTECTED FILE: {prot}. Approve only if you meant to change exactly this file."
    new_lines = content.splitlines()
    bad = deny_reason(sp) or deny_reason(rp)
    if bad:
        # never put a secret's current content on the phone / in the store
        return (f"{head}\n(content hidden: the path matches the secrets denylist ({bad!r}); "
                f"new content {len(new_lines)} lines, {len(content)} chars)"), rp
    old, note = _current_text(rp)
    if old is None and note == "new":
        return _fit(["+" + ln for ln in new_lines], f"{head}\nnew file, {len(new_lines)} lines:"), rp
    if old is None:
        return f"{head}\n{note}\nnew content {len(new_lines)} lines, {len(content)} chars", rp
    if old == content:
        return f"{head}\n(no change: identical content)", rp
    diff = list(difflib.unified_diff(old.splitlines(), new_lines, lineterm="", n=1))[2:]
    add = sum(1 for d in diff if d.startswith("+"))
    rem = sum(1 for d in diff if d.startswith("-"))
    return _fit(diff, f"{head}\n+{add} -{rem} lines:"), rp


def approval_preview(req: Dict[str, Any]) -> Dict[str, Any]:
    """What the phone approval card shows for a write/exec.

    `reason`: one line (title / short label). `args`: multi-line detail for
    the push body — the compact unified diff of a write (or the first lines
    of a new file; hidden for denylisted paths, so an approval never leaks a
    secret's current content), the whole command of an exec (up to
    EXEC_PREVIEW_CHARS). `target`: the resolved server path of a write; the
    runner pins it so the approved write cannot be redirected afterwards by
    a symlink swap. If a command is forbidden, returns only `error` (no `reason`)
    for fail-closed behavior."""
    op = str(req.get("op") or "")
    if op == "write":
        p = str(req.get("path") or "")
        content = req.get("content")
        args, target = _write_preview(p, content if isinstance(content, str) else "")
        # Mention compose backup in the preview (check against the resolved target path)
        if target:
            basename = os.path.basename(target)
            if backed_up(basename):
                if "\n(a backup" not in args:  # avoid duplication
                    lines = args.split("\n")
                    # Insert after the first line (the file path)
                    if len(lines) > 0:
                        args = "\n".join([lines[0], "(a backup .bak-<date> is made first)"] + lines[1:])
        prot = ""
        if target:
            from . import protectedwrite
            prot = protectedwrite.write_reason(p, target)
        title = f"write a file on the server: {_clip1(p, REASON_CHARS - 30)}"
        if prot:
            title = f"write a PROTECTED file on the server: {_clip1(target or p, REASON_CHARS - 40)}"
        return {"reason": title, "args": args, "target": target, "protected": prot}
    if op == "exec":
        cmd = str(req.get("command") or "").strip()
        # Check for forbidden commands: return error without reason for fail-closed behavior
        reason = forbidden_reason(cmd)
        if reason:
            return {"error": f"refused: {reason}"}
        shown = re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]",
                       lambda m: f"\\u{ord(m.group()):04x}", cmd)        # control and invisible characters made visible
        if len(shown) > EXEC_PREVIEW_CHARS:
            shown = (shown[:EXEC_PREVIEW_CHARS]
                     + f"\n... ({len(shown) - EXEC_PREVIEW_CHARS} more characters not shown / caratteri non mostrati: refuse if you cannot read it all / rifiuta se non riesci a leggerlo tutto)")
        if req.get("cwd"):
            shown += f"\n(cwd: {_clip1(req.get('cwd'), 120)})"
        return {"reason": f"run a command on the server: {_clip1(cmd, REASON_CHARS - 30)}",
                "args": shown, "target": None}
    if op in ("read", "ls"):
        # a denylisted path (SPEC §27.8): the card names it, never its content
        p = str(req.get("path") or "/")
        sp = _server_path(p)
        bad = read_deny_reason(sp)
        try:
            rp = _resolve(sp)
        except HostPathError:
            rp = sp
        bad = bad or read_deny_reason(rp)
        what = "read a protected file" if op == "read" else "list a protected folder"
        detail = p + (f"\n-> {rp}" if rp != sp else "")
        detail += (f"\n(matches the secrets denylist: {bad!r}; what it contains will be shown in the "
                   "chat and sent to the model)")
        return {"reason": f"{what} on the server: {_clip1(p, REASON_CHARS - 40)}", "args": detail,
                "target": None}
    return {"reason": f"host op {op!r} on the server", "args": "", "target": None}


OPS = {"ls": op_ls, "read": op_read, "write": op_write, "exec": op_exec}


def execute(req: Dict[str, Any], approved: bool = False) -> Dict[str, Any]:
    """Run one host operation. Returns {ok, output} or {ok: False, error}.
    `approved`: the owner approved this very call (lifts the read denylist;
    writes/execs are approved upstream and do not look at it)."""
    op = str(req.get("op") or "")
    fn = OPS.get(op)
    if fn is None:
        return {"ok": False, "error": f"unknown host op {op!r} (use: ls, read, write, exec)"}
    try:
        if op in ("read", "ls"):
            return fn(req, approved)
        return fn(req)
    except ProtectedPath as e:
        return {"ok": False, "error": str(e), "protected": True}
    except HostPathError as e:
        return {"ok": False, "error": str(e)}
