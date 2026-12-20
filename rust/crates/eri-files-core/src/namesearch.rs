// SPDX-License-Identifier: MPL-2.0
//! Instant filename search (F2): the ordered index `item(space, search_key)` (migration v3).
//!
//! The key is `names::search_key` (case, diacritics and normalization form folded). A query is a
//! substring of it. Results come in two groups, each in key order: names that START with the query,
//! then names that contain it. Both groups are read in index order and stop at the LIMIT, so a common
//! query touches a few hundred rows and only a query that matches nothing reads the whole index.
//!
//! Authorization is the caller's list of spaces: the `space IN (..)` is in the SQL, before the LIMIT,
//! never a filter over a page of hits.

use crate::model::{Error, Meta, Result};
use crate::names::{SEARCH_KEY_VERSION, search_key};
use crate::store::{ITEM_COLS, Store, row_meta};
use rusqlite::{InterruptHandle, params};
use std::sync::Mutex;
use std::sync::atomic::{AtomicBool, Ordering};

/// A query longer than this (after folding) cannot be a file name worth finding.
pub const MAX_QUERY_CHARS: usize = 128;

/// Cancels one running search or listing: set from the request's drop guard, checked before the query
/// starts, and it interrupts the SQLite statement that is running (the connection is only registered
/// while the statement runs).
#[derive(Default)]
pub struct Cancel {
    flag: AtomicBool,
    handle: Mutex<Option<InterruptHandle>>,
}

impl Cancel {
    pub fn new() -> Cancel {
        Cancel::default()
    }
    pub fn cancel(&self) {
        self.flag.store(true, Ordering::SeqCst);
        if let Ok(h) = self.handle.lock()
            && let Some(h) = h.as_ref()
        {
            h.interrupt();
        }
    }
    pub fn is_cancelled(&self) -> bool {
        self.flag.load(Ordering::SeqCst)
    }
    pub(crate) fn arm(&self, h: InterruptHandle) -> Result<()> {
        let mut g = self
            .handle
            .lock()
            .map_err(|_| Error::Other("poisoned".into()))?;
        if self.is_cancelled() {
            return Err(Error::Other("cancelled".into()));
        }
        *g = Some(h);
        Ok(())
    }
    pub(crate) fn disarm(&self) {
        if let Ok(mut g) = self.handle.lock() {
            *g = None;
        }
    }
}

impl Store {
    /// `limit` best hits for `query` over `spaces` (already authorized by the caller): names that
    /// start with it first, then names that contain it, each group ordered by key.
    pub fn search_names_in(
        &self,
        spaces: &[i64],
        query: &str,
        limit: usize,
        cancel: Option<&Cancel>,
    ) -> Result<Vec<Meta>> {
        let q = search_key(query.trim());
        if q.is_empty() || q.chars().count() > MAX_QUERY_CHARS || spaces.is_empty() || limit == 0 {
            return Ok(Vec::new());
        }
        let lim = i64::try_from(limit).unwrap_or(50);
        let upper = format!("{q}\u{10ffff}");
        let c = self.reader()?;
        if let Some(t) = cancel {
            t.arm(c.get_interrupt_handle())?;
        }
        let run = || -> Result<Vec<Meta>> {
            let mut pre: Vec<(String, Meta)> = Vec::new();
            let mut sub: Vec<(String, Meta)> = Vec::new();
            for sp in spaces {
                let mut st = c.prepare_cached(&format!(
                    "SELECT {ITEM_COLS},search_key FROM item WHERE space=?1 AND deleted=0 AND parent<>0 \
                     AND search_key>=?2 AND search_key<?3 ORDER BY search_key LIMIT ?4"
                ))?;
                for r in st.query_map(params![sp, q, upper, lim], keyed)? {
                    pre.push(r?);
                }
                let mut st = c.prepare_cached(&format!(
                    "SELECT {ITEM_COLS},search_key FROM item WHERE space=?1 AND deleted=0 AND parent<>0 \
                     AND search_key IS NOT NULL AND instr(search_key,?2)>1 ORDER BY search_key LIMIT ?3"
                ))?;
                for r in st.query_map(params![sp, q, lim], keyed)? {
                    sub.push(r?);
                }
            }
            pre.sort_by(|a, b| a.0.cmp(&b.0));
            sub.sort_by(|a, b| a.0.cmp(&b.0));
            Ok(pre
                .into_iter()
                .chain(sub)
                .take(limit)
                .map(|(_, m)| m)
                .collect())
        };
        let out = run();
        if let Some(t) = cancel {
            t.disarm();
        }
        let cancelled = cancel.is_some_and(Cancel::is_cancelled);
        match out {
            // an interrupted statement drops the connection: it may hold half a result
            Err(_) if cancelled => Err(Error::Other("cancelled".into())),
            other => {
                self.give_back(c);
                other
            }
        }
    }

    /// One space; kept for the `FileStore` provider and the old endpoint.
    pub fn search_names(&self, space: i64, query: &str, limit: usize) -> Result<Vec<Meta>> {
        self.search_names_in(&[space], query, limit, None)
    }

    /// Recompute every `search_key` that is missing or was written by another `search_key` version
    /// (after migration v3, after a change of the folding, or on demand). Batches of 5,000 rows, one
    /// transaction each, so the writer is never held for long. Returns the rows rewritten.
    pub fn reindex_names(&self) -> Result<u64> {
        let current = self.read(|c| {
            Ok(
                c.query_row("SELECT v FROM meta WHERE k='search_key_version'", [], |r| {
                    r.get::<_, String>(0)
                })
                .ok(),
            )
        })? == Some(SEARCH_KEY_VERSION.to_owned());
        if current {
            return Ok(0);
        }
        let mut done = 0_u64;
        let mut after = 0_i64;
        loop {
            let mut c = self.writer()?;
            let tx = c.transaction()?;
            let rows: Vec<(i64, String, Option<String>)> = {
                let mut st = tx.prepare_cached(
                    "SELECT id,name,search_key FROM item WHERE id>?1 ORDER BY id LIMIT 5000",
                )?;
                st.query_map([after], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
                    .collect::<std::result::Result<_, _>>()?
            };
            let Some(last) = rows.last().map(|r| r.0) else {
                break;
            };
            for (id, name, have) in rows {
                let want = search_key(&name);
                if have.as_deref() != Some(want.as_str()) {
                    tx.execute(
                        "UPDATE item SET search_key=?1 WHERE id=?2",
                        params![want, id],
                    )?;
                    done += 1;
                }
            }
            tx.commit()?;
            after = last;
        }
        self.writer()?.execute(
            "INSERT OR REPLACE INTO meta(k,v) VALUES('search_key_version',?1)",
            [SEARCH_KEY_VERSION],
        )?;
        Ok(done)
    }

    /// `reindex_names` regardless of the version marker.
    pub fn force_reindex_names(&self) -> Result<u64> {
        self.writer()?
            .execute("DELETE FROM meta WHERE k='search_key_version'", [])?;
        self.reindex_names()
    }

    /// Rows whose stored key differs from the key of their name: must be 0 at all times.
    pub fn names_inconsistent(&self) -> Result<u64> {
        self.read(|c| {
            let mut st = c.prepare("SELECT name,search_key FROM item")?;
            let mut n = 0_u64;
            let mut rows = st.query([])?;
            while let Some(r) = rows.next()? {
                let (name, key): (String, Option<String>) = (r.get(0)?, r.get(1)?);
                if key.as_deref() != Some(search_key(&name).as_str()) {
                    n += 1;
                }
            }
            Ok(n)
        })
    }
}

fn keyed(r: &rusqlite::Row<'_>) -> rusqlite::Result<(String, Meta)> {
    let m = row_meta(r)?;
    Ok((r.get::<_, String>(16)?, m))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::commit::tests::{mk, put};
    use crate::model::{Actor, Base};
    use crate::store::StoreConfig;

    fn rel(p: &str) -> Vec<String> {
        p.split('/').map(str::to_owned).collect()
    }
    fn names(v: &[Meta]) -> Vec<String> {
        v.iter().map(|m| m.name.clone()).collect()
    }

    #[test]
    fn finds_ignoring_case_and_diacritics_prefix_first() {
        let (_b, s, sp) = mk();
        for n in [
            "Caf\u{e9} menu.txt",
            "my cafe notes.txt",
            "cafe\u{301}.md",
            "other.txt",
        ] {
            put(&s, &sp, n, b"x", &Base::Any).unwrap();
        }
        let hits = s.search_names(sp.id, "CAFE", 10).unwrap();
        assert_eq!(hits.len(), 3, "{:?}", names(&hits));
        // names that start with the query come before names that merely contain it
        assert_eq!(hits[2].name, "my cafe notes.txt");
        assert!(s.search_names(sp.id, "zzz", 10).unwrap().is_empty());
        assert!(s.search_names(sp.id, "  ", 10).unwrap().is_empty());
        // `%` and `_` are plain characters
        put(&s, &sp, "100%_done.txt", b"x", &Base::Any).unwrap();
        assert_eq!(s.search_names(sp.id, "%_d", 10).unwrap().len(), 1);
        assert_eq!(s.search_names(sp.id, "%", 10).unwrap().len(), 1);
        assert_eq!(s.names_inconsistent().unwrap(), 0);
    }

    #[test]
    fn the_index_follows_create_move_delete_and_restore() {
        let (_b, s, sp) = mk();
        let a = Actor::new("t");
        s.commit_mkdir(&sp, &rel("Taxes"), &a).unwrap();
        put(&s, &sp, "Taxes/declaration.pdf", b"x", &Base::Any).unwrap();
        assert_eq!(s.search_names(sp.id, "declar", 10).unwrap().len(), 1);
        s.commit_move(
            &sp,
            &rel("Taxes/declaration.pdf"),
            &rel("Taxes/\u{e9}t\u{e9}.pdf"),
            false,
            &Base::Any,
            &a,
        )
        .unwrap();
        assert!(s.search_names(sp.id, "declar", 10).unwrap().is_empty());
        assert_eq!(s.search_names(sp.id, "ete", 10).unwrap().len(), 1);
        // deleting the folder takes its content out of the results
        s.commit_delete(&sp, &rel("Taxes"), &Base::Any, &a).unwrap();
        assert!(s.search_names(sp.id, "ete", 10).unwrap().is_empty());
        assert!(s.search_names(sp.id, "taxes", 10).unwrap().is_empty());
        assert_eq!(s.names_inconsistent().unwrap(), 0);
        // restoring brings them back
        let t = s.trash_list(sp.id).unwrap();
        s.restore_trash(&sp, t[0].0, &a).unwrap();
        assert_eq!(s.search_names(sp.id, "ete", 10).unwrap().len(), 1);
        assert_eq!(s.search_names(sp.id, "taxes", 10).unwrap().len(), 1);
        assert_eq!(s.names_inconsistent().unwrap(), 0);
    }

    #[test]
    fn only_the_spaces_the_caller_names_are_searched() {
        let (_b, s, alice) = mk();
        let bob = s
            .add_space("personal-bob", "personal", "bob", "main", None)
            .unwrap();
        put(&s, &alice, "shared-name.txt", b"a", &Base::Any).unwrap();
        put(&s, &bob, "shared-name.txt", b"b", &Base::Any).unwrap();
        put(&s, &bob, "bob-secret.txt", b"b", &Base::Any).unwrap();
        let only_alice = s.search_names_in(&[alice.id], "name", 10, None).unwrap();
        assert_eq!(only_alice.len(), 1);
        assert_eq!(only_alice[0].space, alice.id);
        assert!(
            s.search_names_in(&[alice.id], "secret", 10, None)
                .unwrap()
                .is_empty()
        );
        assert_eq!(
            s.search_names_in(&[alice.id, bob.id], "name", 10, None)
                .unwrap()
                .len(),
            2
        );
        // the space filter is applied before the limit: bob's rows cannot crowd alice's out
        for i in 0..30 {
            put(&s, &bob, &format!("aaa-{i}.txt"), b"x", &Base::Any).unwrap();
        }
        put(&s, &alice, "zzz-aaa.txt", b"x", &Base::Any).unwrap();
        assert_eq!(
            s.search_names_in(&[alice.id], "aaa", 5, None)
                .unwrap()
                .len(),
            1
        );
    }

    #[test]
    fn a_database_from_before_v3_gets_its_keys_and_a_rebuild_keeps_them() {
        let base = crate::testutil::tmpdir("names-mig");
        {
            let s =
                Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
            let sp = s
                .add_space("personal-alice", "personal", "alice", "main", None)
                .unwrap();
            put(&s, &sp, "R\u{e9}sum\u{e9}.txt", b"x", &Base::Any).unwrap();
            // make it look like a v2 database: no keys, no version marker
            let c = s.writer().unwrap();
            c.execute("UPDATE item SET search_key=NULL", []).unwrap();
            c.execute("DELETE FROM meta WHERE k='search_key_version'", [])
                .unwrap();
        }
        let s = Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        let sp = s.space("personal-alice").unwrap();
        assert_eq!(s.names_inconsistent().unwrap(), 0);
        assert_eq!(s.search_names(sp.id, "resume", 10).unwrap().len(), 1);
        // a rebuild from the tree recreates the keys through the scanner
        let (s2, _r) =
            crate::maint::rebuild(vec![("main".into(), base.clone())], StoreConfig::default())
                .unwrap();
        let sp2 = s2.space("personal-alice").unwrap();
        assert_eq!(s2.names_inconsistent().unwrap(), 0);
        assert_eq!(s2.search_names(sp2.id, "RESUME", 10).unwrap().len(), 1);
    }

    #[test]
    fn a_folder_is_read_one_page_at_a_time_in_name_order() {
        let (_b, s, sp) = mk();
        for n in ["b.txt", "A.txt", "c.txt", "\u{e9}.txt", "d.txt"] {
            put(&s, &sp, n, b"x", &Base::Any).unwrap();
        }
        let mut seen = Vec::new();
        let mut after: Option<String> = None;
        loop {
            let page = s
                .children_page(sp.id, sp.root_item, after.as_deref(), 2, None)
                .unwrap();
            if page.is_empty() {
                break;
            }
            seen.extend(names(&page));
            after = page.last().map(|m| m.name.clone());
        }
        assert_eq!(seen, ["A.txt", "b.txt", "c.txt", "d.txt", "\u{e9}.txt"]);
        let t = Cancel::new();
        t.cancel();
        assert!(
            s.children_page(sp.id, sp.root_item, None, 2, Some(&t))
                .is_err()
        );
    }

    #[test]
    fn a_cancelled_search_never_runs_and_is_not_a_result() {
        let (_b, s, sp) = mk();
        put(&s, &sp, "a.txt", b"x", &Base::Any).unwrap();
        let t = Cancel::new();
        t.cancel();
        assert!(s.search_names_in(&[sp.id], "a", 10, Some(&t)).is_err());
        // the store is fine afterwards
        assert_eq!(s.search_names(sp.id, "a", 10).unwrap().len(), 1);
    }

    /// Benchmark on a synthetic tree (`cargo test --release -p eri-files-core bench_names -- --ignored
    /// --nocapture`). Rows are inserted straight into SQLite (no files), over 4 spaces, 5% deleted.
    #[test]
    #[ignore = "benchmark: run by hand in release mode"]
    fn bench_names() {
        use std::time::Instant;
        let n: usize = std::env::var("BENCH_N")
            .ok()
            .and_then(|v| v.parse().ok())
            .unwrap_or(200_000);
        let base = crate::testutil::tmpdir("names-bench");
        let s = Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        let mut ids = Vec::new();
        for i in 0..4 {
            ids.push(
                s.add_space(
                    &format!("space-{i}"),
                    "personal",
                    &format!("u{i}"),
                    "main",
                    None,
                )
                .unwrap(),
            );
        }
        let words = [
            "invoice",
            "report",
            "d\u{e9}claration",
            "photo",
            "contract",
            "budget",
            "meeting",
            "r\u{e9}sum\u{e9}",
            "scan",
            "notes",
            "tax",
            "holiday",
            "Stra\u{df}e",
            "project",
            "draft",
        ];
        let exts = ["pdf", "txt", "jpg", "md", "docx"];
        let t = Instant::now();
        {
            let mut c = s.writer().unwrap();
            let tx = c.transaction().unwrap();
            {
                let mut ins = tx
                    .prepare(
                        "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir,deleted) VALUES(?1,?2,?3,?4,?5,?6,0,?7)",
                    )
                    .unwrap();
                let mut x: u64 = 0x9e37_79b9_7f4a_7c15;
                for i in 0..n {
                    x ^= x << 13;
                    x ^= x >> 7;
                    x ^= x << 17;
                    let sp = &ids[i % 4];
                    let w1 = words[(x % 15) as usize];
                    let w2 = words[((x >> 8) % 15) as usize];
                    let name = format!(
                        "{} {} {} {}.{}",
                        w1,
                        w2,
                        i,
                        2000 + (x >> 20) % 27,
                        exts[((x >> 16) % 5) as usize]
                    );
                    let uid = (i as u128 + 1).to_be_bytes();
                    ins.execute(rusqlite::params![
                        uid.as_slice(),
                        sp.id,
                        sp.root_item,
                        name,
                        crate::names::name_key(&name),
                        search_key(&name),
                        i64::from((x >> 40).is_multiple_of(20))
                    ])
                    .unwrap();
                }
            }
            tx.commit().unwrap();
        }
        println!("BENCH insert {n} rows: {:?}", t.elapsed());
        let all: Vec<i64> = ids.iter().map(|s| s.id).collect();
        let queries = [
            "e",
            "inv",
            "declaration",
            "resume 12",
            "strasse",
            "xyzzy",
            "report draft 19",
            "2026.pdf",
        ];
        let run = |label: &str, f: &dyn Fn(&str) -> usize| {
            for q in queries {
                let mut v = Vec::new();
                let mut hits = 0;
                for _ in 0..15 {
                    let t = Instant::now();
                    hits = f(q);
                    v.push(t.elapsed().as_secs_f64() * 1000.0);
                }
                v.sort_by(f64::total_cmp);
                println!(
                    "BENCH {label:<22} q={q:<16} hits={hits:<3} p50={:>7.2}ms p95={:>7.2}ms",
                    v[7], v[13]
                );
            }
        };
        let e2e = |spaces: &[i64], q: &str| {
            let hits = s.search_names_in(spaces, q, 50, None).unwrap();
            for m in &hits {
                let _ = s.path_of(m.id);
            }
            hits.len()
        };
        run("index, 1 space", &|q| e2e(&all[..1], q));
        run("index, 4 spaces", &|q| e2e(&all, q));
        // the baseline F1 used: LIKE over name_key, no index on it
        run("old LIKE name_key", &|q| {
            let k = crate::names::name_key(q);
            s.read(|c| {
                let mut st = c.prepare(&format!(
                    "SELECT {ITEM_COLS} FROM item WHERE space=?1 AND deleted=0 AND parent<>0 AND name_key LIKE ?2 ORDER BY name LIMIT 50"
                ))?;
                Ok(st.query_map(rusqlite::params![all[0], format!("%{k}%")], row_meta)?.count())
            })
            .unwrap()
        });
        s.writer()
            .unwrap()
            .execute_batch("DROP INDEX item_search")
            .unwrap();
        run("no index, 1 space", &|q| e2e(&all[..1], q));
    }

    /// `cargo test --release -p eri-files-core bench_listing -- --ignored --nocapture`: one folder with
    /// 50,000 children among 150,000 other rows; a page of 500 at the start, middle and end.
    #[test]
    #[ignore = "benchmark: run by hand in release mode"]
    fn bench_listing() {
        use std::time::Instant;
        let base = crate::testutil::tmpdir("list-bench");
        let s = Store::open(vec![("main".into(), base.clone())], StoreConfig::default()).unwrap();
        let sp = s
            .add_space("space-0", "personal", "u0", "main", None)
            .unwrap();
        let big;
        {
            let mut c = s.writer().unwrap();
            let tx = c.transaction().unwrap();
            tx.execute(
                "INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir) VALUES(x'ff',?1,?2,'big','big','big',1)",
                rusqlite::params![sp.id, sp.root_item],
            )
            .unwrap();
            big = tx.last_insert_rowid();
            {
                let mut ins = tx
                .prepare("INSERT INTO item(uid,space,parent,name,name_key,search_key,is_dir) VALUES(?1,?2,?3,?4,?4,?4,0)")
                .unwrap();
                for i in 0..200_000_i64 {
                    let parent = if i % 4 == 0 { big } else { sp.root_item };
                    ins.execute(rusqlite::params![
                        (i as u128 + 1).to_be_bytes().as_slice(),
                        sp.id,
                        parent,
                        format!("f{i:07}.txt")
                    ])
                    .unwrap();
                }
            }
            tx.commit().unwrap();
        }
        let plan: String = s
            .read(|c| {
                let mut st = c.prepare(
                    "EXPLAIN QUERY PLAN SELECT id FROM item WHERE space=1 AND parent=2 AND deleted=0 AND (NULL IS NULL OR name_key>NULL) ORDER BY name_key LIMIT 500",
                )?;
                let v: Vec<String> = st
                    .query_map([], |r| r.get::<_, String>(3))?
                    .collect::<std::result::Result<_, _>>()?;
                Ok(v.join(" | "))
            })
            .unwrap();
        println!("BENCH plan: {plan}");
        for (label, after) in [
            ("start", None),
            ("middle", Some("f0100000.txt")),
            ("end", Some("f0199990.txt")),
        ] {
            let mut v = Vec::new();
            for _ in 0..15 {
                let t = Instant::now();
                let p = s.children_page(sp.id, big, after, 500, None).unwrap();
                assert!(!p.is_empty());
                v.push(t.elapsed().as_secs_f64() * 1000.0);
            }
            v.sort_by(f64::total_cmp);
            println!(
                "BENCH page(500) {label:<7} p50={:.2}ms p95={:.2}ms",
                v[7], v[13]
            );
        }
        let t = Instant::now();
        let all = s.children(big).unwrap();
        println!(
            "BENCH old children() whole folder ({} rows): {:?}",
            all.len(),
            t.elapsed()
        );
    }
}
