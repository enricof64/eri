# SPDX-License-Identifier: MPL-2.0
"""Path confinement, slugs and the project picker.

Every path a client names is RELATIVE to the configured root and is resolved
with `realpath` on the runner side: `..`, absolute paths, symlinks pointing
outside the root and the root itself are refused. The sandbox never gets the
whole share: only the folder of its session (see `workspace.py`).
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
from typing import Any, Dict, List, Optional

from . import freeze, gitsafe
from .config import Settings, settings

SLUG_RX = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
MAX_DEPTH = 3


class PathError(ValueError):
    """A path or slug the runner refuses (maps to HTTP 422/404/409)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def open_inside(root: str, path: str, flags: int = os.O_RDONLY, directory: bool = False) -> int:
    """An fd for `path`, which must lie inside `root`, opened component by
    component with O_NOFOLLOW: the workspace is writable from the sandbox, and
    the runner (often root) must never read or rewrite what a symlink there
    points at. Raises OSError for a link, a path outside, or a non-regular file."""
    rel = os.path.relpath(path, root)
    parts = [p for p in rel.split(os.sep) if p]
    if not parts or parts[0] == "..":
        raise OSError("path outside the workspace")
    dirfd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts[:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dirfd)
            os.close(dirfd)
            dirfd = nxt
        fd = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_DIRECTORY if directory else 0),
                     dir_fd=dirfd)
    finally:
        os.close(dirfd)
    try:
        if not (stat.S_ISDIR if directory else stat.S_ISREG)(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
    except OSError:
        os.close(fd)
        raise
    return fd


def validate_slug(slug: str, s: Optional[Settings] = None) -> str:
    """A name for a NEW project folder: lowercase, digits, `.`, `_`, `-`;
    not `.`/`..`, no `.git` suffix, not the runner's worktree prefix."""
    s = s or settings()
    slug = (slug or "").strip()
    if not SLUG_RX.match(slug) or slug in (".", "..") or ".." in slug:
        raise PathError("slug.invalid", "use 1-63 chars: a-z 0-9 . _ - (starting with a letter or digit)")
    if slug.endswith(".git") or slug.endswith(".") or slug.startswith(s.worktree_prefix):
        raise PathError("slug.reserved", "this name is reserved")
    return slug


def _real_root(s: Settings) -> str:
    return os.path.realpath(s.root)


def within_root(path: str, s: Optional[Settings] = None) -> bool:
    s = s or settings()
    root = _real_root(s)
    real = os.path.realpath(path)
    return real != root and real.startswith(root.rstrip("/") + "/")


def resolve(rel: str, s: Optional[Settings] = None, must_exist: bool = True) -> str:
    """`rel` (relative to the root) -> absolute real path inside the root."""
    s = s or settings()
    rel = (rel or "").strip()
    if not rel or rel.startswith("/") or "\x00" in rel:
        raise PathError("path.invalid", "path must be relative to the projects root")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts) or len(parts) > MAX_DEPTH:
        raise PathError("path.invalid", f"path must stay inside the root (max depth {MAX_DEPTH})")
    if any(p.startswith(".") for p in parts):
        raise PathError("path.invalid", "hidden folders are not workspaces")
    root = _real_root(s)
    real = os.path.realpath(os.path.join(root, *parts))
    if real == root or not real.startswith(root.rstrip("/") + "/"):
        raise PathError("path.outside", "path resolves outside the projects root")
    if must_exist and not os.path.isdir(real):
        raise PathError("path.not_found", "no such folder in the projects root")
    return real


def git_kind(path: str) -> str:
    """`repo` (has a .git dir), `worktree` (.git file), `folder` (no git)."""
    g = os.path.join(path, ".git")
    if os.path.isdir(g):
        return "repo"
    if os.path.isfile(g):
        return "worktree"
    return "folder"


def _git(path: str, *args: str, timeout: float = 3.0) -> Optional[str]:
    try:
        # Project folders are writable from the sandbox: their own git config
        # must not run anything here (#380, see gitsafe).
        argv = ["git", "-c", "safe.directory=*", "-C", path, *args]
        with freeze.frozen(path):
            r = subprocess.run(argv, env=gitsafe.for_call(os.environ, argv), capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def head_branch(path: str) -> Optional[str]:
    """Branch from .git/HEAD without running git (cheap for the listing)."""
    try:
        with open(os.path.join(path, ".git", "HEAD"), encoding="utf-8") as f:
            head = f.read().strip()
    except OSError:
        return None
    return head[len("ref: refs/heads/"):] if head.startswith("ref: refs/heads/") else None


GROUP_MARKER = ".projects-group"
GROUP_DEPTH = 3


def _entries(root: str, rel: str = "", depth: int = 0) -> List[str]:
    """The picker's candidate folders, relative to the root: the top level, and
    the content of any folder holding a `.projects-group` marker (e.g.
    `eri/` with `eri/eri`, `eri/wt/…`), listed in its place, up to
    GROUP_DEPTH levels. A group folder itself is never a project."""
    base = os.path.join(root, rel) if rel else root
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out: List[str] = []
    for n in names:
        if n.startswith("."):
            continue
        r = f"{rel}/{n}" if rel else n
        p = os.path.join(root, r)
        if os.path.isdir(p) and not os.path.islink(p) and depth < GROUP_DEPTH \
                and os.path.isfile(os.path.join(p, GROUP_MARKER)):
            out.extend(_entries(root, r, depth + 1))
        else:
            out.append(r)
    return out


def listing(include_worktrees: bool = False, details: bool = False,
            s: Optional[Settings] = None, group_forks: bool = True) -> List[Dict[str, Any]]:
    """Top-level folders of the root for the picker: git/non-git, branch and
    (with `details`) dirty flag and remotes (credentials stripped). Hidden
    folders and, by default, the runner's
    own worktrees are left out. With `group_forks` (SPEC §86) the local forks
    of a project (its worktrees, other clones of its remote) are left out too
    and counted on the project's row (`forks`)."""
    s = s or settings()
    root = _real_root(s)
    out: List[Dict[str, Any]] = []
    names = _entries(root)
    if not names:
        return out
    hidden: set = set()
    counts: Dict[str, int] = {}
    if group_forks:
        from . import forks
        try:
            hidden, counts = forks.fork_paths(s)
        except Exception:  # noqa: BLE001 - the picker must never fail on the grouping
            hidden, counts = set(), {}
        if include_worktrees:
            hidden = set()
    for name in names:
        if os.path.basename(name).startswith("."):
            continue
        p = os.path.join(root, name)
        if os.path.islink(p) or not os.path.isdir(p):
            continue
        kind = git_kind(p)
        if kind == "worktree" and not include_worktrees:
            continue
        if os.path.basename(name).startswith(s.worktree_prefix) and not include_worktrees:
            continue
        real = os.path.realpath(p)
        if real in hidden:
            continue
        row: Dict[str, Any] = {"path": name, "git": kind != "folder", "kind": kind}
        if kind == "repo":
            row["branch"] = head_branch(p)
            if group_forks:
                row["forks"] = counts.get(real, 0)
        if details and kind != "folder":
            # session modes (SPEC §25.16): does the project already use OpenSpec?
            from .openspec import has_root
            row["openspec"] = has_root(p)
            specs = os.path.join(p, "openspec", "specs")
            row["openspec_specs"] = sum(1 for _d, _s, f in os.walk(specs) if "spec.md" in f) \
                if row["openspec"] and os.path.isdir(specs) else 0
            st = _git(p, "status", "--porcelain", "--untracked-files=normal")
            row["dirty"] = None if st is None else bool(st.strip())
            from .forges import parse_remotes
            row["remotes"] = parse_remotes(_git(p, "config", "--get-regexp", r"^remote\..*\.url$") or "")
            # last commit info for git repos
            log_out = _git(p, "log", "-1", "--format=%h%x00%s%x00%cI")
            if log_out and log_out.strip():
                parts = log_out.strip().split("\x00")
                if len(parts) == 3:
                    row["last_commit"] = {"sha": parts[0], "subject": parts[1][:120], "date": parts[2]}
                else:
                    row["last_commit"] = None
            else:
                row["last_commit"] = None
        out.append(row)
    return out
