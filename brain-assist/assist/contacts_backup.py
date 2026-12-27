# SPDX-License-Identifier: MPL-2.0
"""Nightly copy of every person's contacts as plain files: `contacts-backup` (host cron, `cron-job.sh contacts-backup`).

For each person (`CONTACTS_BACKUP_USERS`, default the primary user only) the job asks eri-brain-api for the whole address book
(`GET /v1/crm/export`) and writes, under `CONTACTS_BACKUP_DIR` (default `/data/contacts-backup`, inside the folder the host's
restic backups already cover):

    <dir>/<person>/contacts-<person>-<YYYY-MM-DD>.vcf    standard vCard 4.0, every contact in ONE file
    <dir>/<person>/contacts-<person>-<YYYY-MM-DD>.csv    the same facts as a spreadsheet
    <dir>/<person>/contacts-<person>-latest.vcf|csv      the newest copy under a name that never changes

* written atomically (a temporary file in the same folder, `fsync`, rename): a crash leaves the previous copy whole;
* files `0600`, folders `0700`; the last `CONTACTS_BACKUP_KEEP` (14) dated generations are kept, the older ones are removed;
* a copy is never replaced by an EMPTY one, and never by one that lost most of the contacts (see `SHRINK_LIMIT`): that is a
  fault to look at, not a backup to rotate in. The status says so (`error`, so the cron monitor tells the operator);
* no image is in the files and no sensitive note: what is in them is decided by the export route, not here.

Nothing is sent anywhere and nothing is read from the files by the service: they exist to be imported into any contacts app.
"""
from __future__ import annotations

import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import brain, owner
from .errors import ApiError

log = logging.getLogger("brain-assist.contacts-backup")

DEFAULT_DIR = "/data/contacts-backup"
SHRINK_LIMIT = 0.5      # a new copy with fewer than this share of the previous copy's contacts is refused
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_USER = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def backup_dir() -> Path:
    return Path(os.getenv("CONTACTS_BACKUP_DIR", DEFAULT_DIR))


def keep() -> int:
    try:
        return max(1, int(os.getenv("CONTACTS_BACKUP_KEEP", "14")))
    except ValueError:
        return 14


def _atomic_write(path: Path, data: str) -> None:
    """Write `data` to `path` so that it either is the whole new file or is not there: temp file, fsync, rename, fsync of the folder."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _count_in_vcf(path: Path) -> Optional[int]:
    try:
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip() == "BEGIN:VCARD")
    except OSError:
        return None


def _dated(folder: Path, user: str, ext: str) -> List[Path]:
    out = []
    for p in folder.glob(f"contacts-{user}-*.{ext}"):
        stem = p.name[len(f"contacts-{user}-"):-len(f".{ext}")]
        if _DAY.match(stem):
            out.append(p)
    return sorted(out, key=lambda p: p.name)


def _rotate(folder: Path, user: str, n: int) -> int:
    removed = 0
    for ext in ("vcf", "csv"):
        files = _dated(folder, user, ext)
        for old in files[:-n] if len(files) > n else []:
            try:
                old.unlink()
                removed += 1
            except OSError:
                log.warning("contacts-backup: an old copy could not be removed")
    return removed


def write_user(root: Path, user: str, export: Dict[str, Any], day: str, n: int) -> Dict[str, Any]:
    """Write one person's files from the export answer; returns the per-person outcome."""
    if not _USER.match(user) or not _DAY.match(day):
        return {"status": "error", "error": "bad_name"}
    vcf, csv_text = export.get("vcf"), export.get("csv")
    count = int(export.get("count") or 0)
    if not isinstance(vcf, str) or not isinstance(csv_text, str):
        return {"status": "error", "error": "bad_export"}
    folder = root / user
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    os.chmod(folder, 0o700)
    latest = folder / f"contacts-{user}-latest.vcf"
    before = _count_in_vcf(latest)
    if count == 0 and before:
        return {"status": "error", "error": "empty_export", "previous": before}
    if before and count < before * SHRINK_LIMIT:
        return {"status": "error", "error": "export_shrank", "previous": before, "count": count}
    names = [f"contacts-{user}-{day}", f"contacts-{user}-latest"]
    for base in names:
        _atomic_write(folder / f"{base}.vcf", vcf)
        _atomic_write(folder / f"{base}.csv", csv_text)
    return {"status": "ok", "count": count, "skipped": int(export.get("skipped") or 0), "removed": _rotate(folder, user, n)}


def forget_files(user: str, dry_run: bool = True) -> Dict[str, int]:
    """Remove EVERY copy of one person's contacts (dated and `latest`, vCard and CSV) when a contact is forgotten for good: the files
    hold the whole address book, with no per-contact key to cut a single entry out of (the spreadsheet has none), so the folder is
    emptied and a fresh copy is written afterwards (`job` for that person). Counts only. The offsite snapshots of the host keep older
    copies until they age out: that is the owner's to decide."""
    if not _USER.match(user or ""):
        return {"files": 0}
    folder = backup_dir() / user
    files = [p for p in folder.glob("contacts-*") if p.is_file()] if folder.is_dir() else []
    if not dry_run:
        for p in files:
            try:
                p.unlink()
            except OSError:
                log.warning("contacts-backup: a copy could not be removed")
    return {"files": len(files)}


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """The `contacts-backup` job. `params.dry_run`: ask for the export and count, write nothing."""
    from .jobs import _users
    root, n = backup_dir(), keep()
    out: Dict[str, Any] = {"status": "ok", "users": {}}
    errors = 0
    for uid in _users(params, "CONTACTS_BACKUP_USERS", owner.user_id()):
        try:
            d = await brain._req("GET", brain._m("/v1/crm/export"), params={"user_id": uid}, timeout=300)
        except ApiError as e:
            errors += 1
            out["users"][uid] = {"status": "error", "error": f"{e.code}"}
            log.error("contacts-backup: the export for %s failed (%s)", uid, e.code)
            continue
        if not isinstance(d, dict):
            errors += 1
            out["users"][uid] = {"status": "error", "error": "bad_export"}
            continue
        if params.get("dry_run"):
            out["users"][uid] = {"status": "ok", "dry_run": True, "count": int(d.get("count") or 0)}
            continue
        try:
            day = str(d.get("generated_on") or "")
            res = write_user(root, uid, d, day, n)
        except OSError as e:
            res = {"status": "error", "error": f"io:{type(e).__name__}"}
        out["users"][uid] = res
        if res.get("status") != "ok":
            errors += 1
            log.error("contacts-backup: %s not written (%s)", uid, res.get("error"))
    if errors:
        out["status"] = "error"
    out["detail"] = f"{len(out['users'])} people, {errors} errors"
    return out
