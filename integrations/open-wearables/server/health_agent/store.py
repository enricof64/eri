# SPDX-License-Identifier: AGPL-3.0-only
"""Personal health records (labs, medicines/supplements, health card), one
encrypted SQLite file PER PERSON.

Why like this
- Separate files: `<HEALTH_DATA_DIR>/persone/<user>.sqlite` (dir 0700, file
  0600). There is no shared table and no "family" scope: every query starts
  from the caller's own file, so a bug in a WHERE clause cannot hand one
  person's labs to another.
- Encrypted at rest: every record is a JSON document sealed with AES-256-GCM.
  The key of each person is derived (HKDF-SHA256) from a master key that lives
  in a secret file (`HEALTH_MASTER_KEY_FILE`, 32+ random bytes, never in the
  repository or in the image), with the person's id as context; the
  associated data binds each blob to (person, kind, id), so a blob copied into
  another person's file, or under another id, does not decrypt. What a stolen
  data directory reveals: who has a file and how many records of each kind —
  no analyte, value, date, medicine or note.
- Fail closed: without the master key the personal-data operations answer 503
  and write nothing (no silent plaintext fallback).
- Backups: the data directory must be backed up only inside the encrypted
  restic repositories, together with — but in a different place from — the
  master key; a backup of the data without the key is unreadable by design.

Records are few (hundreds per person): we load a kind, decrypt and filter in
Python; no searchable plaintext column is needed.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

USER_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
KINDS = ("esame", "farmaco", "scheda")
_LOCK = threading.Lock()


class StoreUnavailable(Exception):
    """No master key, or the data directory is unusable: 503."""


def data_dir() -> Path:
    return Path(os.environ.get("HEALTH_DATA_DIR", "/data").strip() or "/data")


def _master_key() -> bytes:
    path = os.environ.get("HEALTH_MASTER_KEY_FILE", "").strip()
    raw = ""
    if path:
        try:
            with open(path, encoding="utf-8") as fh:
                raw = fh.read().strip()
        except OSError:
            raw = ""
    else:
        raw = os.environ.get("HEALTH_MASTER_KEY", "").strip()
    if not raw:
        raise StoreUnavailable("chiave di cifratura dei dati sanitari non configurata (HEALTH_MASTER_KEY_FILE): "
                               "per sicurezza non salvo né leggo dati personali senza")
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (ValueError, TypeError):
        key = b""
    if len(key) < 32:
        key = raw.encode()
    if len(key) < 32:
        raise StoreUnavailable("chiave di cifratura troppo corta: servono almeno 32 byte casuali")
    return key


def user_key(user: str) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"eri-health/v1",
                info=f"user:{user}".encode()).derive(_master_key())


class UserStore:
    """The records of ONE person. Never constructed for anybody but the caller."""

    def __init__(self, user: str):
        if not USER_RX.match(user or ""):
            raise StoreUnavailable("utente non valido")
        self.user = user
        self.aead = AESGCM(user_key(user))
        base = data_dir() / "persone"
        try:
            base.mkdir(parents=True, exist_ok=True)
            os.chmod(base, 0o700)
        except OSError as e:
            raise StoreUnavailable(f"cartella dati non scrivibile ({type(e).__name__})") from None
        self.path = base / f"{user}.sqlite"
        new = not self.path.exists()
        if new:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT, 0o600)
            os.close(fd)
        with closing(self._db()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, kind TEXT NOT NULL, "
                       "created REAL NOT NULL, blob BLOB NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS records_kind ON records(kind)")
            db.commit()

    def _db(self) -> sqlite3.Connection:
        db = sqlite3.connect(str(self.path), timeout=10)
        db.execute("PRAGMA secure_delete=ON")       # deleted records are overwritten, not left in free pages
        return db

    def _aad(self, kind: str, rid: str) -> bytes:
        return f"{self.user}|{kind}|{rid}".encode()

    def _seal(self, kind: str, rid: str, data: Dict[str, Any]) -> bytes:
        nonce = os.urandom(12)
        return nonce + self.aead.encrypt(nonce, json.dumps(data, ensure_ascii=False).encode(), self._aad(kind, rid))

    def _open(self, kind: str, rid: str, blob: bytes) -> Optional[Dict[str, Any]]:
        try:
            return json.loads(self.aead.decrypt(blob[:12], blob[12:], self._aad(kind, rid)))
        except Exception:  # noqa: BLE001 — a record that does not decrypt is ignored, never shown
            return None

    def add(self, kind: str, data: Dict[str, Any]) -> str:
        assert kind in KINDS
        rid = uuid.uuid4().hex[:10]
        with _LOCK, closing(self._db()) as db:
            db.execute("INSERT INTO records(id, kind, created, blob) VALUES(?,?,?,?)",
                       (rid, kind, time.time(), self._seal(kind, rid, data)))
            db.commit()
        return rid

    def put(self, kind: str, rid: str, data: Dict[str, Any]) -> None:
        with _LOCK, closing(self._db()) as db:
            db.execute("INSERT OR REPLACE INTO records(id, kind, created, blob) VALUES(?,?,?,?)",
                       (rid, kind, time.time(), self._seal(kind, rid, data)))
            db.commit()

    def list(self, kind: str) -> List[Tuple[str, Dict[str, Any]]]:
        with closing(self._db()) as db:
            rows = db.execute("SELECT id, blob FROM records WHERE kind=? ORDER BY created", (kind,)).fetchall()
        out = []
        for rid, blob in rows:
            d = self._open(kind, rid, blob)
            if d is not None:
                out.append((rid, d))
        return out

    def get(self, kind: str, rid: str) -> Optional[Dict[str, Any]]:
        with closing(self._db()) as db:
            r = db.execute("SELECT blob FROM records WHERE kind=? AND id=?", (kind, rid)).fetchone()
        return self._open(kind, rid, r[0]) if r else None

    def delete(self, kind: str, ids: List[str]) -> int:
        n = 0
        with _LOCK, closing(self._db()) as db:
            for rid in ids:
                n += db.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, rid)).rowcount
            db.commit()
            if n:
                db.execute("VACUUM")
        return n


def open_store(user: str) -> UserStore:
    return UserStore(user)
