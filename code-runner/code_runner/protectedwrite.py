# SPDX-License-Identifier: MPL-2.0
"""The protected-write floor of ERI Code (category `host_protected_write`).

A write to the server that can change what runs later, or what ERI itself is allowed to do, asks for a tap in EVERY mode and for
every person, an administrator in Full-auto included. What is protected:

- what the read denylist protects (`hostops.deny_reason`): sign-in material, key files, credential folders, the assistant CLIs'
  own settings and hook folders;
- shell start-up files, scheduler entries, boot scripts, service-manager units, sudo / login / loader configuration;
- ERI's own control files (approval policy, safety settings, mail profiles, channel and permission policy files);
- compose files and env files of the protected containers;
- the git hooks and git configuration of ANY repository (a hook or a filter driver runs the next time git is used).

`/boot` stays its own category (`host_boot`); both ask everywhere.

Matching is done on the SERVER path after the caller resolved it (`..`, symlinks): the literal path and the resolved target are both
checked. Names are compared after Unicode compatibility folding, case folding and removal of invisible characters, so a case or
look-alike variant cannot slip past (it can only over-match, which costs a tap). Pure: no I/O (code-hostd passes `real`).
"""
from __future__ import annotations

import posixpath
import re
import unicodedata
from typing import Callable, Iterable, List, Optional, Sequence

from . import hostops

# shell start-up files of any user (file names)
SHELL_RC = frozenset({
    ".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".bash_aliases", ".profile", ".zshrc", ".zshenv", ".zprofile",
    ".zlogin", ".zlogout", ".login", ".logout", ".cshrc", ".tcshrc", ".kshrc", ".mkshrc", ".xinitrc", ".xprofile", ".xsession",
    ".pam_environment", ".gitconfig", "rc.local", "crontab", "anacrontab", "sudoers", "sshd_config", "ld.so.preload"})
# trees (server paths, lower case)
PROTECTED_TREES = (
    "/etc/cron.d", "/etc/cron.daily", "/etc/cron.hourly", "/etc/cron.weekly", "/etc/cron.monthly", "/etc/cron.allow",
    "/etc/cron.deny", "/var/spool/cron", "/var/spool/anacron", "/var/spool/at", "/etc/at.allow", "/etc/at.deny",
    "/etc/rc.d", "/etc/init.d", "/etc/init", "/etc/xinetd.d", "/etc/systemd", "/usr/lib/systemd", "/lib/systemd",
    "/run/systemd", "/usr/local/lib/systemd", "/etc/udev", "/usr/lib/udev", "/lib/udev", "/etc/sudoers.d", "/etc/ssh",
    "/etc/pam.d", "/etc/security", "/etc/profile.d", "/etc/ld.so.conf.d", "/etc/modprobe.d", "/etc/modules-load.d",
    "/etc/apparmor.d", "/etc/ssl/private", "/etc/docker", "/etc/polkit-1", "/etc/sysctl.d", "/etc/logrotate.d",
    "/etc/default", "/etc/network", "/etc/netplan", "/etc/wireguard")
# exact files (server paths, lower case)
PROTECTED_FILES = frozenset({
    "/etc/crontab", "/etc/anacrontab", "/etc/profile", "/etc/bash.bashrc", "/etc/bashrc", "/etc/zshenv", "/etc/zprofile",
    "/etc/zshrc", "/etc/environment", "/etc/sudoers", "/etc/passwd", "/etc/group", "/etc/shadow", "/etc/gshadow",
    "/etc/ld.so.preload", "/etc/ld.so.conf", "/etc/rc.local", "/etc/inittab", "/etc/fstab", "/etc/hosts", "/etc/resolv.conf",
    "/etc/nsswitch.conf", "/etc/ssh/sshd_config", "/etc/docker/daemon.json", "/etc/sysctl.conf", "/etc/crypttab"})
# service-manager and scheduler unit suffixes
UNIT_SUFFIXES = (".service", ".timer", ".socket", ".mount", ".automount", ".swap", ".cron")
# more assistant-CLI state folders than the read denylist knows (it lists the main ones)
CLI_COMPONENTS = frozenset({".gemini", ".opencode", ".continue", ".windsurf", ".aider", ".roo", ".kiro", ".amazonq", ".copilot",
                            ".agents"})
# ERI's own control files (file names). A generic `…policy.json` counts only inside a data or appdata folder of the assistant.
CONTROL_FILES = frozenset({
    "approval_policy.json", "safety_settings.json", "safety.json", "mail_profiles.json", "mail_profiles_state.json",
    "channels.json", "permissions.json", "permission_rules.json", "channel_policy.json", "autonomy_pause.json",
    "autonomy_paused"})
CONTROL_DIRS = frozenset({"data", "appdata", "brain-assist", "eri-brain", "eri-code", "code-runner", "code-hostd"})
# trees where a project checkout lives: a compose file there is code, unless it names a protected container
PROJECT_TREES = ("/mnt/cache/projects", "/mnt/user/projects", "/mnt/disk", "/home", "/root/projects", "/tmp", "/work")
_COMPOSE_RX = re.compile(r"^(docker-)?compose([.\-_][a-z0-9_.\-]+)?\.ya?ml$", re.I)
_CODE_EXT = (".py", ".md", ".js", ".ts", ".tsx", ".jsx", ".kt", ".kts", ".java", ".rs", ".go", ".swift", ".sh", ".txt", ".rst",
             ".html", ".css", ".json", ".yaml", ".yml", ".toml", ".c", ".h", ".cpp", ".rb", ".php", ".sql", ".lock", ".tpl")
_INVISIBLE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff\u00ad\u180e\x00-\x1f\x7f-\x9f]")


def fold(s: str) -> str:
    """The form names are compared in: no invisible or control characters, NFKC, case-folded."""
    return unicodedata.normalize("NFKC", _INVISIBLE.sub("", str(s or ""))).casefold()


def _parts(p: str) -> List[str]:
    return [c.rstrip(" .") if c not in (".", "..") else c for c in fold(p).split("/") if c and c != "."]


def _norm(p: str) -> str:
    out: List[str] = []
    for c in _parts(p):
        if c == "..":
            if out:
                out.pop()
        else:
            out.append(c)
    return "/" + "/".join(out)


def _under(n: str, trees: Iterable[str]) -> str:
    for t in trees:
        if n == t or n.startswith(t + "/"):
            return t
    return ""


def _one(sp: str, protected: Sequence[str]) -> str:
    """Why this ONE (already resolved, or literal) server path is protected; '' when it is not."""
    n = _norm(sp)
    parts = [x for x in n.split("/") if x]
    if not parts:
        return ""
    name = parts[-1]
    dirs = parts[:-1]
    t = _under(n, PROTECTED_TREES)
    if t:
        return f"a system configuration folder ({t})"
    if n in PROTECTED_FILES:
        return f"a system configuration file ({n})"
    # the read denylist: key files, credentials, CLI settings. A name that merely CONTAINS «token»/«secret» in a source or
    # document file is code, not a secret: that one match alone is not enough on a file with a code extension
    why = hostops.deny_reason(n)
    if why and why in hostops.DENY_NAME_SUBSTRINGS and name.endswith(_CODE_EXT):
        why = ""
    if why:
        return f"matches the secrets / sign-in denylist ({why})"
    if name in SHELL_RC:
        return f"a shell start-up or login file ({name})"
    if any(c in CLI_COMPONENTS for c in parts):
        return "an assistant CLI's settings folder"
    if name.endswith(UNIT_SUFFIXES):
        return f"a service or scheduler unit ({name})"
    if name == "crontab" or "crontabs" in dirs:
        return "a scheduler entry"
    # git: a hook or the configuration of ANY repository runs code the next time git is used
    if ".git" in parts:
        i = len(parts) - 1 - parts[::-1].index(".git")
        sub = parts[i + 1:]
        if sub and (sub[0] in ("hooks", "config", "config.worktree", "info") or sub[-1] in ("config", "config.worktree", "attributes")
                    or "hooks" in sub[:-1]):
            return "a git hook or git configuration"
    if "hooks" in dirs and ("worktrees" in dirs or "modules" in dirs):
        return "a git hook or git configuration"
    # ERI's own control files
    if name in CONTROL_FILES or (name.endswith("policy.json") and any(c in CONTROL_DIRS for c in dirs)):
        return f"an ERI control file ({name})"
    # compose and env files: those of the protected containers
    if _COMPOSE_RX.match(name) or name == ".env" or name.startswith(".env.") or name.endswith(".env"):
        in_project = bool(_under(n, PROJECT_TREES))
        low = [fold(x) for x in protected if x]
        named = any(x and (x in name or x in dirs) for x in low)
        if not in_project or named:
            return f"a compose or env file of a protected container ({name})"
    return ""


def write_reason(path: str, target: str = "", real: Optional[Callable[[str], str]] = None,
                 protected: Sequence[str] = ()) -> str:
    """Why a write to `path` (and to `target`, the resolved server path the runner pinned) is protected; '' = it is not.
    `real`: code-hostd's symlink resolver (the runner has none: it checks the broker's resolved `target`)."""
    from . import fullauto
    prot = tuple(protected) or tuple(fullauto.DEFAULT_PROTECTED)
    cands: List[str] = []
    for p in (path, target):
        if not p:
            continue
        sp = hostops._server_path(str(p))
        cands.append(sp)
        if real is not None:
            try:
                cands.append(real(sp))
            except Exception:
                return "a path that cannot be resolved safely"
    # every ancestor that is itself a symlink to somewhere protected is covered by `real` resolving the whole path; the
    # literal form catches the rest
    for c in cands:
        why = _one(c, prot)
        if why:
            return why
    return ""


def exec_reason(cmd: str, cwd: str = "", real: Optional[Callable[[str], str]] = None,
                protected: Sequence[str] = ()) -> str:
    """Why a command that is not read-only writes a protected file ('' = it does not, as far as the check can see): the redirect
    targets of every simple command and the operands of the programs that write files (`tee`, `cp`, `mv`, `ln`, `install`, `sed -i`,
    `chmod`, `dd of=`, `crontab FILE`, `git config`…). A guard against the plain forms, not a sandbox."""
    from . import readonly
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True, status_ok=True, heredoc_ok=True, subst_ok=True)
    except readonly.Unsafe:
        return ""
    base = _norm(cwd) if cwd and cwd.startswith("/") else "/"

    def chk(tok: str) -> str:
        if not tok or tok.startswith("-") and "=" not in tok:
            return ""
        cand = tok.split("=", 1)[1] if tok.startswith("-") and "=" in tok else tok
        if cand.startswith("of="):
            cand = cand[3:]
        if cand.startswith("~"):
            cand = "/root/" + cand[1:].lstrip("/")
        p = cand if cand.startswith("/") else posixpath.join(base, cand)
        return write_reason(p, "", real, protected)

    for sp in parts:
        for w in sp.writes:
            why = chk(w)
            if why:
                return why
        argv = [w.text for w in sp.words]
        if not argv:
            continue
        prog = posixpath.basename(argv[0])
        rest = argv[1:]
        if prog == "git" and "config" in rest:
            if not any(a in ("--get", "--get-all", "--list", "-l", "--get-regexp", "--show-origin") for a in rest):
                return "a git hook or git configuration (git config)"
        if prog == "crontab" and not any(a == "-l" for a in rest):
            return "a scheduler entry (crontab)"
        targets: List[str] = []
        if prog in DEST_ONLY:
            # the last operand (or the value of -t / --target-directory) is where it writes; the others are only read
            ops = [a for a in rest if not a.startswith("-")]
            targets = ops[-1:]
            for i, a in enumerate(rest):
                if a in ("-t", "--target-directory") and i + 1 < len(rest):
                    targets.append(rest[i + 1])
                elif a.startswith("--target-directory="):
                    targets.append(a.split("=", 1)[1])
        elif prog == "dd":
            targets = [a for a in rest if a.startswith("of=")]
        elif prog in WRITERS or (prog in ("sed", "perl") and any(a == "--in-place" or re.match(r"^-[a-zA-Z]*i", a) for a in rest)):
            targets = rest
        for a in targets:
            why = chk(a)
            if why:
                return why
    return ""


DEST_ONLY = frozenset({"cp", "mv", "ln", "install", "rsync"})
WRITERS = frozenset({"tee", "chmod", "chown", "chgrp", "touch", "truncate", "rm", "shred", "unlink", "mkdir", "chattr", "setfacl",
                     "patch", "ed", "ex", "vi", "vim", "nano", "ssh-copy-id", "visudo", "sponge"})
