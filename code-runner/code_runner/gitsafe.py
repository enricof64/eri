# SPDX-License-Identifier: AGPL-3.0-only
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
submodules recursed into by `status --ignore-submodules=none` read their own
config, which is not scanned here; transport settings (`url.*.insteadOf`,
proxies, `core.sshCommand`, credential helpers) are checked only on push, by
`push_config_problems`.
"""
from __future__ import annotations

import os
import subprocess
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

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
    return _append(harden(env), driver_overrides(argv, env, cwd))


# Repository config keys that could send a push (and its auth header)
# elsewhere, or run a program during it. Lower-case, as `git config -l` prints.
_PUSH_DENY_PREFIXES = ("url.", "credential.", "core.sshcommand", "core.gitproxy",
                       "core.askpass", "http.", "https.")
_REMOTE_DENY_SUBKEYS = ("proxy", "receivepack", "uploadpack", "vcs", "proxyauthmethod")


def push_config_problems(path: str, env: Mapping[str, str],
                         scopes: tuple = ("local", "worktree")) -> List[str]:
    """Keys of the repository's own config (in `scopes`) that must not steer an
    authenticated push: URL rewrites, proxies, credential helpers, transport
    programs, extra HTTP headers/TLS settings. Ordinary remotes are fine (the
    runner pushes to an explicit URL), unless named after a URL."""
    r = subprocess.run(["git", "-C", path, "config", "--list", "--show-scope"],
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


def worktree_admin_ok(admin_dir: str, repo: str) -> bool:
    """The worktree's admin dir is writable from the sandbox; its `commondir`
    must still point at the repository's own .git, or every runner git call
    would read a config (and hooks) chosen by the sandbox."""
    try:
        with open(os.path.join(admin_dir, "commondir")) as f:
            common = f.read().strip()
    except OSError:
        return False
    target = common if os.path.isabs(common) else os.path.join(admin_dir, common)
    return os.path.realpath(target) == os.path.realpath(os.path.join(repo, ".git"))
