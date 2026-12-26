# SPDX-License-Identifier: MPL-2.0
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

- in every mode, the agent's `read` of a file of the sandbox outside /work
  (`/usr/lib/python3/…`, `/tmp/x`): the sandbox's own files, no tap (SPEC
  §25.22: Classic never asks for reads). Never /proc, /sys, /dev, /run (the
  process environment holds the session's egress token) nor the agent dir
  (denied earlier by `policy.py`).

None of them applies to a decision marked `no_auto` (the exfiltration guard
after a private read, SPEC §83.2): those keep asking.
"""
from __future__ import annotations

import os
import posixpath
import re
import shlex
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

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


# SPEC §855: what happens inside the sandbox only (its own filesystem, the registries through the egress proxy). Classic does
# not ask for them either; the exfiltration guard after a private read (`no_auto`) is decided before and still asks.
SANDBOX_LOCAL_REASONS = ("package install", "one-shot package runner", "inline interpreter code")

# `ask` reasons of policy.py that an Auto session approves in the sandbox
AUTO_SANDBOX_REASONS = ("inline interpreter code",)
REGISTRY_REASONS = ("package install",)


def auto_sandbox_ok(reason: str, registries: bool) -> bool:
    """An `ask` decision Auto may approve by itself in the sandbox, also in
    full access (where policy.py scopes it `external`)."""
    return reason in AUTO_SANDBOX_REASONS or (registries and reason in REGISTRY_REASONS)


# ── git add / git commit, performed by the runner (SPEC §83.3) ─────────────
# In a worktree session the sandbox cannot commit: the worktree's git dir is
# inside the main repository, outside the sandbox, on purpose (write access
# there would let it change the owner's hooks, config and refs). The runner
# performs the agent's commit instead, with the agent's message, on the session
# branch. The command itself never runs, so only a narrow grammar is accepted:
#
#     [git add <paths>|-A|-u && ...] git commit [-a] [-q] -m <subject> [-m <body>]
#
# Anything else that touches `git add` / `git commit` is refused with the
# reason, never run in the sandbox (where it would fail anyway).

@dataclass(frozen=True)
class CommitRequest:
    kind: str                   # "add" (stage only) | "commit"
    message: str = ""
    stage: str = "default"      # all | update | paths | default (the runner decides)
    paths: Tuple[str, ...] = ()

    @property
    def subject(self) -> str:
        return self.message.split("\n", 1)[0].strip()


COMMIT_FORM = ("use `git commit -m \"<subject>\" [-m \"<body>\"]`, optionally preceded by "
               "`git add <paths> &&` or `git add -A &&` — or the git_publish tool, which also removes files "
               "(`remove`: paths to stop tracking) and pushes (a `git rm` run as a command of its own is kept "
               "by the next commit)")
_GIT_GLOBAL_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                          "--config-env", "--super-prefix"}
_ADD_OPTS = {"-A": "all", "--all": "all", "-u": "update", "--update": "update"}
_MAX_MESSAGE = 20000
_GIT_SUBCOMMANDS = ("add", "commit")


def _segments(cmd: str) -> Optional[List[List[str]]]:
    """The command's words, split on unquoted shell operators (each operator is
    its own segment, e.g. ["&&"]). None when the quoting is broken."""
    try:
        lx = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        lx.commenters = ""
        toks = list(lx)
    except ValueError:
        return None
    out: List[List[str]] = [[]]
    for t in toks:
        if t and all(ch in "();<>|&" for ch in t):
            out += [[t], []]
        else:
            out[-1].append(t)
    return [s for s in out if s]


def _git_sub(seg: List[str]) -> Tuple[str, int]:
    """(subcommand, its index) of a `git ...` segment; ("", -1) otherwise."""
    if not seg or seg[0] != "git":
        return "", -1
    i = 1
    while i < len(seg) and seg[i].startswith("-"):
        i += 2 if seg[i] in _GIT_GLOBAL_WITH_VALUE else 1
    return (seg[i], i) if i < len(seg) else ("", -1)


def _add_paths(args: List[str], workspace: str) -> Tuple[str, List[str], str]:
    """(stage, paths, error) of `git add` arguments."""
    stage, paths = "", []
    for a in args:
        if a == "--":
            continue
        if a.startswith("-"):
            if a not in _ADD_OPTS:
                return "", [], (f"`git add {a}` is not accepted (only paths, -A/--all and -u/--update; "
                                "never --force)")
            if stage != "all":
                stage = _ADD_OPTS[a]
            continue
        if a.startswith(":") or "\0" in a or "\n" in a:
            return "", [], f"`git add {a}`: pathspec magic is not accepted, name the files"
        p = a
        if p.startswith("/"):
            root = workspace.rstrip("/")
            if p != root and not p.startswith(root + "/"):
                return "", [], f"`git add {a}`: only files of the workspace ({root}) can be committed"
            p = os.path.relpath(p, root)
        p = os.path.normpath(p)
        if p == ".." or p.startswith("../"):
            return "", [], f"`git add {a}`: only files of the workspace can be committed"
        paths.append(p)
    if stage == "all" or not paths:
        return stage or "all", [], ""
    return "paths", paths, ""


def _commit_message(args: List[str]) -> Tuple[List[str], bool, str]:
    """(message parts, -a given, error) of `git commit` arguments."""
    parts: List[str] = []
    tracked = False
    refused = ("only -m/--message, -a/--all and -q are accepted (no --amend, --no-verify, --fixup, "
               "--author, -F, -C, pathspecs…): " + COMMIT_FORM)
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-m", "--message"):
            if i + 1 >= len(args):
                return [], False, "`-m` needs a message: " + COMMIT_FORM
            parts.append(args[i + 1])
            i += 2
            continue
        if a.startswith("--message="):
            parts.append(a[len("--message="):])
        elif a in ("--all",):
            tracked = True
        elif a in ("--quiet",):
            pass
        elif a.startswith("-") and not a.startswith("--") and len(a) > 1:
            j = 1
            while j < len(a):
                ch = a[j]
                if ch == "a":
                    tracked = True
                elif ch == "q":
                    pass
                elif ch == "m":
                    rest = a[j + 1:]
                    if rest:
                        parts.append(rest)
                    elif i + 1 < len(args):
                        i += 1
                        parts.append(args[i])
                    else:
                        return [], False, "`-m` needs a message: " + COMMIT_FORM
                    break
                else:
                    return [], False, f"`git commit {a}`: " + refused
                j += 1
        else:
            return [], False, f"`git commit {a}`: " + refused
        i += 1
    return parts, tracked, ""


def git_commit_request(cmd: str, workspace: str = "/work") -> Tuple[Optional[CommitRequest], str]:
    """The agent's `git add` / `git commit` as the runner performs it.

    (None, "")   the command does not stage or commit: the normal policy applies;
    (None, why)  it does, in a form the runner refuses (the reason is for the agent);
    (req, "")    the runner stages (and commits) as `req` says."""
    segs = _segments(cmd or "")
    if segs is None:
        if re.search(r"\bgit\b[^\n]*\b(add|commit)\b", cmd or ""):
            return None, "the command's quoting could not be read: " + COMMIT_FORM
        return None, ""
    subs = [_git_sub(s) for s in segs]
    if "commit" not in [sub for sub, _ in subs] and not all(
            sub == "add" or seg == ["&&"] for seg, (sub, _) in zip(segs, subs)):
        # no commit, and not only `git add`s (`git add -A && git push`): the
        # normal policy (and the push's own answer) applies
        return None, ""
    # words and operators alternate, and the only operator is `&&`
    if len(segs) % 2 == 0 or any(seg != ["&&"] for seg in segs[1::2]):
        return None, "chain the commands only with &&: " + COMMIT_FORM
    stage, paths, message = "", [], None
    words = list(zip(segs[0::2], subs[0::2]))
    for n, (seg, (sub, at)) in enumerate(words):
        if sub not in _GIT_SUBCOMMANDS:
            return None, ("the runner performs `git add` / `git commit` in this worktree: run them as a "
                          "command of their own (chained only with &&, no other commands): " + COMMIT_FORM)
        if at != 1:
            return None, "no git global options (-C, -c, --git-dir…) on add/commit: " + COMMIT_FORM
        if any(t == "git" for t in seg[1:]):
            return None, "one git command per line, chained with &&: " + COMMIT_FORM
        if sub == "add":
            st, ps, err = _add_paths(seg[2:], workspace)
            if err:
                return None, err
            if st == "all" or stage == "all":
                stage, paths = "all", []
            elif st == "update" and stage in ("", "update"):
                stage = "update"
            else:
                stage, paths = "paths", paths + [p for p in ps if p not in paths]
            continue
        if n != len(words) - 1:
            return None, "`git commit` must be the last command and appear once: " + COMMIT_FORM
        parts, tracked, err = _commit_message(seg[2:])
        if err:
            return None, err
        if not "".join(parts).strip():
            return None, "a commit message is required: " + COMMIT_FORM
        if any("$(" in p or "`" in p for p in parts):
            return None, ("write the message literally with -m (no command substitution, no heredoc): "
                          + COMMIT_FORM)
        message = "\n\n".join(p.strip() for p in parts if p.strip())
        if len(message) > _MAX_MESSAGE:
            return None, f"the commit message is longer than {_MAX_MESSAGE} characters"
        if tracked and not stage:
            stage = "update"
    if message is None:
        return CommitRequest("add", stage=stage or "all", paths=tuple(paths)), ""
    return CommitRequest("commit", message=message, stage=stage or "default", paths=tuple(paths)), ""
_SANDBOX_READ_DENY = ("/proc", "/sys", "/dev", "/run", "/home/agent", "/root")


def sandbox_read_ok(path: str) -> bool:
    """A `read` outside /work that only reads the sandbox's own files."""
    p = posixpath.normpath(str(path or ""))
    if not p.startswith("/") or "\x00" in p:
        return False
    return not any(p == d or p.startswith(d + "/") for d in _SANDBOX_READ_DENY)


# ── git / PR work through the server (SPEC §124.3) ─────────────────────────
# The 2026-10-29 session published by hand through host_exec: `docker cp` of
# git objects out of the sandbox, commit objects built with printf, `git
# update-ref`, the remote session branch deleted and recreated with `gh api`,
# `gh pr merge` past the runner's CI check. The session's git and PR work has
# its own tools (git_publish, open_pr, pr_status, merge_pr, pr_verify): on the
# server these forms are refused, whatever the mode.
_PLUMBING_RX = re.compile(r"\bgit\b[^|;&\n]*?\s(commit-tree|hash-object|mktree|write-tree|update-ref|"
                          r"update-index|read-tree|unpack-objects|fast-import|replace|filter-branch|"
                          r"filter-repo|symbolic-ref)\b")
_DOCKER_CP_GIT_RX = re.compile(r"\bdocker\s+(?:container\s+)?cp\b[^|;&\n]*\.git\b")
_GH_REFS_RX = re.compile(r"\bgh\s+api\b[^|;&\n]*git/refs")
_GH_PR_RX = re.compile(r"\bgh\s+pr\s+(merge|create|close|edit|ready)\b")
_GIT_WRITE_RX = re.compile(r"\bgit\b[^|;&\n]*?\s(push|commit|reset|rebase|merge|cherry-pick|branch\s+-[dDmM]|"
                           r"tag|am|apply|checkout|switch|restore|rm|mv|add|stash)\b")


def host_git_workaround(cmd: str, cwd: str = "", session_paths: Tuple[str, ...] = (),
                        repo_slug: str = "") -> str:
    """Why a host_exec command is refused as git/PR plumbing that the
    session's own tools do safely, or "" when it is not."""
    c = str(cmd or "")
    tools = ("use git_publish (commit + push of the session branch), git_reset_session (drop local commits, "
             "reset/clean the session worktree), open_pr, pr_status, merge_pr and pr_verify: they need no "
             "credential in the sandbox")
    if _PLUMBING_RX.search(c):
        return f"hand-made git objects or refs on the server ({_PLUMBING_RX.search(c).group(1)}): {tools}"
    if _DOCKER_CP_GIT_RX.search(c):
        return f"copying git data in or out of a container: {tools}"
    if _GH_REFS_RX.search(c):
        return f"rewriting or deleting remote branches through the forge API: {tools}"
    here = [p.rstrip("/") for p in session_paths if p and len(p.rstrip("/")) > 1]
    about_session = any(p and (p in c or (cwd or "").rstrip("/").startswith(p)) for p in here) \
        or bool(repo_slug and repo_slug.lower() in c.lower())
    m = _GH_PR_RX.search(c)
    if m and about_session:
        return f"`gh pr {m.group(1)}` on the session's repository: {tools} (merge_pr checks CI and approvals)"
    if about_session and _GIT_WRITE_RX.search(c):
        return (f"git on the session's repository through the server ({_GIT_WRITE_RX.search(c).group(1)}): "
                f"work in /work with your normal tools and {tools}")
    return ""


# ── the session's own work on the server (SPEC §855) ────────────────────
# `host_exec` / `host_write` act on the real server. Classic asks for them, EXCEPT work that stays inside the session's OWN
# worktree: running its tests, build, lint and formatter, and git add / commit / status / diff there; writing a file in it.
# A command qualifies only when the whole of it is understood: the strict tokenizer of `readonly` must accept it, every
# simple command is a known toolchain call, every path it names (and its working directory, and every redirection) is
# inside the worktree after normalisation, and nothing is substituted, assigned or run through a shell. Anything else asks.
_OWN_PLAIN = frozenset({"true", "false", "cd", "echo", "ls", "cat", "pwd", "head", "tail", "wc", "grep", "rg", "sort", "uniq", "diff", "test", "["})
# program -> the subcommands (first non-option word) it may run; None = any (the programs above)
_OWN_SUBS = {
    "git": {"add", "commit", "status", "diff", "log", "show", "stash", "rev-parse", "ls-files"},
    "npm": {"test", "run-test"}, "pnpm": {"test"}, "yarn": {"test"}, "bun": {"test"},
    "go": {"test", "build", "vet", "fmt"},
    "cargo": {"test", "build", "check", "clippy", "fmt"},
    "make": {"test", "build", "lint", "fmt", "format", "check", "all", "typecheck"},
}
_OWN_RUN = {"test", "build", "lint", "format", "fmt", "typecheck", "check"}      # `npm run <one of these>`
_OWN_PYMOD = {"pytest", "ruff", "black", "mypy", "unittest", "compileall"}      # `python3 -m <one of these>`
_SYS_BIN = ("/usr/bin", "/usr/local/bin", "/bin")


def _inside_own(path: str, cwd: str, own: Tuple[str, ...]) -> bool:
    p = str(path or "")
    if p == "/dev/null":
        return True
    if not p or p.startswith(("~", "$")) or "\x00" in p:
        return False
    full = posixpath.normpath(p if p.startswith("/") else posixpath.join(cwd or "/", p))
    for o in own:
        o = posixpath.normpath(o)
        if len(o) > 1 and (full == o or full.startswith(o.rstrip("/") + "/")):
            return True
    return False


_LINTERS = frozenset({"ruff", "black", "isort", "flake8", "mypy", "pyright", "eslint", "prettier", "tsc", "biome", "gofmt", "shellcheck"})


def own_toolchain_id(prog: str, args: List[str]) -> str:
    """The catalogue entry (`classic_params.TOOLCHAIN`) a toolchain call belongs to, '' when it is none of them."""
    if prog == "pytest":
        return "pytest"
    if prog in ("python", "python3"):
        if len(args) >= 2 and args[0] == "-m" and args[1] in _OWN_PYMOD:
            return "pytest" if args[1] == "pytest" else "python_tools"
        return ""
    if prog in _LINTERS:
        return "linters"
    if prog in ("vitest", "jest"):
        return "js_tests"
    if prog in ("npm", "pnpm", "yarn", "bun") and args:
        if args[0] == "test":
            return "js_tests"
        if args[0] == "run" and len(args) >= 2 and args[1] in _OWN_RUN:
            return "js_scripts"
        return ""
    if prog in ("go", "cargo", "make"):
        return prog if args and not args[0].startswith("-") and args[0] in _OWN_SUBS.get(prog, ()) else ""
    if prog == "git" and args and not args[0].startswith("-"):
        return "git_read" if args[0] in ("status", "diff", "log", "show", "rev-parse", "ls-files") else (
            "git_local" if args[0] in ("add", "commit", "stash") else "")
    return ""


def _own_sub(prog: str, args: List[str]) -> bool:
    """Is `prog args` one of the toolchain calls Classic lets through, and is its catalogue entry switched on for this person?
    (options before the subcommand are not modelled: ask)"""
    from . import classic_params
    ident = own_toolchain_id(prog, args)
    return bool(ident) and ident in classic_params.current().own_toolchain


def host_own_exec(cmd: str, cwd: str, own: Tuple[str, ...]) -> bool:
    """True when a server command is the session's own work in its own worktree (see above). `own`: the worktree paths."""
    from . import readonly
    own = tuple(p for p in own if p)
    if not own or not _inside_own(cwd or "", "/", own):
        return False
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True)
    except readonly.Unsafe:
        return False
    here = posixpath.normpath(cwd)
    any_cmd = False
    for simple in parts:
        words = [w for w in simple.words]
        if not words:
            continue
        if any(w.substs or w.glob and w.text.startswith("/") for w in words):
            return False
        argv = [w.text for w in words]
        prog = argv[0]
        if "=" in prog.split("/")[0] or prog.startswith(("./", "../", "~")):
            return False                        # an assignment, or a program given by a relative path
        if prog.startswith("/"):
            if posixpath.dirname(prog) not in _SYS_BIN:
                return False
            prog = posixpath.basename(prog)
        args = argv[1:]
        if prog == "cd":
            if len(args) != 1 or not _inside_own(args[0], here, own):
                return False
            here = posixpath.normpath(args[0] if args[0].startswith("/") else posixpath.join(here, args[0]))
            continue
        if prog == "git" and len(args) >= 2 and args[0] == "-C":      # `git -C <worktree> status`
            if not _inside_own(args[1], here, own):
                return False
            args = args[2:]
        if prog not in _OWN_PLAIN and not _own_sub(prog, args):
            return False
        for a in args:
            if a.startswith("/") or ".." in a.split("/") or a.startswith("~"):
                if not _inside_own(a, here, own):
                    return False
        if any(not _inside_own(t, here, own) for t in simple.writes) or any(not _inside_own(t, here, own) for t in simple.reads):
            return False
        any_cmd = True
    return any_cmd


# ── undoable cleanup inside the session's own worktree (policy review 2026-12) ─────────────────────
# `rm -rf build/`, `find . -name '*.pyc' -delete` (and `git reset --hard` & co. in the sandbox, `git_reset_session` on the server) used to be
# «destructive» wherever they ran, so Semi-auto asked for every one of them. Confined to the session's OWN worktree they
# are different: the runner takes `workspace.snapshot` first (tracked, changed AND untracked files, as a commit under
# refs/eri/snapshots, which `git reset --hard` / `git clean` cannot reach), so what they remove can be restored. NOT
# covered by the snapshot, and said so in the PR: files git ignores (build output, node_modules, caches: regenerated by
# the build) and anything outside the worktree (which is why every operand must be inside it).
# git itself is NOT here (the session's own git tools snapshot on their own); neither are branch/stash/tag deletion, push.
_RM_FLAGS = set("rRfvid")
_RM_LONG = {"--recursive", "--force", "--verbose", "--dir", "--interactive=never"}
_FIND_VALUE = {"-name", "-iname", "-type", "-maxdepth", "-mindepth", "-mtime", "-path", "-ipath"}
_FIND_FLAG = {"-delete", "-empty", "-not", "!", "-depth"}
_VALUE_RX = re.compile(r"^[A-Za-z0-9_.*?/+-]{1,80}$")


def _real_inside(path: str, own: Tuple[str, ...], real: Callable[[str], str]) -> bool:
    """`path` resolved through every symlink is inside the worktree resolved the same way (the sandbox owns /work: it can plant
    `dist -> /srv/appdata`, and a snapshot of the worktree would not bring back what `rm -rf dist/*` deletes there)."""
    try:
        rp = posixpath.normpath(real(path))
        return any(rp == r or rp.startswith(r.rstrip("/") + "/") for r in (posixpath.normpath(real(o)) for o in own))
    except Exception:  # noqa: BLE001 - not resolvable: not provably inside
        return False


def _link_free(path: str, own: Tuple[str, ...], real: Callable[[str], str]) -> bool:
    """No symlink anywhere between the worktree root and `path`: resolving it gives the root's own resolution plus the same
    tail. This is what leaves the sandbox nothing to swap AFTER the check that is not already a link at the moment of the check
    (a swap in the microseconds before the shell walks the path is the residual window, said in the PR)."""
    try:
        p = posixpath.normpath(path)
        for o in own:
            o = posixpath.normpath(o)
            if p == o or p.startswith(o.rstrip("/") + "/"):
                want = posixpath.normpath(real(o).rstrip("/") + p[len(o):])
                return posixpath.normpath(real(p)) == want
    except Exception:  # noqa: BLE001 - not resolvable: not provably free of links
        return False
    return False


_GLOB_CH = re.compile(r"[*?\[]")


def _rewrite_path(a: str, here: str, own: Tuple[str, ...], real: Callable[[str], str]) -> bool:
    """An operand of a cleanup: inside the worktree after normalisation AND after symlinks, never `.git`, never the worktree
    itself. A plain operand is removed as itself (a symlink is removed as a link), so only its parent must resolve inside; a
    trailing slash or a pattern (`dist/*`) acts THROUGH what is named, so then the folder it opens must resolve inside."""
    if not a or a.startswith(("-", "~", "$")) or ".." in a.split("/") or "\x00" in a:
        return False
    full = posixpath.normpath(a if a.startswith("/") else posixpath.join(here, a))
    g = _GLOB_CH.search(full)
    if g:
        if _GLOB_CH.search(posixpath.dirname(full)):
            return False                              # a wildcard in a FOLDER component (`build/*/x`) walks through links the check never sees
        if posixpath.basename(full).startswith("."):
            return False                              # `.*` would match `.git` and `..`
        pre = full[:g.start()]
        pre = pre.rstrip("/") if pre.endswith("/") else posixpath.dirname(pre)
        if any(posixpath.normpath(o) == posixpath.normpath(pre) for o in own):
            return False                              # `rm -rf *` at the top of the worktree: too wide (ignored files are not in the snapshot)
        return bool(pre) and _inside_own(pre, "/", own) and _link_free(pre, own, real) and ".git" not in full.split("/")
    if not _inside_own(full, "/", own) or ".git" in full.split("/"):
        return False
    if any(posixpath.normpath(o) == full for o in own):
        return False                                  # the worktree itself
    if a.endswith("/"):
        return _link_free(full, own, real)
    return _link_free(posixpath.dirname(full), own, real)
# Known limit, said plainly: the check resolves symlinks when it runs and code-hostd runs it again just before the command,
# but a link swapped in between (a race with the sandbox) is not excluded; a wildcard is only ever the LAST component, and
# what it matches is removed as itself (a link is removed as a link, never followed).


def host_own_rewrite(cmd: str, cwd: str, own: Tuple[str, ...], real: Optional[Callable[[str], str]] = None) -> bool:
    """True when a server command is a cleanup confined to the session's own worktree (see above) and so may run after a
    snapshot. `cwd` must be inside it; code-hostd calls this again with `own=(cwd,)`, so every operand must also be
    inside the working directory."""
    from . import readonly
    real = real or os.path.realpath
    own = tuple(p for p in own if p)
    if not own or not cwd or not _inside_own(cwd, "/", own) or not _real_inside(cwd, own, real) or not _link_free(cwd, own, real):
        return False
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=False)
    except readonly.Unsafe:
        return False
    here = posixpath.normpath(cwd)
    rewrote = False
    for simple in parts:
        words = list(simple.words)
        if not words or simple.reads or simple.writes or simple.op in ("|", "|&", "||"):
            return False
        if any(w.substs for w in words):
            return False
        argv = [w.text for w in words]
        prog, args = argv[0], argv[1:]
        glob_ok = prog == "rm"
        if any(w.glob for w in words) and not glob_ok:
            return False
        if prog.startswith("/") and posixpath.dirname(prog) in _SYS_BIN:
            prog = posixpath.basename(prog)
        if prog == "cd":
            if len(args) != 1 or not _inside_own(args[0], here, own):
                return False
            here = posixpath.normpath(args[0] if args[0].startswith("/") else posixpath.join(here, args[0]))
            if not _link_free(here, own, real):
                return False
            continue
        if prog in ("rm", "rmdir"):
            flags = [a for a in args if a.startswith("-")]
            ops = [a for a in args if not a.startswith("-")]
            if any(not ((a.startswith("-") and not a.startswith("--") and set(a[1:]) <= _RM_FLAGS and len(a) > 1) or a in _RM_LONG)
                   for a in flags) or not ops:
                return False
            if not all(_rewrite_path(a, here, own, real) for a in ops):
                return False
        elif prog == "find":
            targets = []
            k = 0
            while k < len(args) and not args[k].startswith("-") and args[k] not in ("!", "(", ")"):
                targets.append(args[k])
                k += 1
            rest = args[k:]
            if not targets or "-delete" not in rest:
                return False
            i = 0
            while i < len(rest):
                if rest[i] in _FIND_FLAG:
                    i += 1
                elif rest[i] in _FIND_VALUE and i + 1 < len(rest) and _VALUE_RX.match(rest[i + 1]):
                    i += 2
                else:
                    return False
            if not all((a == "." and _link_free(here, own, real)) or (a != "." and _rewrite_path(a.rstrip("/") + "/", here, own, real))
                       for a in targets):
                return False
        else:
            return False                    # git on the session's repository goes through git_reset_session (`host_git_workaround`)
        rewrote = True
    return rewrote


_OWN_WRITERS = frozenset({"sed", "tee", "touch", "mkdir", "chmod"})
_OWN_PLAIN_OUT = frozenset({"echo", "printf", "cat", "head", "tail", "sort", "uniq", "wc", "grep", "true"})


def host_own_file_write(cmd: str, cwd: str, own: Tuple[str, ...]) -> bool:
    """`sed -i f`, `tee f`, `echo x > f`, `chmod +x f`, `mkdir d` where every file they write is inside the session's own
    worktree (judged like `host_own_write`: not `.git`, not a secret file, not through a symlink out of it)."""
    from . import readonly
    own = tuple(p for p in own if p)
    if not own or not cwd or not _inside_own(cwd, "/", own):
        return False
    try:
        parts = readonly.tokenize(str(cmd or ""), collect_writes=True)
    except readonly.Unsafe:
        return False
    here = posixpath.normpath(cwd)
    seen = False
    for simple in parts:
        words = list(simple.words)
        if not words or simple.reads or any(w.substs or w.glob for w in words):
            return False
        argv = [w.text for w in words]
        prog, args = posixpath.basename(argv[0]), argv[1:]
        if prog == "cd":
            if len(args) != 1 or not _inside_own(args[0], here, own):
                return False
            here = posixpath.normpath(args[0] if args[0].startswith("/") else posixpath.join(here, args[0]))
            continue
        if prog not in _OWN_WRITERS and prog not in _OWN_PLAIN_OUT:
            return False
        targets = list(simple.writes)
        if prog in _OWN_WRITERS:
            ops = [a for a in args if not a.startswith("-")]
            if prog == "sed":
                ops = ops[1:]
            if prog == "chmod":
                ops = ops[1:]
            targets += ops
            seen = True
        for t in targets:
            if t == "/dev/null":
                continue
            full = t if t.startswith("/") else posixpath.join(here, t)
            if ".." in t.split("/") or not host_own_write(full, own):
                return False
        if simple.writes:
            seen = True
    return seen


def host_own_write(path: str, own: Tuple[str, ...], real: Optional[Callable[[str], str]] = None) -> bool:
    """A server file inside the session's own worktree, never inside `.git`, and not through a symlink that leads out of it
    (the path is resolved as the runner sees it; a path that does not exist yet is judged by its nearest existing parent)."""
    p = posixpath.normpath(str(path or ""))
    own = tuple(x for x in own if x)
    if not p.startswith("/") or "/.git/" in p + "/" or posixpath.basename(p) in (".env", ".git") or not _inside_own(p, "/", own):
        return False
    if real is not None:
        # a caller with its own resolver (code-hostd: the HOST's namespace, `hostops._resolve(strict=False)`: the part that exists
        # resolved, the rest as written); the container's own file system is not the server's
        try:
            return _inside_own(posixpath.normpath(real(p)), "/", tuple(real(x) for x in own) + own)
        except Exception:  # noqa: BLE001 - not resolvable: not provably inside
            return False
    q = p
    while q != "/" and not os.path.lexists(q):
        q = posixpath.dirname(q)
    full = posixpath.normpath(os.path.realpath(q) + p[len(q):] if q != "/" else p)      # the part that exists resolved, the rest as written
    return _inside_own(full, "/", tuple(os.path.realpath(x) for x in own) + own)


# ── code context is not private data (SPEC §855) ────────────────────────
# The exfiltration guard arms after the session READS the owner's private data. The code graph and the offline docs of the
# coding MCP server are the project's own code and public documentation: querying them used to arm the guard for the rest of the
# session (the whole of Classic's «asks every 2-3 actions»). The sessions journal, the tickets and the work context stay private.
CODE_CONTEXT_TOOLS = frozenset({"query_graph", "explain_node", "path_between", "affected_by", "get_graph_report", "architecture_diagram",
                                "list_repos", "search_offline_docs", "read_offline_doc", "how_this_works"})


def code_context_read(policy, tool: str, args) -> bool:
    """A read that does not make the session «private»: the coding MCP's code graph and offline docs, and a directory LISTING
    (`host_ls`: names, no content) of a path the read denylist does not cover. Off with CODE_CLASSIC_RELAXED=0."""
    from . import asklist, hostops
    if not asklist.relaxed():
        return False
    try:
        if tool == "host_ls":
            p = str((args or {}).get("path") or "")
            return bool(p) and p.startswith("/") and not hostops.deny_reason(p)
        if not policy._is_mcp(tool):
            return False
        a = args or {}
        if policy._mcp_server(tool, a) != "eri-coding":
            return False
        name = str(a.get("tool") or "") or tool
        for pref in ("mcp__eri-coding__", "eri-coding_", "eri-coding__"):
            if name.startswith(pref):
                name = name[len(pref):]
        return name in CODE_CONTEXT_TOOLS
    except Exception:  # noqa: BLE001 - never weaken the guard on a surprise
        return False
