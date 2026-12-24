# SPDX-License-Identifier: MPL-2.0
"""Read-only shell commands: the classifier behind the approval-free reads.

`classify(cmd, host=...)` answers one question: does this shell command only
READ? It is used where a "yes" skips a phone approval (SPEC §25.16, §27.8):

- `host_exec` on the server (code-hostd, root, real paths): a read-only command
  runs at once and is logged in the timeline as «auto (sola lettura)»;
- the sandbox's `bash` when a policy `ask` rule matched it (`git remote -v`,
  `grep -rn curl .`) and the session's read-only policy (Plan permission mode
  and the OpenSpec planning phases, `modes.readonly_command`).

Deny by default. The command is tokenized with a small, strict model of the
POSIX shell grammar (below); anything outside that model is "not read-only",
which only means "ask the owner", never "refuse". A false "no" costs a tap; a
false "yes" is a root command nobody approved, so every rule errs towards "no".

What makes a command NOT read-only (ask):
- syntax: command substitution (`$(…)`, backticks), parameter expansion
  (`$X`, `${X}`), ANSI-C quoting (`$'…'`), process substitution, here-docs
  and here-strings, subshells and groups (`( )`, `{ }`), brace expansion,
  background jobs (`&`), any redirection except to `/dev/null` and fd dups
  (`2>&1`), input redirection on the host, an unterminated quote, control
  characters;
- a variable assignment (`X=1 cmd`, `PATH=… ls`), a program given by path
  (`./ls`, `/tmp/x/cat`: only names looked up in the minimal PATH);
- a program outside the allowlist (`sh`, `bash`, `eval`, `xargs`, `sudo`,
  `tee`, `env`, `python`, `curl`, …) or one of its writing / executing flags
  (`find -exec|-delete|-fprint`, `sed -i` and sed's `w`/`e`/`r` commands,
  awk's `system`/`getline`/pipes/redirections, `sort -o`, `uniq IN OUT`,
  `date -s`, `tail -f`, `rg --pre`, `docker exec` of anything but a plain read, `git -c`, …). GNU long
  options may be abbreviated (`sort --out=x` is `--output`), so a forbidden
  long option is matched by every prefix of it.
- an unquoted glob for a program whose arguments can turn into options or
  scripts (a file named `-delete` or `1w x` in the folder).

On the host (`host=True`) the bar is higher, because the output of an
auto-approved read goes to the conversation (and to the model's provider):
- every word goes through the same secrets denylist as `host_read`
  (`hostops.deny_reason`: `.env*`, `*.key`, `id_*`, `*token*`, `/proc`, …),
  so `cat /srv/appdata/x/.env` or `grep -r password /etc` asks;
- programs that print file CONTENT (cat, grep, sed, awk, …) may not read
  through a glob, a `..`, or inside the trees the sandbox can write
  (`untrusted`: the projects root and the runner state, also through
  the other views of the same share in the platform profile), where a planted symlink could launder a secret; nor when
  the working directory became unknown after a relative `cd`;
- a recursive search (`grep -r`, `rg`) gets the denylist appended as
  exclusions (`--exclude=…` / `--iglob=!…`, last match wins: they go at the
  END of the command) and may not follow symlinks (`grep -R`, `rg -L`);
- walking from `/` or from a whole storage pool of the platform profile
  (ERI_HOST_PLATFORM; on Unraid the array, the user share, each disk) asks: heavy
  I/O on a FUSE share froze a server twice;
- `git` on the host (SPEC §97.1) only in a repository the sandbox cannot
  write: a repository's own config runs commands on read-only verbs too
  (`core.fsmonitor`, `core.pager`, diff drivers), and the sandbox can write
  the config of its `new`/`direct` workspaces. So: a known working directory
  outside the untrusted trees, no `-C`/`--git-dir`/`-c`, no verb or flag that
  prints file content, and the command hardened (`GIT_HOST_HARDENING`);
- `ss` and `ip` only list (no socket kill, no other namespace, no batch file);
- `docker inspect` only with a `--format` that cannot print the environment
  (`.Config.Env` is every container's secrets); `docker compose config` only
  with `--services`/`--volumes`/`--images`/`--profiles` (it otherwise prints
  the interpolated `.env`); no `curl` at all.

The parser does not run anything and has no dependency (bashlex is GPL and
parses more than we allow anyway).
"""
from __future__ import annotations

import posixpath
import re
import shlex
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import hostops, hostplatform

# ── tokenizer ───────────────────────────────────────────────────────────────


class Unsafe(Exception):
    """The command is not (provably) read-only; the message says why."""


@dataclass
class Word:
    text: str                 # the word after quote removal
    start: int                # offsets in the original command
    end: int
    glob: bool = False        # an unquoted * ? [ (pathname expansion)
    quoted: bool = False      # some part of it was quoted
    substs: List[str] = field(default_factory=list)    # host: `$(…)` bodies in it (see tokenize)


@dataclass
class Simple:
    """One simple command: words + redirections, and the operator after it."""
    words: List[Word] = field(default_factory=list)
    reads: List[str] = field(default_factory=list)      # `< file` targets
    writes: List[str] = field(default_factory=list)     # `> file` targets (collect_writes only)
    op: str = ""                                        # ; && || | (or "" at the end)
    heredoc: Optional[str] = None                       # host: the body of a quoted-tag here-document


_OPS = ("&&", "||", "|&", ";;", "<<<", "<<", ">>", "&>>", "&>", ">&", "<&", "<>", ">|",
        "|", ";", "&", "<", ">", "(", ")", "\n")
_NAME_RX = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_ASSIGN_RX = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]*\])?\+?=")
# `$` followed by these is a literal dollar (`$'…'` and `$"…"` are not:
# ANSI-C quoting would turn `$'\x2ddelete'` into `-delete` after the check)
_DOLLAR_SAFE = set(" \t\n|&;<>)")


def _check_dollar(cmd: str, i: int, in_dq: bool = False) -> None:
    nxt = cmd[i + 1] if i + 1 < len(cmd) else ""
    if nxt == "" or nxt in _DOLLAR_SAFE or (in_dq and nxt in "\"'"):
        return
    raise Unsafe("shell expansion ($)")


def _match_paren(cmd: str, i: int) -> int:
    """Index of the `)` closing a `$(` whose body starts at `i`, or raise Unsafe."""
    depth, n = 1, len(cmd)
    while i < n:
        c = cmd[i]
        if c == "'":
            j = cmd.find("'", i + 1)
            if j < 0:
                raise Unsafe("unterminated quote")
            i = j + 1
            continue
        if c == '"':
            i += 1
            while i < n and cmd[i] != '"':
                i += 2 if cmd[i] == "\\" else 1
            i += 1
            continue
        if c == "\\":
            i += 2
            continue
        if c == "`":
            raise Unsafe("command substitution")
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise Unsafe("unterminated command substitution")


def tokenize(cmd: str, collect_writes: bool = False, status_ok: bool = False, heredoc_ok: bool = False,
             subst_ok: bool = False) -> List[Simple]:
    """Split a command into simple commands. Raises Unsafe on anything outside
    the supported grammar (see the module docstring). `collect_writes`: a
    redirection to a file is recorded in `Simple.writes` instead of raising
    (Full-auto's destructive-command check, `fullauto.py`).

    Host-only extras (SPEC §744; the sandbox flavour is shared with the CLI and
    keeps refusing all three): `status_ok` accepts `$?` (a number),
    `heredoc_ok` a here-document with a QUOTED tag (no expansion; its body goes
    to `Simple.heredoc`), `subst_ok` a `$(…)` whose body is recorded in
    `Word.substs` for the caller to check (`_check_simple`)."""
    if any(ord(c) < 32 and c not in "\t\n" for c in cmd) or "\x7f" in cmd:
        raise Unsafe("control characters")
    out: List[Simple] = [Simple()]
    pending_redir: Optional[str] = None
    hd_simple: Optional[Simple] = None            # the simple that owns a here-document still to be read
    hd_tag = ""
    hd_used = False
    i, n = 0, len(cmd)

    def dollar(k: int, in_dq: bool, wsub: List[str]):
        """(index after, text) of a `$?` / `$(…)` the flags accept, else None (then `_check_dollar`)."""
        nxt = cmd[k + 1] if k + 1 < n else ""
        if nxt == "?" and status_ok:
            return k + 2, "$?"
        if nxt == "(" and subst_ok and not cmd.startswith("$((", k):
            j = _match_paren(cmd, k + 2)
            wsub.append(cmd[k + 2:j])
            return j + 1, "\x00"
        return None

    def finish_word(w: Word) -> None:
        nonlocal pending_redir, hd_simple, hd_tag, hd_used
        cur = out[-1]
        if pending_redir is not None:
            op, pending_redir = pending_redir, None
            if op == "<<":
                raw = cmd[w.start:w.end]
                if hd_used or len(raw) < 3 or raw[0] not in "'\"" or raw[-1] != raw[0] or raw.count(raw[0]) != 2 \
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", w.text):
                    raise Unsafe("here-document")
                hd_used, hd_simple, hd_tag = True, cur, w.text
                return
            _redirect(cur, op, w, collect_writes)
            return
        cur.words.append(w)

    while i < n:
        c = cmd[i]
        if c in " \t":
            i += 1
            continue
        if c == "\\" and cmd[i:i + 2] == "\\\n":          # line continuation
            i += 2
            continue
        if c == "#":                                       # comment (at a word start)
            j = cmd.find("\n", i)
            i = n if j < 0 else j
            continue
        op = next((o for o in _OPS if cmd.startswith(o, i)), None)
        if op is not None:
            # `2>`, `1>&2`: an fd number glued to the operator was read as a word
            if op in ("\n", ";", "&&", "||", "|", "|&"):
                if pending_redir is not None:
                    raise Unsafe("redirection without a target")
                if not out[-1].words:
                    raise Unsafe("empty command")
                if op == "\n" and hd_simple is not None:
                    # the here-document body: the lines up to one equal to the tag
                    pos, lines = i + 1, []
                    while True:
                        if pos > n:
                            raise Unsafe("here-document")
                        e = cmd.find("\n", pos)
                        line = cmd[pos:] if e < 0 else cmd[pos:e]
                        if line == hd_tag:
                            break
                        lines.append(line)
                        if e < 0:
                            raise Unsafe("here-document")
                        pos = e + 1
                    hd_simple.heredoc = "\n".join(lines) + "\n"
                    hd_simple = None
                    out[-1].op = ";"
                    out.append(Simple())
                    i = pos + len(hd_tag)
                    if i < n and cmd[i] == "\n":
                        i += 1
                    continue
                out[-1].op = ";" if op == "\n" else op
                out.append(Simple())
                i += len(op)
                continue
            if op in ("(", ")"):
                raise Unsafe("subshell or group")
            if op in ("&", ";;"):
                raise Unsafe("background job" if op == "&" else "case syntax")
            if op == "<<<" or (op == "<<" and not heredoc_ok):
                raise Unsafe("here-document")
            if op == "<>":
                raise Unsafe("read-write redirection")
            if (op in ("<", ">")) and cmd.startswith("(", i + 1):
                raise Unsafe("process substitution")
            if pending_redir is not None:
                raise Unsafe("redirection without a target")
            pending_redir = op
            i += len(op)
            continue
        # a word
        start, buf, glob, quoted, wsub = i, [], False, False, []
        while i < n:
            c = cmd[i]
            if c in " \t\n" or any(cmd.startswith(o, i) for o in _OPS if o != "\n"):
                break
            if c == "'":
                j = cmd.find("'", i + 1)
                if j < 0:
                    raise Unsafe("unterminated quote")
                buf.append(cmd[i + 1:j])
                quoted, i = True, j + 1
                continue
            if c == '"':
                i += 1
                quoted = True
                while True:
                    if i >= n:
                        raise Unsafe("unterminated quote")
                    c = cmd[i]
                    if c == '"':
                        i += 1
                        break
                    if c == "`":
                        raise Unsafe("command substitution")
                    if c == "$":
                        d = dollar(i, True, wsub)
                        if d is not None:
                            buf.append(d[1])
                            i = d[0]
                            continue
                        _check_dollar(cmd, i, in_dq=True)
                    if c == "\\" and i + 1 < n and cmd[i + 1] in '$`"\\\n':
                        if cmd[i + 1] != "\n":
                            buf.append(cmd[i + 1])
                        i += 2
                        continue
                    buf.append(c)
                    i += 1
                continue
            if c == "\\":
                if i + 1 >= n:
                    raise Unsafe("trailing backslash")
                if cmd[i + 1] != "\n":
                    buf.append(cmd[i + 1])
                quoted, i = True, i + 2
                continue
            if c == "`":
                raise Unsafe("command substitution")
            if c == "$":
                d = dollar(i, False, wsub)
                if d is not None:
                    buf.append(d[1])
                    i = d[0]
                    continue
                _check_dollar(cmd, i)
            if c in "{}":
                raise Unsafe("brace expansion or group")
            if c in "*?[":
                glob = True
            if c == "~" and not buf and not quoted:
                pass                                      # tilde: checked per word below
            buf.append(c)
            i += 1
        text = "".join(buf)
        w = Word(text, start, i, glob, quoted, wsub)
        # an fd number right before a redirection operator (`2>`, `1>&2`)
        if (not quoted and text.isdigit() and i < n and cmd[i] in "<>"
                and pending_redir is None):
            continue
        finish_word(w)
    if pending_redir is not None or hd_simple is not None:
        raise Unsafe("here-document" if hd_simple is not None else "redirection without a target")
    if not out[-1].words:
        if len(out) == 1:
            raise Unsafe("empty command")
        if out[-2].op in ("&&", "||", "|", "|&"):
            raise Unsafe("dangling operator")
        out.pop()
        out[-1].op = ""
    return out


def _redirect(cur: Simple, op: str, target: Word, collect_writes: bool = False) -> None:
    t = target.text
    if op in (">&", "<&"):
        if t in ("0", "1", "2", "-") and not target.glob:
            if t == "-":
                raise Unsafe("closing a file descriptor")
            return                                         # 2>&1, >&2
        if op == "<&":
            raise Unsafe("input fd redirection")
        op = ">"                                           # `>& file` = `&> file`
    if op == "<":
        if target.glob:
            raise Unsafe("glob in a redirection")
        # bash opens a TCP/UDP connection for these: a network operation, not a read of a file
        if re.match(r"^/dev/(?:tcp|udp)(?:/|$)", t):
            raise Unsafe("network redirection (/dev/tcp)")
        cur.reads.append(t)
        return
    # > >> &> &>> >|
    if t != "/dev/null" or target.glob:
        if collect_writes and not target.glob:
            cur.writes.append(t)
            return
        raise Unsafe("redirection to a file")


# ── per-program validators ──────────────────────────────────────────────────


@dataclass
class Ctx:
    host: bool
    cwd: Optional[str]                        # host: the current directory (None = unknown)
    untrusted: Tuple[str, ...]
    inserts: List[Tuple[int, str]] = field(default_factory=list)   # host rewrites (offset, text)
    notes: List[str] = field(default_factory=list)
    git_at: int = 0                           # host: where the git hardening goes
    untrusted_raw: Tuple[str, ...] = ()       # host: `untrusted` as given (for `$(…)` bodies)
    depth: int = 0                            # host: nesting of `$(…)`
    heredoc: Optional[str] = None             # host: the here-document body of the simple being checked
    skip_word: Optional["Word"] = None        # host: a word the denylist scan must not read (python's code)
    strict: bool = False                      # the member's form (a): no `$(…)`/`$?`/here-document, no interpreter, no curl (see `allowlist`)


def _long_hits(arg: str, forbidden: Iterable[str]) -> bool:
    """`--name[=v]` is (an abbreviation of) one of `forbidden` (without dashes)."""
    if not arg.startswith("--") or arg == "--":
        return False
    name = arg[2:].split("=", 1)[0]
    return bool(name) and any(f.startswith(name) for f in forbidden)


def _short_hits(arg: str, letters: str) -> bool:
    """A short-option cluster (`-uo`, `-fn5`) contains one of `letters`."""
    if not arg.startswith("-") or arg.startswith("--") or len(arg) < 2:
        return False
    body = arg[1:]
    if body.lstrip("-").isdigit():
        return False
    return any(ch in letters for ch in body)


def _positionals(args: Sequence[str], takes_value: Iterable[str] = ()) -> List[str]:
    """Non-option arguments, skipping the values of options in `takes_value`
    (given as `-x` or `--long`; `--long=v` and `-xv` carry their own)."""
    tv = set(takes_value)
    out, skip, dashdash = [], False, False
    for a in args:
        if skip:
            skip = False
            continue
        if dashdash or not a.startswith("-") or a == "-":
            out.append(a)
            continue
        if a == "--":
            dashdash = True
            continue
        if a in tv:
            skip = True
    return out


Validator = Callable[[List[Word], Ctx], None]


def _plain(_w: List[Word], _c: Ctx) -> None:
    return None


def _forbid(short: str = "", long: Sequence[str] = (), exact: Sequence[str] = ()) -> Validator:
    def v(words: List[Word], _c: Ctx) -> None:
        for w in words[1:]:
            a = w.text
            if a in exact or _short_hits(a, short) or _long_hits(a, long):
                raise Unsafe(f"{words[0].text} {a}: writes, follows or runs something")
    return v


def _find(words: List[Word], _c: Ctx) -> None:
    bad = ("-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls")
    for w in words[1:]:
        if w.text in bad:
            raise Unsafe(f"find {w.text}")


def _date(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a in ("-s", "--set") or _short_hits(a, "s") or _long_hits(a, ("set",)):
            raise Unsafe("date --set")
        if a in ("-d", "-f", "-r"):
            skip = True
            continue
        if not a.startswith("-") and not a.startswith("+"):
            raise Unsafe("date with an operand (sets the clock)")


def _uniq(words: List[Word], _c: Ctx) -> None:
    pos = _positionals([w.text for w in words[1:]], ("-f", "-s", "-w"))
    if len(pos) > 1:
        raise Unsafe("uniq INPUT OUTPUT writes a file")


def _ps(words: List[Word], _c: Ctx) -> None:
    for w in words[1:]:
        a = w.text
        # BSD-style cluster (`aux`, `axe`): `e` prints every process' environment
        if not a.startswith("-") and a.isalpha() and "e" in a:
            raise Unsafe("ps e: shows environments")


_AWK_BAD = re.compile(r"system|getline|[|<>@]|\bclose\b|fflush|PROCINFO|ENVIRON")
# host flavour (SPEC §744): `<` alone opens nothing (`getline < f` is caught by `getline`)
_AWK_BAD_HOST = re.compile(r"system|getline|[|>@]|\bclose\b|fflush|PROCINFO|ENVIRON")


def _awk(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    i, prog = 0, None
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-F", "-v"):
            i += 2
            continue
        if (a.startswith("-F") or a.startswith("-v")) and len(a) > 2:
            i += 1
            continue
        if a.startswith("-") and a != "-":
            raise Unsafe(f"awk option {a}")
        break
    if i < len(args):
        prog = args[i]
    if prog is None:
        raise Unsafe("awk without a program")
    if (_AWK_BAD_HOST if _c.host else _AWK_BAD).search(prog):
        raise Unsafe("awk program runs commands or writes")


# sed: a small parser of the safe subset (GNU sed's own scan of `s` and
# addresses: the delimiter ends the part unless backslash-escaped; brackets
# are NOT special, as in sed's match_slash)
_SED_CMDS = set("pPdDnNgGhHxz=")


def _sed_delim(s: str, i: int, d: str) -> int:
    """Index just past the closing delimiter `d`, scanning from `i`."""
    n = len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n":
            raise Unsafe("newline inside a sed regex")
        if c == d:
            return i + 1
        i += 1
    raise Unsafe("unterminated sed regex")


def _sed_addr(s: str, i: int) -> int:
    n = len(s)
    if i < n and s[i].isdigit():
        while i < n and s[i].isdigit():
            i += 1
        if i < n and s[i] == "~":
            i += 1
            while i < n and s[i].isdigit():
                i += 1
        return i
    if i < n and s[i] == "$":
        return i + 1
    if i < n and s[i] == "/":
        i = _sed_delim(s, i + 1, "/")
    elif i + 1 < n and s[i] == "\\" and s[i + 1] not in "\n\\":
        i = _sed_delim(s, i + 2, s[i + 1])
    else:
        return i
    while i < n and s[i] in "IM":
        i += 1
    return i


def sed_script_ok(s: str) -> None:
    """Raise Unsafe unless the script only prints/filters (no w/W/e/r/R/
    a/i/c/labels/branches; s flags limited to g p i I m M and digits)."""
    i, n, depth = 0, len(s), 0
    while i < n:
        c = s[i]
        if c in " \t\n;":
            i += 1
            continue
        if c == "}":
            depth -= 1
            if depth < 0:
                raise Unsafe("sed: unbalanced }")
            i += 1
            continue
        j = _sed_addr(s, i)
        if j != i:
            i = j
            while i < n and s[i] in " \t":
                i += 1
            if i < n and s[i] == ",":
                i += 1
                if i < n and s[i] == "+":
                    i += 1
                    while i < n and s[i].isdigit():
                        i += 1
                else:
                    j = _sed_addr(s, i)
                    if j == i:
                        raise Unsafe("sed: bad address range")
                    i = j
        while i < n and s[i] in " \t":
            i += 1
        if i < n and s[i] == "!":
            i += 1
            while i < n and s[i] in " \t":
                i += 1
        if i >= n:
            raise Unsafe("sed: address without a command")
        c = s[i]
        if c == "{":
            depth += 1
            i += 1
            continue
        if c in _SED_CMDS:
            i += 1
        elif c in "qQl":
            i += 1
            while i < n and s[i] in " \t":
                i += 1
            while i < n and s[i].isdigit():
                i += 1
        elif c in "sy":
            if i + 1 >= n or s[i + 1] in "\\\n":
                raise Unsafe("sed: bad delimiter")
            d = s[i + 1]
            i = _sed_delim(s, i + 2, d)
            i = _sed_delim(s, i, d)
            if c == "s":
                while i < n and s[i] not in " \t\n;}":
                    if s[i] not in "gpiImM0123456789":
                        raise Unsafe(f"sed: s flag {s[i]!r}")
                    i += 1
        else:
            raise Unsafe(f"sed command {c!r}")
        while i < n and s[i] in " \t":
            i += 1
        if i < n and s[i] not in ";\n}":
            raise Unsafe("sed: junk after a command")
    if depth:
        raise Unsafe("sed: unbalanced {")


def _sed(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    scripts: List[str] = []
    i, explicit = 0, False
    while i < len(args):
        a = args[i]
        if a == "--":
            i += 1
            break
        if a in ("-e", "--expression"):
            if i + 1 >= len(args):
                raise Unsafe("sed -e without a script")
            scripts.append(args[i + 1])
            explicit, i = True, i + 2
            continue
        if a.startswith("--expression="):
            scripts.append(a.split("=", 1)[1])
            explicit, i = True, i + 1
            continue
        if a in ("-l",):
            i += 2
            continue
        if a.startswith("--"):
            if a in ("--quiet", "--silent", "--regexp-extended", "--separate", "--unbuffered",
                     "--null-data", "--posix", "--sandbox", "--debug", "--zero-terminated"):
                i += 1
                continue
            raise Unsafe(f"sed option {a}")
        if a.startswith("-") and a != "-":
            if any(ch not in "nErsuz" for ch in a[1:]):
                raise Unsafe(f"sed option {a}")
            i += 1
            continue
        break
    if not explicit:
        if i >= len(args):
            raise Unsafe("sed without a script")
        scripts.append(args[i])
    for s in scripts:
        sed_script_ok(s)


def _rg(words: List[Word], c: Ctx) -> None:
    bad_long = ("pre", "pre-glob", "search-zip", "hostname-bin", "follow")
    for w in words[1:]:
        a = w.text
        if _long_hits(a, bad_long) or _short_hits(a, "zL"):
            raise Unsafe(f"rg {a}")
        if c.host and a == "--":
            raise Unsafe("rg -- on the host")


def _grep(words: List[Word], c: Ctx) -> None:
    if not c.host:
        return
    for w in words[1:]:
        a = w.text
        if a == "--":
            raise Unsafe("grep -- on the host")
        if a in ("-R",) or _long_hits(a, ("dereference-recursive",)) or _short_hits(a, "R"):
            raise Unsafe("grep -R follows symlinks")


def _tail(words: List[Word], _c: Ctx) -> None:
    for w in words[1:]:
        a = w.text
        if _short_hits(a, "fF") or _long_hits(a, ("follow", "retry")):
            raise Unsafe("tail -f never ends")


def _jq(words: List[Word], _c: Ctx) -> None:
    ok_flags = {"-r", "-c", "-S", "-e", "-s", "-n", "-j", "-a", "-M", "-C", "--raw-output",
                "--compact-output", "--sort-keys", "--exit-status", "--slurp", "--null-input",
                "--join-output", "--ascii-output", "--monochrome-output", "--color-output", "--tab",
                "--raw-input", "-R"}
    args = [w.text for w in words[1:]]
    i = 0
    program = False
    while i < len(args):
        a = args[i]
        if a in ("--arg", "--argjson"):
            i += 3
            continue
        if a == "--indent":
            i += 2
            continue
        if a.startswith("-") and a != "-" and a not in ok_flags:
            if not (a[0] == "-" and a[1:2] != "-" and all(("-" + ch) in ok_flags for ch in a[1:])):
                raise Unsafe(f"jq option {a}")
        # the first operand is the program: `env` / `$ENV` hand the process environment (API keys) to the transcript
        if not program and (not a.startswith("-") or a == "-"):
            program = True
            if re.search(r"\benv\b|\$ENV\b|\binput_filename\b", a):
                raise Unsafe("jq program reads the environment")
        i += 1


_CTR_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def _docker_exec(rest: List[str], c: Ctx) -> None:
    """`docker exec [-i] [-t] CONTAINER COMMAND…` where COMMAND is itself a read-only command (the same classifier, host
    flavour, nothing rewritten): `docker exec app ls /app`, `docker exec app sh -c "ls /app; grep -n x /app/f"`.
    No `-u`/`-e`/`-w`/`--privileged`/`--env-file`: the container's own user and environment."""
    k = 0
    while k < len(rest) and rest[k] in ("-i", "-t", "-it", "-ti"):
        k += 1
    if k >= len(rest) or not _CTR_RX.match(rest[k]):
        raise Unsafe("docker exec: only [-i] [-t] CONTAINER COMMAND")
    inner = rest[k + 1:]
    if not inner:
        raise Unsafe("docker exec without a command")
    if inner[0] in ("sh", "bash", "ash", "dash") and inner[1:2] == ["-c"]:
        if len(inner) != 3:
            raise Unsafe("docker exec sh -c: one command string")
        text = inner[2]
    elif inner[0] in ("sh", "bash", "ash", "dash") or inner[0].startswith(("/", ".", "-")):
        raise Unsafe("docker exec: an interpreter or a program given by path")
    else:
        text = shlex.join(inner)
    if c.depth >= 2 or c.cwd is None:
        raise Unsafe("docker exec: nested too deep")
    if c.strict and inner[0] in ("sh", "bash", "ash", "dash"):
        raise Unsafe("docker exec: a nested shell is not in a member's read-only form")
    v = classify(text, host=True, cwd="/", untrusted=c.untrusted_raw, _depth=c.depth + 1, strict=c.strict)
    if not v.readonly or v.command != text:
        raise Unsafe("docker exec: the command inside is not a plain read" + (f" ({v.reason})" if v.reason else ""))


def _docker(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    if not args:
        raise Unsafe("docker without a subcommand")
    if args[0].startswith("-"):
        raise Unsafe("docker global options (-H, --context, --config)")
    sub, rest = args[0], args[1:]
    if sub == "exec":
        _docker_exec(rest, _c)
        return
    if sub in ("container", "image", "network", "volume") and rest:
        obj, sub, rest = sub, rest[0], rest[1:]
        allowed = {"container": ("ls", "ps", "inspect", "logs"), "image": ("ls", "inspect"),
                   "network": ("ls", "inspect"), "volume": ("ls",)}[obj]
        if sub not in allowed:
            raise Unsafe(f"docker {obj} {sub}")
    elif sub == "compose":
        _docker_compose(rest)
        return
    elif sub not in ("ps", "inspect", "logs", "images", "stats", "version"):
        raise Unsafe(f"docker {sub}")
    if sub == "logs" and any(a in ("-f", "--follow") or _short_hits(a, "f") or _long_hits(a, ("follow",))
                             for a in rest):
        raise Unsafe("docker logs -f never ends")
    if sub == "stats" and "--no-stream" not in rest:
        raise Unsafe("docker stats without --no-stream never ends")
    if sub == "inspect":
        fmt = None
        for k, a in enumerate(rest):
            if a in ("-f", "--format") and k + 1 < len(rest):
                fmt = rest[k + 1]
            elif a.startswith("--format="):
                fmt = a.split("=", 1)[1]
            elif a.startswith("-f") and len(a) > 2:
                fmt = a[2:]
        if fmt is None:
            raise Unsafe("docker inspect without --format prints the environment")
        _inspect_format_ok(fmt)


_TPL_CHAIN = re.compile(r"(?<![\w\])\"'])\.([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)?")


def _inspect_format_ok(fmt: str) -> None:
    """A Go template that cannot print `.Config.Env` (secrets of every
    container): no `env` anywhere, no bare `.` / `.Config` passed whole."""
    if "env" in fmt.lower():
        raise Unsafe("docker inspect format reads the environment")
    if re.search(r"\$(?![A-Za-z_])", fmt):
        raise Unsafe("docker inspect format prints the root object ($)")
    for m in _TPL_CHAIN.finditer(fmt):
        chain = m.group(1)
        if not chain or chain.split(".")[0] == "Config" and chain.count(".") == 0:
            raise Unsafe("docker inspect format prints a whole object")


def _docker_compose(rest: List[str]) -> None:
    i = 0
    while i < len(rest) and rest[i].startswith("-"):
        if rest[i] in ("-f", "--file", "-p", "--project-name", "--project-directory", "--profile",
                       "--env-file"):
            i += 2
            continue
        if rest[i].split("=", 1)[0] in ("--file", "--project-name", "--project-directory", "--profile",
                                        "--env-file"):
            i += 1
            continue
        raise Unsafe(f"docker compose option {rest[i]}")
    if i >= len(rest):
        raise Unsafe("docker compose without a subcommand")
    sub, tail = rest[i], rest[i + 1:]
    if sub == "ps":
        return
    if sub == "logs":
        # a bounded read: `-f` never ends, anything else is a flag of the log view (the lines are the container's own output,
        # as `docker logs`) or a service name
        for a in tail:
            if a in ("-f", "--follow") or _short_hits(a, "f"):
                raise Unsafe("docker compose logs -f never ends")
            if a.startswith("-") and not re.fullmatch(r"--(?:tail|since|until)=[A-Za-z0-9:._-]{1,30}|--tail|--since|--until|-n|--no-color|"
                                                      r"--no-log-prefix|-t|--timestamps|-[0-9]+", a):
                raise Unsafe(f"docker compose logs {a}")
        return
    if sub == "config":
        # without one of these it prints the interpolated .env values (`-q` prints nothing: it only validates)
        if not any(a in ("--services", "--volumes", "--images", "--profiles", "-q", "--quiet") for a in tail):
            raise Unsafe("docker compose config prints interpolated secrets")
        return
    raise Unsafe(f"docker compose {sub}")


def _systemctl(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    for a in args:
        if a in ("-H", "-M") or _long_hits(a, ("host", "machine")):
            raise Unsafe("systemctl on another machine")
    pos = [a for a in args if not a.startswith("-")]
    if not pos or pos[0] not in ("status", "is-active", "is-enabled", "is-failed", "list-units",
                                 "list-timers", "list-unit-files"):
        raise Unsafe("systemctl verb")


def _journalctl(words: List[Word], _c: Ctx) -> None:
    bad = ("vacuum-size", "vacuum-time", "vacuum-files", "rotate", "flush", "sync", "relinquish-var",
           "smart-relinquish-var", "setup-keys", "update-catalog", "follow")
    for w in words[1:]:
        if _long_hits(w.text, bad) or _short_hits(w.text, "f"):
            raise Unsafe(f"journalctl {w.text}")


_GIT_READ = {"status", "diff", "log", "show", "ls-files", "grep", "blame", "rev-parse", "describe",
             "shortlog", "ls-tree", "cat-file", "branch", "tag", "remote"}
# On the host (SPEC §97.1) only verbs that print names, refs and history, never
# file CONTENT that the secrets denylist would have stopped (`git show HEAD:.env`,
# `git log -p`, `git grep`, `git blame`, `git cat-file` print it): `diff` and
# `show` only with a stat / name-only format, `log` without a patch.
_GIT_HOST_READ = {"status", "diff", "log", "show", "ls-files", "rev-parse", "describe", "shortlog",
                  "ls-tree", "branch", "tag", "remote"}
_GIT_NAMES_ONLY = ("--stat", "--shortstat", "--numstat", "--name-only", "--name-status", "--dirstat",
                   "--summary", "--no-patch", "-s")
# what the classifier adds to a host git: no fsmonitor, hooks, pager or
# external diff, whatever the repository config says (it wins: command scope)
GIT_HOST_HARDENING = (" -c core.fsmonitor=false -c core.hooksPath=/dev/null -c core.pager=cat"
                      " -c diff.external= --no-pager")


def _git_host(args: List[str], sub: str, rest: List[str], rest_words: List[Word], c: Ctx) -> None:
    """The extra rules of a git read on the server: a repository the sandbox
    cannot write (its config could run programs: fsmonitor, drivers), found
    from a known working directory only, printing no file content."""
    for a in args[:args.index(sub)]:
        if a != "--no-pager":
            raise Unsafe(f"git {a} on the server (repository chosen by an option)")
    if c.cwd is None:
        raise Unsafe("git after a relative cd")
    if any(_under(c.cwd, r) for r in c.untrusted):
        raise Unsafe("git in a folder the sandbox can write (its config runs programs)")
    for a in rest if sub in ("status", "diff", "show", "log", "shortlog") else ():
        if _long_hits(a, ("textconv", "patch", "word-diff", "color-words", "no-index", "verbose", "git-dir",
                          "work-tree", "unified", "patch-with-stat", "patch-with-raw", "cc", "raw",
                          "show-signature", "function-context")) \
                or re.match(r"^-[UL]", a) or _short_hits(a, "puvWL"):
            raise Unsafe(f"git {sub} {a} prints file content on the server")
    if sub in ("diff", "show") and not any(a in _GIT_NAMES_ONLY or a.startswith(("--stat=", "--dirstat="))
                                            for a in rest):
        raise Unsafe(f"git {sub} without --stat/--name-only prints file content on the server")
    if sub == "show":
        if any(":" in a for a in rest if not a.startswith("-")):
            raise Unsafe("git show <rev>:<path> prints a file on the server")
        # a blob id would be printed whole: every revision must be a commit
        for w in rest_words:
            if w.text == "--":
                break
            if not w.text.startswith("-"):
                c.inserts.append((w.end, "'^{commit}'"))
    if c.git_at >= 0:
        c.inserts.append((c.git_at, GIT_HOST_HARDENING))
    c.notes.append("git hardened")


_GIT_HARDENING_WORDS = GIT_HOST_HARDENING.split()


def _git(words: List[Word], c: Ctx) -> None:
    hardened = False
    if c.host and [w.text for w in words[1:1 + len(_GIT_HARDENING_WORDS)]] == _GIT_HARDENING_WORDS:
        # the command this classifier wrote (code-hostd checks it again): its own prefix only
        words = words[:1] + words[1 + len(_GIT_HARDENING_WORDS):]
        hardened = True
    args = [w.text for w in words[1:]]
    for a in args:
        # -O / --open-files-in-pager (`git grep -O<cmd>`) runs a program
        if a == "-c" or _long_hits(a, ("output", "ext-diff", "exec-path", "config-env", "upload-pack",
                                       "receive-pack", "exec", "open-files-in-pager")) \
                or a.startswith("-c") or a.startswith("-O"):
            raise Unsafe(f"git {a}")
    sub = next((a for a in args if not a.startswith("-")), "")
    if sub not in (_GIT_HOST_READ if c.host else _GIT_READ):
        raise Unsafe(f"git {sub or '(no subcommand)'}")
    rest = args[args.index(sub) + 1:]
    if c.host:
        c.git_at = -1 if hardened else words[0].end
        _git_host(args, sub, rest, words[1 + args.index(sub) + 1:], c)
    if sub in ("branch", "tag", "remote") and any(not a.startswith("-") for a in rest) \
            and not (sub == "remote" and rest[:1] in (["-v"], ["show"], ["get-url"])):
        raise Unsafe(f"git {sub} creates something")
    if sub == "remote" and rest[:1] == ["show"]:
        raise Unsafe("git remote show contacts the remote")
    if sub in ("branch", "tag") and any(a in ("-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move",
                                              "-f", "--force", "--set-upstream-to", "-u", "--edit-description")
                                        for a in rest):
        raise Unsafe(f"git {sub} changes something")


_OPENSPEC_READ = {"list", "show", "status", "instructions", "validate", "context", "schemas", "templates",
                  "spec", "--version", "-V", "version", "--help", "help"}


def _openspec(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    sub = next((a for a in args if not a.startswith("--") or a in ("--version", "--help")), "")
    if sub not in _OPENSPEC_READ:
        raise Unsafe(f"openspec {sub}")
    if sub == "spec" and not (len(args) > 1 and args[1] in ("show", "list", "validate")):
        raise Unsafe("openspec spec")


# `ip` (SPEC §97.1): only the listing verbs of a few objects; no -batch file,
# no other namespace, no `exec`
_IP_OPTS = {"-4", "-6", "-br", "-brief", "-c", "-color", "-s", "-stats", "-statistics", "-d", "-details",
            "-j", "-json", "-p", "-pretty", "-o", "-oneline", "-h", "-human", "-human-readable"}
_IP_OBJECTS = {"a", "addr", "address", "l", "link", "r", "ro", "route", "n", "neigh", "neighbor", "neighbour",
               "ru", "rule", "maddr", "maddress"}
_IP_VERBS = {"show", "sh", "s", "list", "ls", "lst"}
_IP_WORD_RX = re.compile(r"^[A-Za-z0-9_.:/@%+-]+$")


def _ip(words: List[Word], _c: Ctx) -> None:
    args = [w.text for w in words[1:]]
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] not in _IP_OPTS:
            raise Unsafe(f"ip option {args[i]}")
        i += 1
    if i >= len(args) or args[i] not in _IP_OBJECTS:
        raise Unsafe(f"ip {args[i] if i < len(args) else '(no object)'}")
    rest = args[i + 1:]
    if rest and rest[0] not in _IP_VERBS:
        raise Unsafe(f"ip {args[i]} {rest[0]}")
    for a in rest[1:]:
        if not _IP_WORD_RX.match(a) or a in ("exec", "add", "del", "delete", "change", "replace", "flush",
                                             "set", "save", "restore", "append", "prepend", "get"):
            raise Unsafe(f"ip {args[i]} … {a}")


# ── host-only: python (a read-only SQLite query) and curl (a GET on the LAN) ─
_PY_FLAGS = ("-I", "-S", "-u", "-B")
# what the classifier adds to a host python (like the git hardening): `-I` keeps the cwd, the user site and
# PYTHON* variables out of sys.path, `-S` skips `site` (`.pth` files, sitecustomize), so `import json` can
# only be the standard library, never a file the sandbox planted next to the command
PY_HOST_HARDENING = " -I -S"
CURL_HOST_HARDENING = " -q"                    # curl reads ~/.curlrc unless `-q` is the first argument


def _python(words: List[Word], c: Ctx) -> None:
    """`python3 [-I] -` with a quoted here-document, or `python3 [-I] -c CODE`:
    only if the snippet is a provably read-only SQLite query (`pyreadonly`)."""
    from . import pyreadonly
    if c.cwd is None or any(_under(c.cwd, r) for r in c.untrusted):
        raise Unsafe("python in a folder the sandbox can write")
    args = words[1:]
    flags = {a.text for a in args if a.text in _PY_FLAGS}
    while args and args[0].text in _PY_FLAGS:
        args = args[1:]
    if not {"-I", "-S"} <= flags:
        c.inserts.append((words[0].end, PY_HOST_HARDENING))
    if len(args) == 2 and args[0].text == "-c":
        code = args[1].text
        if "$" in code or args[1].substs:
            raise Unsafe("python -c with a $ in the code (the shell would expand it)")
        c.skip_word = args[1]
    elif [a.text for a in args] in ([], ["-"]) and c.heredoc is not None:
        code = c.heredoc
    else:
        raise Unsafe("python: only `-c CODE` or a quoted here-document")
    try:
        paths = pyreadonly.check(code)
    except pyreadonly.Reject as e:
        raise Unsafe(f"python: {e}") from None
    for p in paths:
        # the SPELLING is not the file: resolve every symlink in the server's own namespace, then judge the TARGET (the
        # secrets denylist and the folders the sandbox can write). A link swapped in after this check is a known limit
        # (the same one `host_read` has: it re-checks at open time, an inline python cannot).
        try:
            rp = hostops._resolve(hostops._server_path(p), strict=False)
        except hostops.HostPathError:
            raise Unsafe(f"python: {p} cannot be resolved") from None
        if hostops.read_deny_reason(rp):
            raise Unsafe(f"python: {p} resolves to a path that matches the secrets denylist")
        if posixpath.normpath(hostops._server_path(p)) != rp:
            # the spelling goes through a symlink (or `..`): what it names can change between this check and the open, and an
            # inline python cannot be made to open through a guarded descriptor, so it asks instead of running by itself
            raise Unsafe(f"python: {p} goes through a symlink (the file it opens could change after the check)")
        if any(_under(p, r) or _under(rp, r) for r in c.untrusted):
            raise Unsafe(f"python: {p} is inside a folder the sandbox can write (symlinks)")


# the ports of the services of the platform that a read may ask: CODE_CURL_PORTS overrides
CURL_PORTS_DEFAULT = (3000, 3001, 3100, 3111, 5000, 7575, 7878, 8000, 8050, 8080, 8081, 8083, 8086, 8087, 8088,
                      8090, 8091, 8092, 8096, 8097, 8100, 8120, 8123, 8191, 8686, 8767, 8768, 8769, 8771, 8790,
                      8989, 9090, 9093, 9100, 9292, 9696, 11434, 18096)
_CURL_FLAGS = set("sSfkiIv")
_CURL_VALUE_SHORT = {"-m", "-H", "-X"}
_CURL_VALUE_LONG = {"--max-time", "--connect-timeout", "--header", "--request"}
_CURL_LONG = {"--silent", "--show-error", "--fail", "--insecure", "--head", "--include", "--verbose",
              "--compressed"}
_CURL_SECRET_HEADER = re.compile(r"(?i)^\s*(?:proxy-)?(?:authorization|cookie|set-cookie)\s*:|"
                                 r"^\s*[\w-]*(?:token|key|secret|auth|password|passwd|credential)[\w-]*\s*:")
_LAN_HOST = re.compile(r"^(localhost|127(\.\d{1,3}){3}|192\.168\.1\.\d{1,3})$")


def _curl_ports() -> Tuple[int, ...]:
    import os
    raw = os.environ.get("CODE_CURL_PORTS", "")
    got = tuple(int(x) for x in raw.replace(" ", "").split(",") if x.isdigit())
    return got or CURL_PORTS_DEFAULT


def _curl(words: List[Word], _c: Ctx) -> None:
    """A GET (or HEAD) to localhost / the LAN on a known port: no body, no file,
    no redirect following, no proxy, no config file."""
    from urllib.parse import urlsplit
    args = [w.text for w in words[1:]]
    urls: List[str] = []
    i = 0
    if args[:1] == ["-q"]:
        i = 1
    else:
        _c.inserts.append((words[0].end, CURL_HOST_HARDENING))
    while i < len(args):
        a = args[i]
        name, eq, inline = a.partition("=") if a.startswith("--") else (a, "", "")
        if a in _CURL_VALUE_SHORT or name in _CURL_VALUE_LONG:
            if eq:
                val = inline
            else:
                i += 1
                if i >= len(args):
                    raise Unsafe("curl: option without a value")
                val = args[i]
            if name in ("-X", "--request"):
                if val != "GET":
                    raise Unsafe("curl: only GET")
            elif name in ("-H", "--header"):
                if "\n" in val or "\r" in val or val.startswith("@") or ":" not in val:
                    raise Unsafe("curl: bad header")
                if _CURL_SECRET_HEADER.match(val):
                    raise Unsafe("curl: a header that carries a credential")
            elif not val.isdigit():
                raise Unsafe("curl: a number is expected")
        elif a.startswith("--"):
            if a not in _CURL_LONG:
                raise Unsafe(f"curl {a}: not allowed")
        elif a.startswith("-") and a != "-":
            if not set(a[1:]) <= _CURL_FLAGS:
                raise Unsafe(f"curl {a}: not allowed")
        else:
            urls.append(a)
        i += 1
    if not urls:
        raise Unsafe("curl without a URL")
    ports = _curl_ports()
    for u in urls:
        if any(ch in u for ch in "\\{}[]<>|^`\"'@ \t"):
            raise Unsafe("curl: odd characters in the URL")
        try:
            sp = urlsplit(u)
            host, port = (sp.hostname or "").lower(), sp.port
        except ValueError:
            raise Unsafe("curl: bad URL") from None
        if sp.scheme not in ("http", "https") or "@" in sp.netloc or not _LAN_HOST.match(host):
            raise Unsafe("curl: only http(s) to localhost or the LAN")
        if port not in ports:
            raise Unsafe("curl: not a known service port")


@dataclass(frozen=True)
class Prog:
    check: Validator = _plain
    content: bool = False      # prints file contents (host: path rules)
    walker: bool = False       # may walk a tree (host: no whole pools)
    glob_ok: bool = False      # an unquoted glob cannot become an option/script
    host: bool = True          # allowed on the host
    sandbox: bool = True       # allowed in the sandbox


PROGRAMS: Dict[str, Prog] = {
    # listing / metadata
    "ls": Prog(walker=True, glob_ok=True),
    "stat": Prog(glob_ok=True),
    "file": Prog(_forbid("C", ("compile",))),
    "find": Prog(_find, walker=True),
    "du": Prog(walker=True, glob_ok=True),
    "df": Prog(glob_ok=True),
    "wc": Prog(glob_ok=True),
    "pwd": Prog(), "uptime": Prog(), "which": Prog(glob_ok=True), "whoami": Prog(), "id": Prog(),
    "uname": Prog(), "free": Prog(), "true": Prog(),
    "date": Prog(_date),
    "ps": Prog(_ps),
    "echo": Prog(glob_ok=True), "printf": Prog(glob_ok=True),
    "basename": Prog(glob_ok=True), "dirname": Prog(glob_ok=True),
    "realpath": Prog(glob_ok=True), "readlink": Prog(glob_ok=True),
    "cd": Prog(),
    # content readers and filters
    "cat": Prog(content=True, glob_ok=True),
    "head": Prog(content=True, glob_ok=True),
    "tail": Prog(_tail, content=True),
    "grep": Prog(_grep, content=True, walker=True, glob_ok=True),
    "egrep": Prog(_grep, content=True, walker=True, glob_ok=True),
    "fgrep": Prog(_grep, content=True, walker=True, glob_ok=True),
    "rg": Prog(_rg, content=True, walker=True),
    "sort": Prog(_forbid("oT", ("output", "compress-program", "temporary-directory", "random-source")),
                 content=True),
    "uniq": Prog(_uniq, content=True),
    "cut": Prog(content=True), "tr": Prog(), "nl": Prog(content=True), "column": Prog(content=True),
    "awk": Prog(_awk, content=True), "gawk": Prog(_awk, content=True), "mawk": Prog(_awk, content=True),
    "sed": Prog(_sed, content=True),
    "jq": Prog(_jq, content=True),
    # server state (host only)
    "docker": Prog(_docker, sandbox=False),
    # sockets and addresses: no socket kill, no dump to a file, no other namespace
    "ss": Prog(_forbid("KDFNE", ("kill", "diag", "filter", "net", "events")), sandbox=False),
    "ip": Prog(_ip, sandbox=False),
    "systemctl": Prog(_systemctl, sandbox=False),
    "journalctl": Prog(_journalctl, sandbox=False),
    # git reads: on the host only in a repository the sandbox cannot write,
    # hardened, without file contents (`_git_host`, SPEC §97.1)
    "git": Prog(_git),
    # host only (SPEC §744): a read-only SQLite query in python, a GET on the LAN
    "python3": Prog(_python, sandbox=False), "python": Prog(_python, sandbox=False),
    "curl": Prog(_curl, sandbox=False),
    # sandbox only: the OpenSpec CLI, fd, tree, diff
    "openspec": Prog(_openspec, host=False),
    "fd": Prog(_forbid("xX", ("exec", "exec-batch")), host=False),
    "fdfind": Prog(_forbid("xX", ("exec", "exec-batch")), host=False),
    "tree": Prog(_forbid("o", ("fromfile",)), host=False),
    "diff": Prog(host=False),
}

# directories a host walker may not start from: `/` (core) + the platform
# profile's whole pools (Unraid: the array and the FUSE share)
def broad_roots_rx(profile: "hostplatform.Profile") -> "re.Pattern[str]":
    return re.compile("|".join(f"(?:{r})" for r in profile.walk_deny_roots))


BROAD_ROOTS_RX = broad_roots_rx(hostplatform.PROFILE)


# ── host rules ──────────────────────────────────────────────────────────────

def _ci(s: str) -> str:
    """A case-insensitive glob for a literal name (`.env` → `.[eE][nN][vV]`)."""
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else
                   (f"[{c}]" if c in "*?[" else c) for c in s)


def _secret_globs() -> Tuple[List[str], List[str]]:
    """(file globs, dir names) mirroring hostops' denylist, for exclusions."""
    files = [_ci(n) for n in hostops.DENY_NAMES]
    files += ["*" + _ci(s) for s in hostops.DENY_SUFFIXES]
    files += [_ci(p) + "*" for p in hostops.DENY_NAME_PREFIXES]
    files += ["*" + _ci(s) + "*" for s in hostops.DENY_NAME_SUBSTRINGS]
    files += [_ci(c) for c in hostops.DENY_COMPONENTS]
    dirs = [_ci(c) for c in hostops.DENY_COMPONENTS]
    dirs += [_ci(t.rstrip("/").rsplit("/", 1)[-1]) for t in hostops.DENY_TREES]
    return files, dirs


def grep_exclusions() -> str:
    files, dirs = _secret_globs()
    opts = [f"--exclude={g}" for g in files] + [f"--exclude-dir={d}" for d in dirs]
    return " " + " ".join(shlex.quote(o) for o in opts)


def rg_exclusions() -> str:
    files, dirs = _secret_globs()
    # rg globs: later ones win; `!name` matches files and dirs at any depth
    opts = [f"--glob=!{g}" for g in dict.fromkeys(files + dirs)]
    return " " + " ".join(shlex.quote(o) for o in opts)


# Roots under which `<root>/<pool>/<rest>` are views of ONE share (platform
# profile `share_views_root`, e.g. Unraid's pools and user share). Generic: none.
def share_views(profile: "hostplatform.Profile") -> Tuple[str, ...]:
    return tuple("/" + r.strip("/") for r in profile.share_views_roots)


SHARE_VIEWS = share_views(hostplatform.PROFILE)


def _untrusted_roots(roots: Iterable[str]) -> Tuple[str, ...]:
    """The sandbox-writable trees, also as seen through the other views of
    the same share (SHARE_VIEWS, from the platform profile)."""
    out: List[str] = []
    for r in roots:
        r = posixpath.normpath(r or "/")
        if r == "/":
            continue
        out.append(r)
        parts = r.split("/")
        for v in SHARE_VIEWS:
            if len(parts) > 3 and parts[1] == v[1:]:
                out.append(v + "/*/" + "/".join(parts[3:]))
    return tuple(dict.fromkeys(out))


def _under(p: str, root: str) -> bool:
    for v in SHARE_VIEWS:
        if root.startswith(v + "/*/"):
            parts = p.split("/")
            if len(parts) < 3 or parts[1] != v[1:]:
                return False
            p = v + "/*/" + "/".join(parts[3:])
            break
    return p == root or p.startswith(root + "/")


def _abs(path: str, cwd: Optional[str]) -> Optional[str]:
    """Lexical absolute form, or None when it depends on an unknown cwd."""
    if path.startswith("~"):
        if path == "~" or path.startswith("~/"):
            path = "/root" + path[1:]
        else:
            return None
    if not path.startswith("/"):
        if cwd is None:
            return None
        path = posixpath.join(cwd, path)
    return "/" + posixpath.normpath(path).lstrip("/")


def _host_checks(sc: Simple, prog: Prog, name: str, ctx: Ctx) -> None:
    words = sc.words
    n = len(_GIT_HARDENING_WORDS)
    if name == "git" and [w.text for w in words[1:1 + n]] == _GIT_HARDENING_WORDS:
        words = words[:1] + words[1 + n:]          # the classifier's own prefix (`_git`)
    if ctx.skip_word is not None:
        words = [w for w in words if w is not ctx.skip_word]      # python's code: parsed, not a path
    # 1. the secrets denylist on every word (and every `< file`)
    for t in [w.text for w in words[1:]] + sc.reads:
        if name == "cut" and _env_names_only(words, t):
            continue
        for cand in (t, t.split("=", 1)[1] if "=" in t else ""):
            if cand and hostops.read_deny_reason(_abs(cand, ctx.cwd) or cand):
                raise Unsafe(f"{cand}: matches the secrets denylist")
    if ctx.cwd is not None and hostops.read_deny_reason(ctx.cwd):
        raise Unsafe("working directory matches the secrets denylist")
    args = [w.text for w in words[1:]]
    operands = [w for w in words[1:] if not w.text.startswith("-") or w.text == "-"]
    # 2. content readers: no glob, no `..`, nothing in a sandbox-writable tree
    files = _file_operands(name, args) if prog.content else []
    if files or sc.reads:
        if ctx.cwd is None:
            raise Unsafe("reads files after a relative cd")
        if any(_under(ctx.cwd, r) for r in ctx.untrusted):
            raise Unsafe("reads files in a folder the sandbox can write")
        paths = [w.text for w in operands] + sc.reads
        if prog.content and any(w.glob for w in words[1:]):
            raise Unsafe("a glob in a command that prints file contents")
        for t in paths + [a.split("=", 1)[1] for a in args if a.startswith("--") and "=" in a]:
            if ".." in t.split("/"):
                raise Unsafe("`..` in a path")
            ap = _abs(t, ctx.cwd)
            if ap is None:
                raise Unsafe(f"{t}: path relative to an unknown home")
            if any(_under(ap, r) for r in ctx.untrusted):
                raise Unsafe(f"{t}: inside a folder the sandbox can write (symlinks)")
    # 3. no walk of a whole pool
    if prog.walker and _walks(name, words):
        if name == "find":
            targets = []
            for a in args:
                if a.startswith("-") or a in ("!", "(", ")"):
                    break
                targets.append(a)
        elif name in ("grep", "egrep", "fgrep", "rg"):
            targets = _file_operands(name, args)
        else:
            targets = [w.text for w in operands]
        cands = targets or ["."]
        for t in cands:
            ap = _abs(t, ctx.cwd)
            if ap is None or BROAD_ROOTS_RX.match(ap):
                raise Unsafe(f"walks {ap or t}: too broad (FUSE/array I/O)")
    # 4. recursive content search: append the secrets as exclusions
    if name in ("grep", "egrep", "fgrep") and _grep_recursive(args):
        ctx.inserts.append((words[-1].end, grep_exclusions()))
        ctx.notes.append("secrets excluded")
    elif name == "rg":
        ctx.inserts.append((words[-1].end, rg_exclusions()))
        ctx.notes.append("secrets excluded")


_ENV_FILE = re.compile(r"^(?:.*/)?\.env(?:\.[A-Za-z0-9_-]+)?$")


def _env_names_only(words: List[Word], t: str) -> bool:
    """`cut -d= -f1 -s FILE.env`: prints the NAMES of the variables of an env file and
    never a value (a line without `=` is dropped by -s; field 1 is what precedes the first `=`)."""
    if not _ENV_FILE.match(t):
        return False
    flags = sorted(w.text for w in words[1:] if w.text != t)
    return flags in (sorted(["-d=", "-f1", "-s"]), sorted(["-d", "=", "-f1", "-s"]))


_GREP_VALUES = ("-e", "-f", "-m", "-A", "-B", "-C", "-d", "-D", "-g", "-t", "-T", "-M", "-j", "--regexp",
                "--file", "--max-count", "--glob", "--type", "--include", "--exclude", "--exclude-dir")
_VALUE_OPTS: Dict[str, Tuple[str, ...]] = {
    "grep": _GREP_VALUES, "egrep": _GREP_VALUES, "fgrep": _GREP_VALUES, "rg": _GREP_VALUES,
    "head": ("-n", "-c", "--lines", "--bytes"), "tail": ("-n", "-c", "--lines", "--bytes", "-s"),
    "sort": ("-k", "-t", "-S", "--key", "--field-separator", "--buffer-size"),
    "cut": ("-d", "-f", "-c", "-b", "--delimiter", "--fields", "--characters", "--bytes"),
    "uniq": ("-f", "-s", "-w"), "awk": ("-F", "-v"), "gawk": ("-F", "-v"), "mawk": ("-F", "-v"),
    "sed": ("-e", "-l", "--expression"), "jq": ("--arg", "--argjson", "--indent"),
    "nl": ("-b", "-d", "-f", "-h", "-i", "-n", "-s", "-v", "-w"), "column": ("-s", "-c", "-o"),
}


def _file_operands(name: str, args: List[str]) -> List[str]:
    """The operands of a content reader that name files (an empty list =
    it reads stdin). Over-approximates: option values may count as files."""
    pos = _positionals(args, _VALUE_OPTS.get(name, ()))
    pattern_given = any(a in ("-e", "-f") or a.startswith(("--regexp", "--file", "--expression", "-e"))
                        for a in args)
    if name in ("grep", "egrep", "fgrep", "rg", "sed", "awk", "gawk", "mawk", "jq") and not pattern_given:
        pos = pos[1:]
    if name in ("awk", "gawk", "mawk"):
        pos = [p for p in pos if not _ASSIGN_RX.match(p)]
    return pos


def _grep_recursive(args: List[str]) -> bool:
    for k, a in enumerate(args):
        if a == "-r" or _short_hits(a, "r") or _long_hits(a, ("recursive",)):
            return True
        if a.startswith("--directories") or a.startswith("--dir"):
            return True
        if a == "-d" and k + 1 < len(args) and args[k + 1] == "recurse":
            return True
        if a.startswith("-d") and a[2:] == "recurse":
            return True
    return False


def _walks(name: str, words: List[Word]) -> bool:
    args = [w.text for w in words[1:]]
    if name == "ls":
        return any(_short_hits(a, "R") or _long_hits(a, ("recursive",)) for a in args)
    if name in ("grep", "egrep", "fgrep"):
        return _grep_recursive(args)
    return name in ("find", "du", "rg")


# ── the classifier ──────────────────────────────────────────────────────────


@dataclass
class Verdict:
    readonly: bool
    reason: str = ""            # why not (logs, tests)
    command: str = ""           # what to run (host: with exclusions appended)
    note: str = ""              # e.g. "secrets excluded"

    def __bool__(self) -> bool:
        return self.readonly


# the programs that are read-only only through a special form of their own (an inline interpreter, a request): never part of a
# member's form (a); `curl` has its own form (c) in `allowlist`
STRICT_REFUSED = frozenset({"python", "python3", "curl"})


def classify(cmd: str, host: bool = False, cwd: Optional[str] = "/",
             untrusted: Iterable[str] = (), _depth: int = 0, strict: bool = False) -> Verdict:
    """Is `cmd` read-only? `host=True`: a host_exec on the server (stricter;
    `cwd` = its working directory, `untrusted` = sandbox-writable trees).
    `strict=True` (everyone who is not an administrator): the host extras that widen the grammar are off — no `$(…)` under
    echo, no `$?`, no here-document, no inline interpreter, no curl — so only the plain structured reads remain."""
    cmd = cmd or ""
    if not cmd.strip():
        return Verdict(False, "empty command")
    if len(cmd) > 4000:
        return Verdict(False, "command too long")
    try:
        x = host and not strict
        cmds = tokenize(cmd, status_ok=x, heredoc_ok=x, subst_ok=x)
        untrusted = tuple(untrusted)
        ctx = Ctx(host=host, cwd=_abs(cwd or "/", "/") if host else "/",
                  untrusted=_untrusted_roots(untrusted), untrusted_raw=untrusted, depth=_depth, strict=strict)
        for sc in cmds:
            _check_simple(sc, ctx)
    except Unsafe as e:
        return Verdict(False, str(e))
    out = cmd
    for off, text in sorted(ctx.inserts, reverse=True):
        out = out[:off] + text + out[off:]
    return Verdict(True, "", out, ", ".join(dict.fromkeys(ctx.notes)))


def _check_substs(sc: Simple, name: str, ctx: Ctx) -> None:
    """`$(…)` (host): only as an argument of `echo` (its output is just printed
    there, never a path or an option of something else), and the body must be
    itself read-only, unchanged by the classifier."""
    if name != "echo" or sc.words[0].substs or ctx.depth >= 2 or ctx.cwd is None:
        raise Unsafe("shell expansion ($)")
    for w in sc.words:
        for inner in w.substs:
            v = classify(inner, host=True, cwd=ctx.cwd, untrusted=ctx.untrusted_raw, _depth=ctx.depth + 1, strict=ctx.strict)
            if not v.readonly or v.command != inner:
                raise Unsafe("command substitution that is not a plain read")


def _check_simple(sc: Simple, ctx: Ctx) -> None:
    if not sc.words:
        raise Unsafe("empty command")
    first = sc.words[0]
    if _ASSIGN_RX.match(first.text) and not first.quoted:
        raise Unsafe("variable assignment")
    name = first.text
    if first.glob or "/" in name or not name:
        raise Unsafe("program given by path or pattern")
    prog = PROGRAMS.get(name)
    if ctx.strict and name in STRICT_REFUSED:
        raise Unsafe(f"{name}: not in a member's read-only form")
    if prog is None or (ctx.host and not prog.host) or (not ctx.host and not prog.sandbox):
        raise Unsafe(f"{name}: not a known read-only program")
    for w in sc.words[1:]:
        if w.glob and not prog.glob_ok:
            raise Unsafe(f"{name}: unquoted glob")
        if w.text.startswith("~") and not (w.text == "~" or w.text.startswith("~/")):
            raise Unsafe("~user expansion")
    if sc.heredoc is not None and name not in ("python3", "python"):
        raise Unsafe("here-document")
    if any(w.substs for w in sc.words):
        _check_substs(sc, name, ctx)
    ctx.heredoc, ctx.skip_word = sc.heredoc, None
    prog.check(sc.words, ctx)
    if ctx.host:
        _host_checks(sc, prog, name, ctx)
    if name == "cd":
        args = [w.text for w in sc.words[1:]]
        if len(args) > 1 or (args and args[0].startswith("-")):
            ctx.cwd = None
        elif not args:
            ctx.cwd = "/root"
        else:
            ctx.cwd = _abs(args[0], ctx.cwd) if args[0].startswith("/") else None


def readonly(cmd: str) -> bool:
    """Sandbox flavour, as a plain bool (the planning phases' policy)."""
    return classify(cmd).readonly
