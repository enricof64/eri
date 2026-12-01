#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""privacy-guard PreToolUse hook for Claude Code, Codex CLI (same JSON protocol)
and Pi (through pi-privacy-guard.ts, which feeds it the same JSON).

On a Bash tool call that runs `git commit` or `git push`, run the installed
privacy-guard on what that command could record or send, and DENY the call
when it finds personal data or secrets. Also denies attempts to skip the git
hooks (`--no-verify`, `-n`, `core.hooksPath=`, a `PRIVACY_GUARD_*` variable
pointing the check elsewhere). Valid for any folder: the per-repository policy
(policy.conf) is applied by `privacy-guard check`. Anything else: allowed, no
output.

The command is parsed like a shell would: quotes, `;` `&&` `||` `|` `&`,
redirections (`2>&1`, `>/dev/null`, `&>f`) and their targets are not git
arguments, here-document bodies are skipped, `cd DIR` and `git -C DIR` set the
repository, `bash -c '…'` is parsed too.

Fail-closed: if the tool is missing or crashes, or the command cannot be
parsed, a commit/push is denied with the reason (a human can still commit from
a terminal). The git hooks run underneath anyway.

Installed as <tool home>/agent-hooks/pretooluse-git.py: the tool is the parent
of this file's folder (<tool home>/bin/privacy-guard).

Input on stdin: {"tool_name": "Bash", "tool_input": {"command": "..."}, "cwd": "..."}
Output (deny): {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                "permissionDecision": "deny", "permissionDecisionReason": "..."}}
"""
import json
import os
import re
import subprocess
import sys
from typing import List, Optional, Tuple

PG_HOME = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENGINE = os.path.join(PG_HOME, "bin", "privacy-guard")
PY = "/usr/local/bin/python3" if os.path.exists("/usr/local/bin/python3") else sys.executable

MAYBE_GIT = re.compile(r"\bgit\b[\s\S]*\b(commit|push)\b")
BYPASS = re.compile(r"--no-verify\b|core\.hookspath|GIT_CONFIG_(GLOBAL|COUNT|PARAMETERS)\s*=|PRIVACY_GUARD_\w*\s*=", re.I)
VALUE_OPTS = {"-m", "-F", "-C", "-c", "--message", "--file", "--author", "--date", "-t", "--template",
              "--reuse-message", "--reedit-message", "--fixup", "--squash", "--trailer", "-o", "--push-option",
              "--repo", "--receive-pack", "--exec", "--cleanup", "--pathspec-from-file"}
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--config-env",
                  "--super-prefix", "--list-cmds", "--attr-source"}
WRAPPERS = {"env", "sudo", "command", "exec", "nice", "nohup", "time", "timeout", "xargs", "stdbuf", "ionice",
            "builtin", "chronic", "unbuffer"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
OPERATORS = (";;", "&&", "||", "|&", ";", "|", "&", "(", ")")
REDIR = re.compile(r"(&>>|&>|>>|>&|>\||>|<<<|<<-|<<|<&|<>|<)")
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")


class ParseError(ValueError):
    pass


Cmd = List[str]   # a simple command: its words, redirections removed


def strip_heredocs(cmd: str) -> str:
    """Drop the bodies of here-documents (up to their delimiter line): a commit
    message with an apostrophe or a parenthesis must not confuse the parser.
    A `<<WORD` without a delimiter line is left alone."""
    lines = cmd.split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        out.append(line)
        i += 1
        for m in HEREDOC.finditer(line):
            dash, delim = m.group(1), m.group(3)
            for j in range(i, len(lines)):
                cand = lines[j].lstrip("\t") if dash else lines[j]
                if cand.strip() == delim:
                    i = j + 1
                    break
    return "\n".join(out)


def _skip_subst(s: str, i: int, close: str) -> int:
    """Index after the `)` (or backtick) closing a substitution opened before `i`."""
    depth = 1
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if close == "`":
            if c == "`":
                return i + 1
            i += 1
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated quote")
            i = j + 1
            continue
        if c == '"':
            i = _skip_dquote(s, i + 1)
            continue
        if s.startswith("$(", i):
            i = _skip_subst(s, i + 2, ")")
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ParseError("unterminated substitution")


def _skip_dquote(s: str, i: int) -> int:
    """Index after the `"` closing a double-quoted string that starts at `i`."""
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
        elif c == '"':
            return i + 1
        elif s.startswith("$(", i):
            i = _skip_subst(s, i + 2, ")")
        elif c == "`":
            i = _skip_subst(s, i + 1, "`")
        else:
            i += 1
    raise ParseError("unterminated quote")


def tokenize(s: str) -> List[Tuple[str, str]]:
    """[(kind, text)]: kind is "word" (quotes removed, substitutions kept as
    written), "op" (; && || | & ( ) newline) or "redir"."""
    toks: List[Tuple[str, str]] = []
    word: List[str] = []
    in_word = False
    i = 0

    def end() -> None:
        nonlocal in_word
        if in_word:
            toks.append(("word", "".join(word)))
            word.clear()
            in_word = False

    while i < len(s):
        c = s[i]
        if c in " \t":
            end()
            i += 1
        elif c == "\n":
            end()
            toks.append(("op", "\n"))
            i += 1
        elif c == "#" and not in_word:
            j = s.find("\n", i)
            i = len(s) if j < 0 else j
        elif c == "\\":
            if s.startswith("\\\n", i):
                i += 2
                continue
            word.append(s[i + 1:i + 2])
            in_word = True
            i += 2
        elif c == "'":
            j = s.find("'", i + 1)
            if j < 0:
                raise ParseError("unterminated quote")
            word.append(s[i + 1:j])
            in_word = True
            i = j + 1
        elif c == '"':
            j = _skip_dquote(s, i + 1)
            word.append(re.sub(r'\\([\\"$`])', r"\1", s[i + 1:j - 1]))
            in_word = True
            i = j
        elif s.startswith("$(", i):
            j = _skip_subst(s, i + 2, ")")
            word.append(s[i:j])
            in_word = True
            i = j
        elif c == "`":
            j = _skip_subst(s, i + 1, "`")
            word.append(s[i:j])
            in_word = True
            i = j
        else:
            m = REDIR.match(s, i)
            if m and not (s.startswith("<(", i) or s.startswith(">(", i)):
                if in_word and "".join(word).isdigit():
                    word.clear()                  # `2>`: the digits are the fd, not a word
                    in_word = False
                end()
                toks.append(("redir", m.group(1)))
                i = m.end()
                continue
            op = next((o for o in OPERATORS if s.startswith(o, i)), None)
            if op:
                end()
                toks.append(("op", op))
                i += len(op)
                continue
            word.append(c)
            in_word = True
            i += 1
    end()
    return toks


def commands(s: str) -> List[Cmd]:
    """The simple commands of a command line, in order, without redirections."""
    out: List[Cmd] = []
    cur: Cmd = []
    toks = tokenize(strip_heredocs(s))
    k = 0
    while k < len(toks):
        kind, text = toks[k]
        if kind == "op":
            if cur:
                out.append(cur)
            cur = []
        elif kind == "redir":
            if k + 1 < len(toks) and toks[k + 1][0] == "word":
                k += 1                            # the target (`/dev/null`, `1`, the here-doc word)
        else:
            cur.append(text)
        k += 1
    if cur:
        out.append(cur)
    return out


def _join(d: str, target: str) -> str:
    return os.path.normpath(os.path.join(d, os.path.expanduser(target)))


def git_ops(s: str, cwd: str, depth: int = 0) -> List[Tuple[str, List[str], str, bool]]:
    """[(op, args, directory, git-add-ran-before)] for every `git commit` /
    `git push` of the command line `s`, run from `cwd`."""
    out: List[Tuple[str, List[str], str, bool]] = []
    d = cwd
    added = False
    for words in commands(s):
        i = 0
        while i < len(words) and re.fullmatch(r"[A-Za-z_]\w*=.*", words[i], re.S):
            i += 1                                # FOO=bar git …
        if i < len(words) and words[i] in ("cd", "pushd"):
            target = next((w for w in words[i + 1:] if not w.startswith("-")), "~")
            d = _join(d, target)
            continue
        while i < len(words) and os.path.basename(words[i]) in WRAPPERS:
            i += 1
            while i < len(words) and (words[i].startswith("-") or re.fullmatch(r"[\d.]+[smhd]?", words[i])
                                      or re.fullmatch(r"[A-Za-z_]\w*=.*", words[i], re.S)):
                i += 1
        if i >= len(words):
            continue
        prog = os.path.basename(words[i])
        if depth < 3 and (prog in SHELLS or prog == "eval"):
            rest = words[i + 1:]
            if prog == "eval":
                out += git_ops(" ".join(rest), d, depth + 1)
            elif "-c" in rest[:-1] or any(re.fullmatch(r"-\w*c\w*", w) for w in rest[:-1]):
                idx = next(n for n, w in enumerate(rest) if w == "-c" or re.fullmatch(r"-\w*c\w*", w))
                if idx + 1 < len(rest):
                    out += git_ops(rest[idx + 1], d, depth + 1)
            continue
        if prog != "git":
            continue
        gd = d
        j = i + 1
        while j < len(words) and words[j].startswith("-"):
            opt = words[j]
            if opt in GIT_VALUE_OPTS:
                if opt == "-C" and j + 1 < len(words):
                    gd = _join(gd, words[j + 1])
                j += 2
            else:
                if opt.startswith("--work-tree="):
                    gd = _join(gd, opt.split("=", 1)[1])
                j += 1
        if j >= len(words):
            continue
        sub, args = words[j], words[j + 1:]
        if sub == "add":
            added = True
        elif sub in ("commit", "push"):
            out.append((sub, args, gd, added))
    return out


def short_flags(toks: List[str]) -> str:
    """The letters of the short options among a git command's args, skipping
    option values (`-m "fix -n"` does not count as -n)."""
    out, skip = "", False
    for t in toks:
        if skip:
            skip = False
            continue
        if t in VALUE_OPTS:
            skip = True
            continue
        if t == "--":
            break
        if re.fullmatch(r"-[a-zA-Z]+", t):
            letters = t[1:]
            for k, ch in enumerate(letters):      # -am "msg": -m takes the next token
                out += ch
                if ch in "mFCct":
                    skip = k == len(letters) - 1
                    break
    return out


def push_revs(toks: List[str]) -> list:
    pos, skip = [], False
    for t in toks:
        if skip:
            skip = False
        elif t in VALUE_OPTS:
            skip = True
        elif not t.startswith("-"):
            pos.append(t)
    if any(t in ("--all", "--mirror", "--branches") for t in toks):
        srcs = ["--branches"]
    else:
        srcs = [t.lstrip("+").split(":", 1)[0] for t in pos[1:]] or ["HEAD"]
        srcs = [s for s in srcs if s] or ["HEAD"]
    if "--tags" in toks:
        srcs.append("--tags")
    remote = pos[0] if pos else ""
    return [*srcs, "--not", f"--remotes={remote}" if remote and "/" not in remote and ":" not in remote
            else "--remotes"]


def deny(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": reason[:3500]}}))
    sys.exit(0)


def engine(args, cwd: str) -> subprocess.CompletedProcess:
    """`privacy-guard check`: the installed tool, with this repository's policy."""
    return subprocess.run([PY, ENGINE, "check", "--repo", cwd, *args], capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=240)


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return
    if data.get("tool_name") not in ("Bash", "shell", "exec_command"):
        return
    cmd = (data.get("tool_input") or {}).get("command") or ""
    if isinstance(cmd, list):
        cmd = " ".join(cmd)
    cwd = data.get("cwd") or os.getcwd()
    if not MAYBE_GIT.search(cmd):
        return
    try:
        ops = git_ops(cmd, cwd)
    except (ParseError, IndexError, ValueError) as e:
        deny(f"privacy-guard: cannot parse this command ({e}) and it may run git commit/push: blocked "
             "(fail-closed). Write it more simply, e.g. one git command per call.")
        return
    if not ops:
        return
    if BYPASS.search(cmd) or any("n" in short_flags(a) for op, a, _d, _ad in ops if op == "commit"):
        deny("privacy-guard: do not skip the git hooks (--no-verify / -n / hooksPath / PRIVACY_GUARD_*). They check for "
             "personal data and secrets. Fix what they report instead; if it is a false positive, ask the owner.")
    if not os.path.isfile(ENGINE):
        deny(f"privacy-guard: engine not installed ({ENGINE}); commit/push blocked. Ask the owner to run install.sh.")
    reports = []
    for op, args, d, added in ops:
        if not os.path.isdir(d):
            continue
        if subprocess.run(["git", "-C", d, "rev-parse", "--git-dir"], capture_output=True).returncode != 0:
            continue
        if op == "commit":
            everything = added or "a" in short_flags(args) or "--all" in args
            scan = ["--worktree" if everything else "--staged", "--action", "commit"]
        else:
            scan = ["--range=" + " ".join(push_revs(args)), "--action", "push"]
        try:
            r = engine(scan, d)
        except Exception as e:  # noqa: BLE001
            deny(f"privacy-guard could not run ({type(e).__name__}); commit/push blocked.")
            return
        if r.returncode == 1:
            reports.append(r.stderr.strip())
        elif r.returncode != 0:
            deny("privacy-guard error, commit/push blocked: " + r.stderr.strip()[-600:])
    if reports:
        deny("\n\n".join(reports))


def parse_only(cmd: str, cwd: str = "/") -> Optional[list]:
    """For tests: the operations the hook would check (None = parse error)."""
    try:
        return git_ops(cmd, cwd)
    except (ParseError, IndexError, ValueError):
        return None


if __name__ == "__main__":
    main()
