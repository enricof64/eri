# SPDX-License-Identifier: MPL-2.0
"""Run git on trees the sandbox can write without running the sandbox's code.

A repository's own config can make git EXECUTE programs, also on read-only
verbs: `core.fsmonitor` runs on `status`/`diff`/`add`, hooks run on `commit`,
`commit.gpgSign` + `gpg.program` run a "signer" on `commit`.
The `.git` of a `new` workspace (and the admin dir of a worktree, whose
`commondir` points at the config) is writable from inside the sandbox, and the
runner calls git there after every turn, as the share owner or as root. Without
this, a sandboxed agent could plant `core.fsmonitor = <cmd>` and get <cmd> run
by the runner, outside the sandbox (#380).

Config passed through GIT_CONFIG_COUNT has "command" scope and wins over the
repository's, whatever the repository says and whenever it says it.

Drivers are the other way in: `.gitattributes` (or `info/attributes`, or a
`core.attributesFile` named by the repo config) gives a path a driver NAME, and
the repo config gives that name a program: `filter.<n>.clean|smudge|process`
(run by status/add/commit/checkout), `diff.<n>.textconv|command` and
`diff.external` (diff/log -p/show), `merge.<n>.driver`. Command-scope config
cannot wildcard a name, so `for_call` reads the repository's config right
before each git process (`git config --list` itself runs nothing, and follows
`include.path`) and disarms, by name, every driver defined outside the command
scope: filters become empty (content passes through unchanged), textconv
becomes `cat`, an external diff becomes "" (git refuses to diff instead of
running it; the runner's diffs pass --no-ext-diff anyway), a merge driver
becomes `false` (a conflict). Rejecting such repositories outright would be as
safe but would lock out ordinary repos that use git-lfs; neutralising keeps
them readable, and only ever lets git run `cat` or `false`.

Residual risk: a sandbox process still running while the runner calls git
could rename its driver between the config read and the git call (a narrow
race, possible only for the calls made during a turn: the diff asked by the
UI, the loop guard's fingerprint; the end-of-turn commit runs after the
sandbox container has exited);
submodules are never recursed into (runner calls pass `--ignore-submodules=all`, plus the
submodule.*/diff.ignoreSubmodules entries of HARDENING), because they read their own
config, which is not scanned here; transport settings (`url.*.insteadOf`,
proxies, `core.sshCommand`, credential helpers) are checked before every network
verb (push, fetch, ls-remote), by `push_config_problems`.
"""
from __future__ import annotations

import os
import subprocess
from typing import Dict, List, Mapping, Optional, Sequence, Tuple


class UnsafeGitLayout(OSError):
    """The folder's `.git` leaves the layout git itself creates (a worktree
    admin dir of a real repository): not followed. An OSError, so callers that
    treat "git did not run" as a failed call keep working."""

# key -> value, applied to every git process the runner starts.
HARDENING = (
    ("core.fsmonitor", "false"),
    ("core.hooksPath", "/dev/null"),
    ("core.pager", "cat"),
    # signing and signature display run gpg.program (or gpg.<fmt>.program)
    ("commit.gpgSign", "false"),
    ("tag.gpgSign", "false"),
    ("push.gpgSign", "false"),
    ("log.showSignature", "false"),
    # transport programs: a repo config that names one runs it on fetch/push
    ("core.sshCommand", "ssh"),
    ("core.gitProxy", ""),
    # other programs a repo config can name: alternates lister, editors (run by rebase/commit -e)
    ("core.alternateRefsCommand", "true"),
    ("core.editor", "true"),
    ("sequence.editor", "true"),
    # credentials and prompts: never a helper/askpass program named by a repo config
    ("credential.helper", ""),
    ("core.askpass", ""),
    # submodules are never recursed into by the runner (their own config is not scanned)
    ("submodule.recurse", "false"),
    ("diff.ignoreSubmodules", "all"),
    ("status.submoduleSummary", "false"),
    ("fetch.recurseSubmodules", "false"),
    ("push.recurseSubmodules", "no"),
    ("protocol.ext.allow", "never"),
)

# driver section -> (program keys, disarming entries)
_DRIVERS = {
    "filter": (("clean", "smudge", "process"),
               (("clean", ""), ("smudge", ""), ("process", ""), ("required", "false"))),
    "diff": (("command", "textconv"), (("command", ""), ("textconv", "cat"))),
    "merge": (("driver",), (("driver", "false"),)),
}


def _append(env: Mapping[str, str], entries) -> Dict[str, str]:
    out = dict(env)
    try:
        n = int(out.get("GIT_CONFIG_COUNT") or 0)
    except ValueError:
        n = 0
    for k, v in entries:
        out[f"GIT_CONFIG_KEY_{n}"] = k
        out[f"GIT_CONFIG_VALUE_{n}"] = v
        n += 1
    out["GIT_CONFIG_COUNT"] = str(n)
    return out


def harden(env: Mapping[str, str]) -> Dict[str, str]:
    """`env` plus the hardening entries, appended after any GIT_CONFIG_*
    entries already present (so the auth header of a push keeps working)."""
    n = (env.get("GIT_CONFIG_COUNT") or "0")
    done = n.isdigit() and int(n) and env.get(f"GIT_CONFIG_KEY_{int(n) - 1}") == HARDENING[-1][0]
    out = dict(env) if done else _append(env, HARDENING)
    out.pop("GIT_EXTERNAL_DIFF", None)
    # never the machine's or the user's config: only what the runner passes
    out["GIT_CONFIG_NOSYSTEM"] = "1"
    out["GIT_CONFIG_GLOBAL"] = "/dev/null"
    return out


def _location(argv: Sequence[str]) -> List[str]:
    """The options of a `git ...` argv that pick the repository (-C,
    --git-dir, --work-tree), up to the subcommand."""
    loc: List[str] = []
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        a = argv[i]
        if a in ("-C", "-c") and i + 1 < len(argv):
            if a == "-C":
                loc += [a, argv[i + 1]]
            i += 2
            continue
        if a.startswith(("--git-dir=", "--work-tree=")):
            loc.append(a)
        i += 1
    return loc


def driver_overrides(argv: Sequence[str], env: Mapping[str, str],
                     cwd: Optional[str] = None) -> List[Tuple[str, str]]:
    """Command-scope entries that disarm every program-running driver the
    repository of `argv` defines outside the command scope. Raises
    OSError/TimeoutExpired if the config cannot be read (callers fail)."""
    r = subprocess.run(["git", *_location(argv), "config", "--list", "--show-scope", "-z"],
                       env=harden(env), cwd=cwd, capture_output=True, timeout=30)
    if r.returncode != 0:          # not a repository (yet): nothing to disarm
        return []
    out: List[Tuple[str, str]] = []
    seen = set()
    # -z with --show-scope: "<scope>\0<key>[\n<value>]\0" per entry
    fields = r.stdout.split(b"\0")
    for i in range(0, len(fields) - 1, 2):
        scope = fields[i].decode("utf-8", "surrogateescape")
        key = fields[i + 1].split(b"\n", 1)[0].decode("utf-8", "surrogateescape")
        if not key or scope == "command":
            continue
        section, _, rest = key.partition(".")
        section = section.lower()
        name, _, var = rest.rpartition(".")
        if section == "diff" and not name and var.lower() == "external":
            todo = [("diff.external", "")]
        elif section in _DRIVERS and name and var.lower() in _DRIVERS[section][0]:
            todo = [(f"{section}.{name}.{k}", v) for k, v in _DRIVERS[section][1]]
        else:
            continue
        for kv in todo:
            if kv not in seen:
                seen.add(kv)
                out.append(kv)
    return out


def for_call(env: Mapping[str, str], argv: Sequence[str], cwd: Optional[str] = None) -> Dict[str, str]:
    """The environment for one `git` process: `harden(env)` plus the
    neutralised drivers of the repository it will run in."""
    problem = argv_layout_problem(argv, cwd)
    if problem:
        raise UnsafeGitLayout(problem)
    pins = [("core.worktree", a[len("--work-tree="):]) for a in _location(argv) if a.startswith("--work-tree=")]
    return _append(harden(env), pins + driver_overrides(argv, env, cwd))


# Repository config keys that could send a push (and its auth header)
# elsewhere, or run a program during it. Lower-case, as `git config -l` prints.
_PUSH_DENY_PREFIXES = ("url.", "credential.", "core.sshcommand", "core.gitproxy",
                       "core.askpass", "http.", "https.", "protocol.", "ssh.", "gpg.",
                       "core.worktree", "extensions.", "include.", "includeif.")
_REMOTE_DENY_SUBKEYS = ("proxy", "receivepack", "uploadpack", "vcs", "proxyauthmethod")


def push_config_problems(path: str, env: Mapping[str, str],
                         scopes: tuple = ("local", "worktree"),
                         location: Optional[Sequence[str]] = None) -> List[str]:
    """Keys of the repository's own config (in `scopes`) that must not steer an
    authenticated push: URL rewrites, proxies, credential helpers, transport
    programs, extra HTTP headers/TLS settings. Ordinary remotes are fine (the
    runner pushes to an explicit URL), unless named after a URL."""
    r = subprocess.run(["git", *(location or ["-C", path]), "config", "--list", "--show-scope"],
                       env=harden(env), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=30)
    bad: List[str] = []
    for line in r.stdout.splitlines():
        scope, _, kv = line.partition("\t")
        if scope not in scopes:
            continue
        key = kv.split("=", 1)[0].strip().lower()
        if key.startswith("remote."):
            name, _, sub = key[len("remote."):].rpartition(".")
            if sub in _REMOTE_DENY_SUBKEYS or "/" in name or ":" in name:
                bad.append(key)
        elif key.startswith(_PUSH_DENY_PREFIXES):
            bad.append(key)
    return bad


def _read_line(path: str) -> Optional[str]:
    """First line of a small regular file (never through a symlink)."""
    try:
        if os.path.islink(path) or not os.path.isfile(path):
            return None
        with open(path) as f:
            return f.readline().strip()
    except (OSError, UnicodeDecodeError):
        return None


def _gitfile_target(path: str) -> Optional[str]:
    """Where the `.git` FILE of `path` points (absolute, unresolved); None when
    it is not a plain `gitdir: <dir>` file."""
    line = _read_line(os.path.join(path, ".git"))
    if not line or not line.startswith("gitdir:"):
        return None
    t = line[len("gitdir:"):].strip()
    return t if os.path.isabs(t) else os.path.join(path, t)


def _admin_problem(admin: str, repo_git: Optional[str] = None) -> Optional[str]:
    """Why `admin` is not a genuine `<repo>/.git/worktrees/<name>` (None = ok).
    `repo_git`: the .git it must belong to, when the caller knows it."""
    real = os.path.realpath(admin)
    if os.path.basename(os.path.dirname(real)) != "worktrees":
        return "the worktree admin dir is not under .git/worktrees"
    common_real = os.path.dirname(os.path.dirname(real))
    if repo_git is not None and common_real != os.path.realpath(repo_git):
        return "the worktree admin dir belongs to another repository"
    common = _read_line(os.path.join(admin, "commondir"))
    if common is None:
        return "commondir is missing or not a plain file"
    target = common if os.path.isabs(common) else os.path.join(admin, common)
    if os.path.realpath(target) != common_real:
        return "commondir does not point at the repository's own .git"
    for name in ("HEAD", "config.worktree", "gitdir"):
        p = os.path.join(admin, name)
        if os.path.islink(p):
            return f"{name} of the worktree admin dir is a symlink"
    return None


def new_git_problem(path: str) -> Optional[str]:
    """Why the `.git` of a `new` workspace (a plain directory the sandbox can
    write) must not be trusted as a standalone repository (None = ok). It has
    to be a real directory without the entries that make git read ANOTHER
    repository or tree: `commondir`, `gitdir`, `worktrees/`, `objects/info/
    alternates`, and without symlinks in its top levels."""
    g = os.path.join(path, ".git")
    if os.path.islink(g) or not os.path.isdir(g):
        return ".git is not a plain directory"
    for name in ("commondir", "gitdir", "worktrees", os.path.join("objects", "info", "alternates")):
        if os.path.lexists(os.path.join(g, name)):
            return f".git/{name} is not allowed in a standalone repository"
    try:
        for top in (g, os.path.join(g, "objects"), os.path.join(g, "refs"), os.path.join(g, "info")):
            if not os.path.isdir(top):
                continue
            with os.scandir(top) as it:
                for e in it:
                    if e.is_symlink():
                        return f"{os.path.relpath(e.path, path)} is a symlink"
        for dirpath, dirnames, filenames in os.walk(os.path.join(g, "refs")):
            for n in dirnames + filenames:
                if os.path.islink(os.path.join(dirpath, n)):
                    return "a ref is a symlink"
    except OSError as e:
        return f".git cannot be read ({e.__class__.__name__})"
    return None


def new_location(path: str) -> Tuple[List[str], Dict[str, str]]:
    """git options that name a `new` workspace from the runner's own record of
    its path: explicit --git-dir/--work-tree (which win over `core.worktree`
    in the sandbox-writable config) after `new_git_problem` found nothing."""
    bad = new_git_problem(path)
    if bad:
        raise UnsafeGitLayout(bad)
    return ([f"--git-dir={os.path.join(path, '.git')}", f"--work-tree={path}"], {})


def _inside(child: str, root: str) -> bool:
    return child == root or child.startswith(root.rstrip("/") + "/")


def layout_problem(path: str) -> Optional[str]:
    """Why git run in `path` could read a gitdir/config the sandbox chose
    (None = fine or not a repository). An allowlist: a `.git` symlink is
    refused; a `.git` FILE is followed only when it names a genuine worktree
    admin dir (`<repo>/.git/worktrees/<n>`, commondir intact) or a submodule's
    `.git/modules/<n>`, and ONLY when that location, and the repository it
    belongs to, lie OUTSIDE the workspace folder itself (everything inside it
    is writable by the sandbox, so a complete fake `.git/worktrees/x` with its
    own `config` could live there). Anything else is refused."""
    g = os.path.join(path, ".git")
    if os.path.islink(g):
        return ".git is a symlink"
    if not os.path.isfile(g):
        return None
    t = _gitfile_target(path)
    if t is None:
        return ".git file is not a plain gitdir pointer"
    real = os.path.realpath(t)
    root = os.path.realpath(path)
    if _inside(real, root):
        return ".git file points inside the workspace"
    if os.path.lexists(os.path.join(t, "commondir")):
        bad = _admin_problem(t)
        if bad:
            return bad
        if _inside(os.path.dirname(os.path.dirname(real)), root):
            return "the worktree's repository lies inside the workspace"
        return None
    if "/.git/modules/" in real + "/":
        return None
    return ".git file does not point at a worktree admin dir or a submodule"


def argv_layout_problem(argv: Sequence[str], cwd: Optional[str]) -> Optional[str]:
    """`layout_problem` for the folder a `git ...` argv runs in: `-C <dir>`
    (relative to `cwd`) or `cwd`; nothing to check with an explicit --git-dir."""
    target = cwd
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        a = argv[i]
        if a.startswith("--git-dir"):
            return None
        if a == "-C" and i + 1 < len(argv):
            nxt = argv[i + 1]
            target = nxt if os.path.isabs(nxt) or not target else os.path.join(target, nxt)
        i += 2 if a in ("-C", "-c") else 1
    return layout_problem(target) if target else None


def worktree_admin_ok(admin_dir: str, repo: str, work: Optional[str] = None) -> bool:
    """The worktree's admin dir is writable from the sandbox; its `commondir`
    must still point at the repository's own .git, or every runner git call
    would read a config (and hooks) chosen by the sandbox. With `work` (the
    worktree folder) its `.git` file must also still point at this admin dir."""
    if _admin_problem(admin_dir, os.path.join(repo, ".git")):
        return False
    if work is not None:
        t = _gitfile_target(work)
        if os.path.islink(os.path.join(work, ".git")) or t is None \
                or os.path.realpath(t) != os.path.realpath(admin_dir):
            return False
    return True


def worktree_location(admin_dir: str, repo: str, work: str) -> Tuple[List[str], Dict[str, str]]:
    """The git options and env that name a worktree from TRUSTED paths only:
    the runner's records of the admin dir, the repository and the folder, never
    the `.git` file / `commondir` the sandbox can rewrite (GIT_COMMON_DIR makes
    git skip `commondir` altogether)."""
    return ([f"--git-dir={admin_dir}", f"--work-tree={work}"],
            {"GIT_COMMON_DIR": os.path.join(repo, ".git")})
