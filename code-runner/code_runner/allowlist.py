# SPDX-License-Identifier: MPL-2.0
"""The POSITIVE allowlist of ERI Code for everyone who is not an administrator (SPEC §998.4).

Why it exists. Every earlier round of review found two or three new ways round a BLOCKLIST classifier of shell strings
(`fullauto.host_exec_class` says what is dangerous; whatever it did not name ran by itself, `host_exec` in Semi-auto and
Full-auto). A blocklist never converges. For a member the rule is inverted:

    a command runs without a tap ONLY when it is read by the strict tokenizer in full AND is one of the forms below;
    anything else, whatever it is, asks. Nothing here says what is dangerous.

The forms (one table, `FORMS`, and the per-tool data in `TOOLS`; the golden tests in `tests/test_allowlist_golden.py` pin both
and run a corpus of adversarial commands that must all ask):

- `readonly`   (a) the read-only classifier in its STRICT flavour (`readonly.classify(strict=True)`): no `$(…)`, no `$?`, no
               here-document, no inline interpreter, no curl. Decided where it is used, not here.
- `own_tool`   (d) a test / lint / build / local-git call of the language tooling, in the session's own worktree, built from
               exact flags (`TOOLS`); a flag that is not listed, `--`, an abbreviation, an unknown binary: ask.
- `own_write`  (b) a small file edit in the own worktree (`touch`, `mkdir`, `chmod 755`, `tee`, `sed -i 's/a/b/'`, `echo x > f`).
- `own_cleanup`(b) `rm` / `find -delete` confined to the worktree (`autorules.host_own_rewrite`), after a snapshot.
- `curl_get`   (c) one structured http(s) GET/HEAD to the LAN, a registry or a forge, exact flags only, hardened by the runner.

The check is shared: the runner (`session_host`) and the broker (`hostd`) call the SAME functions with the same arguments (the
worktree root travels signed in the request as `_own_root`), so they cannot disagree. Pure apart from `real` (the symlink
resolver of whoever calls) and the file system it reads through it.

Fail closed: a category that is not in `NON_ADMIN_AUTO` (or in `OUT_OF_SCOPE`) asks for a member in Semi-auto and Full-auto
(`approval_policy`), so a category added tomorrow asks until somebody decides otherwise on purpose.
"""
from __future__ import annotations

import os
import posixpath
import re
from typing import Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from . import asklist as A
from . import readonly

VERSION = 3

# ── which categories may run without a tap for a member (Semi-auto, Full-auto) ─────────────────────────────────────────
# Only categories that a POSITIVE predicate above assigns, or that are not the outcome of classifying a shell string.
NON_ADMIN_AUTO: FrozenSet[str] = frozenset({
    A.LOCAL,             # a file edit inside the workspace (policy rule of the sandbox, not a shell string)
    A.GIT_REWRITE,       # sandbox history rewrite, the worktree is snapshotted first
    A.HOST_OWN,          # own_tool / own_write (this module)
    A.HOST_OWN_REWRITE,  # own_cleanup, snapshot first
    A.NET_READ,          # curl_get (this module); never wget
    A.FORGE_READ,        # `gh <noun> view|list|…` read through the tokenizer (`gh_read`)
})
# not outcomes of classifying a shell string: unchanged by this PR (said in SPEC §998.4)
OUT_OF_SCOPE: FrozenSet[str] = frozenset({
    A.CHILD_AGENT, A.MCP_WRITE, A.MCP_CODE_WRITE, A.PUSH_BRANCH, A.MERGE_OTHER,
})
# floors already ask or refuse these; listed so the table below is complete (a test checks every category is in exactly one set)
ALREADY_FLOORED: FrozenSet[str] = frozenset({
    A.DELETE_OUTSIDE, A.PUSH_DEFAULT, A.FORCE_PUSH, A.MERGE_DEFAULT, A.HOST_DESTRUCTIVE, A.HOST_UNCHECKED, A.HOST_BOOT,
    A.HOST_PROTECTED_READ, A.HOST_PROTECTED_WRITE, A.EXFIL_UNKNOWN, A.DEPENDENCY, A.HOST_SERVICE, A.HOST_DATA, A.HOST_NET_WRITE,
})
# everything else asks for a member: sandbox_risky, sandbox_local (installs, inline interpreters, one-shot runners), host_write,
# host_exec, host_move, host_file_write, exfil_known

FORMS: Dict[str, Dict[str, str]] = {
    "readonly": {"category": "(none: auto-approved as a read)", "how": "readonly.classify(strict=True)"},
    "own_tool": {"category": A.HOST_OWN, "how": "TOOLS, exact flags, paths inside the own worktree"},
    "own_write": {"category": A.HOST_OWN, "how": "WRITERS, targets inside the own worktree"},
    "own_move": {"category": A.HOST_OWN_REWRITE, "how": "MOVERS (cp, mv), every operand inside the worktree or the session scratch, snapshot first"},
    "own_cleanup": {"category": A.HOST_OWN_REWRITE, "how": "autorules.host_own_rewrite + snapshot"},
    "curl_get": {"category": A.NET_READ, "how": "CURL, hardened, literal http(s) URLs"},
    "gh_read": {"category": A.FORGE_READ, "how": "GH_READ_NOUNS x GH_READ_VERBS, plain words"},
}

# ── the grammar every form lives in ────────────────────────────────────────────────────────────────────────────────────
MAX_CMD = 1500
MAX_SIMPLES = 6
_PRINTABLE = re.compile(r"^[\x20-\x7e]*$")                     # no control character, no non-ASCII letter, no NUL, no newline
SAFE_WORD = re.compile(r"^[A-Za-z0-9_./:=@%+,#-]{1,300}$")      # the characters of a path, a flag, a ref; nothing a shell reads
_PATHISH = re.compile(r"^[A-Za-z0-9_./@%+,#=-]{1,200}$")
_NODE_ID = re.compile(r"^[A-Za-z0-9_]{1,80}$")
_SEQ_OPS = ("&&", ";", "")                                      # no pipe, no `||`, no `&`, no here-doc, no subshell


_COMMENT = re.compile(r"(^|\s)#")


def _basic(cmd: str) -> bool:
    """Printable ASCII, one line, no backslash (no escape, no line continuation), no comment, not long."""
    c = str(cmd or "")
    return bool(c.strip()) and len(c) <= MAX_CMD and bool(_PRINTABLE.match(c)) and "\\" not in c and not _COMMENT.search(c)


def _shape_ok(parts: List["readonly.Simple"]) -> bool:
    """The shape every form shares: simple commands joined by `&&` or `;` only (the last one with no operator at all), a program
    that is a plain unquoted name, and no quote that is not needed (a quoted `'commit'` or `'-q'` is somebody hiding a word)."""
    if not parts or len(parts) > MAX_SIMPLES:
        return False
    for i, s in enumerate(parts):
        if not s.words or s.heredoc is not None or s.reads:
            return False
        if s.op != ("" if i == len(parts) - 1 else s.op) or (i < len(parts) - 1 and s.op not in ("&&", ";")):
            return False
        if not _plain_prog(s.words[0]) or any(w.substs for w in s.words):
            return False
        prog = s.words[0].text
        for k, w in enumerate(s.words[1:], 1):
            # a quote that hides nothing (`'commit'`, `'-q'`) is somebody hiding a word; scripts, messages and echo text may be quoted
            if w.quoted and SAFE_WORD.match(w.text) and (w.text.startswith("-") or (k == 1 and prog not in WRITERS)):
                return False
    return True


def _tokens(cmd: str, writes: bool = True) -> Optional[List[readonly.Simple]]:
    """The command as simple commands, or None (= not understood = ask): printable ASCII only, no backslash anywhere (no
    escapes, no line continuation), the strict tokenizer (no `$`, no substitution, no ANSI-C, no here-doc, no brace
    expansion, no background job, no unquoted redirect other than the file targets it records), at most `MAX_SIMPLES`."""
    c = str(cmd or "")
    if not _basic(c):
        return None
    try:
        parts = readonly.tokenize(c, collect_writes=writes)
    except readonly.Unsafe:
        return None
    if not _shape_ok(parts) or any(w.glob for s in parts for w in s.words):
        return None
    return parts


# the two programs that are a relative path on purpose: the session venv's own pip, and the project's gradle wrapper. They are
# checked as paths inside the worktree (after symlinks) in `match_exec`; a pip that is not the venv's own is `pip` (machine-wide)
_PATH_PROG = re.compile(r"^(?:\./)?(?:\.venv|venv)/bin/pip3?$|^\./gradlew$")


_VENV_PIP = re.compile(r"(?:^|[\s;&])(?:\./)?(?:\.venv|venv)/bin/pip3?\s+install\s")


def _plain_prog(w: "readonly.Word") -> bool:
    t = w.text
    if w.quoted or "=" in t:
        return False
    return bool(re.fullmatch(r"[a-z][a-z0-9._+-]{0,30}", t)) or bool(_PATH_PROG.match(t))


# ── paths ──────────────────────────────────────────────────────────────────────────────────────────────────────────────
def _inside(path: str, own: Sequence[str]) -> bool:
    p = posixpath.normpath(path)
    for o in own:
        o = posixpath.normpath(o)
        if len(o) > 1 and (p == o or p.startswith(o.rstrip("/") + "/")):
            return True
    return False


def _real_inside(path: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    try:
        rp = posixpath.normpath(real(path))
        return any(rp == r or rp.startswith(r.rstrip("/") + "/") for r in (posixpath.normpath(real(o)) for o in own))
    except Exception:  # noqa: BLE001 - not resolvable: not provably inside
        return False


def own_operand(a: str, here: str, own: Sequence[str], real: Callable[[str], str], node_id: bool = False) -> bool:
    """A path operand: plain characters, not an option, no `~`, no `..`, no `.git`, inside the worktree after normalisation
    AND after symlinks (a link planted in the worktree towards the server is refused; a link swapped in the instant between
    this check and the command is the residual window, SPEC §998.4)."""
    if node_id and "::" in a:
        a, _, rest = a.partition("::")
        if not all(_NODE_ID.match(x) for x in rest.split("::")):
            return False
    if not _PATHISH.match(a) or a.startswith(("-", "~")) or ".." in a.split("/") or ".git" in a.split("/"):
        return False
    full = posixpath.normpath(a if a.startswith("/") else posixpath.join(here, a))
    return _inside(full, own) and _real_inside(full, own, real)


def _cwd_ok(cwd: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    if not cwd or not cwd.startswith("/") or "\x00" in cwd or ".." in cwd.split("/"):
        return False
    n = posixpath.normpath(cwd)
    if n != cwd:
        return False                                          # `/a/`, `/a//b`, `/a/./b`: not written the way it resolves
    return _inside(n, own) and _real_inside(n, own, real)


# ── the language tooling (d): exact flags, nothing abbreviated, nothing else ──────────────────────────────────────────
_ID = re.compile(r"^[A-Za-z0-9_.]{1,60}$")
_NUM = re.compile(r"^[0-9]{1,4}$")
_GOPKG = re.compile(r"^\./(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*(?:\.\.\.|[A-Za-z0-9_-][A-Za-z0-9_.-]*)?$|^\./\.\.\.$")
_DOTTED = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,100}$")

# tool -> spec. `flags`: exact words; `values`: option -> regex of its value (`--opt=v` or `--opt v`); `ops`: "paths" (inside the
# worktree), "node" (paths with `::id`), "gopkg", "dotted", "none"; `subs`: subcommand -> spec (the first word must be one).
TOOLS: Dict[str, Dict] = {
    "pytest": {"flags": ["-q", "-v", "-vv", "-x", "-s", "-ra", "-rA", "--lf", "--ff", "--no-header", "--collect-only", "--strict-markers",
                         "--disable-warnings", "--tb=short", "--tb=line", "--tb=no", "--tb=long", "--tb=auto"],
               "values": {"-k": _ID, "-m": _ID, "--maxfail": _NUM}, "ops": "node"},
    "ruff": {"subs": {"check": {"flags": ["--fix", "--diff", "--quiet", "-q", "--statistics", "--no-cache", "--output-format=concise",
                                          "--output-format=full", "--output-format=json"], "ops": "paths"},
                      "format": {"flags": ["--check", "--diff", "--quiet", "-q"], "ops": "paths"}}},
    "black": {"flags": ["--check", "--diff", "-q", "--quiet"], "ops": "paths"},
    "isort": {"flags": ["--check", "--check-only", "--diff", "-q"], "ops": "paths"},
    "flake8": {"flags": ["-q", "--count", "--statistics"], "ops": "paths"},
    "mypy": {"flags": ["--strict", "--ignore-missing-imports", "--no-error-summary", "--no-incremental"], "ops": "paths"},
    "pyright": {"flags": [], "ops": "paths"},
    "eslint": {"flags": ["--fix", "--quiet", "--no-cache"], "ops": "paths"},
    "prettier": {"flags": ["--check", "--write", "--list-different"], "ops": "paths"},
    "tsc": {"flags": ["--noEmit", "--pretty"], "ops": "none"},
    "biome": {"subs": {"check": {"flags": ["--write"], "ops": "paths"}, "lint": {"flags": [], "ops": "paths"},
                       "format": {"flags": ["--write"], "ops": "paths"}}},
    "gofmt": {"flags": ["-l", "-d", "-s", "-w"], "ops": "paths"},
    "shellcheck": {"flags": [], "ops": "paths"},
    "vitest": {"flags": ["--run", "--passWithNoTests", "--coverage", "--silent"], "ops": "paths"},
    "jest": {"flags": ["--passWithNoTests", "--coverage", "--silent", "--ci"], "ops": "paths"},
    "go": {"subs": {"test": {"flags": ["-v", "-race", "-short", "-cover"], "values": {"-count": _NUM}, "ops": "gopkg"},
                    "build": {"flags": ["-v"], "ops": "gopkg"}, "vet": {"flags": [], "ops": "gopkg"}, "fmt": {"flags": [], "ops": "gopkg"}}},
    "cargo": {"subs": {s: {"flags": ["--release", "-q", "--quiet", "--all", "--workspace", "--all-targets", "--locked", "--offline"]
                           + (["--check"] if s == "fmt" else []), "ops": "none"}
                       for s in ("test", "build", "check", "clippy", "fmt")}},
    "make": {"flags": [], "ops": "make"},
}
MAKE_TARGETS = frozenset({"test", "build", "lint", "fmt", "format", "check", "all", "typecheck"})
SCRIPT_RUNNERS = ("npm", "pnpm", "yarn", "bun")          # `<runner> test` | `<runner> run <script>`: no other word, no flag
SCRIPTS = frozenset({"test", "build", "lint", "format", "fmt", "typecheck", "check"})
PY_MODULES: Dict[str, Dict] = {                           # `python3 -m <module> …`
    "pytest": TOOLS["pytest"], "ruff": TOOLS["ruff"], "black": TOOLS["black"], "mypy": TOOLS["mypy"],
    "unittest": {"flags": ["-v", "-q"], "ops": "dotted"}, "compileall": {"flags": ["-q"], "ops": "paths"},
}
PYTHON = ("python", "python3")

# SPEC §998.5 — the installs of the session's own dependencies: the project's own lock file / package.json (no package named on
# the command line), or a venv of the worktree
INSTALLERS: Dict[str, Dict] = {                           # `<runner> <verb> [flags]`: exact flags, no operand
    "npm": {"verbs": ("ci", "install"), "flags": ["--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline", "--legacy-peer-deps", "--silent"]},
    "pnpm": {"verbs": ("install",), "flags": ["--frozen-lockfile", "--ignore-scripts", "--prefer-offline", "--silent"]},
    "yarn": {"verbs": ("install",), "flags": ["--frozen-lockfile", "--immutable", "--ignore-scripts", "--prefer-offline", "--silent"]},
    "bun": {"verbs": ("install",), "flags": ["--frozen-lockfile", "--ignore-scripts", "--silent"]},
}
PIP_FLAGS = ["-q", "--quiet", "--no-input", "--disable-pip-version-check", "--no-cache-dir", "-U", "--upgrade"]
_PIP_SPEC = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}(?:==[A-Za-z0-9.!+_-]{1,30})?$")   # `name` or `name==1.2`: no URL, no extras, no path
GRADLE_FLAGS = ["--offline", "-q", "--quiet", "--no-daemon", "--console=plain", "--stacktrace", "--continue", "--parallel", "--no-parallel"]
_GRADLE_TASK = re.compile(r"^(?::?[A-Za-z0-9_-]{1,40}:)*(?:test|check|build|assemble|clean|lint|detekt|ktlintCheck|spotlessCheck|spotlessApply|"
                          r"(?:test|assemble|compile|lint)[A-Za-z0-9]{0,60})$")
_GRADLE_TEST = re.compile(r"^[A-Za-z0-9_.*]{1,100}$")
# cp / mv inside the worktree (and the session scratch): every operand inside after symlinks; the overwrite is covered by the snapshot
MOVERS: Dict[str, Dict] = {"cp": {"flags": ["-p", "-v", "-n", "-u"]}, "mv": {"flags": ["-v", "-n", "-u"]}}     # no -r/-R/-a: a copy of a tree writes through links we cannot see

GIT_MESSAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._,:;()/#'+=\[\]@%-]{0,299}$")
_REF = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,100}(?:\.\.\.?[A-Za-z0-9_][A-Za-z0-9_./-]{0,100})?$")
_REF_OPS = re.compile(r"^(?:HEAD|[A-Za-z0-9_][A-Za-z0-9_./-]{0,100})$")
GIT: Dict[str, Dict] = {
    "add": {"flags": ["-A", "--all", "-u", "--update"], "ops": "paths", "dashdash": True},
    "commit": {"flags": ["-s", "--signoff", "-a", "--all", "-q", "--quiet"], "values": {"-m": GIT_MESSAGE}, "ops": "none", "need": ["-m"]},
    "stash": {"flags": [], "ops": "none", "subs_opt": ("push", "list")},
    "status": {"flags": ["-s", "--short", "-b", "--branch", "--porcelain"], "ops": "paths", "dashdash": True},
    "diff": {"flags": ["--stat", "--name-only", "--name-status", "--cached", "--staged", "--no-color"], "ops": "refs+paths", "dashdash": True},
    "log": {"flags": ["--oneline", "--stat", "--no-color", "--graph"], "patterns": [re.compile(r"^-[0-9]{1,3}$"), re.compile(r"^--max-count=[0-9]{1,3}$")],
            "ops": "refs+paths", "dashdash": True},
    "show": {"flags": ["--stat", "--name-only", "--no-color"], "ops": "refs", "dashdash": False},
    "rev-parse": {"flags": ["--abbrev-ref", "--short", "--show-toplevel"], "ops": "refs", "dashdash": False},
    "ls-files": {"flags": ["-m", "-o", "--others", "--modified", "--cached"], "ops": "paths", "dashdash": True},
    # SPEC §998.5: only INTO the worktree, only from a remote of the repository's own (`origin`, `upstream`), never a URL, a path or
    # a refspec with a colon; `pull` only as a fast-forward (it cannot create a merge or rewrite what is there)
    "fetch": {"flags": ["--prune", "-p", "--tags", "--no-tags", "-q", "--quiet", "--all"], "ops": "remote"},
    "pull": {"flags": ["--ff-only", "-q", "--quiet"], "ops": "remote", "need": ["--ff-only"]},
}
REMOTES = frozenset({"origin", "upstream"})

# the writers (b): programs that change a file of the own worktree, each with its exact flags
WRITERS: Dict[str, Dict] = {
    "touch": {"flags": []}, "mkdir": {"flags": ["-p"]}, "tee": {"flags": ["-a"]},
    "chmod": {"flags": [], "mode": re.compile(r"^(?:[0-7]{3}|[ugoa]*[+-][rwxX]+)$")},      # never a 4-digit mode: no setuid / setgid / sticky
    "sed": {"flags": ["-i", "-E"], "script": True},
    "echo": {"flags": [], "redirect_only": True}, "printf": {"flags": [], "redirect_only": True},
}


def _match_flags(spec: Dict, args: List[str], here: str, own: Sequence[str], real: Callable[[str], str],
                 first_op_index: int = 0) -> Optional[List[str]]:
    """Walk `args` against `spec`; the operands that remain, or None. A word that starts with `-` must be listed exactly (or be
    `--opt=v` / `--opt v` with a value of the listed shape); `--` only where `dashdash` says."""
    flags, values, pats = set(spec.get("flags") or ()), spec.get("values") or {}, spec.get("patterns") or ()
    ops: List[str] = []
    i, dd = 0, False
    while i < len(args):
        a = args[i]
        i += 1
        if dd:
            ops.append(a)
            continue
        if a == "--":
            if not spec.get("dashdash"):
                return None
            dd = True
            continue
        if a.startswith("-"):
            if a in flags or any(p.match(a) for p in pats):
                continue
            name, eq, val = a.partition("=")
            if name in values:
                if not eq:
                    if i >= len(args):
                        return None
                    val, i = args[i], i + 1
                if not values[name].match(val) or val.startswith("-"):
                    return None
                continue
            return None
        ops.append(a)
    for need in spec.get("need") or ():
        if need not in args and not any(x.startswith(need + "=") for x in args):
            return None
    return ops


def _ops_ok(kind: str, ops: List[str], here: str, own: Sequence[str], real: Callable[[str], str], dd_after: int = -1) -> bool:
    if len(ops) > 30:
        return False
    if kind == "none":
        return not ops
    if kind in ("paths", "node"):
        return all(own_operand(o, here, own, real, node_id=(kind == "node")) for o in ops)
    if kind == "gopkg":
        return all(_GOPKG.match(o) and ".." not in o.split("/")
                   and own_operand(re.sub(r"/?\.\.\.$", "", o) or ".", here, own, real) for o in ops)
    if kind == "dotted":
        return all(_DOTTED.match(o) for o in ops)
    if kind == "make":
        return len(ops) == 1 and ops[0] in MAKE_TARGETS
    if kind == "remote":                                   # `[origin [branch]]`: a configured remote's name, then a plain branch
        if len(ops) > 2 or (ops and ops[0] not in REMOTES):
            return False
        return all(_REF_OPS.match(o) and ".." not in o.split("/") for o in ops[1:])
    if kind == "refs":
        return all((_REF_OPS.match(o) or _REF.match(o)) and ".." not in o.split("/") for o in ops)
    if kind == "refs+paths":                               # refs before `--`, paths after it; without `--` only refs
        return all(_REF.match(o) and ".." not in o.split("/") for o in ops)
    return False


def _tool_ok(spec: Dict, args: List[str], here: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    if "subs" in spec:
        if not args or args[0].startswith("-") or args[0] not in spec["subs"]:
            return False
        return _tool_ok(spec["subs"][args[0]], args[1:], here, own, real)
    ops = _match_flags(spec, args, here, own, real)
    return ops is not None and _ops_ok(spec.get("ops", "none"), ops, here, own, real)


def _git_ok(args: List[str], here: str, own: Sequence[str], real: Callable[[str], str]) -> Optional[str]:
    """`git [-C <worktree path>] <verb> …` (the verbs in GIT, exact flags); `here` after `-C`, or None when it does not match."""
    if len(args) >= 2 and args[0] == "-C":
        if not own_operand(args[1], here, own, real):
            return None
        here = posixpath.normpath(args[1] if args[1].startswith("/") else posixpath.join(here, args[1]))
        args = args[2:]
    if not args or args[0].startswith("-") or args[0] not in GIT:
        return None
    verb, rest = args[0], args[1:]
    spec = GIT[verb]
    if verb == "stash":
        if rest and rest[0] in spec["subs_opt"]:
            rest = rest[1:]
        return here if not rest else None
    if verb in ("add", "status", "ls-files", "diff", "log"):
        # paths only after `--` for the verbs that take both; `add` / `status` / `ls-files` take plain own paths without it
        dd = rest.index("--") if "--" in rest else -1
        head, tail = (rest[:dd], rest[dd + 1:]) if dd >= 0 else (rest, [])
        if "--" in tail:
            return None
        ops = _match_flags({**spec, "dashdash": False}, head, here, own, real)
        if ops is None:
            return None
        if spec["ops"] == "refs+paths":
            if not all(_REF.match(o) and ".." not in o.split("/") for o in ops) or not all(own_operand(t, here, own, real) for t in tail) or len(tail) > 30:
                return None
        elif not _ops_ok("paths", ops + tail, here, own, real):
            return None
        return here
    ops = _match_flags(spec, rest, here, own, real)
    return here if ops is not None and _ops_ok(spec["ops"], ops, here, own, real) else None


def _sed_ok(args: List[str], here: str, own: Sequence[str], real: Callable[[str], str]) -> Optional[List[str]]:
    """`sed -i [-E] SCRIPT FILE…`: the script must be one the read-only sed validator accepts (no w/e/r…), every file inside."""
    if not args or args[0] != "-i":
        return None
    k = 1
    while k < len(args) and args[k] == "-E":
        k += 1
    if len(args) - k < 2:
        return None
    script, files = args[k], args[k + 1:]
    if script.startswith("-") or not _PRINTABLE.match(script) or len(script) > 300:
        return None
    try:
        readonly.sed_script_ok(script)
    except readonly.Unsafe:
        return None
    return files if all(own_operand(f, here, own, real) for f in files) else None


def _write_target_ok(t: str, here: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    if t == "/dev/null":
        return True
    from . import autorules
    if not _PATHISH.match(t) or t.startswith(("-", "~")) or ".." in t.split("/") or ".git" in t.split("/"):
        return False
    full = posixpath.normpath(t if t.startswith("/") else posixpath.join(here, t))
    return autorules.host_own_write(full, tuple(own), real)


def _writer_ok(prog: str, args: List[str], writes: List[str], here: str, own: Sequence[str],
               real: Callable[[str], str]) -> bool:
    spec = WRITERS.get(prog)
    if spec is None:
        return False
    if spec.get("redirect_only"):
        if not writes or any(a.startswith("-") for a in args[:1]) or not all(_PRINTABLE.match(a) for a in args):
            return False
        return all(_write_target_ok(t, here, own, real) for t in writes)
    if writes:
        return False
    if prog == "sed":
        files = _sed_ok(args, here, own, real)
        return files is not None and all(_write_target_ok(f, here, own, real) for f in files)
    rest = args
    if prog == "chmod":
        if len(rest) < 2 or not spec["mode"].match(rest[0]):
            return False
        rest = rest[1:]
    ops = _match_flags(spec, rest, here, own, real)
    return bool(ops) and len(ops) <= 30 and all(_write_target_ok(t, here, own, real) for t in ops)


def _scratch_rm(cmd: str) -> bool:
    """Only `rm [flags] /abs/path…` (each simple command): the judge below is told the scratch is the cwd, so a relative operand
    (which the shell would resolve against the REAL cwd) is never given to it."""
    try:
        parts = readonly.tokenize(cmd, collect_writes=False)
    except readonly.Unsafe:
        return False
    return _shape_ok(parts) and all(
        s.words[0].text == "rm" and len(s.words) > 1 and all(w.text.startswith(("-", "/")) for w in s.words[1:]) for s in parts)


def _cleanup_shape(cmd: str) -> bool:
    try:
        return _shape_ok(readonly.tokenize(cmd, collect_writes=False))
    except readonly.Unsafe:
        return False


def _root_of(p: str, here: str, own: Sequence[str]) -> str:
    full = posixpath.normpath(p if p.startswith("/") else posixpath.join(here, p))
    return next((o for o in own if _inside(full, (o,))), "")


def _mover_ok(prog: str, args: List[str], here: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    """`cp` / `mv` of plain files inside the worktree or the scratch. `cp` opens its destination THROUGH a link (a link planted at
    `dst/<name>` by the sandbox would be written as root), so every `dst/<basename of a source>` is judged as an operand too; no tree
    copy (`-r`, `-R`, `-a`: the destination tree cannot be proved link-free). `mv` renames (a link at the target is replaced, not
    followed) but across two roots (worktree and scratch are different file systems) falls back to a copy: same root only."""
    ops = _match_flags({**MOVERS[prog], "dashdash": False}, args, here, own, real)
    if ops is None or not 2 <= len(ops) <= 30 or not all(own_operand(o, here, own, real) for o in ops) or any(o.endswith("/") for o in ops):
        return False
    dst = ops[-1]
    if not all(own_operand(posixpath.join(dst, posixpath.basename(o)), here, own, real) for o in ops[:-1]):
        return False
    if prog == "mv":
        roots = {_root_of(o, here, own) for o in ops}
        return len(roots) == 1 and "" not in roots
    return True


def _pip_ok(args: List[str], here: str, own: Sequence[str], real: Callable[[str], str]) -> bool:
    """`<venv>/bin/pip install [-q …] (-r FILE | name | name==1.2)…`: the venv is the worktree's own (checked by the caller), the
    flags exact (no `--target`, `--prefix`, `--root`, `--user`, `--index-url`, `--find-links`, `-e`, no URL or path operand)."""
    if not args or args[0] != "install":
        return False
    rest, ops, i = args[1:], [], 0
    while i < len(rest):
        a = rest[i]
        i += 1
        if a == "-r":
            if i >= len(rest) or not own_operand(rest[i], here, own, real):
                return False
            i += 1
        elif a in PIP_FLAGS:
            continue
        elif a.startswith("-") or not _PIP_SPEC.match(a):
            return False
        else:
            ops.append(a)
    return len(ops) <= 30 and (any(x == "-r" for x in rest) or bool(ops))


def _gradle_ok(args: List[str]) -> bool:
    tasks, i = [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a in GRADLE_FLAGS:
            continue
        if a == "--tests":
            if i >= len(args) or not _GRADLE_TEST.match(args[i]):
                return False
            i += 1
        elif a.startswith("-") or not _GRADLE_TASK.match(a):
            return False                                     # `-p`, `-I`, `-c`, `-D`, `-P`, init scripts, `--project-dir`: ask
        else:
            tasks.append(a)
    return 1 <= len(tasks) <= 6


def own_roots(root: str, session: str = "") -> Tuple[str, ...]:
    """The places a session may change by itself: its worktree and its scratch folder (`/tmp/eri-code/<session>`, SPEC §744). With no
    worktree there is no own place at all (the scratch alone is not a project). Runner and broker both call this."""
    if not root:
        return ()
    from . import fullauto
    sc = fullauto.scratch_dir(session)
    return (root, sc) if sc else (root,)


# ── the entry point shared by the runner and the broker ───────────────────────────────────────────────────────────────
def _real_default(p: str) -> str:
    return os.path.realpath(p)


def match_exec(cmd: str, cwd: str, own: Sequence[str], real: Optional[Callable[[str], str]] = None) -> str:
    """The form (`own_tool`, `own_write`, `own_cleanup`, `curl_get`) a server command positively matches, '' when none.
    `own`: the session's own worktree (the broker gets it signed in `_own_root`); `real`: the caller's symlink resolver."""
    real = real or _real_default
    own = tuple(o for o in (own or ()) if o and o.startswith("/"))
    cmd = str(cmd or "")
    if c := curl_get(cmd):
        return c
    if not own or not _cwd_ok(str(cwd or ""), own, real):
        return ""
    from . import autorules
    if _basic(cmd) and _cleanup_shape(cmd) and autorules.host_own_rewrite(cmd, cwd, own, real=real):
        return "own_cleanup"
    if len(own) > 1 and _basic(cmd) and _scratch_rm(cmd) and autorules.host_own_rewrite(cmd, own[1], (own[1],), real=real):
        return "own_cleanup"                                 # `rm -rf /tmp/eri-code/<session>/x`: the session's scratch, absolute paths only
    parts = _tokens(cmd)
    if parts is None:
        return ""
    here = posixpath.normpath(cwd)
    kinds = set()
    for s in parts:
        argv = [w.text for w in s.words]
        if not _plain_prog(s.words[0]) or any(a == "" for a in argv):
            return ""
        prog, args = argv[0], argv[1:]
        if any(w.quoted and w.text.startswith("-") for w in s.words[1:]):
            return ""                                        # a quoted option is still an option: not a form
        if prog == "cd":
            if s.writes or len(args) != 1 or not own_operand(args[0], here, own, real):
                return ""
            here = posixpath.normpath(args[0] if args[0].startswith("/") else posixpath.join(here, args[0]))
            continue
        if s.writes and prog not in WRITERS:
            return ""
        if _PATH_PROG.match(prog):
            if not own_operand(prog, here, own, real):        # the venv's own pip / the project's gradle wrapper, not a link elsewhere
                return ""
            if prog.endswith("gradlew"):
                if not _gradle_ok(args):
                    return ""
            elif not _pip_ok(args, here, own, real):
                return ""
            kinds.add("own_tool")
            continue
        if prog in MOVERS:
            if s.writes or not _mover_ok(prog, args, here, own, real):
                return ""
            kinds.add("own_move")
            continue
        if prog == "gradle":
            if not _gradle_ok(args):
                return ""
            kinds.add("own_tool")
            continue
        if prog in WRITERS:
            if not _writer_ok(prog, args, list(s.writes), here, own, real):
                return ""
            kinds.add("own_write")
        elif prog == "git":
            h = _git_ok(args, here, own, real)
            if h is None:
                return ""
            kinds.add("own_tool")
        elif prog in SCRIPT_RUNNERS:
            inst = INSTALLERS.get(prog)
            if inst and args and args[0] in inst["verbs"]:
                if not all(a in inst["flags"] for a in args[1:]):
                    return ""
            elif not (args == ["test"] or (len(args) == 2 and args[0] == "run" and args[1] in SCRIPTS)):
                return ""
            kinds.add("own_tool")
        elif prog in PYTHON:
            if len(args) < 2 or args[0] != "-m" or args[1] not in PY_MODULES or not _tool_ok(PY_MODULES[args[1]], args[2:], here, own, real):
                return ""
            kinds.add("own_tool")
        elif prog in TOOLS:
            if not _tool_ok(TOOLS[prog], args, here, own, real):
                return ""
            kinds.add("own_tool")
        else:
            return ""                                        # an unknown binary: ask
    if not kinds:
        return ""                                            # only `cd`
    if "own_move" in kinds:
        return "own_move"                                    # asks for the snapshot first (an overwrite must be undoable)
    return "own_tool" if "own_tool" in kinds else "own_write"


# ── curl (c) and gh (read) ────────────────────────────────────────────────────────────────────────────────────────────
CURL_HARDEN = ["-q", "--proto", "=http,https", "--proto-redir", "=http,https"]
CURL = {
    "flags": ["-s", "-S", "-f", "-L", "-I", "-i", "-sS", "-Ss", "-sf", "-fs", "-sSf", "-fsS", "-sSL", "-fsSL", "-sL", "-Ls", "-LsS",
              "--silent", "--show-error", "--fail", "--location", "--head", "--include"],
    "values": {"-m": _NUM, "--max-time": _NUM, "--connect-timeout": _NUM},
}
_URL_CH = re.compile(r"^https?://[A-Za-z0-9._~:/?#@!$&'()*+,;=%-]{1,500}$", re.I)


def curl_get(cmd: str, hosts_ok: Optional[Callable[[str], bool]] = None, hardened: bool = True) -> str:
    """'curl_get' when `cmd` is ONE structured curl GET/HEAD: exact flags (no abbreviation, no `-o`, no `-X`, no header, no
    proxy, no config), literal http(s) URLs only, and (on the server, `hardened`) preceded by the runner's `CURL_HARDEN`.
    `hosts_ok`: for the sandbox, whether a host is one the owner knows (on the server `fullauto._curl_url_risk` decides)."""
    parts = _tokens(cmd, writes=False)
    if parts is None or len(parts) != 1:
        return ""
    words = parts[0].words
    if words[0].text != "curl" or words[0].quoted:
        return ""
    args = [w.text for w in words[1:]]
    if hardened:
        if args[:len(CURL_HARDEN)] != CURL_HARDEN:
            return ""
        args = args[len(CURL_HARDEN):]
    elif args[:1] == ["-q"]:
        args = args[1:]
    spec = {**CURL, "dashdash": False}
    ops = _match_flags(spec, args, "/", (), _real_default)
    if not ops or len(ops) > 3:
        return ""
    for u in ops:
        if not _URL_CH.match(u):
            return ""
        if hosts_ok is None:
            from . import fullauto
            if fullauto._curl_url_risk(u):
                return ""
        else:
            hs = A.hosts_in(u)
            if not hs or not all(hosts_ok(h) for h in hs) or "@" in u.split("/")[2]:
                return ""
    return "curl_get"


GH_READ_NOUNS = frozenset({"pr", "issue", "run", "release", "workflow", "repo", "label", "gist", "cache", "ruleset"})
GH_READ_VERBS = frozenset({"view", "list", "status", "diff", "checks", "watch"})
_GH_WORD = re.compile(r"^[A-Za-z0-9_./#:=@,-]{1,100}$")


def gh_read(cmd: str) -> bool:
    """`gh pr view 12 --json state`: a forge CLI that only reads, from plain words (the old regex let a newline through)."""
    parts = _tokens(cmd, writes=False)
    if parts is None or len(parts) != 1 or parts[0].words[0].text != "gh" or parts[0].words[0].quoted:
        return False
    a = [w.text for w in parts[0].words[1:]]
    if a in (["--version"], ["version"], ["auth", "status"]):
        return True
    return len(a) >= 2 and a[0] in GH_READ_NOUNS and a[1] in GH_READ_VERBS and all(_GH_WORD.match(x) for x in a[2:])


# ── what the runner and the broker both call ──────────────────────────────────────────────────────────────────────────
def member_exec_category(cat: str, cmd: str, cwd: str, own: Sequence[str], real: Optional[Callable[[str], str]] = None,
                         cleanup_snapshotted: bool = True) -> Tuple[str, str]:
    """(category, form) of a server command for someone who is not an administrator. The classifier's `cat` only ever gets
    STRICTER here: what it called `host_exec` / `host_file_write` (nothing bad found) runs by itself only when a form matches
    (else `host_unchecked`, which asks); a cleanup is `host_own_rewrite` only when the form `own_cleanup` matches (and, on the
    broker, the runner said it took the snapshot); everything else keeps the category it had (the floors and the ask lists)."""
    form = match_exec(cmd, cwd, own, real)
    if form == "own_move" and cat == A.HOST_EXEC:
        return (A.HOST_OWN_REWRITE, form) if cleanup_snapshotted else (A.HOST_UNCHECKED, form)
    if form == "own_move":
        form = ""
    if cat in (A.HOST_DESTRUCTIVE, A.HOST_EXEC) and form == "own_cleanup" and cleanup_snapshotted:
        return A.HOST_OWN_REWRITE, form
    if cat == A.HOST_NET_WRITE and form == "own_tool" and _VENV_PIP.search(cmd):
        # the classifier calls every `pip install NAME` «for the whole machine»; the venv's own pip, in the exact form of `_pip_ok`
        # (no --target/--user/--prefix/--root/index options, no URL, no path), installs into the worktree's venv only
        return A.HOST_OWN, form
    if cat in (A.HOST_EXEC, A.HOST_FILE_WRITE):
        if form in ("own_tool", "own_write"):
            return A.HOST_OWN, form
        if form == "curl_get" and cat == A.HOST_EXEC:
            return A.NET_READ, form
        return A.HOST_UNCHECKED, form
    return cat, form


def member_write_category(cat: str, target: str, own: Sequence[str], real: Optional[Callable[[str], str]] = None) -> str:
    """The same for `host_write`: a file of the own worktree is `host_own`; any other server file stays `host_write`, which asks."""
    from . import autorules
    own = tuple(o for o in (own or ()) if o and o.startswith("/"))
    if cat == A.HOST_WRITE and own and autorules.host_own_write(str(target or ""), own, real):
        return A.HOST_OWN
    return cat


def table() -> Dict:
    """The whole table as plain data (the golden test pins its digest: a change is a decision, with a new `VERSION`)."""
    def plain(o):
        if isinstance(o, dict):
            return {str(k): plain(v) for k, v in sorted(o.items(), key=lambda kv: str(kv[0]))}
        if isinstance(o, (list, tuple, set, frozenset)):
            return sorted((plain(x) for x in o), key=str) if isinstance(o, (set, frozenset)) else [plain(x) for x in o]
        if hasattr(o, "pattern"):
            return "rx:" + o.pattern
        return o
    return plain({"version": VERSION, "non_admin_auto": NON_ADMIN_AUTO, "out_of_scope": OUT_OF_SCOPE,
                  "already_floored": ALREADY_FLOORED, "forms": FORMS, "tools": TOOLS, "py_modules": sorted(PY_MODULES),
                  "git": GIT, "writers": WRITERS, "curl": CURL, "curl_harden": CURL_HARDEN, "script_runners": SCRIPT_RUNNERS,
                  "scripts": SCRIPTS, "installers": INSTALLERS, "pip_flags": PIP_FLAGS, "gradle_flags": GRADLE_FLAGS, "movers": MOVERS,
                  "remotes": REMOTES, "make_targets": MAKE_TARGETS, "gh": [GH_READ_NOUNS, GH_READ_VERBS]})
