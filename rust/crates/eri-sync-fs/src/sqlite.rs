// SPDX-License-Identifier: MPL-2.0
//! The client database: one SQLite file in the synced folder's `.eri-sync/`. A batch of deltas is one
//! transaction (rollback journal, `synchronous=FULL`), so a power cut leaves the last committed state, and the
//! engine re-plans from there. Losing the file is survivable by design (the engine then resyncs and
//! quarantines what it cannot vouch for), so the schema is a plain key/value table of JSON rows.

use eri_sync_core::state::{Delta, State, StateStore};
use eri_sync_core::types::Rid;
use rusqlite::{Connection, Transaction, params};
use std::path::Path;

pub struct SqliteState {
    c: Connection,
}

const SCHEMA: &str = "CREATE TABLE IF NOT EXISTS kv(kind TEXT NOT NULL, key TEXT NOT NULL, val TEXT NOT NULL, PRIMARY KEY(kind, key)) WITHOUT ROWID;";

impl SqliteState {
    pub fn open(path: &Path) -> Result<SqliteState, String> {
        if let Some(p) = path.parent() {
            std::fs::create_dir_all(p).map_err(|e| e.to_string())?;
        }
        let c = Connection::open(path).map_err(|e| e.to_string())?;
        // Rollback journal, no memory mapping: WAL keeps a memory-mapped `-shm` file next to the database, and when the volume
        // holding it vanishes (a force-detached external disk) the next touch of a mapped page is a SIGBUS that kills the
        // process. With `journal_mode=DELETE` and `mmap_size=0` a vanished volume is an ordinary I/O error the caller can
        // report. One writer and whole-batch transactions: WAL's concurrent readers are worth nothing here.
        c.execute_batch(
            "PRAGMA mmap_size=0; PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000;",
        )
        .map_err(|e| e.to_string())?;
        c.execute_batch(SCHEMA).map_err(|e| e.to_string())?;
        Ok(SqliteState { c })
    }
}

impl SqliteState {
    /// How many batches have been committed to this database, by any process (kept in `meta/gen`, bumped in the batch's own
    /// transaction). A process that sees a number other than the one it loaded knows its in-memory state is out of date.
    pub fn generation(&self) -> u64 {
        self.c
            .query_row(
                "SELECT val FROM kv WHERE kind='meta' AND key='gen'",
                [],
                |r| r.get::<_, String>(0),
            )
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(0)
    }
}

fn js<T: serde::Serialize>(v: &T) -> String {
    serde_json::to_string(v).unwrap_or_default()
}

fn put(tx: &Transaction, kind: &str, key: &str, val: &str) -> rusqlite::Result<()> {
    tx.execute(
        "INSERT OR REPLACE INTO kv(kind,key,val) VALUES(?1,?2,?3)",
        params![kind, key, val],
    )?;
    Ok(())
}

fn del(tx: &Transaction, kind: &str, key: &str) -> rusqlite::Result<()> {
    tx.execute(
        "DELETE FROM kv WHERE kind=?1 AND key=?2",
        params![kind, key],
    )?;
    Ok(())
}

fn clear(tx: &Transaction, kind: &str) -> rusqlite::Result<()> {
    tx.execute("DELETE FROM kv WHERE kind=?1", params![kind])?;
    Ok(())
}

fn apply(tx: &Transaction, d: &Delta) -> rusqlite::Result<()> {
    match d {
        Delta::SetCursor { epoch, cursor } => {
            put(tx, "meta", "epoch", &epoch.to_string())?;
            put(tx, "meta", "cursor", &cursor.to_string())
        }
        Delta::SetRoot(r) => put(tx, "meta", "root", &r.0),
        Delta::BasePut(b) => put(tx, "base", &b.rid.0, &js(b)),
        Delta::BaseDel(r) => {
            del(tx, "base", &r.0)?;
            del(tx, "left", &r.0)
        }
        Delta::BaseClear => {
            clear(tx, "base")?;
            clear(tx, "left")
        }
        Delta::RemotePut(i) => {
            del(tx, "left", &i.id.0)?;
            put(tx, "remote", &i.id.0, &js(i))
        }
        Delta::RemoteDel(r) => del(tx, "remote", &r.0),
        Delta::RemoteClear => clear(tx, "remote"),
        Delta::QPut(p, q) => put(tx, "quarantine", p, &js(q)),
        Delta::QDel(p) => del(tx, "quarantine", p),
        Delta::OpId(k, v) => put(tx, "opid", k, v),
        Delta::OpIdDel(k) => del(tx, "opid", k),
        Delta::PendOp(k, v) => put(tx, "pendop", k, &js(v)),
        Delta::PendOpDel(k) => del(tx, "pendop", k),
        Delta::Park(k, v) => put(tx, "park", k, v),
        Delta::Unpark(k) => del(tx, "park", k),
        Delta::SetResync(Some(r)) => put(tx, "meta", "resync", &js(r)),
        Delta::SetResync(None) => del(tx, "meta", "resync"),
        Delta::SetRevoked(v) => put(tx, "meta", "revoked", if *v { "1" } else { "0" }),
        Delta::PendMove(r, a, b) => put(tx, "pend", &r.0, &js(&(a, b))),
        Delta::PendDone(r) => del(tx, "pend", &r.0),
        Delta::Left(r) => put(tx, "left", &r.0, "1"),
        Delta::DelLog(ts, n) => {
            tx.execute(
                "INSERT INTO kv(kind,key,val) VALUES('dellog',?1,?2)
                 ON CONFLICT(kind,key) DO UPDATE SET val=CAST(CAST(val AS INTEGER)+CAST(excluded.val AS INTEGER) AS TEXT)",
                params![ts.to_string(), n.to_string()],
            )?;
            Ok(())
        }
        Delta::SelfDel(hs, ts) => {
            for h in hs {
                put(tx, "selfdel", &h.hex(), &ts.to_string())?;
            }
            Ok(())
        }
        Delta::SelfDelForget(hs) => {
            for h in hs {
                del(tx, "selfdel", &h.hex())?;
            }
            Ok(())
        }
        Delta::DelLogPrune(before) => {
            tx.execute(
                "DELETE FROM kv WHERE kind='dellog' AND CAST(key AS INTEGER)<?1",
                params![before],
            )?;
            Ok(())
        }
    }
}

impl StateStore for SqliteState {
    fn load(&mut self) -> Result<State, String> {
        let mut st = State::default();
        let mut q = self
            .c
            .prepare("SELECT kind,key,val FROM kv")
            .map_err(|e| e.to_string())?;
        let rows = q
            .query_map([], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            })
            .map_err(|e| e.to_string())?;
        for row in rows {
            let (kind, key, val) = row.map_err(|e| e.to_string())?;
            let (k2, key2) = (kind.clone(), key.clone());
            let bad = move |e: serde_json::Error| format!("state row {k2}/{key2}: {e}");
            match kind.as_str() {
                "meta" => match key.as_str() {
                    "epoch" => st.epoch = val.parse().unwrap_or(0),
                    "cursor" => st.cursor = val.parse().ok(),
                    "root" => st.root = Some(Rid(val)),
                    "resync" => st.resync = Some(serde_json::from_str(&val).map_err(bad)?),
                    "revoked" => st.revoked = val == "1",
                    _ => {}
                },
                "base" => {
                    let b: eri_sync_core::BaseEntry = serde_json::from_str(&val).map_err(bad)?;
                    st.base.insert(b.rid.clone(), b);
                }
                "remote" => {
                    let i: eri_sync_core::RItem = serde_json::from_str(&val).map_err(bad)?;
                    st.remote.insert(i.id.clone(), i);
                }
                "quarantine" => {
                    st.quarantine
                        .insert(key, serde_json::from_str(&val).map_err(bad)?);
                }
                "left" => {
                    st.left.insert(Rid(key));
                }
                "dellog" => {
                    if let (Ok(t), Ok(n)) = (key.parse::<i64>(), val.parse::<u32>()) {
                        st.deleted_log.push((t, n));
                    }
                }
                "opid" => {
                    st.opids.insert(key, val);
                }
                "selfdel" => {
                    if let Some(h) = eri_sync_core::Hash::from_hex(&key) {
                        st.self_deleted.insert(h, val.parse().unwrap_or(0));
                    }
                }
                "park" => {
                    st.parked.insert(key, val);
                }
                "pendop" => {
                    st.pending_ops
                        .insert(key, serde_json::from_str(&val).map_err(bad)?);
                }
                "pend" => {
                    let (a, b): (String, String) = serde_json::from_str(&val).map_err(bad)?;
                    st.pending_moves.insert(Rid(key), (a, b));
                }
                _ => {}
            }
        }
        Ok(st)
    }

    fn commit(&mut self, deltas: &[Delta]) -> Result<(), String> {
        let tx = self.c.transaction().map_err(|e| e.to_string())?;
        for d in deltas {
            apply(&tx, d).map_err(|e| e.to_string())?;
        }
        if !deltas.is_empty() {
            tx.execute(
                "INSERT INTO kv(kind,key,val) VALUES('meta','gen','1')
                 ON CONFLICT(kind,key) DO UPDATE SET val=CAST(CAST(val AS INTEGER)+1 AS TEXT)",
                [],
            )
            .map_err(|e| e.to_string())?;
        }
        tx.commit().map_err(|e| e.to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn no_wal_and_no_shm_file_so_a_vanished_volume_cannot_sigbus() {
        let d = std::env::temp_dir().join(format!(
            "eri-sqlite-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        let mut s = SqliteState::open(&d.join("state.sqlite")).unwrap();
        s.commit(&[Delta::SetRoot(Rid("r".into()))]).unwrap();
        let mode: String =
            s.c.query_row("PRAGMA journal_mode", [], |r| r.get(0))
                .unwrap();
        assert_eq!(mode, "delete");
        let mm: i64 = s.c.query_row("PRAGMA mmap_size", [], |r| r.get(0)).unwrap();
        assert_eq!(mm, 0);
        assert!(!d.join("state.sqlite-shm").exists());
        assert!(!d.join("state.sqlite-wal").exists());
        // a database left in WAL by an older client is converted on open
        drop(s);
        Connection::open(d.join("state.sqlite"))
            .unwrap()
            .execute_batch("PRAGMA journal_mode=WAL;")
            .unwrap();
        let s = SqliteState::open(&d.join("state.sqlite")).unwrap();
        let mode: String =
            s.c.query_row("PRAGMA journal_mode", [], |r| r.get(0))
                .unwrap();
        assert_eq!(mode, "delete");
        drop(s);
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn the_record_of_bytes_this_client_deleted_survives_a_restart_and_can_be_forgotten() {
        let d = std::env::temp_dir().join(format!("erisync-selfdel-{}", std::process::id()));
        let (a, b) = (
            eri_sync_core::Hash::of(b"alpha"),
            eri_sync_core::Hash::of(b"beta"),
        );
        {
            let mut s = SqliteState::open(&d.join("state.sqlite")).unwrap();
            s.commit(&[Delta::SelfDel(vec![a, b], 1_700_000_000)])
                .unwrap();
            s.commit(&[Delta::SelfDelForget(vec![b])]).unwrap();
        }
        let mut s = SqliteState::open(&d.join("state.sqlite")).unwrap();
        let st = s.load().unwrap();
        assert_eq!(st.self_deleted.get(&a), Some(&1_700_000_000));
        assert!(!st.self_deleted.contains_key(&b));
        drop(s);
        let _ = std::fs::remove_dir_all(d);
    }

    #[test]
    fn every_batch_moves_the_generation_and_an_empty_one_does_not() {
        let dir = std::env::temp_dir().join(format!("erisync-gen-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let mut a = SqliteState::open(&dir.join("state.sqlite")).unwrap();
        let b = SqliteState::open(&dir.join("state.sqlite")).unwrap();
        assert_eq!(a.generation(), 0);
        a.commit(&[]).unwrap();
        assert_eq!(a.generation(), 0);
        a.commit(&[Delta::SetRevoked(false), Delta::SetRevoked(true)])
            .unwrap();
        a.commit(&[Delta::SetRevoked(false)]).unwrap();
        // a second connection (another process) sees the same number, and the meta row does not leak into the loaded state
        assert_eq!(b.generation(), 2);
        assert!(!a.load().unwrap().revoked);
        let _ = std::fs::remove_dir_all(&dir);
    }
}
