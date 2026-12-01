# SPDX-License-Identifier: AGPL-3.0-only
"""Permissions of the data directory (`/data`, harness review 2026-10-13 §3).

`/data` holds every store of brain-assist: chat history, mail state, MCP
secrets (encrypted), the broker key, approvals... Production had the
directory at 777 and the databases at 644: anyone with a shell on the host,
or any container that mounted the folder, could read them.

At startup (`secure()`):
- the process umask becomes `DATA_UMASK` (default 077), so every file the
  stores create from now on — SQLite databases, their -wal/-shm, the JSON
  files written via a temporary file — is 0600 and every directory 0700;
- files and directories already in `DATA_DIR` (default `/data`) that are
  readable by group or others are tightened to 0600 / 0700 (owned by this
  process only; never following symlinks; never failing the startup).

`DATA_PERMS=keep` disables both (e.g. a deployment where another uid must
read the folder). Without a `DATA_DIR` directory nothing changes, umask
included (tests, a development run outside the container).
"""
from __future__ import annotations

import logging
import os
import stat

log = logging.getLogger("brain-assist.datadir")

FILE_MODE = 0o600
DIR_MODE = 0o700
MAX_ENTRIES = 20_000          # a mis-pointed DATA_DIR must not walk a whole disk


def data_dir() -> str:
    return os.getenv("DATA_DIR", "/data").strip() or "/data"


def _umask() -> int:
    raw = os.getenv("DATA_UMASK", "077").strip() or "077"
    try:
        v = int(raw, 8)
    except ValueError:
        return 0o077
    return v & 0o777


def _tighten(path: str, is_dir: bool, uid: int) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode) or st.st_uid != uid:
        return False
    if not (stat.S_ISDIR(st.st_mode) if is_dir else stat.S_ISREG(st.st_mode)):
        return False
    if not st.st_mode & 0o077:
        return False
    want = DIR_MODE if is_dir else FILE_MODE
    try:
        os.chmod(path, want)
    except OSError:
        return False
    return True


def tighten(root: str) -> int:
    """chmod 0700/0600 what `root` holds with group/other bits. Returns the
    number of entries changed."""
    if not os.path.isdir(root) or os.path.islink(root):
        return 0
    uid = os.geteuid()
    changed = int(_tighten(root, True, uid))
    seen = 0
    for top, dirs, files in os.walk(root, followlinks=False):
        for d in dirs:
            changed += _tighten(os.path.join(top, d), True, uid)
        for f in files:
            changed += _tighten(os.path.join(top, f), False, uid)
        seen += len(dirs) + len(files)
        if seen > MAX_ENTRIES:
            log.warning("datadir: more than %d entries under %s, stopped tightening", MAX_ENTRIES, root)
            break
    return changed


def secure() -> None:
    """Startup hook: never raises."""
    if os.getenv("DATA_PERMS", "").strip().lower() == "keep":
        return
    if not os.path.isdir(data_dir()):
        return                    # no data volume (tests, a dev run): change nothing
    try:
        os.umask(_umask())
        n = tighten(data_dir())
        if n:
            log.warning("datadir: tightened permissions of %d entries under %s (0600/0700)", n, data_dir())
    except Exception:  # noqa: BLE001 - permissions must never stop the service
        log.exception("datadir: could not tighten permissions")
