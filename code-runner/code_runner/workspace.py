# SPDX-License-Identifier: MPL-2.0
"""Workspaces of a Code session, under the configured projects root.

Three modes (owner requirement):

- `worktree` — an existing git repo in the share: the runner adds a git
  worktree + branch next to it (`<root>/<prefix><slug>-<id>`). The sandbox
  mounts only that worktree rw, plus the repo's `.git` read-only and the
  worktree's own admin dir (`.git/worktrees/<name>`, index/HEAD) rw.
- `new` — the runner (never the sandbox) creates `<root>/<slug>` (validated,
  must not exist), `git init`, an initial empty commit. The sandbox mounts only
  that folder.
- `direct` — an existing NON-git folder, edited in place. Allowed only after a
  phone approval at session start (brain-assist). Before the sandbox starts the
  runner snapshots the folder into a SHADOW git dir kept in the runner's state
  (outside the folder, invisible to the sandbox), so every change is
  reviewable and revertable.

Ownership: files the runner creates are chowned to CODE_FILE_UID/GID (on
Unraid 99:100, nobody:users) so they stay usable from SMB; git operations on an
existing repo run as the owner of its `.git` (whatever scheme it already has).
Read-only git commands run with GIT_OPTIONAL_LOCKS=0 so they never rewrite the
index behind the sandbox's back.
"""
from __future__ import annotations

import functools
import hashlib
import os
import re
import shutil
import stat
import subprocess
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import freeze, gitsafe, paths
from .config import Settings, settings
from .paths import PathError

MODES = ("worktree", "new", "direct", "clone")   # clone = clone into the root, then a worktree (§28.2)
CLONE_NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
BRANCH_PREFIX = "eri/code/"


class GitError(RuntimeError):
    pass


@dataclass
class Workspace:
    mode: str
    path: str                         # runner path mounted rw at /work
    sid: str
    repo: Optional[str] = None        # worktree mode: the main repo
    branch: Optional[str] = None
    base: Optional[str] = None        # commit the diff is computed against
    admin_dir: Optional[str] = None   # worktree mode: <repo>/.git/worktrees/<name>
    shadow: Optional[str] = None      # direct mode: shadow git dir (runner state)
    created: bool = False             # the runner created `path` (new / worktree)
    extra: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: Dict[str, Any]) -> "Workspace":
        return Workspace(**{k: d.get(k) for k in Workspace.__dataclass_fields__ if k in d})


# ── running git as the right user ───────────────────────────────────────────

def _owner(path: str) -> Tuple[int, int]:
    st = os.stat(path)
    return st.st_uid, st.st_gid


def _env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp",
           "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
           # repos owned by another uid: git refuses them without this
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*"}
    env.update(extra or {})
    return gitsafe.harden(env)


def run(argv: List[str], cwd: Optional[str] = None, uid: Optional[int] = None,
        gid: Optional[int] = None, env: Optional[Dict[str, str]] = None, timeout: float = 120.0,
        check: bool = True, input_text: Optional[str] = None) -> subprocess.CompletedProcess:
    """Run a command, as `uid:gid` when the runner is root and they differ."""
    kw: Dict[str, Any] = {}
    if os.geteuid() == 0 and uid is not None and gid is not None and (uid, gid) != (0, 0):
        kw.update(user=uid, group=gid, extra_groups=[], umask=0o002)
    full = _env(env)
    if argv and argv[0] == "git":
        try:
            full = gitsafe.for_call(full, argv, cwd)   # disarm the repo's own drivers (#380)
        except gitsafe.UnsafeGitLayout as e:
            raise GitError(f"git refused: {e}") from None
    # never strict UTF-8: a patch or a log of binary files is not text (the
    # 2026-10-30 push died on a UnicodeDecodeError ~12.8 MB into one, SPEC §136)
    r = subprocess.run(argv, cwd=cwd, env=full, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, input=input_text, **kw)
    if check and r.returncode != 0:
        raise GitError(f"{' '.join(argv[:4])}…: {(r.stderr or r.stdout).strip()[-300:]}")
    return r


def locate(ws: "Workspace") -> Tuple[List[str], Dict[str, str]]:
    """How the runner addresses `ws` in a git command: (argv after `git`, extra
    env). A worktree is named from the runner's own records (admin dir, repo,
    folder) after checking that what the sandbox may rewrite (`.git` file,
    `commondir`) still points where it should; anything else by `-C <path>`
    (direct mode: the runner-private shadow git dir)."""
    if ws.shadow:
        return [f"--git-dir={ws.shadow}", f"--work-tree={ws.path}"], {}
    if ws.mode == "worktree":
        if not (ws.admin_dir and ws.repo and gitsafe.worktree_admin_ok(ws.admin_dir, ws.repo, ws.path)):
            raise GitError("git refused: the worktree's git admin dir or .git file no longer points at its "
                           "repository")
        return gitsafe.worktree_location(ws.admin_dir, ws.repo, ws.path)
    if ws.mode == "new":
        try:
            return gitsafe.new_location(ws.path)
        except gitsafe.UnsafeGitLayout as e:
            raise GitError(f"git refused: {e}") from None
    return ["-C", ws.path], {}


def git(ws_or_path: Any, *args: str, as_owner_of: Optional[str] = None, readonly: bool = False,
        check: bool = True, env: Optional[Dict[str, str]] = None,
        timeout: float = 120.0, input_text: Optional[str] = None) -> subprocess.CompletedProcess:
    """git in a workspace (direct mode = shadow git dir + work tree)."""
    e = dict(env or {})
    if readonly:
        e["GIT_OPTIONAL_LOCKS"] = "0"
    if isinstance(ws_or_path, Workspace) and ws_or_path.shadow:
        argv = ["git", f"--git-dir={ws_or_path.shadow}", f"--work-tree={ws_or_path.path}"]
        cwd = ws_or_path.path
        uid = gid = None                      # shadow is runner-private
    elif isinstance(ws_or_path, Workspace) and ws_or_path.mode in ("worktree", "new"):
        loc, extra = locate(ws_or_path)
        argv = ["git", *loc]
        e.update(extra)
        cwd = ws_or_path.path
        uid, gid = _owner(as_owner_of) if as_owner_of else (None, None)
    else:
        cwd = ws_or_path.path if isinstance(ws_or_path, Workspace) else ws_or_path
        argv = ["git", "-C", cwd]
        uid, gid = _owner(as_owner_of) if as_owner_of else (None, None)
    return run(argv + list(args), cwd=cwd, uid=uid, gid=gid, env=e, timeout=timeout, check=check,
               input_text=input_text)


def chown_tree(path: str, s: Optional[Settings] = None) -> None:
    """Hand a tree the runner created to the share's uid/gid (no-op unless root)."""
    s = s or settings()
    if os.geteuid() != 0:
        return
    for dirpath, dirnames, filenames in os.walk(path):
        for n in [dirpath] + [os.path.join(dirpath, x) for x in dirnames + filenames]:
            try:
                os.lchown(n, s.file_uid, s.file_gid)
            except OSError:
                pass


def slugify(text: str, n: int = 32) -> str:
    t = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return (t[:n].strip("-") or "task")


# ── creation ────────────────────────────────────────────────────────────────

def _git_identity(s: Settings, author: Optional[Tuple[str, str]] = None) -> Dict[str, str]:
    """The identity of a commit the runner makes. `author` (name, email): the
    person the session works for (SPEC §124.4: their forge connection's
    identity, or CODE_COMMIT_AUTHOR); else CODE_GIT_NAME / CODE_GIT_EMAIL."""
    name, email = author if author and author[0] and author[1] else (s.git_name, s.git_email)
    return {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
            "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email}


def create_worktree(sid: str, repo_rel: str, task: str, base: Optional[str] = None,
                    s: Optional[Settings] = None) -> Workspace:
    s = s or settings()
    repo = paths.resolve(repo_rel, s)
    if paths.git_kind(repo) != "repo":
        raise PathError("workspace.not_git", "worktree mode needs a git repository (with a .git folder)")
    gitdir = os.path.join(repo, ".git")
    slug = slugify(task, 24)
    name = f"{s.worktree_prefix}{os.path.basename(repo)}-{sid[:8]}"
    wt = os.path.join(paths._real_root(s), name)
    if os.path.lexists(wt):
        raise PathError("workspace.exists", "worktree folder already exists")
    branch = f"{BRANCH_PREFIX}{slug}-{sid[:8]}"
    ref = (base or "HEAD").strip()
    if not re.match(r"^[A-Za-z0-9._/@^~-]{1,100}$", ref) or ref.startswith("-"):
        raise PathError("workspace.base", "invalid base ref")
    head = git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}", as_owner_of=gitdir, readonly=True,
               check=False)
    if head.returncode != 0:
        raise PathError("workspace.base", f"base ref not found: {ref}")
    sha = head.stdout.strip()
    git(repo, "worktree", "add", "-b", branch, wt, sha, as_owner_of=gitdir)
    admin = git(wt, "rev-parse", "--absolute-git-dir", as_owner_of=gitdir, readonly=True).stdout.strip()
    chown_tree(wt, s)
    chown_tree(admin, s)
    return Workspace(mode="worktree", path=wt, sid=sid, repo=repo, branch=branch, base=sha,
                     admin_dir=admin, created=True)


def create_new(sid: str, slug: str, s: Optional[Settings] = None) -> Workspace:
    s = s or settings()
    slug = paths.validate_slug(slug, s)
    root = paths._real_root(s)
    target = os.path.join(root, slug)
    if os.path.lexists(target):
        raise PathError("workspace.exists", "a folder with this name already exists")
    os.mkdir(target, 0o775)
    if os.geteuid() == 0:
        os.chown(target, s.file_uid, s.file_gid)
    uidgid = (s.file_uid, s.file_gid)
    env = _git_identity(s)
    try:
        run(["git", "-C", target, "init", "-q", "-b", "main"], uid=uidgid[0], gid=uidgid[1])
        run(["git", "-C", target, "commit", "-q", "--allow-empty", "-m", "Initial commit"],
            uid=uidgid[0], gid=uidgid[1], env=env)
        sha = run(["git", "-C", target, "rev-parse", "HEAD"], uid=uidgid[0], gid=uidgid[1]).stdout.strip()
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    chown_tree(target, s)
    return Workspace(mode="new", path=target, sid=sid, branch="main", base=sha, created=True)


def _size_mb(path: str, cap_mb: int) -> float:
    total = 0
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for f in filenames:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
        if total > cap_mb * 1024 * 1024:
            break
    return total / (1024 * 1024)


def create_direct(sid: str, rel: str, s: Optional[Settings] = None) -> Workspace:
    s = s or settings()
    folder = paths.resolve(rel, s)
    if paths.git_kind(folder) != "folder":
        raise PathError("workspace.is_git", "this folder is a git repository: use worktree mode")
    if os.path.basename(folder).startswith(s.worktree_prefix):
        raise PathError("workspace.reserved", "runner worktrees cannot be edited directly")
    if _size_mb(folder, s.direct_max_mb) > s.direct_max_mb:
        raise PathError("workspace.too_big", f"folder larger than {s.direct_max_mb} MB")
    shadow = os.path.join(s.state_dir, "sessions", sid, "shadow.git")
    os.makedirs(os.path.dirname(shadow), exist_ok=True)
    ws = Workspace(mode="direct", path=folder, sid=sid, shadow=shadow)
    run(["git", "init", "-q", "--bare", shadow])
    git(ws, "config", "core.bare", "false")
    git(ws, "add", "-A")
    git(ws, "commit", "-q", "--allow-empty", "-m", "snapshot before ERI Code", env=_git_identity(s))
    ws.base = git(ws, "rev-parse", "HEAD").stdout.strip()
    return ws


# ── inspection ──────────────────────────────────────────────────────────────

def _owner_dir(ws: Workspace) -> Optional[str]:
    if ws.mode == "worktree" and ws.repo:
        return os.path.join(ws.repo, ".git")
    if ws.mode == "new":
        return ws.path
    return None


def _frozen(fn):
    """Run a host-side read of the workspace's git state with the session's
    sandbox paused (freeze.py), so its config cannot change between the
    runner's checks and the git call."""
    @functools.wraps(fn)
    def wrapper(ws, *a, **k):
        with freeze.frozen(getattr(ws, "path", "") or ""):
            return fn(ws, *a, **k)
    return wrapper


def _untracked(ws: Workspace) -> List[str]:
    r = git(ws, "ls-files", "--others", "--exclude-standard", "-z", as_owner_of=_owner_dir(ws),
            readonly=True, check=False)
    return [x for x in r.stdout.split("\0") if x]


@_frozen
def fingerprint(ws: Workspace) -> str:
    """State of the workspace for the loop guard: tracked changes vs HEAD,
    status, and size/mtime of untracked files. Read-only."""
    h = hashlib.sha1()
    own = _owner_dir(ws)
    for args in (("status", "--porcelain=v1", "-uall"), ("diff", "--no-ext-diff", "--no-textconv", "HEAD")):
        r = git(ws, *args, as_owner_of=own, readonly=True, check=False, timeout=30)
        h.update(r.stdout.encode("utf-8", "replace"))
    for f in _untracked(ws):
        try:
            st = os.lstat(os.path.join(ws.path, f))
            h.update(f"{f}\0{st.st_size}\0{st.st_mtime_ns}\0".encode())
        except OSError:
            pass
    return h.hexdigest()[:16]


def changed_blob_ids(ws: Workspace, limit: int = 3) -> List[Dict[str, str]]:
    """`[{path, fp}]` for up to `limit` files the session changed: `fp` is the git object id of the file's CURRENT
    content (what `git hash-object` gives, the same id git stores for that content). It is the code fingerprint the
    agent ledger compares: it changes when, and only when, that file's content changes. Read-only; a file that is
    gone or unreadable is simply left out."""
    own = _owner_dir(ws)
    out: List[Dict[str, str]] = []
    for f in diff(ws, 1)["files"]:
        rel = str(f.get("path") or "")
        if not rel or f.get("status") == "deleted" or ".." in rel.split("/"):
            continue
        r = git(ws, "hash-object", "--no-filters", "--", rel, as_owner_of=own, readonly=True, check=False, timeout=30)
        sha = (r.stdout or "").strip()
        if r.returncode == 0 and len(sha) in (40, 64) and all(c in "0123456789abcdef" for c in sha):
            out.append({"path": rel, "fp": sha[:16]})
        if len(out) >= limit:
            break
    return out


@_frozen
def diff(ws: Workspace, max_bytes: int = 2_000_000) -> Dict[str, Any]:
    """Unified diff against the session base + per-file numstat.
    Untracked (new, not ignored) files are included. Read-only."""
    own = _owner_dir(ws)
    base = ws.base or "HEAD"
    parts: List[str] = []
    files: List[Dict[str, Any]] = []
    r = git(ws, "diff", "--no-color", "--no-ext-diff", "--no-textconv", base, as_owner_of=own, readonly=True,
            check=False, timeout=60)
    parts.append(r.stdout)
    kinds = {}
    nst = git(ws, "diff", "--name-status", "--no-renames", base, as_owner_of=own, readonly=True, check=False)
    for line in nst.stdout.splitlines():
        k, _, p = line.partition("\t")
        kinds[p] = {"A": "added", "D": "deleted"}.get(k[:1], "modified")
    ns = git(ws, "diff", "--numstat", "--no-renames", base, as_owner_of=own, readonly=True, check=False)
    for line in ns.stdout.splitlines():
        a, d, p = (line.split("\t", 2) + ["", "", ""])[:3]
        files.append({"path": p, "added": int(a) if a.isdigit() else None,
                      "removed": int(d) if d.isdigit() else None, "status": kinds.get(p, "modified")})
    for f in _untracked(ws):
        r = git(ws, "diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-index", "--", "/dev/null", f, as_owner_of=own,
                readonly=True, check=False)
        parts.append(r.stdout)
        n = r.stdout.count("\n+") - (1 if "\n+++ " in r.stdout else 0)
        files.append({"path": f, "added": max(n, 0), "removed": 0, "status": "added"})
    text = "".join(parts)
    truncated = len(text.encode()) > max_bytes
    if truncated:
        text = text.encode()[:max_bytes].decode("utf-8", "ignore")
    return {"base": base, "files": files, "diff": text, "truncated": truncated}


def numstat_path(ws: Workspace, rel: str) -> Dict[str, Any]:
    for f in diff(ws, max_bytes=1)["files"]:
        if f["path"] == rel:
            return f
    return {"path": rel, "added": 0, "removed": 0, "status": "unchanged"}


# ── end of session ──────────────────────────────────────────────────────────

# ── what the runner's automatic commits never sweep in (SPEC §136) ─────────
# The 2026-10-30 session built an Android fork inside the sandbox: a JDK, an
# SDK, a Gradle home and the APKs lived untracked under /work, and the WIP
# commit of «Apri PR» (`git add -A`) swallowed ~70,000 files and 46 MB.
# Toolchain/cache folders nobody commits: also written to the git dir's
# info/exclude, so `git status` stays readable and no `git add -A` sees them.
EXCLUDED_DIRS = (".toolchain", ".gradle-home", ".gradle", ".gradletmp", ".sqltmp", "node_modules", ".venv",
                 "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cxx", ".kotlin")
# build outputs and binaries: skipped by the automatic commits only (some
# repositories do commit a `dist/` or a prebuilt `.so`: an explicit path of
# git_publish still commits them)
BUILD_DIRS = ("build", "target", "dist", "out", ".next")
BINARY_SUFFIXES = (".apk", ".aab", ".ap_", ".dex", ".class", ".so", ".o", ".a", ".dylib", ".dll", ".exe",
                   ".pyc", ".pyo", ".keystore", ".jks")


class AutoCommitRefused(GitError):
    """The staged set of an automatic commit is above the configured totals."""


def junk_reason(rel: str) -> str:
    """Why an UNTRACKED path is never swept into an automatic commit, '' if
    it may be: a toolchain/cache/build folder or a binary build output."""
    parts = [x for x in str(rel or "").split("/") if x]
    if not parts:
        return ""
    for d in parts[:-1]:
        if d in EXCLUDED_DIRS or d in BUILD_DIRS:
            return f"under {d}/"
    name = parts[-1].lower()
    for suf in BINARY_SUFFIXES:
        if name.endswith(suf):
            return f"*{suf}"
    return ""


def _skip_why(ws: Workspace, rel: str, s: Settings) -> str:
    why = junk_reason(rel)
    if not why and _size(ws, rel) > s.autocommit_file_mb * 1024 ** 2:
        why = f"larger than {s.autocommit_file_mb:g} MB"
    return why


def _size(ws: Workspace, rel: str) -> int:
    try:
        return os.lstat(os.path.join(ws.path, rel)).st_size
    except OSError:
        return 0


def _add_paths(ws: Workspace, own: Optional[str], rels: Sequence[str]) -> None:
    """`git add` of exact paths (literal pathspecs, through stdin: any count)."""
    if rels:
        git(ws, "add", "--pathspec-from-file=-", "--pathspec-file-nul", as_owner_of=own,
            env={"GIT_LITERAL_PATHSPECS": "1"}, timeout=300, input_text="\0".join(rels) + "\0")


def _unstage_paths(ws: Workspace, own: Optional[str], rels: Sequence[str]) -> None:
    if rels:
        git(ws, "reset", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", as_owner_of=own,
            env={"GIT_LITERAL_PATHSPECS": "1"}, check=False, timeout=300, input_text="\0".join(rels) + "\0")


def skip_summary(skipped: Sequence[Dict[str, Any]]) -> str:
    """«N files skipped: 412 under build/, 3 *.apk, 1 larger than 5 MB (x.bin) …»"""
    if not skipped:
        return ""
    by: Dict[str, List[str]] = {}
    for x in skipped:
        by.setdefault(x["why"], []).append(x["path"])
    parts = [f"{len(v)} {k} ({', '.join(v[:3])}{' …' if len(v) > 3 else ''})"
             for k, v in sorted(by.items(), key=lambda kv: -len(kv[1]))]
    return f"{len(skipped)} untracked file(s) left out: " + "; ".join(parts[:6])


def _check_totals(ws: Workspace, own: Optional[str], s: Settings) -> None:
    """Refuse (and unstage) a staged set above CODE_AUTOCOMMIT_MAX_FILES / _MB."""
    names = _staged(ws, own)
    total = sum(_size(ws, p) for p in _staged(ws, own, "--diff-filter=AM"))
    mb = total / 1024 ** 2
    if len(names) > s.autocommit_max_files or mb > s.autocommit_max_mb:
        git(ws, "reset", "-q", as_owner_of=own, check=False)
        raise AutoCommitRefused(
            f"automatic commit refused: {len(names)} files / {mb:.1f} MB staged (limits "
            f"{s.autocommit_max_files} files / {s.autocommit_max_mb:g} MB). Nothing was committed. Commit the "
            "files that belong to the repository with git_publish(message, paths=[...]); build outputs, "
            "toolchains and downloads stay out of git")


def stage_auto(ws: Workspace, s: Optional[Settings] = None, keep_removed: bool = True,
               check_totals: bool = True) -> List[Dict[str, Any]]:
    """Stage «every change» for an automatic commit, without the junk (SPEC
    §136): tracked changes and removals (`git add -u`), the removals the
    sandbox staged itself (§124.1), and the untracked files that are neither
    toolchains/caches/build outputs/binaries (`junk_reason`) nor larger than
    CODE_AUTOCOMMIT_FILE_MB. Never `.uploads/`. Then the totals
    (CODE_AUTOCOMMIT_MAX_FILES / _MB): above them nothing stays staged and
    AutoCommitRefused is raised. Returns the skipped untracked files
    [{path, why}]."""
    s = s or settings()
    own = _owner_dir(ws)
    removed = [p for p in _staged(ws, own, "--diff-filter=D") if not is_upload_path(p)] if keep_removed else []
    git(ws, "reset", "-q", as_owner_of=own, check=False)
    git(ws, "add", "-u", as_owner_of=own, timeout=300)
    keep: List[str] = []
    skipped: List[Dict[str, Any]] = []
    for rel in _untracked(ws):
        if is_upload_path(rel):
            continue
        why = _skip_why(ws, rel, s)
        if why:
            skipped.append({"path": rel, "why": why})
        else:
            keep.append(rel)
    _add_paths(ws, own, keep)
    if removed:
        git(ws, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--pathspec-from-file=-", "--pathspec-file-nul",
            as_owner_of=own, env={"GIT_LITERAL_PATHSPECS": "1"}, input_text="\0".join(dict.fromkeys(removed)) + "\0")
    git(ws, "reset", "-q", "--", UPLOAD_DIR, as_owner_of=own, check=False)   # never the uploads
    if check_totals:
        _check_totals(ws, own, s)
    return skipped


def drop_junk_staged(ws: Workspace, explicit: Sequence[str], s: Optional[Settings] = None) -> List[Dict[str, Any]]:
    """After `git add -- <paths>`: unstage the NEW files that are junk or too
    big, unless the agent named that exact file (a folder given as a path is
    not an intention to commit its build outputs). [{path, why}]."""
    s = s or settings()
    own = _owner_dir(ws)
    named = {os.path.normpath(p) for p in explicit}
    out: List[Dict[str, Any]] = []
    for rel in _staged(ws, own, "--diff-filter=A"):
        if rel in named:
            continue
        why = _skip_why(ws, rel, s)
        if why:
            out.append({"path": rel, "why": why})
    _unstage_paths(ws, own, [x["path"] for x in out])
    return out


def commit_all(ws: Workspace, message: str, s: Optional[Settings] = None,
               author: Optional[Tuple[str, str]] = None,
               report: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """The runner's automatic commit (the WIP fallback of a push/open_pr,
    Task checkpoints, «Tieni», «Apri PR», a new project's publish): every
    change but `.uploads/` (SPEC §124.2) and the junk of `stage_auto` (SPEC
    §136). The new sha, None if there was nothing to commit — or when the
    staged set is above the totals: then nothing is committed and
    `report["refused"]` says why. `report["skipped"]`: the untracked files
    left out."""
    s = s or settings()
    rep = report if report is not None else {}
    rep.setdefault("skipped", [])
    if ws.mode == "direct":
        return None
    own = _owner_dir(ws)
    try:
        rep["skipped"] = stage_auto(ws, s)
    except AutoCommitRefused as e:
        rep["refused"] = str(e)
        return None
    st = git(ws, "diff", "--cached", "--name-only", as_owner_of=own, readonly=True)
    if not st.stdout.strip():
        return None
    git(ws, "commit", "-q", "--no-verify", "-m", message, as_owner_of=own, env=_git_identity(s, author))
    sha = git(ws, "rev-parse", "HEAD", as_owner_of=own, readonly=True).stdout.strip()
    if ws.admin_dir:
        chown_tree(ws.admin_dir, s)
    return sha


def _staged(ws: Workspace, own: Optional[str], *extra: str) -> List[str]:
    r = git(ws, "diff", "--cached", "--name-only", "-z", *extra, as_owner_of=own, readonly=True, check=False)
    return [x for x in r.stdout.split("\0") if x]


def is_upload_path(rel: str) -> bool:
    """`.uploads` or anything under it (the session's chat attachments)."""
    p = str(rel or "").strip()
    if p.startswith("/work/"):
        p = p[len("/work/"):]
    p = os.path.normpath(p).lstrip("/")
    return p == UPLOAD_DIR or p.startswith(UPLOAD_DIR + "/")


def commit_staged(ws: Workspace, message: str, stage: str = "all", paths: Sequence[str] = (),
                  s: Optional[Settings] = None, remove: Sequence[str] = (),
                  author: Optional[Tuple[str, str]] = None,
                  report: Optional[Dict[str, Any]] = None) -> Tuple[Optional[str], int]:
    """The agent's `git commit` of a worktree session, performed by the runner
    (the sandbox cannot write the main repository's git dir, SPEC §83.3):
    stage `all` (-A), `update` (-u) or `paths`, never `.uploads/`, then
    privacy-guard on the staged diff and the message, then commit on the
    session branch with the session's author (SPEC §124.4). Hooks never run
    (gitsafe).

    The sandbox CAN write the worktree's index (its admin dir is mounted rw),
    so a `git rm --cached <file>` / `git rm <file>` there really stages the
    removal: those staged removals are kept (SPEC §124.1 — the 2026-10-29
    session lost them and committed only its .gitignore). `remove`: paths to
    stop tracking in this commit (`git rm --cached -r`: the files stay on disk).
    `all` stages like the automatic commits (`stage_auto`: no toolchains,
    build outputs, binaries or big untracked files, the totals checked —
    AutoCommitRefused above them); `paths` leaves out the junk found inside a
    named folder, never a file named exactly (SPEC §136). `report["skipped"]`:
    what was left out. Returns (new sha, files committed); (None, 0) when
    nothing was staged."""
    s = s or settings()
    if ws.mode != "worktree" or not ws.branch:
        raise GitError("the runner commits for worktree sessions only")
    if not (ws.admin_dir and ws.repo and gitsafe.worktree_admin_ok(ws.admin_dir, ws.repo, ws.path)):
        raise GitError("commit refused: the worktree's git admin dir no longer points at its repository")
    own = _owner_dir(ws)
    head = git(ws, "symbolic-ref", "-q", "HEAD", as_owner_of=own, readonly=True, check=False).stdout.strip()
    if head != f"refs/heads/{ws.branch}":
        raise GitError(f"commit refused: HEAD is not the session branch {ws.branch} "
                       "(commits go on the session branch only)")
    # what the sandbox itself staged as removed (git rm / git rm --cached / git mv)
    removed = [p for p in _staged(ws, own, "--diff-filter=D") if not is_upload_path(p)]
    removed += [p for p in remove if p and not is_upload_path(p)]
    git(ws, "reset", "-q", as_owner_of=own, check=False)            # only what THIS commit stages
    rep = report if report is not None else {}
    rep["skipped"] = []
    if stage == "update":
        git(ws, "add", "-u", as_owner_of=own)
    elif stage == "paths" and paths:
        git(ws, "add", "--", *paths, as_owner_of=own)
        rep["skipped"] = drop_junk_staged(ws, paths, s)
    elif stage != "none":
        rep["skipped"] = stage_auto(ws, s, keep_removed=False)
    if removed:
        git(ws, "rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", *dict.fromkeys(removed), as_owner_of=own)
    git(ws, "reset", "-q", "--", UPLOAD_DIR, as_owner_of=own, check=False)   # never the uploads
    names = _staged(ws, own)
    if not names:
        return None, 0
    try:
        privacy_check_commit(ws, message)
        git(ws, "commit", "-q", "--no-verify", "-m", message, as_owner_of=own, env=_git_identity(s, author))
    except Exception:
        git(ws, "reset", "-q", as_owner_of=own, check=False)
        raise
    sha = git(ws, "rev-parse", "HEAD", as_owner_of=own, readonly=True).stdout.strip()
    if ws.admin_dir:
        chown_tree(ws.admin_dir, s)
    return sha, len(names)


def committed_files(ws: Workspace, sha: str) -> List[Dict[str, str]]:
    """[{status, path}] of one commit (A/M/D/R…), at most 200. Read-only."""
    r = git(ws, "show", "--no-renames", "--name-status", "--format=", sha, as_owner_of=_owner_dir(ws),
            readonly=True, check=False)
    out = []
    for line in r.stdout.splitlines():
        k, _, p = line.partition("\t")
        if p:
            out.append({"status": k[:1], "path": p})
    return out[:200]


def would_come_back(ws: Workspace, paths: Sequence[str]) -> List[str]:
    """Paths still on disk that a later `git add -A` would add back (not
    ignored): reported after a removal that kept the local copy."""
    own = _owner_dir(ws)
    back = []
    for p in paths:
        if os.path.lexists(os.path.join(ws.path, p)):
            r = git(ws, "check-ignore", "-q", "--", p, as_owner_of=own, readonly=True, check=False)
            if r.returncode != 0:
                back.append(p)
    return back


def remove_worktree(ws: Workspace, delete_branch: bool) -> None:
    if ws.mode != "worktree" or not ws.repo:
        return
    own = os.path.join(ws.repo, ".git")
    git(ws.repo, "worktree", "remove", "--force", ws.path, as_owner_of=own, check=False)
    if os.path.isdir(ws.path) and paths.within_root(ws.path):
        shutil.rmtree(ws.path, ignore_errors=True)
    git(ws.repo, "worktree", "prune", as_owner_of=own, check=False)
    if delete_branch and ws.branch:
        git(ws.repo, "branch", "-D", ws.branch, as_owner_of=own, check=False)


def discard(ws: Workspace) -> None:
    """Throw the session's work away."""
    if ws.mode == "worktree":
        remove_worktree(ws, delete_branch=True)
    elif ws.mode == "new":
        if ws.created and paths.within_root(ws.path):
            shutil.rmtree(ws.path, ignore_errors=True)
    elif ws.mode == "direct" and ws.shadow and ws.base:
        git(ws, "checkout", "-f", ws.base, "--", ".")
        git(ws, "clean", "-fdq")


# ── remotes, push (runner only, after approval) ─────────────────────────────

GH_RX = re.compile(r"^(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)"
                   r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$")


def _git_dir_of(path: str) -> Optional[str]:
    g = os.path.join(path, ".git")
    return g if os.path.exists(g) else None


def remotes(path: str) -> List[Dict[str, str]]:
    """Remotes of the repo at `path` as [{name, url}], credentials stripped,
    `origin` first. Read-only; [] when not a repo."""
    from .forges import parse_remotes
    if not path or not os.path.isdir(path):
        return []
    r = git(path, "config", "--get-regexp", r"^remote\..*\.url$", as_owner_of=_git_dir_of(path),
            readonly=True, check=False, timeout=10)
    return parse_remotes(r.stdout) if r.returncode == 0 else []


def github_repo(ws: Workspace) -> Optional[Tuple[str, str]]:
    if ws.mode != "worktree" or not ws.repo:
        return None
    r = git(ws.repo, "remote", "get-url", "origin", as_owner_of=os.path.join(ws.repo, ".git"),
            readonly=True, check=False)
    m = GH_RX.match(r.stdout.strip())
    return (m.group(1), m.group(2)) if m else None


def _repo_dir(ws: Workspace) -> str:
    return ws.repo if ws.mode == "worktree" and ws.repo else ws.path


def _push_guard(ws: Workspace) -> None:
    """The sandbox can write this workspace's git config (new mode) or the
    worktree's admin dir: nothing there may redirect a push / an
    authenticated fetch or its auth header (#380)."""
    if ws.mode == "direct":
        raise GitError("direct sessions cannot be pushed")
    if ws.mode == "worktree" and not (ws.admin_dir and ws.repo
                                      and gitsafe.worktree_admin_ok(ws.admin_dir, ws.repo, ws.path)):
        raise GitError("push refused: the worktree's git admin dir no longer points at its repository")
    scopes = ("worktree",) if ws.mode == "worktree" else ("local", "worktree")
    loc, extra = locate(ws)
    bad = gitsafe.push_config_problems(ws.path, _env(extra), scopes, location=loc)
    if bad:
        raise GitError("push refused: the workspace git config sets " + ", ".join(sorted(set(bad))[:5]))


def push(ws: Workspace, forge: Any, *refspecs: str) -> None:
    """`git push <forge repo url> <refspec>` with the forge token as an
    ephemeral auth header (GIT_CONFIG_* env of this one process: never argv,
    never a remote URL, never `.git/config`). Errors are redacted."""
    from .forges import git_auth_env
    _push_guard(ws)
    uploads_guard(ws)
    privacy_check(ws)
    try:
        git(ws, "push", "--no-verify", *[r for r in refspecs if r.startswith("--")], forge.repo_git_url(),
            *[r for r in refspecs if not r.startswith("--")],
            as_owner_of=os.path.join(_repo_dir(ws), ".git"), env=git_auth_env(forge), timeout=180)
    except GitError as e:
        raise GitError(forge.redact(str(e))) from None
    except subprocess.TimeoutExpired:
        raise GitError("git push timed out") from None


def push_to(ws: Workspace, forge: Any, branch: str, force: bool = False) -> Dict[str, Any]:
    """Push HEAD to `branch` of the forge repository (SPEC §25.22). A force
    push first saves what the remote branch held: fetched into the local ref
    `refs/eri/backups/<branch>/<time>` and pushed as the tag
    `eri-backup/<branch>/<time>` (best effort for the tag), then pushed with a
    lease on exactly that commit. Returns {branch, force, backup?, backup_sha?}."""
    from .forges import git_auth_env
    if not branch or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$", branch) or ".." in branch:
        raise GitError("invalid branch name")
    out: Dict[str, Any] = {"branch": branch, "force": bool(force)}
    if not force:
        if branch == ws.branch:
            push_branch(ws, forge)
        else:
            push(ws, forge, f"HEAD:refs/heads/{branch}")
        return out
    _push_guard(ws)
    own = os.path.join(_repo_dir(ws), ".git") if ws.mode == "worktree" else _owner_dir(ws)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    ref = f"refs/eri/backups/{branch}/{stamp}"
    sha = ""
    try:
        git(ws, "fetch", "--no-tags", forge.repo_git_url(), f"+refs/heads/{branch}:{ref}",
            as_owner_of=own, env=git_auth_env(forge), timeout=180)
        sha = git(ws, "rev-parse", "--verify", ref, as_owner_of=own, readonly=True).stdout.strip()
    except GitError:
        sha = ""                       # a new remote branch: nothing to save
    if sha:
        out.update(backup=ref, backup_sha=sha)
        try:
            push(ws, forge, f"{ref}:refs/tags/eri-backup/{branch}/{stamp}")
            out["backup_tag"] = f"eri-backup/{branch}/{stamp}"
        except GitError:
            pass                       # the local ref is the backup that matters
        push(ws, forge, f"--force-with-lease=refs/heads/{branch}:{sha}", f"+HEAD:refs/heads/{branch}")
    else:
        push(ws, forge, f"+HEAD:refs/heads/{branch}")
    return out


def snapshot(ws: Workspace, why: str = "", tracked_only: bool = False) -> Dict[str, Any]:
    """The whole working tree (tracked, changed and untracked files, not the
    ignored ones) as a commit on top of HEAD, kept under
    `refs/eri/snapshots/<time>` (SPEC §25.22: before a history rewrite). The
    index and the working tree are not touched (a private temporary index).
    {} when there is nothing to snapshot (no HEAD yet)."""
    own = _owner_dir(ws)
    head = git(ws, "rev-parse", "--verify", "-q", "HEAD", as_owner_of=own, readonly=True, check=False)
    if head.returncode != 0 or not head.stdout.strip():
        return {}
    idx = f"/tmp/eri-snapshot-{os.getpid()}-{time.monotonic_ns()}.idx"
    env = {"GIT_INDEX_FILE": idx, "GIT_AUTHOR_NAME": "ERI Code", "GIT_AUTHOR_EMAIL": "eri-code@localhost",
           "GIT_COMMITTER_NAME": "ERI Code", "GIT_COMMITTER_EMAIL": "eri-code@localhost"}
    try:
        git(ws, "read-tree", "HEAD", as_owner_of=own, env=env)
        git(ws, "add", "-u" if tracked_only else "-A", as_owner_of=own, env=env, timeout=300)
        tree = git(ws, "write-tree", as_owner_of=own, env=env).stdout.strip()
        commit = git(ws, "commit-tree", tree, "-p", head.stdout.strip(), "-m",
                     ("ERI Code snapshot before: " + (why or "a history rewrite"))[:200],
                     as_owner_of=own, env=env).stdout.strip()
        ref = f"refs/eri/snapshots/{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}-{commit[:7]}"
        git(ws, "update-ref", ref, commit, as_owner_of=own)
    finally:
        try:
            os.unlink(idx)
        except OSError:
            pass
    return {"ref": ref, "sha": commit}


def _read_blob(ws: Workspace, spec: str) -> Optional[str]:
    own = os.path.join(_repo_dir(ws), ".git")
    loc, extra = locate(ws)
    r = run(["git", *loc, "show", spec], cwd=ws.path, uid=_owner(own)[0], gid=_owner(own)[1],
            env={"GIT_OPTIONAL_LOCKS": "0", **extra}, check=False, timeout=30)
    return r.stdout if r.returncode == 0 else None


def privacy_config(ws: Workspace) -> Any:
    """The scanned repository's .privacy-guard.json as committed at the
    session's base (the sandbox cannot widen it)."""
    from . import privacy
    return privacy.config_at(lambda spec: _read_blob(ws, spec), ws.base)


def privacy_check(ws: Workspace) -> None:
    """privacy-guard on every commit the push would send (contents, file names,
    messages): GitError when it finds personal data. Runs git through `run`,
    hardened like every other runner git call (#380)."""
    from . import privacy
    own = os.path.join(_repo_dir(ws), ".git")
    uid, gid = _owner(own)
    try:
        loc, extra = locate(ws)
        r = run(["git", *loc, *privacy.push_log_args()], cwd=ws.path, uid=uid, gid=gid,
                env={"GIT_OPTIONAL_LOCKS": "0", **extra}, timeout=180)
        privacy.check_patch(r.stdout, privacy_config(ws))
    except privacy.PrivacyBlocked as e:
        raise GitError(str(e)) from None
    except subprocess.TimeoutExpired:
        raise GitError("push refused: privacy-guard could not read the commits in time") from None


PREVIEW_STAT_LINES = 25


def push_preview(ws: Workspace) -> str:
    """What the push card shows besides the command: a diffstat of the commits the push would send, the privacy-guard verdict and the
    secret-scanner (gitleaks) verdict when it is installed. Read-only, never raises (a failure is said in the text, the card still
    asks). Values are never shown: only counts, file names and rule names."""
    from . import privacy
    own = os.path.join(_repo_dir(ws), ".git")
    uid, gid = _owner(own)
    lines: List[str] = []
    try:
        loc, extra = locate(ws)
        env = {"GIT_OPTIONAL_LOCKS": "0", **extra}
        r = run(["git", *loc, "log", "--stat=100", "--format=", "--no-color", "HEAD", "--not", "--remotes", "--"],
                cwd=ws.path, uid=uid, gid=gid, env=env, timeout=60)
        stat = [x for x in r.stdout.splitlines() if x.strip()]
        shown = stat[:PREVIEW_STAT_LINES]
        lines.append("Changes this push would send / Modifiche che il push invierebbe:" if shown else "No new commits to send / Nessun commit nuovo da inviare.")
        lines += shown
        if len(stat) > len(shown):
            lines.append(f"... (+{len(stat) - len(shown)} more lines)")
        try:
            p = run(["git", *loc, *privacy.push_log_args()], cwd=ws.path, uid=uid, gid=gid, env=env, timeout=120)
            privacy.check_patch(p.stdout, privacy_config(ws))
            lines.append("privacy-guard: clean")
        except privacy.PrivacyBlocked as e:
            lines.append("privacy-guard: BLOCKED. " + str(e)[:600])
        lines.append(_gitleaks_verdict(ws, loc, uid, gid, env))
    except Exception as e:  # noqa: BLE001 - a preview never stops the question
        lines.append(f"(preview unavailable: {type(e).__name__})")
    return "\n".join(lines)


def _gitleaks_verdict(ws: Workspace, loc: List[str], uid: Any, gid: Any, env: Dict[str, str]) -> str:
    import shutil
    exe = shutil.which("gitleaks")
    if not exe:
        return "gitleaks: not installed here / non installato (privacy-guard still scans the push)"
    try:
        # gitleaks starts its own `git`: hand it the same pinned location and disarmed drivers as the runner's calls
        loc, extra = locate(ws)
        genv = gitsafe.for_call(_env({**env, **extra}), ["git", *loc], ws.path)
        for a in loc:
            if a.startswith("--git-dir="):
                genv["GIT_DIR"] = a[len("--git-dir="):]
            elif a.startswith("--work-tree="):
                genv["GIT_WORK_TREE"] = a[len("--work-tree="):]
        r = run([exe, "git", "--no-banner", "--redact", "--exit-code", "7", "--log-opts", "HEAD --not --remotes", ws.path],
                cwd=ws.path, uid=uid, gid=gid, env=genv, timeout=120, check=False)
    except Exception as e:  # noqa: BLE001
        return f"gitleaks: could not run ({type(e).__name__})"
    if r.returncode == 0:
        return "gitleaks: clean"
    if r.returncode == 7:
        return "gitleaks: LEAKS FOUND (values not shown)"
    return f"gitleaks: failed (exit {r.returncode})"


def privacy_check_text(ws: Workspace, title: str, body: str) -> None:
    """privacy-guard on a draft PR's title and body (GitError if blocked)."""
    from . import privacy
    cfg = privacy_config(ws)
    try:
        privacy.check_text("(pull request title)", title or "", cfg)
        privacy.check_text("(pull request body)", body or "", cfg)
    except privacy.PrivacyBlocked as e:
        raise GitError(str(e)) from None


def privacy_check_commit(ws: Workspace, message: str) -> None:
    """privacy-guard on a commit the runner is about to make: the staged diff
    (contents, file names) and the message (GitError if blocked)."""
    from . import privacy
    cfg = privacy_config(ws)
    try:
        r = git(ws, "diff", "--cached", *privacy.engine().DIFF_OPTS, as_owner_of=_owner_dir(ws),
                readonly=True, timeout=180)
        privacy.check_patch(r.stdout, cfg, what="commit")
        privacy.check_text("(commit message)", message or "", cfg, what="commit")
    except privacy.PrivacyBlocked as e:
        raise GitError(str(e)) from None
    except subprocess.TimeoutExpired:
        raise GitError("commit refused: privacy-guard could not read the staged changes in time") from None


def push_branch(ws: Workspace, forge: Any) -> None:
    """Push the session branch (worktree mode)."""
    if not ws.branch:
        raise GitError("no session branch")
    push(ws, forge, f"HEAD:refs/heads/{ws.branch}")


def set_origin(ws: Workspace, url: str) -> None:
    """Point `origin` of a `new` project at its (credential-free) remote."""
    from .forges import clean_url
    url = clean_url(url)
    own = _owner_dir(ws)
    has = git(ws, "remote", "get-url", "origin", as_owner_of=own, readonly=True, check=False)
    if has.returncode == 0:
        git(ws, "remote", "set-url", "origin", url, as_owner_of=own)
    else:
        git(ws, "remote", "add", "origin", url, as_owner_of=own)


# ── clone / fetch (SPEC §28.2: sessions on repos without a local copy) ──────

def validate_clone_name(name: str, s: Optional[Settings] = None) -> str:
    """The folder a repository is cloned into: the repo name (case kept),
    no hidden names, no `.git` suffix, never the runner's worktree prefix."""
    s = s or settings()
    name = (name or "").strip()
    if not CLONE_NAME_RX.match(name) or ".." in name or name.endswith((".git", ".")):
        raise PathError("clone.name", "invalid folder name for the clone")
    if name.startswith(s.worktree_prefix):
        raise PathError("slug.reserved", "this name is reserved")
    return name


def clone_repo(name: str, forge: Any, s: Optional[Settings] = None) -> str:
    """`git clone <forge>/<owner>/<repo>.git <root>/<name>` as the share's
    uid:gid. The forge token (if any) travels only in the GIT_CONFIG_* env of
    that one git process (same pattern as push); `origin` is then set to the
    credential-free public URL. A failed clone leaves nothing behind."""
    from .forges import clean_url, git_auth_env
    s = s or settings()
    name = validate_clone_name(name, s)
    root = paths._real_root(s)
    target = os.path.join(root, name)
    if os.path.lexists(target):
        raise PathError("workspace.exists", "a folder with this name already exists in the projects root")
    os.mkdir(target, 0o775)
    if os.geteuid() == 0:
        os.chown(target, s.file_uid, s.file_gid)
    env = git_auth_env(forge) if forge.token else {}
    uid, gid = s.file_uid, s.file_gid
    try:
        run(["git", "clone", "--quiet", "--no-hardlinks", forge.repo_git_url(), target],
            uid=uid, gid=gid, env=env, timeout=s.clone_timeout_s)
        run(["git", "-C", target, "remote", "set-url", "origin", clean_url(forge.repo_public_url())],
            uid=uid, gid=gid)
    except GitError as e:
        shutil.rmtree(target, ignore_errors=True)
        raise GitError(forge.redact(str(e))) from None
    except subprocess.TimeoutExpired:
        shutil.rmtree(target, ignore_errors=True)
        raise GitError("git clone timed out") from None
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    chown_tree(target, s)
    return target


def _norm_url(url: str) -> str:
    u = (url or "").strip().rstrip("/")
    return (u[:-4] if u.endswith(".git") else u).lower()


def prepare_clone(name: str, forge: Any, upstream_url: str = "", s: Optional[Settings] = None) -> Dict[str, Any]:
    """«Nuovo progetto» (SPEC §112): the folder `<root>/<name>` holding the
    forge repo. Idempotent: an existing folder whose `origin` IS that repo is
    reused (a re-run after a partial failure), any other one is refused. For a
    fork, `upstream` points at the original (added or updated)."""
    from .forges import clean_url
    s = s or settings()
    name = validate_clone_name(name, s)
    target = os.path.join(paths._real_root(s), name)
    created = False
    if os.path.lexists(target):
        origin = next((r["url"] for r in remotes(target) if r.get("name") == "origin"), "")
        if not origin or _norm_url(origin) != _norm_url(clean_url(forge.repo_public_url())):
            raise PathError("workspace.exists", "a folder with this name already exists in the projects root")
    else:
        clone_repo(name, forge, s)
        created = True
    if upstream_url:
        url = clean_url(upstream_url)
        has = run(["git", "-C", target, "remote", "get-url", "upstream"], uid=s.file_uid, gid=s.file_gid,
                  check=False)
        verb = "set-url" if has.returncode == 0 else "add"
        run(["git", "-C", target, "remote", verb, "upstream", url], uid=s.file_uid, gid=s.file_gid)
    return {"path": name, "created": created, "reused": not created}


def prepare_init(name: str, git_init: bool = True, s: Optional[Settings] = None) -> Dict[str, Any]:
    """A plain folder `<root>/<name>` for a local project, optionally a git
    repo with an empty first commit on `main`. Refused when the name is taken."""
    s = s or settings()
    name = validate_clone_name(name, s)
    target = os.path.join(paths._real_root(s), name)
    if os.path.lexists(target):
        raise PathError("workspace.exists", "a folder with this name already exists in the projects root")
    os.mkdir(target, 0o775)
    if os.geteuid() == 0:
        os.chown(target, s.file_uid, s.file_gid)
    if git_init:
        try:
            run(["git", "-C", target, "init", "-q", "-b", "main"], uid=s.file_uid, gid=s.file_gid)
            run(["git", "-C", target, "commit", "-q", "--allow-empty", "-m", "Initial commit"],
                uid=s.file_uid, gid=s.file_gid, env=_git_identity(s))
        except Exception:
            shutil.rmtree(target, ignore_errors=True)
            raise
    chown_tree(target, s)
    return {"path": name, "created": True, "reused": False, "git": bool(git_init)}


def fetch_remote(repo: str, forge: Any = None, s: Optional[Settings] = None) -> Dict[str, Any]:
    """Refresh `refs/remotes/origin/*` of a local repo before a worktree is
    cut from it. With a forge (a connection matching origin) the fetch goes to
    the forge's git URL with its token in the env of that one process; without
    one, a plain `git fetch origin` (public https; ssh fails fast: BatchMode).
    Best effort: {ok, error?}, never raises."""
    from .forges import git_auth_env, redact
    s = s or settings()
    gitdir = os.path.join(repo, ".git")
    try:
        bad = gitsafe.push_config_problems(repo, _env(), ("worktree",))
    except (OSError, subprocess.SubprocessError):
        bad = ["unreadable"]
    if bad:
        return {"ok": False, "error": "fetch refused: the repository config sets " + ", ".join(sorted(set(bad))[:5])}
    if forge is not None:
        argv = ["fetch", "--prune", "--no-tags", forge.repo_git_url(), "+refs/heads/*:refs/remotes/origin/*"]
        env = git_auth_env(forge) if forge.token else {}
        secret = forge.token
    else:
        has = git(repo, "remote", "get-url", "origin", as_owner_of=gitdir, readonly=True, check=False)
        if has.returncode != 0:
            return {"ok": False, "error": "no origin remote"}
        argv = ["fetch", "--prune", "--no-tags", "origin"]
        env = {"GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o ConnectTimeout=10"}
        secret = ""
    try:
        git(repo, *argv, as_owner_of=gitdir, env=env, timeout=min(s.clone_timeout_s, 300))
    except GitError as e:
        return {"ok": False, "error": redact(str(e), secret)[:300]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "git fetch timed out"}
    return {"ok": True}


def remote_branch(repo: str, branch: str) -> Optional[str]:
    """`origin/<branch>` when that remote-tracking ref exists (after a fetch)."""
    if not branch or not re.match(r"^[A-Za-z0-9._/-]{1,100}$", branch):
        return None
    r = git(repo, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{branch}^{{commit}}",
            as_owner_of=os.path.join(repo, ".git"), readonly=True, check=False)
    return f"origin/{branch}" if r.returncode == 0 else None


# ── maintenance: stale worktrees, parking, disk space (P3) ──────────────────

@_frozen
def is_dirty(ws: Workspace) -> bool:
    """Uncommitted changes (tracked or untracked, not ignored). Read-only."""
    if not os.path.isdir(ws.path):
        return False
    r = git(ws, "status", "--porcelain=v1", "-uall", as_owner_of=_owner_dir(ws), readonly=True,
            check=False, timeout=30)
    return bool(r.stdout.strip())


def unpushed_count(ws: Workspace) -> int:
    """Commits on the session branch past its base that no remote-tracking ref
    contains: what deleting the branch would lose. Read-only."""
    if ws.mode != "worktree" or not ws.repo or not ws.branch:
        return 0
    own = os.path.join(ws.repo, ".git")
    ok = git(ws.repo, "rev-parse", "--verify", "-q", f"refs/heads/{ws.branch}", as_owner_of=own,
             readonly=True, check=False)
    if ok.returncode != 0:
        return 0
    rng = f"{ws.base}..refs/heads/{ws.branch}" if ws.base else f"refs/heads/{ws.branch}"
    r = git(ws.repo, "rev-list", "--count", rng, "--not", "--remotes", as_owner_of=own,
            readonly=True, check=False)
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 0


def park_worktree(ws: Workspace) -> None:
    """Remove the worktree folder of an idle session, KEEP the branch (all
    committed work stays reachable). Callers make sure it is clean first."""
    if ws.mode != "worktree":
        raise ValueError("only worktree sessions can be parked")
    remove_worktree(ws, delete_branch=False)
    ws.extra["parked"] = True


def restore_worktree(ws: Workspace, s: Optional[Settings] = None) -> None:
    """Bring back a parked worktree from its branch (same path)."""
    s = s or settings()
    if ws.mode != "worktree" or not ws.repo or not ws.branch:
        raise ValueError("not a worktree session")
    if os.path.isdir(ws.path):
        ws.extra.pop("parked", None)
        return
    gitdir = os.path.join(ws.repo, ".git")
    git(ws.repo, "worktree", "prune", as_owner_of=gitdir, check=False)
    git(ws.repo, "worktree", "add", ws.path, ws.branch, as_owner_of=gitdir)
    ws.admin_dir = git(ws.path, "rev-parse", "--absolute-git-dir", as_owner_of=gitdir,
                       readonly=True).stdout.strip()
    chown_tree(ws.path, s)
    chown_tree(ws.admin_dir, s)
    ws.extra.pop("parked", None)


def disk(s: Optional[Settings] = None) -> Dict[str, Any]:
    """Free space on the projects share vs the configured minimum."""
    s = s or settings()
    try:
        u = shutil.disk_usage(s.root)
    except OSError as e:
        return {"path": s.root, "ok": False, "error": type(e).__name__, "min_free_gb": s.min_free_gb}
    free_gb = round(u.free / 1024 ** 3, 1)
    total_gb = round(u.total / 1024 ** 3, 1)
    ok = free_gb >= s.min_free_gb and (u.total == 0 or u.free / u.total * 100 >= s.min_free_pct)
    return {"path": s.root, "free_gb": free_gb, "total_gb": total_gb, "min_free_gb": s.min_free_gb,
            "min_free_pct": s.min_free_pct, "ok": ok}


class DiskLow(RuntimeError):
    """Free space on the projects share below CODE_MIN_FREE_GB / _PCT."""


def ensure_disk(s: Optional[Settings] = None) -> None:
    d = disk(s)
    if not d.get("ok"):
        raise DiskLow(f"free space on the projects share too low ({d.get('free_gb', '?')} GB free, "
                      f"minimum {d.get('min_free_gb')} GB)")


# ── uploaded files (SPEC §25.18) ───────────────────────────────────────────

UPLOAD_DIR = ".uploads"


def uploads_dir(ws: Workspace) -> str:
    """Where the phone's uploaded files live: inside the workspace root."""
    return os.path.join(ws.path, UPLOAD_DIR)


def exclude_uploads(ws: Workspace, s: Optional[Settings] = None) -> bool:
    """Keep `.uploads/` out of the session's git, per workspace (SPEC §25.18,
    §124.2): the exclusion goes in the gitdir's `info/exclude` — invisible to
    the agent, the repository's own .gitignore untouched, it survives across
    turns. Idempotent; called at session start and on every upload. The file
    is the one of the COMMON git dir: a linked worktree's own `info/exclude`
    is not honoured by git. git runs hardened (`safe.directory`): the runner
    is root and the worktree is not (before 2026-10-29 git refused the
    «dubious ownership» and the exclusion was silently never written).
    The toolchain/cache folders of EXCLUDED_DIRS go in the same file (SPEC
    §136): a JDK or a Gradle home built inside the sandbox never shows in
    `git status` nor in a `git add -A`.
    True when the exclusion is in place."""
    wanted = [UPLOAD_DIR + "/"] + [d + "/" for d in EXCLUDED_DIRS]
    try:
        if not os.path.isdir(ws.path):
            return False
        r = git(ws, "rev-parse", "--path-format=absolute", "--git-common-dir", as_owner_of=_owner_dir(ws),
                readonly=True, check=False, timeout=10)
        out = r.stdout.strip()
        if r.returncode != 0 or not out:
            return False
        gitdir = out if os.path.isabs(out) else os.path.join(ws.path, out)
        info = os.path.join(gitdir, "info")
        excl = os.path.join(info, "exclude")
        if os.path.islink(info) or os.path.islink(excl):
            return False                        # never written through a symlink
        # The git dir of a `new` workspace lies inside the sandbox-writable tree: walk it
        # with O_NOFOLLOW from the workspace root. Another git dir (a worktree's
        # repository) is outside it and is opened from its own path.
        inside = os.path.realpath(gitdir).startswith(os.path.realpath(ws.path).rstrip("/") + "/")
        root = ws.path if inside else gitdir
        new_dir = not os.path.isdir(info)
        if new_dir:
            os.makedirs(info, exist_ok=True)
        dfd = paths.open_inside(root, info, os.O_RDONLY, directory=True)
        try:
            have: set = set()
            tail_nl = True
            try:
                rfd = os.open("exclude", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            except FileNotFoundError:
                rfd = -1                        # no info/exclude yet: created below
            if rfd >= 0:
                with open(rfd, encoding="utf-8", errors="replace") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        return False
                    text = f.read()
                have = {x.strip() for x in text.splitlines()}
                tail_nl = not text or text.endswith("\n")
            missing = [x for x in wanted if x not in have]
            if not missing:
                return True
            wfd = os.open("exclude", os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                          0o664, dir_fd=dfd)
            with open(wfd, "a", encoding="utf-8") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    return False
                f.write(("" if tail_nl else "\n") + "".join(x + "\n" for x in missing))
                f.flush()
                if os.geteuid() == 0:
                    uid, gid = _owner(gitdir)
                    try:
                        os.fchown(f.fileno(), uid, gid)
                        if new_dir:
                            os.fchown(dfd, uid, gid)
                    except OSError:
                        pass
        finally:
            os.close(dfd)
        return True
    except (OSError, subprocess.SubprocessError, GitError):
        # a workspace without a git repo (a plain folder) has nothing to exclude
        return False


def uploads_in_history(ws: Workspace, base: str = "") -> List[str]:
    """Files under `.uploads/` that the commits about to be pushed (the
    session's, `base`..HEAD; base = the session base) add or touch. Read-only."""
    base = base or ws.base or ""
    rng = [f"{base}..HEAD"] if base else ["HEAD"]
    # `run`, not `git`: like privacy_check, a read of the commits before the push
    own = _owner_dir(ws)
    uid, gid = _owner(own) if own and os.path.exists(own) else (None, None)
    loc, extra = locate(ws)
    r = run(["git", *loc, "log", "--format=", "--name-only", "--no-renames", *rng, "--", UPLOAD_DIR], cwd=ws.path,
            uid=uid, gid=gid, env={"GIT_OPTIONAL_LOCKS": "0", **extra}, check=False, timeout=60)
    if r is None or r.returncode != 0:
        return []
    return sorted({x for x in r.stdout.splitlines() if x.strip()})


def uploads_guard(ws: Workspace) -> None:
    """A push never sends the session's chat attachments (SPEC §124.2)."""
    if ws.mode == "direct":
        return
    bad = uploads_in_history(ws)
    if bad:
        raise GitError(
            f"push refused: the commits to push contain {len(bad)} file(s) under {UPLOAD_DIR}/ "
            f"({', '.join(bad[:5])}). {UPLOAD_DIR}/ holds the files the user attached in the chat: they never "
            "go to the repository. Removing them in a new commit is not enough (they would stay in the "
            "history): the session branch has to be rebuilt without them, which needs the owner's approval")


# ── verification of what reached the forge (SPEC §124.5) ───────────────────

def remote_tip(ws: Workspace, forge: Any, branch: str) -> Optional[str]:
    """The sha of `branch` on the forge (git ls-remote, the token in the env
    of this one process), None when the branch does not exist."""
    from .forges import git_auth_env
    if not branch or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$", branch) or ".." in branch:
        raise GitError("invalid branch name")
    _push_guard(ws)                       # transport settings of the repo config: before every network verb
    try:
        r = git(ws, "ls-remote", forge.repo_git_url(), f"refs/heads/{branch}",
                as_owner_of=os.path.join(_repo_dir(ws), ".git"), env=git_auth_env(forge), readonly=True,
                timeout=60)
    except GitError as e:
        raise GitError(forge.redact(str(e))) from None
    sha = (r.stdout.split() or [""])[0]
    return sha or None


def fetch_verify_ref(ws: Workspace, forge: Any, branch: str) -> str:
    """Fetch `branch` of the forge into `refs/eri/verify/<branch>` and return
    its sha (what the forge has NOW, not the local view)."""
    from .forges import git_auth_env
    if not branch or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$", branch) or ".." in branch:
        raise GitError("invalid branch name")
    _push_guard(ws)
    own = os.path.join(_repo_dir(ws), ".git") if ws.mode == "worktree" else _owner_dir(ws)
    ref = f"refs/eri/verify/{branch}"
    try:
        git(ws, "fetch", "--no-tags", "--no-write-fetch-head", forge.repo_git_url(),
            f"+refs/heads/{branch}:{ref}", as_owner_of=own, env=git_auth_env(forge), timeout=180)
    except GitError as e:
        raise GitError(forge.redact(str(e))) from None
    except subprocess.TimeoutExpired:
        raise GitError("git fetch timed out") from None
    return git(ws, "rev-parse", "--verify", ref, as_owner_of=own, readonly=True).stdout.strip()


def blob_at(ws: Workspace, rev: str, path: str) -> Optional[str]:
    """The blob id of `path` at `rev`, None when the path is not there."""
    r = git(ws, "rev-parse", "--verify", "-q", f"{rev}:{path}", as_owner_of=_owner_dir(ws), readonly=True,
            check=False)
    return (r.stdout.strip() or None) if r.returncode == 0 else None


def history_count(ws: Workspace, rev: str, path: str) -> int:
    """How many commits reachable from `rev` touched `path` (the file is in
    the history even after it was removed)."""
    r = git(ws, "rev-list", "--count", rev, "--", path, as_owner_of=_owner_dir(ws), readonly=True,
            check=False, timeout=60)
    try:
        return int(r.stdout.strip() or 0)
    except ValueError:
        return 0


def session_changes(ws: Workspace) -> List[Dict[str, str]]:
    """[{status, path}] the session committed (base..HEAD), D = removed."""
    if not ws.base:
        return []
    r = git(ws, "diff", "--no-renames", "--name-status", f"{ws.base}..HEAD", as_owner_of=_owner_dir(ws),
            readonly=True, check=False)
    out = []
    for line in r.stdout.splitlines():
        k, _, p = line.partition("\t")
        if p:
            out.append({"status": k[:1], "path": p})
    return out


def has_ci_config(ws: Workspace) -> bool:
    """The repository configures a CI at the session's HEAD (GitHub Actions,
    Forgejo/Gitea Actions, Woodpecker, Drone, GitLab CI). Read-only."""
    own = _owner_dir(ws)
    r = git(ws, "ls-tree", "-r", "--name-only", "HEAD", "--", ".github/workflows", ".forgejo/workflows",
            ".gitea/workflows", ".woodpecker", ".woodpecker.yml", ".woodpecker.yaml", ".drone.yml",
            ".gitlab-ci.yml", as_owner_of=own, readonly=True, check=False)
    return bool(r.stdout.strip()) if r.returncode == 0 else True     # unreadable: assume there is one


_CI_PATH_PREFIXES = (".github/", ".forgejo/", ".gitea/", ".woodpecker/", ".circleci/", ".buildkite/",
                     ".gitlab/", ".drone/")
_CI_PATH_FILES = (".woodpecker.yml", ".woodpecker.yaml", ".drone.yml", ".gitlab-ci.yml", ".travis.yml",
                  "azure-pipelines.yml", "bitbucket-pipelines.yml", "jenkinsfile")


def is_ci_path(rel: str) -> bool:
    """A path that configures CI / automation on the forge (a push of it can
    start a job with the repository's secrets)."""
    r = (rel or "")
    while r.startswith("./"):
        r = r[2:]
    r = r.lstrip("/")
    low = r.lower()
    return low.startswith(_CI_PATH_PREFIXES) or low in _CI_PATH_FILES or low.rsplit("/", 1)[-1] == "jenkinsfile"


def ci_files_in_push(ws: Workspace) -> List[str]:
    """CI/workflow/config files that the commits about to be pushed (the
    session base..HEAD) add, change or delete. An unreadable history counts as
    "touches CI" (the caller then asks). Read-only."""
    base = ws.base or ""
    rng = [f"{base}..HEAD"] if base else ["HEAD"]
    try:
        r = git(ws, "log", "--format=", "--name-only", "--no-renames", "-z", *rng, as_owner_of=_owner_dir(ws),
                readonly=True, check=False, timeout=60)
    except Exception:  # noqa: BLE001
        return ["(history unreadable)"]
    if r is None or r.returncode != 0:
        return ["(history unreadable)"]
    return sorted({x for x in r.stdout.split("\0") if x.strip() and is_ci_path(x.strip())})


# ── reset of the session branch, performed by the runner (SPEC §136) ───────

SHA_RX = re.compile(r"^[0-9a-fA-F]{4,64}$")


def _is_ancestor(ws: Workspace, own: Optional[str], a: str, b: str) -> bool:
    return git(ws, "merge-base", "--is-ancestor", a, b, as_owner_of=own, readonly=True,
               check=False).returncode == 0


def reset_plan(ws: Workspace, forge: Any, to: str = "", clean: bool = False,
               base_branch: str = "main") -> Dict[str, Any]:
    """What a reset of the SESSION branch would do, nothing changed yet (the
    forge's branch is fetched into refs/eri/verify/<branch>). The target is
    the forge's tip of the session branch (default), or `to`, a commit equal
    to or an ancestor of that tip; a branch never pushed can only go back to
    the session base. GitError when refused: not a worktree session, HEAD
    not on the session branch, the session branch is main/master/the base,
    `to` not on the forge's history of the branch.
    {head, target, remote, ahead: [{sha, subject, on_forge}] (dropped
    commits, newest first), fast_forward, dirty: [tracked paths whose
    uncommitted changes are discarded], untracked: [paths `clean` removes],
    destructive}."""
    if ws.mode != "worktree" or not ws.branch or not ws.repo:
        raise GitError("only a worktree session has a session branch to reset")
    br = ws.branch
    if br in ("main", "master", base_branch) or not br.startswith(BRANCH_PREFIX):
        raise GitError(f"refused: {br} is not a session branch (main, master and the base are never reset)")
    if not (ws.admin_dir and gitsafe.worktree_admin_ok(ws.admin_dir, ws.repo, ws.path)):
        raise GitError("reset refused: the worktree's git admin dir no longer points at its repository")
    own = _owner_dir(ws)
    head_ref = git(ws, "symbolic-ref", "-q", "HEAD", as_owner_of=own, readonly=True, check=False).stdout.strip()
    if head_ref != f"refs/heads/{br}":
        raise GitError(f"reset refused: HEAD is not the session branch {br}")
    head = git(ws, "rev-parse", "--verify", "HEAD", as_owner_of=own, readonly=True).stdout.strip()
    remote = remote_tip(ws, forge, br)
    if remote:
        remote = fetch_verify_ref(ws, forge, br)
    to = str(to or "").strip()
    if to and not SHA_RX.match(to):
        raise GitError("`to` must be a commit id (hex)")
    if remote:
        target = remote
        if to:
            r = git(ws, "rev-parse", "--verify", "-q", f"{to}^{{commit}}", as_owner_of=own, readonly=True,
                    check=False)
            target = r.stdout.strip()
            if r.returncode != 0 or not target:
                raise GitError(f"reset refused: {to} is not a commit of this repository")
            if not _is_ancestor(ws, own, target, remote):
                raise GitError(f"reset refused: {to[:12]} is not on the forge's history of {br} (the target must "
                               f"be the forge's tip {remote[:7]} or one of its ancestors)")
    else:
        if not ws.base:
            raise GitError(f"reset refused: {br} is not on the forge and the session has no base commit")
        target = ws.base
        if to and not target.startswith(to.lower()):
            raise GitError(f"reset refused: {br} was never pushed; it can only go back to the session base "
                           f"{target[:7]}")
    log_ = git(ws, "log", "--format=%H%x00%s", f"{target}..{head}", as_owner_of=own, readonly=True,
               check=False, timeout=60).stdout
    ahead = []
    for line in log_.splitlines():
        sha, _, subj = line.partition("\0")
        if sha:
            ahead.append({"sha": sha, "subject": subj[:120],
                          "on_forge": bool(remote) and _is_ancestor(ws, own, sha, remote)})
    ff = head != target and _is_ancestor(ws, own, head, target)
    st = git(ws, "diff", "HEAD", "--name-only", "--no-renames", "-z", as_owner_of=own, readonly=True,
             check=False, timeout=60)
    dirty = [p for p in st.stdout.split("\0") if p and not is_upload_path(p)]
    untracked: List[str] = []
    if clean:
        untracked = [p for p in _untracked(ws) if not is_upload_path(p)]
    destructive = bool(ahead) or bool(dirty) or bool(untracked)
    return {"branch": br, "head": head, "target": target, "remote": remote, "ahead": ahead,
            "fast_forward": ff, "dirty": dirty, "untracked": untracked, "clean": bool(clean),
            "destructive": destructive}


def reset_apply(ws: Workspace, plan: Dict[str, Any], s: Optional[Settings] = None) -> Dict[str, Any]:
    """Run a `reset_plan`: the old HEAD is kept as refs/eri/backups/reset/…
    when commits are dropped, uncommitted changes of tracked files as a
    snapshot (refs/eri/snapshots/…); then the branch, the index and the
    tracked files go to the target (`reset --mixed` + `checkout-index`: files
    tracked only by the dropped commits stay on disk, untracked); with
    `clean`, the untracked files that are not ignored are removed (never
    `.uploads/`, never the excluded toolchains). Refused when HEAD moved
    since the plan. {backup?, snapshot?, removed}."""
    s = s or settings()
    own = _owner_dir(ws)
    head = git(ws, "rev-parse", "--verify", "HEAD", as_owner_of=own, readonly=True).stdout.strip()
    if head != plan["head"]:
        raise GitError("reset refused: the session branch moved since it was checked; check it again")
    out: Dict[str, Any] = {"removed": 0}
    if plan.get("dirty"):
        snap = snapshot(ws, "a reset of the session branch", tracked_only=True)
        if snap:
            out["snapshot"] = snap["ref"]
    if plan.get("ahead"):
        ref = f"refs/eri/backups/reset/{plan['branch']}/{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}"
        git(ws, "update-ref", ref, head, as_owner_of=own)
        out["backup"] = ref
    git(ws, "reset", "-q", "--mixed", plan["target"], as_owner_of=own, timeout=300)
    git(ws, "checkout-index", "-a", "-f", as_owner_of=own, timeout=300)
    if plan.get("clean"):
        r = git(ws, "clean", "-fd", "-e", UPLOAD_DIR + "/", as_owner_of=own, check=False, timeout=300)
        out["removed"] = sum(1 for x in r.stdout.splitlines() if x.startswith("Removing "))
    if ws.admin_dir:
        chown_tree(ws.admin_dir, s)
    return out
