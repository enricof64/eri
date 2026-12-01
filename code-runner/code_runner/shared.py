# SPDX-License-Identifier: AGPL-3.0-only
"""Files the agent hands to the user: the share_file tool (SPEC §137).

The agent names a file of its workspace (`/work/...` or relative to it). The
runner checks it is a regular file INSIDE the session's workspace (realpath,
no `..`, no symlink out, re-checked on the opened descriptor), that it is not
a secret (the host read deny list plus `.git/` and a few build credential
files), and that it fits the caps; then COPIES it into the session's state
(`<state>/sessions/<sid>/shared/<id>-<name>`), so a later rebuild never changes
what was shared and the agent cannot rewrite it afterwards (a hardlink would
share the inode with /work). The metadata (id, name, size, sha256, mime,
created, note) is in `shared/index.json`. The folder goes with the session's
state directory when the session is deleted.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import stat
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from . import hostops
from .paths import PathError

SANDBOX_WORK = "/work"
SHARED_DIR = "shared"
INDEX = "index.json"
MAX_FILES = 50                  # per session
NOTE_CHARS = 300
NAME_CHARS = 120
CHUNK = 1024 * 1024

# Build credentials the host deny list does not name (Gradle signing,
# package registries): never handed out even from the workspace.
EXTRA_DENY_NAMES = ("local.properties", "keystore.properties", "signing.properties", ".npmrc",
                    ".pypirc", ".yarnrc.yml", "gradle.properties")
EXTRA_DENY_COMPONENTS = (".git",)

# Types `mimetypes` does not know everywhere (the APK is the reason this exists)
MIME = {".apk": "application/vnd.android.package-archive",
        ".aab": "application/octet-stream",
        ".md": "text/markdown",
        ".log": "text/plain",
        ".jsonl": "application/x-ndjson",
        ".ipa": "application/octet-stream",
        ".whl": "application/zip"}

_NAME_RX = re.compile(r"[^A-Za-z0-9._+-]+")
_ID_RX = re.compile(r"^[0-9a-f]{12}$")


def mime_of(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return MIME.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def safe_name(name: str) -> str:
    """The download name: the basename, only `[A-Za-z0-9._+-]`, never hidden."""
    n = _NAME_RX.sub("_", os.path.basename(name or "")).strip("._") or "file"
    if len(n) > NAME_CHARS:
        root, ext = os.path.splitext(n)
        n = root[:NAME_CHARS - len(ext[:16])] + ext[:16]
    return n


def secret_reason(rel: str) -> str:
    """Why a workspace path may not be shared ('' = it may)."""
    parts = [p for p in rel.split("/") if p and p != "."]
    low = [p.lower() for p in parts]
    for c in EXTRA_DENY_COMPONENTS:
        if c in low:
            return c + "/"
    if not low:
        return ""
    name = low[-1]
    if name in EXTRA_DENY_NAMES:
        return name
    # the host read deny list (SPEC §27.8) minus its server trees (/proc…),
    # which mean nothing inside a workspace
    for c in hostops.DENY_COMPONENTS:
        if c in low:
            return c
    if name in hostops.DENY_NAMES:
        return name
    for sfx in hostops.DENY_SUFFIXES:
        if name.endswith(sfx):
            return sfx
    for pre in hostops.DENY_NAME_PREFIXES:
        if name.startswith(pre):
            return pre
    for sub in hostops.DENY_NAME_SUBSTRINGS:
        if sub in name:
            return sub
    return ""


def _under(real: str, root: str) -> bool:
    return real != root and real.startswith(root.rstrip("/") + "/")


def resolve(ws_path: str, raw: str) -> Tuple[str, str]:
    """(real path, path relative to the workspace) of a file the agent names:
    `/work/x`, `x` or `./x`. Anything else absolute, `..`, NUL, or a realpath
    outside the workspace is refused."""
    p = str(raw or "").strip()
    if not p or "\x00" in p:
        raise PathError("share.path", "give the path of a file in /work")
    if p == SANDBOX_WORK or p.startswith(SANDBOX_WORK + "/"):
        p = p[len(SANDBOX_WORK):]
    elif p.startswith("/"):
        raise PathError("share.outside", f"{raw} is outside the session workspace (/work)")
    parts = [x for x in p.split("/") if x not in ("", ".")]
    if not parts:
        raise PathError("share.path", "give the path of a file in /work, not the folder itself")
    if any(x == ".." for x in parts):
        raise PathError("share.outside", "`..` is not allowed: name the file inside /work")
    root = os.path.realpath(ws_path)
    real = os.path.realpath(os.path.join(root, *parts))
    if not _under(real, root):
        raise PathError("share.outside", f"{raw} resolves outside the session workspace (/work)")
    return real, os.path.relpath(real, root)


def _dir(state: str) -> str:
    return os.path.join(state, SHARED_DIR)


def entries(state: str) -> List[Dict[str, Any]]:
    """The session's shared files, oldest first ([] when none)."""
    try:
        with open(os.path.join(_dir(state), INDEX), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return []
    return [e for e in d if isinstance(e, dict) and _ID_RX.match(str(e.get("id") or ""))] \
        if isinstance(d, list) else []


def _write_index(state: str, items: List[Dict[str, Any]]) -> None:
    tmp = os.path.join(_dir(state), INDEX + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f)
    os.replace(tmp, os.path.join(_dir(state), INDEX))


def share(ws_path: str, state: str, raw: str, note: str = "", max_bytes: int = 300 * 1024 ** 2,
          total_bytes: int = 1024 ** 3) -> Dict[str, Any]:
    """Validate `raw` and copy it into the session's shared area. Returns the
    metadata entry. Raises PathError with a message for the agent."""
    real, rel = resolve(ws_path, raw)
    why = secret_reason(rel) or secret_reason(str(raw or "").replace(SANDBOX_WORK + "/", "", 1))
    if why:
        raise PathError("share.secret", f"{rel} looks like a credential or git data ({why}): it is never shared")
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        raise PathError("share.missing", f"{rel} does not exist in /work")
    except OSError as e:
        raise PathError("share.unreadable", f"{rel} cannot be opened ({e.strerror or type(e).__name__})")
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            raise PathError("share.not_file", f"{rel} is a folder: share one file (zip it first if needed)")
        if not stat.S_ISREG(st.st_mode):
            raise PathError("share.not_file", f"{rel} is not a regular file")
        # the descriptor, not the name: a component swapped after resolve() is caught here
        try:
            opened = os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            opened = real
        if not _under(opened, os.path.realpath(ws_path)):
            raise PathError("share.outside", f"{raw} resolves outside the session workspace (/work)")
        if st.st_size > max_bytes:
            raise PathError("share.too_large", f"{rel} is {_mb(st.st_size)}, the maximum is {_mb(max_bytes)} "
                                               "(CODE_SHARE_MAX_MB)")
        items = entries(state)
        if len(items) >= MAX_FILES:
            raise PathError("share.too_many", f"this session already shared {MAX_FILES} files")
        used = sum(int(e.get("size") or 0) for e in items)
        if used + st.st_size > total_bytes:
            raise PathError("share.too_large", f"the session's shared files would exceed {_mb(total_bytes)} "
                                               "(CODE_SHARE_TOTAL_MB)")
        os.makedirs(_dir(state), exist_ok=True)
        fid = uuid.uuid4().hex[:12]
        name = safe_name(os.path.basename(rel))
        dest = os.path.join(_dir(state), f"{fid}-{name}")
        tmp = dest + ".part"
        h, size = hashlib.sha256(), 0
        try:
            out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
            with os.fdopen(out, "wb") as f:
                while True:
                    b = os.read(fd, CHUNK)
                    if not b:
                        break
                    size += len(b)
                    if size > max_bytes:       # it grew while being copied
                        raise PathError("share.too_large", f"{rel} grew beyond {_mb(max_bytes)} while copied")
                    h.update(b)
                    f.write(b)
            os.replace(tmp, dest)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    finally:
        os.close(fd)
    entry = {"id": fid, "name": name, "path": rel, "size": size, "sha256": h.hexdigest(),
             "mime": mime_of(name), "created": round(time.time()),
             "note": " ".join(str(note or "").split())[:NOTE_CHARS]}
    _write_index(state, items + [entry])
    return entry


def get(state: str, fid: str) -> Tuple[str, Dict[str, Any]]:
    """(stored path, metadata) of a shared file; PathError when unknown."""
    if not _ID_RX.match(str(fid or "")):
        raise PathError("share.missing", "no such shared file")
    for e in entries(state):
        if e["id"] == fid:
            p = os.path.join(_dir(state), f"{fid}-{safe_name(str(e.get('name') or ''))}")
            if os.path.isfile(p) and not os.path.islink(p):
                return p, e
    raise PathError("share.missing", "no such shared file")


def public(e: Dict[str, Any]) -> Dict[str, Any]:
    """What clients see of an entry (the workspace path stays on the server)."""
    return {k: e.get(k) for k in ("id", "name", "size", "sha256", "mime", "created", "note")}


def _mb(n: float) -> str:
    return f"{n / 1024 ** 2:.1f} MB"


def size_text(n: Optional[int]) -> str:
    n = int(n or 0)
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.2f} GB"
