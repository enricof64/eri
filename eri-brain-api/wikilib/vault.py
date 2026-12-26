# SPDX-License-Identifier: MPL-2.0
"""The vault: Markdown files on disk, one folder per wiki (SPEC §806.3).

`FsVault` is the real directory, `MemVault` the same contract in a dict (tests).
Both work on **relative paths** under one root, laid out as

    <space dir>/<wiki slug>/<page>.md

Safety rules, tested in `tests/test_wiki_vault.py`:

* a relative path is validated component by component: no empty part, no `.` or
  `..`, no NUL or backslash, no leading dot except the names ERI itself owns;
* symlinks are never followed, on read or on write: every component is lstat-ed
  and the final open uses `O_NOFOLLOW`;
* a write goes to a temporary file in the same folder and is renamed over the
  target, so a reader (or a crash) never sees half a page;
* a vault has a file-count cap and a page has a size cap.
"""
from __future__ import annotations

import hashlib
import os
import re
import stat
from typing import Dict, Iterable, List, Optional, Tuple

MAX_PAGE_BYTES = 512 * 1024
MAX_FILES = 20000
MAX_ASSET_BYTES = 20 * 1024 * 1024
_COMPONENT = re.compile(r"^[^\x00/\\]{1,120}$")
#: dot-names ERI writes itself; any other dot-name is refused.
_OWNED_DOT = {".wiki.yml", ".trash", ".eri-moved-to-files.json"}

SPACE_RE = re.compile(r"^(personal:[a-z][a-z0-9_-]{1,30}|shared:[a-z][a-z0-9_-]{1,30}|ws_[0-9A-HJKMNP-TV-Z]{26})$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


class VaultError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def space_dir(space: str) -> str:
    if not SPACE_RE.match(space or ""):
        raise VaultError(422, "wiki.bad_space", "space: personal:<user>, shared:<scope> or ws_<id>")
    return space.replace(":", "--")


def wiki_dir(space: str, slug: str) -> str:
    if not SLUG_RE.match(slug or ""):
        raise VaultError(422, "wiki.bad_slug", "wiki slug: a-z, 0-9 and '-', at most 48 characters")
    return f"{space_dir(space)}/{slug}"


def clean_rel(path: str) -> str:
    """Validated relative path (no leading slash). Raises VaultError 422 `wiki.bad_path`."""
    p = str(path or "")
    if not p or p.startswith("/") or len(p) > 400:
        raise VaultError(422, "wiki.bad_path", "path must be relative and at most 400 characters")
    parts = p.split("/")
    for c in parts:
        if c in ("", ".", "..") or not _COMPONENT.match(c):
            raise VaultError(422, "wiki.bad_path", "path has an invalid component")
        if c.startswith(".") and c not in _OWNED_DOT:
            raise VaultError(422, "wiki.bad_path", "path components cannot start with a dot")
    return "/".join(parts)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class MemVault:
    """Dict-backed vault: same contract as FsVault, mtimes from a counter."""

    def __init__(self, max_files: int = MAX_FILES):
        self.files: Dict[str, Tuple[str, int]] = {}
        self.blobs: Dict[str, bytes] = {}
        self.max_files = max_files
        self.tick = 0

    def read(self, rel: str) -> Optional[Tuple[str, int]]:
        return self.files.get(clean_rel(rel))

    def write(self, rel: str, text: str) -> int:
        rel = clean_rel(rel)
        if len(text.encode("utf-8")) > MAX_PAGE_BYTES:
            raise VaultError(413, "wiki.too_large", "a page is at most 512 KiB")
        if rel not in self.files and len(self.files) >= self.max_files:
            raise VaultError(507, "wiki.vault_full", "this vault reached its file limit")
        self.tick += 1
        self.files[rel] = (text, self.tick)
        return self.tick

    def delete(self, rel: str) -> bool:
        self.blobs.pop(clean_rel(rel), None)
        return self.files.pop(clean_rel(rel), None) is not None

    def write_bytes(self, rel: str, data: bytes) -> None:
        rel = clean_rel(rel)
        if len(data) > MAX_ASSET_BYTES:
            raise VaultError(413, "wiki.too_large", "an attachment is at most 20 MiB")
        if rel not in self.blobs and len(self.files) + len(self.blobs) >= self.max_files:
            raise VaultError(507, "wiki.vault_full", "this vault reached its file limit")
        self.blobs[rel] = bytes(data)

    def read_bytes(self, rel: str) -> Optional[bytes]:
        return self.blobs.get(clean_rel(rel))

    def move(self, src: str, dst: str) -> None:
        src, dst = clean_rel(src), clean_rel(dst)
        if src not in self.files:
            raise VaultError(404, "wiki.not_found", "file not found")
        if dst in self.files:
            raise VaultError(409, "wiki.exists", "the target path is taken")
        self.files[dst] = self.files.pop(src)

    def listing(self, prefix: str) -> List[str]:
        pre = clean_rel(prefix).rstrip("/") + "/"
        return sorted(p for p in [*self.files, *self.blobs] if p.startswith(pre))


class FsVault:
    def __init__(self, root: str, max_files: int = MAX_FILES):
        self.root = os.path.realpath(root)
        self.max_files = max_files
        os.makedirs(self.root, exist_ok=True)

    def _abs(self, rel: str, *, create_dirs: bool = False) -> str:
        rel = clean_rel(rel)
        cur = self.root
        parts = rel.split("/")
        for i, c in enumerate(parts):
            cur = os.path.join(cur, c)
            try:
                st = os.lstat(cur)
            except FileNotFoundError:
                if create_dirs and i < len(parts) - 1:
                    os.mkdir(cur, 0o750)
                    continue
                if i < len(parts) - 1:
                    return cur + "/" + "/".join(parts[i + 1:])     # a missing ancestor: nothing to follow
                return cur
            if stat.S_ISLNK(st.st_mode):
                raise VaultError(422, "wiki.bad_path", "symbolic links are never followed")
        return cur

    def read(self, rel: str) -> Optional[Tuple[str, int]]:
        path = self._abs(rel)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            raise VaultError(422, "wiki.bad_path", "the file cannot be opened")
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_PAGE_BYTES * 2:
                raise VaultError(422, "wiki.bad_path", "not a regular file or too large")
            with os.fdopen(fd, "rb", closefd=False) as f:
                data = f.read()
        finally:
            os.close(fd)
        return data.decode("utf-8", "replace"), int(st.st_mtime_ns)

    def write(self, rel: str, text: str) -> int:
        raw = text.encode("utf-8")
        if len(raw) > MAX_PAGE_BYTES:
            raise VaultError(413, "wiki.too_large", "a page is at most 512 KiB")
        path = self._abs(rel, create_dirs=True)
        if not os.path.lexists(path) and self.count() >= self.max_files:
            raise VaultError(507, "wiki.vault_full", "this vault reached its file limit")
        tmp = os.path.join(os.path.dirname(path), f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return int(os.stat(path).st_mtime_ns)

    def delete(self, rel: str) -> bool:
        path = self._abs(rel)
        try:
            os.unlink(path)
            return True
        except FileNotFoundError:
            return False

    def write_bytes(self, rel: str, data: bytes) -> None:
        if len(data) > MAX_ASSET_BYTES:
            raise VaultError(413, "wiki.too_large", "an attachment is at most 20 MiB")
        path = self._abs(rel, create_dirs=True)
        if not os.path.lexists(path) and self.count() >= self.max_files:
            raise VaultError(507, "wiki.vault_full", "this vault reached its file limit")
        tmp = os.path.join(os.path.dirname(path), f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def read_bytes(self, rel: str) -> Optional[bytes]:
        path = self._abs(rel)
        try:
            fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except (FileNotFoundError, NotADirectoryError):
            return None
        except OSError:
            raise VaultError(422, "wiki.bad_path", "the file cannot be opened")
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_ASSET_BYTES:
                raise VaultError(422, "wiki.bad_path", "not a regular file or too large")
            with os.fdopen(fd, "rb", closefd=False) as f:
                return f.read()
        finally:
            os.close(fd)

    def move(self, src: str, dst: str) -> None:
        a, b = self._abs(src), self._abs(dst, create_dirs=True)
        if not os.path.lexists(a):
            raise VaultError(404, "wiki.not_found", "file not found")
        if os.path.lexists(b):
            raise VaultError(409, "wiki.exists", "the target path is taken")
        os.rename(a, b)

    def listing(self, prefix: str) -> List[str]:
        base = self._abs(prefix)
        out: List[str] = []
        pre = clean_rel(prefix).rstrip("/")
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))]
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                if fn.startswith(".tmp-") or os.path.islink(full):
                    continue
                rel = pre + "/" + os.path.relpath(full, base).replace(os.sep, "/")
                out.append(rel)
        return sorted(out)

    def count(self) -> int:
        n = 0
        for _d, _s, fns in os.walk(self.root, followlinks=False):
            n += len(fns)
        return n


def pages_in(listing: Iterable[str], wiki_prefix: str) -> List[str]:
    """Wiki-relative paths of the page files in a listing: *.md outside `_assets`, `_templates`,
    `_views` and any dot folder (the trash, Obsidian's own config)."""
    out = []
    pre = wiki_prefix.rstrip("/") + "/"
    for p in listing:
        if not p.startswith(pre):
            continue
        rel = p[len(pre):]
        parts = rel.split("/")
        if not rel.endswith(".md") or any(c.startswith(".") for c in parts):
            continue
        if parts[0] in ("_assets", "_templates", "_views"):
            continue
        out.append(rel)
    return out
