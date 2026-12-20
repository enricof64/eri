# SPDX-License-Identifier: MPL-2.0
"""Server folders for chat projects (SPEC §21.10): the `local` provider.

Read-only directories of the server mounted into the container (typically a
share of code repositories) that a project can link like a Nextcloud folder.
Optional: without `PROJECT_FOLDER_LOCAL_ROOTS` the provider does not exist.

    PROJECT_FOLDER_LOCAL_ROOTS="projects=/srv/projects"   # name=dir;name2=dir2
    PROJECT_FOLDER_LOCAL_USERS="alice"                     # who may use them

Paths are written `/<root name>/a/b`. The rules, all enforced here:
- only the people in PROJECT_FOLDER_LOCAL_USERS, only in their own projects
  (never in a shared account's project), see or use these folders;
- every path is resolved with realpath and must stay inside its root (a
  symlink pointing outside is invisible and unreadable);
- VCS/dependency/build directories are skipped, binaries and files over the
  size cap are not read;
- secret-looking files (`.env*`, keys, keystores, credentials, `secrets/`)
  are never listed nor returned, and obvious tokens are redacted from text;
- nothing here writes.
"""
from __future__ import annotations

import fnmatch
import mimetypes
import os
import re
import stat as statmod
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .errors import ApiError

PROVIDER = "local"

SKIP_DIRS = {".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox",
             ".mypy_cache", ".pytest_cache", ".ruff_cache", ".gradle", ".idea", ".next",
             ".nuxt", ".cache", "dist", "build", "target", "out", ".terraform", "coverage",
             ".kotlin", ".cxx", ".dart_tool", "Pods", "vendor"}
SECRET_DIRS = {"secrets", ".secrets", ".ssh", ".gnupg", ".aws", ".docker", ".kube"}
SECRET_FILES = (".env", ".env.*", "*.env", "*.pem", "*.key", "id_*", "*.keystore", "*.jks",
                "*.p12", "*.pfx", "credentials*", "*.kdbx", ".netrc", ".pgpass", ".npmrc",
                ".pypirc", "*.tfstate", "*.tfstate.*", "*secret*.json", "*.ppk",
                "service-account*.json", "*token*.txt", ".htpasswd")

# `name=value` assignments and token shapes that are redacted from any text
# returned (defence in depth: secret files are already refused by name).
_TOKEN_RES = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}\b"),
    re.compile(r"\bsbmcp_[A-Za-z0-9_\-]{12,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
]
_ASSIGN_RE = re.compile(
    r"""(?ix)
    (\b[\w.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|apikey|access[_\-]?key|
       private[_\-]?key|client[_\-]?secret|auth)[\w.\-]*["']?\s*[:=]\s*)
    (?:"([^"\s]{8,})"|'([^'\s]{8,})'|([^\s"',;)}\]]{8,}))""")
REDACTED = "[REDACTED]"


def _n(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def cfg() -> Dict[str, float]:
    return {"max_bytes": _n("PROJECT_FOLDER_LOCAL_MAX_BYTES", 1024 * 1024),
            "raw_max": _n("PROJECT_FOLDER_LOCAL_RAW_MAX_BYTES", 10 * 1024 * 1024),
            "grep_files": _n("PROJECT_FOLDER_LOCAL_GREP_FILES", 3000),
            "grep_matches": _n("PROJECT_FOLDER_LOCAL_GREP_MATCHES", 40),
            "grep_timeout_s": _n("PROJECT_FOLDER_LOCAL_GREP_TIMEOUT_S", 5),
            "search_dirs": _n("PROJECT_FOLDER_LOCAL_SEARCH_DIRS", 3000)}


def roots() -> Dict[str, str]:
    """`name -> real directory` from PROJECT_FOLDER_LOCAL_ROOTS (missing or
    non-directory entries are dropped)."""
    out: Dict[str, str] = {}
    for part in re.split(r"[;,]", os.getenv("PROJECT_FOLDER_LOCAL_ROOTS") or ""):
        if "=" not in part:
            continue
        name, path = (x.strip() for x in part.split("=", 1))
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.\-]{0,40}", name or "") or not path:
            continue
        real = os.path.realpath(path)
        if os.path.isdir(real):
            out[name] = real
    return out


def code_root_name() -> Optional[str]:
    """The local root that holds ERI Code's projects folders (`code_path` links
    of ERI Work projects, SPEC §98.8): `PROJECT_FOLDER_CODE_ROOT` (default
    `projects`), when it is one of `roots()`."""
    name = (os.getenv("PROJECT_FOLDER_CODE_ROOT") or "projects").strip()
    return name if name in roots() else None


def code_path_folder(ref: str) -> Optional[str]:
    """A `code_path` link (a top-level folder of the projects root) as a local
    folder path `/<root>/<name>`; None without the code root or for a bad ref."""
    root = code_root_name()
    name = str(ref or "").strip().strip("/")
    if not root or not name or "/" in name or name in (".", "..") or len(name) > 255 \
            or any(ord(c) < 32 or ord(c) == 127 for c in name):
        return None
    return f"/{root}/{name}"


def folder_code_path(path: str) -> Optional[str]:
    """The reverse of `code_path_folder`: `/<code root>/<name>` → `name`, else None
    (a deeper folder, or another root, is not a `code_path`)."""
    root = code_root_name()
    segs = [x for x in str(path or "").split("/") if x]
    if not root or len(segs) != 2 or segs[0] != root:
        return None
    return segs[1]


def users() -> List[str]:
    return [u.strip().lower() for u in (os.getenv("PROJECT_FOLDER_LOCAL_USERS") or "").split(",")
            if u.strip()]


def allowed(owner: Optional[str], viewer: Optional[str]) -> bool:
    """Server folders exist only for an allowed person in their OWN project."""
    o = (owner or "").strip().lower()
    return bool(o) and o == (viewer or "").strip().lower() and o in users() and bool(roots())


class LocalError(Exception):
    """A path that does not exist, is hidden or escapes its root (one message
    for all three: the caller must not learn which)."""


def _secret_name(name: str) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, pat) for pat in SECRET_FILES)


VCS_NAMES = {".git", ".hg", ".svn"}        # a worktree's `.git` is a FILE pointing at the repo


def hidden_segment(seg: str, is_dir: bool) -> bool:
    if seg in VCS_NAMES:
        return True
    if is_dir:
        return seg in SKIP_DIRS or seg.lower() in SECRET_DIRS
    return _secret_name(seg)


def _segments(path: str) -> List[str]:
    return [s for s in path.split("/") if s]


def resolve(path: str) -> Tuple[str, str, str]:
    """(root name, real root, real target) of a logical `/root/a/b` path.
    LocalError if the root is unknown, a segment is hidden, or the real path
    (symlinks resolved) leaves the root."""
    segs = _segments(path)
    rs = roots()
    if not segs or segs[0] not in rs:
        raise LocalError("not found")
    root = rs[segs[0]]
    rest = segs[1:]
    for i, s in enumerate(rest):
        if s in (".", "..") or "\x00" in s:
            raise LocalError("not found")
        if hidden_segment(s, True) or (i == len(rest) - 1 and _secret_name(s)):
            raise LocalError("not found")
    real = os.path.realpath(os.path.join(root, *rest))
    if real != root and not real.startswith(root + os.sep):
        raise LocalError("not found")
    # the RESOLVED path is checked too: a harmless-looking symlink inside the
    # root may point at `.git/…` or `secrets/…`
    rel = os.path.relpath(real, root)
    rsegs = [] if rel == "." else rel.split(os.sep)
    for i, s in enumerate(rsegs):
        if hidden_segment(s, True) or (i == len(rsegs) - 1 and _secret_name(s)):
            raise LocalError("not found")
    if not os.path.exists(real):
        raise LocalError("not found")
    return segs[0], root, real


@dataclass
class LEntry:
    name: str
    path: str
    is_dir: bool
    size: int = 0
    mime: str = ""
    modified: str = ""


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _visible(root: str, full: str, name: str) -> Optional[os.stat_result]:
    """stat of a directory entry if it may be shown: inside the root once
    resolved, not hidden, a regular file or a directory."""
    try:
        real = os.path.realpath(full)
    except OSError:
        return None
    if real != root and not real.startswith(root + os.sep):
        return None
    try:
        st = os.stat(real)
    except OSError:
        return None
    is_dir = statmod.S_ISDIR(st.st_mode)
    if not is_dir and not statmod.S_ISREG(st.st_mode):
        return None
    if hidden_segment(name, is_dir):
        return None
    tail = os.path.basename(real)
    if tail != name and hidden_segment(tail, is_dir):
        return None
    return st


def children(path: str) -> List[LEntry]:
    """Visible entries of a directory, folders first. `/` lists the roots."""
    if (path or "/").strip("/") == "":
        return [LEntry(n, f"/{n}", True) for n in sorted(roots())]
    _name, root, real = resolve(path)
    if not os.path.isdir(real):
        raise LocalError("not found")
    base = "/" + "/".join(_segments(path))
    out: List[LEntry] = []
    try:
        names = os.listdir(real)
    except OSError:
        raise LocalError("not found")
    for n in names:
        st = _visible(root, os.path.join(real, n), n)
        if st is None:
            continue
        d = statmod.S_ISDIR(st.st_mode)
        out.append(LEntry(n, f"{base}/{n}", d, 0 if d else st.st_size,
                          "inode/directory" if d else (mimetypes.guess_type(n)[0] or ""),
                          _iso(st.st_mtime)))
    return sorted(out, key=lambda e: (not e.is_dir, e.name.lower()))


def stat(path: str) -> LEntry:
    _name, root, real = resolve(path)
    st = os.stat(real)
    d = statmod.S_ISDIR(st.st_mode)
    if not d and not statmod.S_ISREG(st.st_mode):
        raise LocalError("not found")
    name = _segments(path)[-1]
    return LEntry(name, "/" + "/".join(_segments(path)), d, 0 if d else st.st_size,
                  "inode/directory" if d else (mimetypes.guess_type(name)[0] or ""),
                  _iso(st.st_mtime))


def browse(path: str) -> List[Dict[str, str]]:
    return [{"name": e.name, "path": e.path} for e in children(path) if e.is_dir]


def _fold(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).lower()


def search_dirs(path: str, q: str, max_results: int = 30, max_depth: int = 4) -> List[Dict[str, str]]:
    """Folders below `path` whose name contains `q` (case/accent-insensitive),
    breadth-first and bounded."""
    want = _fold(q.strip())
    found: List[Dict[str, str]] = []
    level = [p for p in ([path] if path.strip("/") else [e.path for e in children("/")])]
    if not path.strip("/"):
        found = [{"name": p.strip("/"), "path": p} for p in level if want in _fold(p.strip("/"))]
    budget = int(cfg()["search_dirs"])
    for _depth in range(max_depth):
        nxt: List[str] = []
        for p in level:
            if budget <= 0 or len(found) >= max_results:
                return found[:max_results]
            budget -= 1
            try:
                kids = children(p)
            except LocalError:
                continue
            for e in kids:
                if e.is_dir:
                    if want in _fold(e.name) and len(found) < max_results:
                        found.append({"name": e.name, "path": e.path})
                    nxt.append(e.path)
        level = nxt
        if not level:
            break
    return found[:max_results]


_GLOB = re.compile(r"[*?\[]")


def _name_matcher(q: str):
    """How `find_files` compares a name: a glob («*.md», «eri-*-plan*») with fnmatch, otherwise every
    word of the query in the name, in any order («ERI Rust plan» finds «eri-rust-master-plan.md»).
    Case and accents ignored. None for an empty query."""
    q = (q or "").strip()
    if not q:
        return None
    if _GLOB.search(q):
        pat = _fold(q)
        return lambda name: fnmatch.fnmatchcase(_fold(name), pat)
    words = [w for w in re.split(r"[\s_\-./]+", _fold(q)) if w]
    if not words:
        return None
    return lambda name: all(w in _fold(name) for w in words)


def find_files(path: str, q: str, max_results: int = 40, max_depth: int = 8) -> Tuple[List[LEntry], bool]:
    """Files AND folders below `path` (`/` = every root) whose name matches `q` (see `_name_matcher`),
    breadth-first (shallow hits first), with the same visibility rules as `children` (secrets, VCS and
    dependency folders never listed). Bounded by `PROJECT_FOLDER_LOCAL_SEARCH_DIRS` folders visited and
    `PROJECT_FOLDER_LOCAL_GREP_TIMEOUT_S`. Returns (entries, truncated)."""
    match = _name_matcher(q)
    if match is None:
        return [], False
    c = cfg()
    budget = int(c["search_dirs"])
    deadline = time.monotonic() + c["grep_timeout_s"]
    found: List[LEntry] = []
    level = [path or "/"]
    for _depth in range(max_depth):
        nxt: List[str] = []
        for p in level:
            if budget <= 0 or time.monotonic() > deadline:
                return found, True
            budget -= 1
            try:
                kids = children(p)
            except LocalError:
                continue
            for e in kids:
                if match(e.name):
                    found.append(e)
                    if len(found) >= max_results:
                        return found, True
                if e.is_dir:
                    nxt.append(e.path)
        level = nxt
        if not level:
            break
    return found, False


def host_prefixes() -> List[Tuple[str, str]]:
    """`PROJECT_FOLDER_LOCAL_HOST_PATHS="projects=/srv/repos|/volume1/repos"`: the path a root
    has on the HOST, so a path the person copies from a terminal («/srv/repos/_plans/x.md») can
    be read as `/projects/_plans/x.md`. Only a spelling: `resolve` still checks every segment and keeps
    the real path inside the root. [(host prefix, root name)], longest prefix first."""
    rs = roots()
    out: List[Tuple[str, str]] = []
    for part in re.split(r"[;,]", os.getenv("PROJECT_FOLDER_LOCAL_HOST_PATHS") or ""):
        if "=" not in part:
            continue
        name, paths = (x.strip() for x in part.split("=", 1))
        if name not in rs:
            continue
        for hp in paths.split("|"):
            hp = "/" + hp.strip().strip("/")
            if len(hp) > 1:
                out.append((hp, name))
    return sorted(out, key=lambda x: len(x[0]), reverse=True)


def logical_path(raw: str) -> str:
    """A path as the model wrote it → the logical `/<root>/...` path: a host spelling is translated,
    anything else is returned as it is (and `resolve` decides)."""
    p = "/" + "/".join(_segments(str(raw or "")))
    for hp, name in host_prefixes():
        if p == hp or p.startswith(hp + "/"):
            return f"/{name}" + p[len(hp):]
    return p


def redact(text: str) -> str:
    for r in _TOKEN_RES:
        text = r.sub(REDACTED, text)

    def _assign(m: re.Match) -> str:
        val = m.group(2) or m.group(3) or m.group(4) or ""
        # code, not a literal: `token = get_token()`, `password: str`
        if not (m.group(2) or m.group(3)) and (re.search(r"[(.\[]", val) or val.isidentifier()
                                               and not any(c.isdigit() for c in val)):
            return m.group(0)
        q = '"' if m.group(2) else ("'" if m.group(3) else "")
        return f"{m.group(1)}{q}{REDACTED}{q}"
    return _ASSIGN_RE.sub(_assign, text)


def _looks_binary(head: bytes) -> bool:
    if b"\x00" in head:
        return True
    try:
        head.decode("utf-8")
        return False
    except UnicodeDecodeError as e:
        return e.start < len(head) - 4          # a cut multibyte char at the end is fine


def read_bytes(path: str, cap: int) -> Tuple[LEntry, bytes]:
    e = stat(path)
    if e.is_dir:
        raise LocalError("is a directory")
    if e.size > cap:
        raise ApiError(413, "projects.file_too_large", "file too large")
    _name, _root, real = resolve(path)
    with open(real, "rb") as f:
        data = f.read(cap + 1)
    if len(data) > cap:
        raise ApiError(413, "projects.file_too_large", "file too large")
    return e, data


def text_of(path: str) -> Tuple[LEntry, Optional[str]]:
    """(entry, redacted text or None for binaries / unsupported formats).
    Text files up to PROJECT_FOLDER_LOCAL_MAX_BYTES; PDF and DOCX through the
    same extraction as Nextcloud files."""
    c = cfg()
    e = stat(path)
    if e.is_dir:
        raise LocalError("is a directory")
    ext = e.name.rsplit(".", 1)[-1].lower() if "." in e.name else ""
    if ext in ("pdf", "docx"):
        e, raw = read_bytes(path, int(c["raw_max"]))
        from .project_folders import extract
        _mime, text, _cut, _pages = extract(e.name, raw, 2_000_000)
        return e, redact(text) if text else None
    if e.size > c["max_bytes"]:
        return e, None
    e, raw = read_bytes(path, int(c["max_bytes"]))
    if _looks_binary(raw[:8192]):
        return e, None
    return e, redact(raw.decode("utf-8", errors="replace"))


def grep(bases: List[str], query: str) -> Tuple[List[Tuple[str, int, str]], bool]:
    """Literal, case-insensitive search of `query` in the text files below
    `bases` (file names match too). Bounded by files, matches and time.
    Returns ([(path, line, snippet)], truncated)."""
    c = cfg()
    q = query.strip().lower()
    if len(q) < 2:
        return [], False
    deadline = time.monotonic() + c["grep_timeout_s"]
    out: List[Tuple[str, int, str]] = []
    files = 0
    queue = list(bases)
    while queue:
        cur = queue.pop(0)
        try:
            kids = children(cur)
        except LocalError:
            continue
        for e in kids:
            if time.monotonic() > deadline or files >= c["grep_files"] or len(out) >= c["grep_matches"]:
                return out, True
            if e.is_dir:
                queue.append(e.path)
                continue
            files += 1
            if q in e.name.lower():
                out.append((e.path, 0, "(nome del file)"))
            if e.size > c["max_bytes"] or e.size == 0:
                continue
            try:
                _n2, _root, real = resolve(e.path)
                with open(real, "rb") as f:
                    raw = f.read(int(c["max_bytes"]))
            except (LocalError, OSError):
                continue
            if _looks_binary(raw[:8192]):
                continue
            text = raw.decode("utf-8", errors="replace")
            if q not in text.lower():
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if q in line.lower():
                    out.append((e.path, i, redact(line.strip())[:200]))
                    if len(out) >= c["grep_matches"]:
                        return out, True
    return out, False
