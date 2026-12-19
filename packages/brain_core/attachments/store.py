# SPDX-License-Identifier: MPL-2.0
"""Quarantine + audit log, one namespace per owner, with limited retention.

* Originals live at `<root>/quarantine/<owner-hash>/<sha256>`, mode 0600 in a 0700 directory. The file name
  is the hash, never anything the sender chose. The same bytes received by two owners are two separate files.
* The audit log is SQLite. It records what arrived and what was decided, never the content. Every read is
  filtered by owner.
* `purge()` deletes originals older than `original_days` and audit rows older than `audit_days`.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .body import Body

_SHA = re.compile(r"^[0-9a-f]{64}$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS attachment_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,
  owner TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size INTEGER NOT NULL,
  name TEXT NOT NULL,
  source TEXT NOT NULL,
  channel TEXT NOT NULL DEFAULT 'mail',
  trust TEXT NOT NULL DEFAULT 'unknown',
  mode TEXT NOT NULL DEFAULT 'sandbox',
  kind TEXT NOT NULL,
  av_status TEXT NOT NULL,
  av_signature TEXT NOT NULL,
  sandbox_status TEXT NOT NULL,
  verdict TEXT NOT NULL,
  reason TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS audit_owner_ts ON attachment_audit(owner, ts);
"""


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def owner_key(owner: str) -> str:
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("owner is required")
    return hashlib.sha256(owner.encode("utf-8")).hexdigest()[:32]


@dataclass
class Audit:
    owner: str
    sha256: str
    size: int
    name: str
    source: str
    channel: str = "mail"
    trust: str = "unknown"
    mode: str = "sandbox"
    kind: str = ""
    av_status: str = "skipped"
    av_signature: str = ""
    sandbox_status: str = "skipped"
    verdict: str = "rejected"      # delivered | rejected | blocked
    reason: str = ""


class Store:
    def __init__(self, root: str, *, original_days: int = 14, audit_days: int = 90, now=time.time):
        self.root = root
        self.original_days = original_days
        self.audit_days = audit_days
        self._now = now
        os.makedirs(os.path.join(root, "quarantine"), mode=0o700, exist_ok=True)
        self._db = os.path.join(root, "audit.sqlite3")
        with self._conn() as c:
            c.executescript(_SCHEMA)
        os.chmod(self._db, 0o600)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self._db, timeout=10)
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def _path(self, owner: str, sha: str) -> str:
        if not _SHA.match(sha):
            raise ValueError("bad hash")
        return os.path.join(self.root, "quarantine", owner_key(owner), sha)

    def put(self, owner: str, data: "bytes | Body") -> str:
        """Keep the original. A spooled `Body` is hard-linked into place (no copy, no read); bytes are written to a
        unique temporary name and renamed. Either way the first copy wins and the same bytes arriving twice at the
        same time (two identical uploads, or a retry) are not an error."""
        body = data if isinstance(data, Body) else None
        sha = body.sha256 if body is not None else sha256_hex(data)
        path = self._path(owner, sha)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        if os.path.exists(path):
            return sha
        if body is not None and body.path:
            try:
                os.link(body.path, path)
                return sha
            except FileExistsError:
                return sha
            except OSError:
                pass                     # e.g. a filesystem without hard links: copy it below, in chunks
        tmp = f"{path}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                for chunk in (body.chunks() if body is not None else (data,)):
                    f.write(chunk)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return sha

    def has(self, owner: str, sha: str) -> bool:
        return os.path.exists(self._path(owner, sha))

    def record(self, a: Audit) -> None:
        with self._conn() as c:
            c.execute("INSERT INTO attachment_audit(ts,owner,sha256,size,name,source,channel,trust,mode,kind,av_status,"
                      "av_signature,sandbox_status,verdict,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (int(self._now()), a.owner, a.sha256, a.size, a.name[:80], a.source[:40], a.channel[:20],
                       a.trust[:10], a.mode[:10], a.kind,
                       a.av_status, a.av_signature, a.sandbox_status, a.verdict, a.reason[:120]))

    def history(self, owner: str, limit: int = 50) -> List[Dict[str, Any]]:
        with self._conn() as c:
            c.row_factory = sqlite3.Row
            rows = c.execute("SELECT * FROM attachment_audit WHERE owner=? ORDER BY id DESC LIMIT ?",
                             (owner, max(1, min(limit, 500)))).fetchall()
        return [dict(r) for r in rows]

    def purge(self) -> Dict[str, int]:
        now = self._now()
        removed = 0
        qroot = os.path.join(self.root, "quarantine")
        cutoff = now - self.original_days * 86400
        for od in os.listdir(qroot):
            d = os.path.join(qroot, od)
            if not os.path.isdir(d) or os.path.islink(d):
                continue
            for fn in os.listdir(d):
                p = os.path.join(d, fn)
                try:
                    if os.path.islink(p) or os.stat(p).st_mtime < cutoff:
                        os.unlink(p)
                        removed += 1
                except OSError:
                    continue
            try:
                os.rmdir(d)          # only if now empty
            except OSError:
                pass
        with self._conn() as c:
            cur = c.execute("DELETE FROM attachment_audit WHERE ts < ?", (int(now - self.audit_days * 86400),))
            rows = cur.rowcount
        return {"originals": removed, "audit_rows": rows}
