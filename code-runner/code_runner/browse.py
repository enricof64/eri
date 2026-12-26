# SPDX-License-Identifier: MPL-2.0
"""Read-only file browser of a project folder or a session workspace (SPEC §147).

brain-assist decides WHO may look (the project's or the session's visibility)
and names WHAT: a folder of the projects root (`paths.resolve`) or a session.
This module decides what of that tree may be shown and served:

* every path is relative to the tree's root; `..`, NUL, absolute paths are
  refused, and the realpath must stay inside the root (a symlink to something
  inside is followed, one pointing outside is invisible);
* `.git` (a directory, or a worktree's `.git` file) is never listed nor
  entered; `.uploads/` (the phone attachments of ERI Code sessions, §25.18) is
  hidden in a project folder, shown only in the session that owns it;
* secrets — the share_file deny list (§137: `.env*`, keys, keystores,
  `gradle.properties`, `local.properties`, `.npmrc`…) — are listed as
  `locked` and never served, on the requested and on the resolved path;
* only regular files and directories are shown (fifos, sockets, devices are
  not), and a file is opened with O_NOFOLLOW and re-checked on the opened
  descriptor, so a component swapped after the check is caught;
* `.gitignore`d entries are flagged `ignored` (the UI dims them: build
  outputs such as APKs are often what the person wants) — asked to a hardened
  git (`gitsafe`), never decided by running the repository's config.

Nothing here writes.
"""
from __future__ import annotations

import os
import stat
import subprocess
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import freeze, gitsafe, shared
from .paths import PathError

MAX_ENTRIES = 2000              # per listing; the rest is cut (`truncated`)
PATH_CHARS = 1000
CHUNK = 64 * 1024
HIDDEN = (".git",)
UPLOADS = ".uploads"

# what a preview may be rendered as by a browser: images inline (never SVG,
# which can carry script), everything textual as plain text
_INLINE_IMAGES = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/x-icon",
                  "image/vnd.microsoft.icon", "image/avif")


_TEXT_APPS = ("application/json", "application/xml", "application/javascript", "application/x-sh",
              "application/toml", "application/yaml", "application/x-yaml", "application/x-ndjson",
              "application/sql", "application/x-httpd-php", "application/x-tex", "application/x-perl",
              "application/x-python", "application/x-ruby", "application/typescript", "application/x-csh")


class NotFound(PathError):
    def __init__(self) -> None:
        # one message for missing, hidden and outside: the caller learns nothing more
        super().__init__("browse.not_found", "no such file or folder")


def _parts(rel: str) -> List[str]:
    p = str(rel or "")
    if "\x00" in p or len(p) > PATH_CHARS or p.startswith("/") or "\\" in p:
        raise NotFound()
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if any(x == ".." for x in parts):
        raise NotFound()
    return parts


def _under(real: str, root: str) -> bool:
    return real == root or real.startswith(root.rstrip("/") + "/")


def _hidden(parts: List[str], hide_uploads: bool) -> bool:
    low = [x.lower() for x in parts]
    if any(x in HIDDEN for x in low):
        return True
    return hide_uploads and UPLOADS in low


def locked(rel: str) -> bool:
    """A secret by the share_file deny list (§137), `.git/` included."""
    return bool(shared.secret_reason(rel))


def _resolve(root: str, rel: str, hide_uploads: bool) -> Tuple[str, str, List[str]]:
    """(real root, real path, workspace-relative parts of the RESOLVED path).
    NotFound when outside, hidden or missing."""
    real_root = os.path.realpath(root)
    parts = _parts(rel)
    if _hidden(parts, hide_uploads):
        raise NotFound()
    real = os.path.realpath(os.path.join(real_root, *parts))
    if not _under(real, real_root) or not os.path.lexists(real):
        raise NotFound()
    rparts = [] if real == real_root else os.path.relpath(real, real_root).split(os.sep)
    if _hidden(rparts, hide_uploads):
        raise NotFound()
    return real_root, real, rparts


def mime_of(name: str) -> str:
    return shared.mime_of(name)


def _ignored(real_root: str, dir_real: str, names: List[Tuple[str, bool]]) -> set:
    """The names of `dir_real` that git ignores ({} when it is not a repository
    or git does not answer quickly)."""
    if not names or not os.path.lexists(os.path.join(real_root, ".git")):
        return set()
    argv = ["git", "-c", "safe.directory=*", "-C", dir_real, "check-ignore", "-z", "--stdin"]
    # a directory-only pattern (`build/`) matches only the path with its slash
    data = "".join((n + "/" if d else n) + "\0" for n, d in names)
    try:
        with freeze.frozen(dir_real):          # the sandbox cannot swap the config between check and git
            env = gitsafe.for_call({**os.environ, "GIT_OPTIONAL_LOCKS": "0"}, argv)   # may refuse a redirected .git
            r = subprocess.run(argv, env=env, input=data.encode("utf-8", "surrogateescape"), capture_output=True,
                               timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    if r.returncode not in (0, 1):
        return set()
    return {x.decode("utf-8", "surrogateescape").rstrip("/") for x in r.stdout.split(b"\0") if x}


def listing(root: str, rel: str = "", *, hide_uploads: bool = True) -> Dict[str, Any]:
    """The entries of one folder: folders first, then files, by name.
    `{path, entries: [{name, path, kind, size, modified, mime, locked, ignored, link}], truncated}`."""
    real_root, real, rparts = _resolve(root, rel, hide_uploads)
    rel_norm = "/".join(_parts(rel))
    if locked(rel_norm) or locked("/".join(rparts)) or not os.path.isdir(real):
        raise NotFound()
    out: List[Dict[str, Any]] = []
    truncated = False
    try:
        it = sorted(os.scandir(real), key=lambda e: e.name)
    except OSError:
        raise NotFound()
    for de in it:
        name = de.name
        if name.lower() in HIDDEN or (hide_uploads and name.lower() == UPLOADS):
            continue
        is_link = de.is_symlink()
        full = os.path.join(real, name)
        target = os.path.realpath(full) if is_link else full
        if is_link and (not _under(target, real_root) or target == real_root):
            continue                       # a link out of the tree is not shown at all
        try:
            st = os.stat(target)
        except OSError:
            continue
        is_dir = stat.S_ISDIR(st.st_mode)
        if not is_dir and not stat.S_ISREG(st.st_mode):
            continue                       # fifos, sockets, devices
        child = f"{rel_norm}/{name}" if rel_norm else name
        tparts = os.path.relpath(target, real_root).split(os.sep)
        if is_link and _hidden(tparts, hide_uploads):
            continue
        lk = locked(child) or (is_link and locked("/".join(tparts)))
        out.append({"name": name, "path": child, "kind": "dir" if is_dir else "file",
                    "size": 0 if is_dir else st.st_size, "modified": int(st.st_mtime),
                    "mime": "" if is_dir else mime_of(name), "locked": lk, "ignored": False, "link": is_link})
        if len(out) >= MAX_ENTRIES:
            truncated = True
            break
    ign = _ignored(real_root, real, [(e["name"], e["kind"] == "dir") for e in out])
    for e in out:
        e["ignored"] = e["name"] in ign
    out.sort(key=lambda e: (e["kind"] != "dir", e["name"].lower()))
    return {"path": rel_norm, "entries": out, "truncated": truncated}


def open_file(root: str, rel: str, max_bytes: int, *, hide_uploads: bool = True
              ) -> Tuple[int, os.stat_result, str]:
    """(open descriptor, its stat, the file name) of a file that may be
    served. PathError: `browse.not_found` (404), `browse.locked` (403),
    `browse.too_large` (413). The caller closes the descriptor."""
    real_root, real, rparts = _resolve(root, rel, hide_uploads)
    rel_norm = "/".join(_parts(rel))
    if not rel_norm:
        raise NotFound()
    if locked(rel_norm) or locked("/".join(rparts)):
        raise PathError("browse.locked", "this file looks like a credential: it is never served")
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        raise NotFound()
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise NotFound()
        try:
            opened = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            opened = real
        if not _under(opened, real_root) or opened == real_root:
            raise NotFound()
        oparts = os.path.relpath(opened, real_root).split(os.sep)
        if _hidden(oparts, hide_uploads) or locked("/".join(oparts)):
            raise NotFound()
        if st.st_size > max_bytes:
            raise PathError("browse.too_large", f"the file is {shared.size_text(st.st_size)}, "
                                                f"the maximum here is {shared.size_text(max_bytes)}")
    except BaseException:
        os.close(fd)
        raise
    return fd, st, os.path.basename(rel_norm)


def chunks(fd: int, size: int) -> Iterator[bytes]:
    """The file's first `size` bytes (its size when opened: a file that grows
    meanwhile is cut there), then the descriptor is closed."""
    try:
        left = size
        while left > 0:
            b = os.read(fd, min(CHUNK, left))
            if not b:
                break
            left -= len(b)
            yield b
    finally:
        os.close(fd)


def looks_text(fd: int) -> bool:
    """The first 8 KB decode as UTF-8 and hold no NUL (the offset is reset)."""
    head = os.pread(fd, 8192, 0)
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start >= len(head) - 4        # a multibyte char cut at the end


def preview_type(name: str, fd: int) -> Optional[str]:
    """The Content-Type a preview is served with, or None when the file is not
    previewable (binary): safe images as themselves, text as text/plain."""
    m = mime_of(name)
    if m in _INLINE_IMAGES:
        return m
    # a known binary type (an APK, a zip, a PDF…) is not shown as text even
    # when its first bytes happen to decode; unknown types are sniffed
    textual = m.startswith("text/") or m in _TEXT_APPS or m.endswith(("+json", "+xml")) \
        or m == "application/octet-stream"
    if textual and looks_text(fd):
        return "text/plain; charset=utf-8"
    return None


def disposition(kind: str, name: str) -> str:
    """`attachment`/`inline` with an ASCII fallback and the RFC 5987 name."""
    from urllib.parse import quote
    safe = shared.safe_name(name)
    return f"{kind}; filename=\"{safe}\"; filename*=UTF-8''{quote(name, safe='')}"
