# SPDX-License-Identifier: MPL-2.0
"""Project secrets for ERI Code: store, scrubber, env-file writer and `run_with_secret`
(docs/design/2026-11-17-conversational-setup.md §13.2-§13.3, tests T17-T20).

The model may ask the person for a variable (`MY_API_KEY`); the person types the value in a card, and it lands here. What the
model gets back is an outcome («saved MY_API_KEY»), never the value. This module is the part that can be tested in
isolation; the engine tool, the card in the ERI Code UI and the approval text are wired on top of it.

Rules enforced here, each with a test:
- **names** `^[A-Z][A-Z0-9_]{1,63}$`, minus the names that change how a process runs (`PATH`, `LD_PRELOAD`...): a hostile name is a
  code-execution primitive even with a harmless value;
- **store**: one sealed file per project (AES-GCM, key from `CODE_SECRETS_KEY_FILE`); with no key or no `cryptography` the store
  REFUSES to write (fail closed, never a plaintext file);
- **file target** (optional second target): a `.env*` file DIRECTLY in the worktree root, canonicalised, never a symlink, and
  covered by `.gitignore` (`git check-ignore`) before anything is written: a secret file that could be committed is not written;
- **scrubber**: the values entered in this session are replaced by `[REDACTED]` in anything that goes back to the model, in the
  plain, base64, URL-encoded and JSON-escaped forms; a value under 8 characters is refused (it would redact ordinary text);
- **run_with_secret**: the values reach the environment of ONE named, approved command only; its stdout and stderr are scrubbed.

Residual (stated in the UI): an approved command that prints the value in an encoding this scrubber does not know (rot13, a hash)
defeats it. The approval and the egress rule are the controls.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.parse
from typing import Dict, Iterable, List, Optional

NAME_RX = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
MIN_VALUE = 8
MAX_VALUE = 8192
REDACTED = "[REDACTED]"
OUTPUT_CAP = 20000
# Names that change how a process starts or what it loads: refused whatever the value.
REFUSED_NAMES = frozenset({
    "PATH", "HOME", "SHELL", "USER", "LOGNAME", "PWD", "IFS", "ENV", "BASH_ENV", "CDPATH", "TMPDIR", "TERM",
    "LD_PRELOAD", "LD_LIBRARY_PATH", "LD_AUDIT", "DYLD_INSERT_LIBRARIES", "DYLD_LIBRARY_PATH", "DYLD_FRAMEWORK_PATH",
    "PYTHONPATH", "PYTHONSTARTUP", "PYTHONHOME", "NODE_OPTIONS", "NODE_PATH", "RUBYOPT", "RUBYLIB", "PERL5OPT", "PERL5LIB",
    "GIT_SSH_COMMAND", "GIT_SSH", "GIT_ASKPASS", "GIT_EXEC_PATH", "GIT_CONFIG_GLOBAL", "GIT_DIR", "GIT_WORK_TREE",
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE", "REQUESTS_CA_BUNDLE",
    "JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH", "GOFLAGS", "CARGO_HOME", "RUSTC_WRAPPER", "NPM_CONFIG_REGISTRY",
    # security audit 2026-12-04 (N9): more names that change how a command STARTS or what it loads. Exact names only,
    # no prefixes: the check also runs when a stored secret is injected, and a legitimate CARGO_REGISTRY_TOKEN, a PIP_/UV_
    # index URL with credentials or a GOPROXY must keep working (the person typed them on purpose).
    "PROMPT_COMMAND", "PS0", "PS1", "PS2", "PS4", "SHELLOPTS", "BASHOPTS", "GLIBC_TUNABLES", "NODE_EXTRA_CA_CERTS",
    "NODE_TLS_REJECT_UNAUTHORIZED", "GRADLE_OPTS", "MAVEN_OPTS", "JAVA_OPTS", "JDK_JAVA_OPTIONS", "RUSTFLAGS",
    "RUSTDOCFLAGS", "RUSTUP_HOME", "PYTHONUSERBASE", "PYTHONWARNINGS", "PYTHONBREAKPOINT", "PYTHONINSPECT",
    "XDG_CONFIG_HOME", "XDG_DATA_HOME", "MALLOC_CONF", "DOCKER_HOST", "DOCKER_CONFIG",
})
REFUSED_PREFIXES = ("LD_", "DYLD_", "BASH_FUNC_", "GIT_CONFIG", "NPM_CONFIG_")


class SecretError(ValueError):
    """A refusal with a code (maps to a 4xx); the message never contains a value."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def valid_name(name: str) -> str:
    n = str(name or "")
    if not NAME_RX.match(n):
        raise SecretError("name.invalid", "use upper-case letters, digits and underscores, starting with a letter (2-64)")
    if n in REFUSED_NAMES or n.startswith(REFUSED_PREFIXES):
        raise SecretError("name.reserved", "this name changes how programs start and cannot be used")
    return n


def valid_value(value: str) -> str:
    v = str(value if value is not None else "")
    if len(v) < MIN_VALUE:
        raise SecretError("value.short", f"at least {MIN_VALUE} characters (shorter values cannot be hidden from output safely)")
    if len(v) > MAX_VALUE or "\x00" in v or "\n" in v or "\r" in v:
        raise SecretError("value.invalid", "a single line without control characters")
    return v


# ── scrubber ────────────────────────────────────────────────────────────────

def _variants(v: str) -> List[str]:
    raw = v.encode("utf-8")
    out = {v, urllib.parse.quote(v, safe=""), urllib.parse.quote_plus(v), json.dumps(v)[1:-1],
           base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode(),
           base64.b64encode(raw).decode().rstrip("="), base64.urlsafe_b64encode(raw).decode().rstrip("="),
           raw.hex(), raw.hex().upper()}
    # base64 of the value inside a LARGER base64 text, at the other two alignments: only the characters that lie fully
    # inside the value's bytes are stable (first fully covered char = ceil(8k/6), last = floor(8(k+n)/6))
    for k in (1, 2):
        for enc in (base64.b64encode, base64.urlsafe_b64encode):
            full = enc(b"\x01" * k + raw).decode()
            a, b = -(-8 * k // 6), (8 * (k + len(raw))) // 6
            out.add(full[a:b])
    return sorted((x for x in out if len(x) >= MIN_VALUE), key=len, reverse=True)


class Scrubber:
    """Replaces the values entered through cards in this session, in every encoding it knows, by `[REDACTED]`."""

    def __init__(self) -> None:
        self._needles: List[str] = []

    def add(self, value: str) -> None:
        valid_value(value)
        self._needles = sorted(set(self._needles) | set(_variants(value)), key=len, reverse=True)

    def scrub(self, text: str) -> str:
        t = text if isinstance(text, str) else str(text)
        for n in self._needles:
            if n in t:
                t = t.replace(n, REDACTED)
        return t

    def __bool__(self) -> bool:
        return bool(self._needles)

    def __repr__(self) -> str:       # never prints a needle
        return f"<Scrubber {len(self._needles)} patterns>"


_SESSIONS: Dict[str, Scrubber] = {}


def scrubber_for(session_id: str) -> Scrubber:
    return _SESSIONS.setdefault(session_id, Scrubber())


def forget_session(session_id: str) -> None:
    _SESSIONS.pop(session_id, None)


# ── sealed per-project store ────────────────────────────────────────────────

def _key(path: str = "") -> bytes:
    p = path or os.environ.get("CODE_SECRETS_KEY_FILE", "")
    if not p:
        raise SecretError("store.no_key", "project secrets need CODE_SECRETS_KEY_FILE: nothing is stored without it")
    try:
        raw = open(p, "rb").read().strip()
    except OSError:
        raise SecretError("store.no_key", "the secrets key file cannot be read")
    key = base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4)) if len(raw) != 32 else raw
    if len(key) != 32:
        raise SecretError("store.bad_key", "the secrets key must be 32 bytes (base64 allowed)")
    return key


class Store:
    """`<dir>/<project>.json`: names in clear, each value sealed with AES-GCM bound to project and name."""

    def __init__(self, directory: str, key_file: str = ""):
        self.dir, self.key_file = directory, key_file

    def _aes(self):
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        except ImportError:
            raise SecretError("store.no_crypto", "the cryptography package is missing: nothing is stored")
        return AESGCM(_key(self.key_file))

    def _path(self, project: str) -> str:
        if not re.match(r"^[a-z0-9][a-z0-9._-]{0,62}$", project or ""):
            raise SecretError("project.invalid", "invalid project")
        return os.path.join(self.dir, f"{project}.json")

    def _load(self, project: str) -> Dict[str, str]:
        try:
            return json.load(open(self._path(project), encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def set(self, project: str, name: str, value: str) -> None:
        valid_name(name); valid_value(value)
        aes = self._aes()
        nonce = os.urandom(12)
        ct = aes.encrypt(nonce, value.encode("utf-8"), f"{project}\0{name}".encode())
        data = self._load(project)
        data[name] = base64.b64encode(nonce + ct).decode()
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        tmp = self._path(project) + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self._path(project))

    def names(self, project: str) -> List[str]:
        return sorted(self._load(project))

    def get(self, project: str, name: str) -> Optional[str]:
        blob = self._load(project).get(name)
        if not blob:
            return None
        raw = base64.b64decode(blob)
        try:
            return self._aes().decrypt(raw[:12], raw[12:], f"{project}\0{name}".encode()).decode("utf-8")
        except Exception:                      # a moved or tampered entry does not decrypt
            return None

    def delete(self, project: str, name: str) -> bool:
        data = self._load(project)
        if name not in data:
            return False
        del data[name]
        with open(self._path(project), "w", encoding="utf-8") as f:
            json.dump(data, f)
        return True


# ── the optional file target ────────────────────────────────────────────────

_ENV_FILE = re.compile(r"^\.env(\.[A-Za-z0-9_-]{1,30})?$")


def env_file_target(worktree: str, filename: str) -> str:
    """The canonical path of a `.env*` file DIRECTLY in the worktree root. Refuses subfolders, `..`, a symlink at the target
    or in the root's path, and anything that does not match `.env` / `.env.<word>`."""
    if not _ENV_FILE.match(str(filename or "")):
        raise SecretError("target.invalid", "only a .env or .env.<name> file in the project root")
    root = os.path.realpath(worktree)
    path = os.path.join(root, filename)
    if os.path.islink(path) or os.path.realpath(path) != path or os.path.dirname(path) != root:
        raise SecretError("target.invalid", "the file must be a plain file in the project root")
    return path


def is_git_ignored(worktree: str, path: str) -> bool:
    # through the runner's hardened git (gitsafe): the worktree's config is writable from the sandbox
    from . import workspace
    try:
        r = workspace.run(["git", "-C", worktree, "check-ignore", "-q", "--no-index", path], cwd=worktree,
                          check=False, timeout=10)
    except (workspace.GitError, OSError, subprocess.SubprocessError):
        return False                       # unreadable / refused layout: treated as not ignored (nothing written)
    return r.returncode == 0


def write_env_var(worktree: str, filename: str, name: str, value: str, add_to_gitignore: bool = False) -> Dict[str, object]:
    """Write `NAME=value` into the file, replacing a previous line, ONLY when the file is ignored by git. With
    `add_to_gitignore` the file name is appended to `.gitignore` first (the person approved that visible change)."""
    valid_name(name); valid_value(value)
    path = env_file_target(worktree, filename)
    changed_ignore = False
    if not is_git_ignored(worktree, path):
        if not add_to_gitignore:
            raise SecretError("target.not_ignored", f"{filename} is not covered by .gitignore: it could be committed, so nothing was written")
        gi = os.path.join(os.path.realpath(worktree), ".gitignore")
        with open(gi, "a", encoding="utf-8") as f:
            f.write(("" if not os.path.exists(gi) or open(gi).read().endswith("\n") else "\n") + filename + "\n")
        changed_ignore = True
        if not is_git_ignored(worktree, path):
            raise SecretError("target.not_ignored", "could not make the file ignored by git: nothing was written")
    lines = []
    if os.path.exists(path):
        lines = [ln for ln in open(path, encoding="utf-8").read().splitlines() if not ln.startswith(f"{name}=")]
    lines.append(f"{name}={value}")
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(path + ".tmp", path)
    return {"saved": name, "file": filename, "gitignore_changed": changed_ignore}


# ── run one approved command with the secrets in its environment ────────────

def run_with_secret(command: str, names: Iterable[str], project: str, store: Store, scrubber: Scrubber, cwd: str,
                    timeout: float = 120.0, base_env: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    """Run `command` (an already APPROVED command line) with ONLY the named secrets added to the environment. stdout and
    stderr come back scrubbed and capped; the secrets are never in the returned dict or the command line."""
    wanted = [valid_name(n) for n in names]
    if not wanted:
        raise SecretError("names.empty", "name at least one secret")
    env = dict(base_env if base_env is not None else {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "TERM")})
    for n in wanted:
        v = store.get(project, n)
        if v is None:
            raise SecretError("secret.missing", f"{n} is not set for this project")
        env[n] = v
        scrubber.add(v)
    try:
        r = subprocess.run(["/bin/sh", "-c", command], cwd=cwd, env=env, capture_output=True, timeout=timeout)
        out, err, code = r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace"), r.returncode
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode("utf-8", "replace"); err = (e.stderr or b"").decode("utf-8", "replace"); code = 124
    finally:
        env.clear()
    return {"exit": code, "stdout": scrubber.scrub(out)[:OUTPUT_CAP], "stderr": scrubber.scrub(err)[:OUTPUT_CAP]}
