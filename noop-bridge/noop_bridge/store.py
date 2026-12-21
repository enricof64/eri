# SPDX-License-Identifier: MPL-2.0
"""Lettura del database di noop_sync e stato locale del ponte.

noop_sync (https://github.com/bhelm/noop_sync) conserva ogni riga ricevuta in
una sola tabella:

    records(source_id, device_id, stream, key_json, data_json,
            selector_day, selector_ts,
            PRIMARY KEY (source_id, device_id, stream, key_json))

Il ponte la apre in SOLA LETTURA (`mode=ro`): non scrive mai nel database del
ricevitore, quindi non può alterarne le conferme né la continuità.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

MUTABLE_STREAMS = ("dailyMetric", "sleepSession", "workout")


class NoopStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        # percorso assoluto, percent-codificato (`?`, `#`, `%` nel nome non cambiano l'URI)
        uri = self.path.absolute().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=10)
        db.execute("PRAGMA query_only=ON")
        # Il container gira con filesystem di sola lettura e senza /tmp scrivibile: un
        # GROUP BY/ORDER BY che non sta nella cache di SQLite scrive un file temporaneo
        # e fallisce con «disk I/O error» (incidente 2026-12-08: ogni giro falliva sullo
        # stesso lotto di frequenza cardiaca, per due giorni). I temporanei restano in RAM.
        db.execute("PRAGMA temp_store=MEMORY")
        return db

    def exists(self) -> bool:
        return self.path.is_file()

    def mutable_rows(self, stream: str):
        """Tutte le righe di uno stream «a finestra» (una per giorno/sessione:
        poche migliaia anche dopo anni), come (source_id, device_id, key, data)."""
        if stream not in MUTABLE_STREAMS:
            raise ValueError(stream)
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT source_id, device_id, key_json, data_json FROM records WHERE stream=? "
                "ORDER BY source_id, device_id, key_json", (stream,)).fetchall()
        out = []
        for source_id, device_id, key_json, data_json in rows:
            try:
                key, data = json.loads(key_json), json.loads(data_json)
            except ValueError:
                continue
            if isinstance(key, dict) and isinstance(data, dict):
                out.append((source_id, device_id, key, data))
        return out

    def hr_new_rows(self, after_rowid: int, limit: int):
        """Campioni hrSample inseriti dopo `after_rowid`: [(rowid, source, device, ts)].

        Il rowid di SQLite cresce a ogni inserimento e un upsert non lo cambia,
        quindi «rowid > ultimo visto» trova anche i recuperi di dati vecchi che
        arrivano tardi da una sincronizzazione del bracciale.
        """
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT rowid, source_id, device_id, selector_ts FROM records "
                "WHERE stream='hrSample' AND rowid>? AND selector_ts IS NOT NULL "
                "ORDER BY rowid LIMIT ?", (after_rowid, limit)).fetchall()

    def receiver_state_id(self) -> str:
        """ID di continuità del ricevitore: se cambia (database sostituito o
        ripristinato) i rowid non valgono più e il ponte riparte da capo."""
        with closing(self._connect()) as db:
            try:
                row = db.execute(
                    "SELECT value FROM receiver_metadata WHERE key='receiver_state_id'").fetchone()
            except sqlite3.OperationalError:
                return ""
        return row[0] if row else ""

    def hr_max_rowid(self) -> int:
        with closing(self._connect()) as db:
            row = db.execute("SELECT MAX(rowid) FROM records WHERE stream='hrSample'").fetchone()
        return int(row[0] or 0)

    def hr_latest_ts(self) -> int:
        """Istante dell'ultimo campione hrSample ricevuto (0 se non ce ne sono)."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT MAX(selector_ts) FROM records WHERE stream='hrSample'").fetchone()
        return int(row[0] or 0)

    def hr_pending(self, after_rowid: int) -> int:
        """Quanti campioni hrSample il ponte non ha ancora visto (arretrato)."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT COUNT(*) FROM records WHERE stream='hrSample' AND rowid>?",
                             (after_rowid,)).fetchone()
        return int(row[0] or 0)

    def hr_rowid_before(self, since_ts: int) -> int:
        """rowid appena prima del primo campione con selector_ts >= since_ts, per
        rimandare gli ultimi giorni (0 se nessun campione è così recente)."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT MIN(rowid) FROM records WHERE stream='hrSample' AND selector_ts>=?",
                             (since_ts,)).fetchone()
        return max(0, int(row[0]) - 1) if row and row[0] else 0

    def hr_bucket_means(self, source_id: str, device_id: str, start_ts: int, end_ts: int,
                        bucket_s: int) -> list[tuple[int, float]]:
        """Media dei bpm per secchio in [start_ts, end_ts), usando l'indice
        records_window_ts di noop_sync. Con bucket_s ≤ 1 restituisce i campioni."""
        b = max(1, int(bucket_s))
        with closing(self._connect()) as db:
            return [(int(t), float(v)) for t, v in db.execute(
                "SELECT (selector_ts / ?) * ?, AVG(CAST(json_extract(data_json,'$.bpm') AS REAL)) "
                "FROM records WHERE source_id=? AND device_id=? AND stream='hrSample' "
                "AND selector_ts>=? AND selector_ts<? GROUP BY 1 ORDER BY 1",
                (b, b, source_id, device_id, start_ts, end_ts)).fetchall() if v is not None]


class BridgeState:
    """Cosa è già stato consegnato a Open Wearables, per utente.

    `sent` ricorda l'impronta di ogni elemento inviato con successo: si rimanda
    solo ciò che è nuovo o cambiato. `meta` tiene il segnalibro sugli
    inserimenti di hrSample. Si scrive solo DOPO una risposta 2xx.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS sent (
                    user TEXT NOT NULL, item TEXT NOT NULL, digest TEXT NOT NULL,
                    PRIMARY KEY (user, item));
                CREATE TABLE IF NOT EXISTS meta (
                    user TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL,
                    PRIMARY KEY (user, k));
            """)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=10)

    def sent_digests(self, user: str) -> dict[str, str]:
        with closing(self._connect()) as db:
            return dict(db.execute("SELECT item, digest FROM sent WHERE user=?", (user,)).fetchall())

    def mark_sent(self, user: str, items: list[tuple[str, str]]) -> None:
        if not items:
            return
        with closing(self._connect()) as db, db:
            db.executemany(
                "INSERT INTO sent(user,item,digest) VALUES(?,?,?) "
                "ON CONFLICT(user,item) DO UPDATE SET digest=excluded.digest",
                [(user, i, d) for i, d in items])

    def get(self, user: str, k: str, default: str = "") -> str:
        with closing(self._connect()) as db:
            row = db.execute("SELECT v FROM meta WHERE user=? AND k=?", (user, k)).fetchone()
        return row[0] if row else default

    def put(self, user: str, k: str, v: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO meta(user,k,v) VALUES(?,?,?) "
                       "ON CONFLICT(user,k) DO UPDATE SET v=excluded.v", (user, k, str(v)))

    def forget_mutable(self, user: str, streams=("dailyMetric", "workout")) -> int:
        """Dimentica le impronte degli elementi di questi stream (item = «stream|…»): il
        prossimo giro li rimanda (upsert idempotente sugli ID stabili). Non è «gli ultimi
        N giorni»: riguarda tutti gli elementi di quegli stream, che sono poche decine."""
        with closing(self._connect()) as db, db:
            return sum(db.execute("DELETE FROM sent WHERE user=? AND item LIKE ?", (user, f"{st}|%")).rowcount
                       for st in streams)

    def reset(self, user: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM sent WHERE user=?", (user,))
            db.execute("DELETE FROM meta WHERE user=?", (user,))
