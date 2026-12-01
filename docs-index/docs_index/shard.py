# SPDX-License-Identifier: AGPL-3.0-only
"""One shard = one SQLite file (units + FTS5) + a flat int8 vector file + a manifest."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Iterator, Optional

import numpy as np
import zstandard as zstd

from . import EMBED_DIM, SCHEMA_VERSION

_SCHEMA = """
CREATE TABLE IF NOT EXISTS unit(
  rowid INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, doc TEXT, book TEXT, title TEXT, kind TEXT,
  text_z BLOB NOT NULL, tags TEXT, score INTEGER DEFAULT 0, accepted INTEGER DEFAULT 0, year INTEGER,
  licence TEXT, author TEXT, url_path TEXT, hot INTEGER DEFAULT 0, hash TEXT, has_vec INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS unit_doc ON unit(doc);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(title, body, content='', contentless_delete=1,
  tokenize="unicode61 remove_diacritics 2 tokenchars '_#+'");
"""
_CAMEL = re.compile(r"[a-z0-9][A-Z]|[A-Z]{2}[a-z]")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{5,}")
_SPLIT = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|_")


def expand_identifiers(text: str) -> str:
    """Extra FTS tokens: camelCase / snake_case identifiers split in their parts."""
    seen: set[str] = set()
    for m in _IDENT.finditer(text):
        w = m.group(0)
        if "_" in w or _CAMEL.search(w):
            for p in _SPLIT.split(w):
                if len(p) > 2:
                    seen.add(p.lower())
    return " ".join(sorted(seen))


def unit_hash(u: dict) -> str:
    h = hashlib.sha1()
    for k in ("title", "text", "licence", "tags", "score", "accepted"):
        h.update(str(u.get(k, "")).encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()[:20]


def quantise(vec: np.ndarray) -> tuple[np.ndarray, float]:
    """float vector -> (int8 vector, scale); dot(q1,q2)*s1*s2 ~ dot(v1,v2)."""
    v = np.asarray(vec, dtype=np.float32)
    n = float(np.linalg.norm(v)) or 1.0
    v = v / n
    m = float(np.abs(v).max()) or 1.0
    scale = m / 127.0
    return np.clip(np.rint(v / scale), -127, 127).astype(np.int8), scale


class ShardWriter:
    """Resumable writer. Files are `<source>.sqlite.new` / `.vec.new` / `.scale.new` until `finalize`."""

    def __init__(self, directory: str | Path, source: str, dim: int = EMBED_DIM):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.source, self.dim = source, dim
        self.p_db = self.dir / f"{source}.sqlite.new"
        self.p_vec = self.dir / f"{source}.vec.new"
        self.p_scale = self.dir / f"{source}.scale.new"
        self.db = sqlite3.connect(self.p_db)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(_SCHEMA)
        self.count = int(self.db.execute("SELECT COALESCE(MAX(rowid),0) FROM unit").fetchone()[0])
        # vector files may be longer than the committed rows after a crash: cut them back
        self._vec = open(self.p_vec, "ab+")
        self._scale = open(self.p_scale, "ab+")
        self._vec.truncate(self.count * dim)
        self._scale.truncate(self.count * 4)
        self._vec.seek(0, 2)
        self._scale.seek(0, 2)
        self._z = zstd.ZstdCompressor(level=6)
        self._since = 0

    def cursor(self) -> Optional[str]:
        r = self.db.execute("SELECT v FROM meta WHERE k='cursor'").fetchone()
        return r[0] if r else None

    def add(self, u: dict, vec: Optional[np.ndarray] = None) -> int:
        """Append one unit; `vec` is a float embedding or None (keyword-only unit)."""
        self.count += 1
        rid = self.count
        text = u["text"]
        h = u.get("hash") or unit_hash(u)
        self.db.execute(
            "INSERT INTO unit(rowid,id,doc,book,title,kind,text_z,tags,score,accepted,year,licence,author,url_path,hot,hash,has_vec)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, u["id"], u.get("doc"), u.get("book"), u.get("title", ""), u.get("kind", "ref"),
             self._z.compress(text.encode("utf-8")), u.get("tags", ""), int(u.get("score") or 0),
             int(u.get("accepted") or 0), u.get("year"), u.get("licence", ""), u.get("author", ""),
             u.get("url_path", ""), int(u.get("hot") or 0), h, 0 if vec is None else 1))
        self.db.execute("INSERT INTO fts(rowid,title,body) VALUES(?,?,?)",
                        (rid, u.get("title", ""), text + "\n" + expand_identifiers(text) + " " + u.get("tags", "")))
        if vec is None:
            self._vec.write(b"\x00" * self.dim)
            self._scale.write(np.float32(0).tobytes())
        else:
            q, s = quantise(vec)
            self._vec.write(q.tobytes())
            self._scale.write(np.float32(s).tobytes())
        self._since += 1
        return rid

    def checkpoint(self, cursor: str) -> None:
        self._vec.flush(); os.fsync(self._vec.fileno())
        self._scale.flush(); os.fsync(self._scale.fileno())
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('cursor',?)", (cursor,))
        self.db.commit()
        self._since = 0

    def finalize(self, manifest: dict, keep_prev: bool = True) -> dict:
        """Commit, build the manifest and swap the new files in atomically (old kept as `.prev`)."""
        self.db.commit()
        self.db.execute("DELETE FROM meta WHERE k='cursor'")
        self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('schema',?)", (str(SCHEMA_VERSION),))
        self.db.commit()
        self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.db.execute("INSERT INTO fts(fts) VALUES('optimize')")
        self.db.commit()
        # a finished shard is a single plain file: a reader (another machine, a read-only mount) must not need a -wal/-shm
        self.db.execute("PRAGMA journal_mode=DELETE")
        self.db.close()
        self._vec.close(); self._scale.close()
        files = {}
        for ext, path in (("sqlite", self.p_db), ("vec", self.p_vec), ("scale", self.p_scale)):
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            files[ext] = {"size": os.path.getsize(path), "sha256": h.hexdigest()}
        m = dict(manifest)
        m.update(source=self.source, units=self.count, dim=self.dim, schema=SCHEMA_VERSION,
                 sha256=files["sqlite"]["sha256"], files=files, built=time.strftime("%Y-%m-%d"),
                 bytes=sum(os.path.getsize(p) for p in (self.p_db, self.p_vec, self.p_scale)))
        for ext, newp in (("sqlite", self.p_db), ("vec", self.p_vec), ("scale", self.p_scale)):
            final = self.dir / f"{self.source}.{ext}"
            if keep_prev and final.exists():
                os.replace(final, str(final) + ".prev")
            os.replace(newp, final)
        for suffix in ("-wal", "-shm"):
            try:
                os.remove(str(self.p_db) + suffix)
            except FileNotFoundError:
                pass
        tmp = self.dir / f"{self.source}.manifest.json.tmp"
        tmp.write_text(json.dumps(m, indent=1, sort_keys=True))
        os.replace(tmp, self.dir / f"{self.source}.manifest.json")
        return m


class Shard:
    """Read-only view of a finished shard."""

    def __init__(self, directory: str | Path, source: str):
        self.dir = Path(directory)
        self.source = source
        self.manifest = json.loads((self.dir / f"{source}.manifest.json").read_text())
        self.dim = int(self.manifest.get("dim", EMBED_DIM))
        self.db = sqlite3.connect(f"file:{self.dir / (source + '.sqlite')}?mode=ro", uri=True, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._z = zstd.ZstdDecompressor()
        n = int(self.manifest["units"])
        vp, sp = self.dir / f"{source}.vec", self.dir / f"{source}.scale"
        self.vec = np.memmap(vp, dtype=np.int8, mode="r", shape=(n, self.dim)) if n and vp.exists() else None
        self.scale = np.fromfile(sp, dtype=np.float32) if n and sp.exists() else None
        self.has_vec = None  # lazily: array of 0/1 per row

    @property
    def embedder(self) -> Optional[str]:
        return self.manifest.get("embedder")

    def _valid(self) -> np.ndarray:
        if self.has_vec is None:
            rows = self.db.execute("SELECT has_vec FROM unit ORDER BY rowid").fetchall()
            self.has_vec = np.fromiter((r[0] for r in rows), dtype=np.uint8, count=len(rows))
        return self.has_vec

    DENSE_CHUNK = 1024      # rows per block: the float32 copy stays in cache (measured 6x faster than 16k-row blocks)
    DENSE_THREADS = 4

    def dense_topk(self, q: np.ndarray, k: int = 40) -> list[tuple[int, float]]:
        """Brute-force cosine over the int8 vectors: blocks of 1024 rows converted into a reused float32 buffer,
        sliced over a few threads (numpy releases the GIL). rowid = row index + 1."""
        if self.vec is None or self.scale is None:
            return []
        qv = np.asarray(q, dtype=np.float32)
        qv = qv / (np.linalg.norm(qv) or 1.0)
        valid = self._valid()
        n = self.vec.shape[0]
        chunk = self.DENSE_CHUNK

        def scan(lo: int, hi: int) -> tuple[np.ndarray, np.ndarray]:
            buf = np.empty((chunk, self.dim), np.float32)
            ids: list[np.ndarray] = []
            sims_l: list[np.ndarray] = []
            for i in range(lo, hi, chunk):
                j = min(i + chunk, hi)
                m = j - i
                np.copyto(buf[:m], self.vec[i:j], casting="unsafe")
                sims = (buf[:m] @ qv) * self.scale[i:j]
                sims[valid[i:j] == 0] = -9.0
                kk = min(k, m)
                top = np.argpartition(-sims, kk - 1)[:kk]
                ids.append(top + i)
                sims_l.append(sims[top])
            ii, ss = np.concatenate(ids), np.concatenate(sims_l)
            keep = np.argsort(-ss)[:k]
            return ii[keep], ss[keep]

        t = max(1, min(self.DENSE_THREADS, n // (chunk * 8)))
        bounds = [(n * x // t, n * (x + 1) // t) for x in range(t)]
        if t == 1:
            parts = [scan(0, n)]
        else:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(t) as ex:
                parts = list(ex.map(lambda b: scan(*b), bounds))
        ii = np.concatenate([p[0] for p in parts])
        ss = np.concatenate([p[1] for p in parts])
        order = np.argsort(-ss)[:k]
        return [(int(ii[o]) + 1, float(ss[o])) for o in order if ss[o] > -1.0]

    def fts_topk(self, match: str, k: int = 40) -> list[tuple[int, float]]:
        try:
            rows = self.db.execute(
                "SELECT rowid, bm25(fts, 3.0, 1.0) AS r FROM fts WHERE fts MATCH ? ORDER BY r LIMIT ?", (match, k)).fetchall()
        except sqlite3.OperationalError:
            return []
        return [(int(r[0]), -float(r[1])) for r in rows]

    def get(self, rowid: int) -> Optional[dict]:
        r = self.db.execute("SELECT * FROM unit WHERE rowid=?", (rowid,)).fetchone()
        return self._row(r)

    def get_by_id(self, uid: str) -> Optional[dict]:
        r = self.db.execute("SELECT * FROM unit WHERE id=?", (uid,)).fetchone()
        return self._row(r)

    def _row(self, r) -> Optional[dict]:
        if r is None:
            return None
        d = dict(r)
        d["text"] = self._z.decompress(d.pop("text_z")).decode("utf-8")
        d["source"] = self.source
        return d

    def iter_hashes(self) -> Iterator[tuple[str, str, int]]:
        yield from self.db.execute("SELECT id, hash, has_vec FROM unit ORDER BY rowid")

    def vector(self, rowid: int) -> Optional[np.ndarray]:
        if self.vec is None or not self._valid()[rowid - 1]:
            return None
        return self.vec[rowid - 1].astype(np.float32) * float(self.scale[rowid - 1])
