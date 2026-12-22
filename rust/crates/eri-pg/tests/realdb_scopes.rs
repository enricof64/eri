// SPDX-License-Identifier: MPL-2.0
//! The grants reader against a real, throwaway Postgres whose schema was built by the Python
//! migration runner. Set `ERI_PG_TEST_DSN`; without it the test says so and does nothing, so the
//! default `cargo test` (and CI, which has no database) never needs one.
//!
//! Its own test binary: `realdb.rs` leaves its fixture users behind, so the guard below lets this
//! one run on a database that holds nothing but golden-fixture users.
//!
//! Every world of `shared/authz-golden/scopes.jsonl` (invented data) is loaded into the tables
//! (booleans coerced the way Python reads them: a column cannot hold `"yes"` or `1`) and
//! `load_scope_snapshot` reads it back. Three checks:
//!
//! 1. the grants come back as the raw rows, in database order (`ORDER BY subject, mode, object`);
//! 2. every read-only query of the file gives the same answer on that snapshot as on one put
//!    together by hand from independent reads, so the transaction and the row mapping add and lose
//!    nothing, whatever the world holds;
//! 3. where the tables hold the world exactly (a handful: the generator mostly writes cells a
//!    column cannot), the answers are the Python ones from the file, up to the database order of
//!    the grants and the display name (the golden registries have none).

use std::path::PathBuf;
use std::task::Poll;

use eri_authz::scopes::{Grant, Snapshot};
use eri_pg::scopes::{load_grants, load_scope_snapshot};
use eri_pg::{PoolConfig, check_schema, pool};
use serde_json::{Value, json};
use tokio_postgres::Client;

fn dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../shared/authz-golden")
}

fn arg(a: &[Value], i: usize) -> &str {
    a.get(i).and_then(Value::as_str).unwrap_or("")
}

/// The read-only questions of the file (the statement builders do not touch the database).
fn ask(s: &Snapshot, f: &str, a: &[Value]) -> Option<Value> {
    let gj = |v: Vec<&Grant>| json!(v.iter().map(|g| g.as_json(None)).collect::<Vec<_>>());
    Some(match f {
        "scopes_of" => json!(s.scopes_of(arg(a, 0))),
        "merge_scopes" => json!(s.merge_scopes(arg(a, 0))),
        "memberships" => json!(s.memberships(arg(a, 0))),
        "expand_scopes" => json!(s.expand_scopes(arg(a, 0))),
        "writable_of" => json!(s.writable_of(arg(a, 0))),
        "readable_of" => json!(s.readable_of(arg(a, 0))),
        "owner_of" => json!(s.owner_of(arg(a, 0))),
        "is_active" => json!(s.is_active(arg(a, 0))),
        "is_admin" => json!(s.is_admin(arg(a, 0))),
        "visible_users" => json!(s.visible_users(arg(a, 0))),
        "can_read" => json!(s.can_read(arg(a, 0), arg(a, 1))),
        "relation" => json!(s.relation(arg(a, 0), arg(a, 1))),
        "outgoing" => gj(s.outgoing(arg(a, 0), a.get(1).and_then(Value::as_str))),
        "incoming" => gj(s.incoming(arg(a, 0), a.get(1).and_then(Value::as_str))),
        _ => return None,
    })
}

/// Can the tables hold this registry as it is? The generator also writes cells a boolean column
/// cannot (`"active": "yes"`, `1`, `""`), a `null` kind, `null` display names: those worlds test
/// Python's tolerance and are replayed by `scopes_golden.rs`, not here.
fn representable(reg: &Value) -> bool {
    let Some(users) = reg.get("users").and_then(Value::as_object) else {
        return false;
    };
    users.iter().all(|(k, u)| {
        let b = |f: &str| u.get(f).is_none_or(Value::is_boolean);
        let s = |f: &str| u.get(f).is_some_and(Value::is_string);
        let emails = u
            .get("emails")
            .is_none_or(|e| e.as_array().is_some_and(|a| a.iter().all(Value::is_string)));
        u.get("user_id")
            .is_none_or(|i| i.as_str() == Some(k.as_str()))
            && *k == k.trim().to_lowercase()
            && b("active")
            && u.get("active").is_some()
            && b("is_admin")
            && b("is_primary")
            && s("kind")
            && u.get("display_name").is_none_or(Value::is_string)
            && emails
            && u.get("owner_id")
                .is_none_or(|o| o.is_null() || o.is_string())
    })
}

fn st(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}

/// Load a world; returns how many rows the schema refused.
async fn load_world(c: &Client, reg: &Value, grants: &[Value]) -> usize {
    c.batch_execute(
        "TRUNCATE brain_users CASCADE; TRUNCATE brain_user_groups; TRUNCATE brain_scope_grants",
    )
    .await
    .expect("clean");
    let mut refused = 0;
    let users = reg
        .get("users")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();
    for (uid, u) in &users {
        let emails: Vec<String> = u["emails"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        // display_name is a distinct, recognisable value: the test would see a wrong column
        let dn = format!("Name of {uid}");
        let flag = |f: &str| match u.get(f) {
            Some(Value::Bool(b)) => *b,
            Some(Value::Number(n)) => n.as_f64().is_some_and(|x| x != 0.0),
            Some(Value::String(t)) => !t.is_empty(),
            _ => false,
        };
        let r = c.execute(
            "INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, active, is_admin) VALUES($1,$2,$3,$4,$5,$6,$7)",
            &[uid, &dn, &st(u, "kind").unwrap_or_default(), &emails, &flag("is_primary"), &flag("active"), &flag("is_admin")],
        )
        .await;
        refused += usize::from(r.is_err());
    }
    for (uid, u) in &users {
        if let Some(o) = st(u, "owner_id") {
            let r = c
                .execute(
                    "UPDATE brain_users SET owner_id=$1 WHERE user_id=$2",
                    &[&o, uid],
                )
                .await;
            refused += usize::from(r.is_err());
        }
    }
    for (uid, gs) in reg
        .get("groups")
        .and_then(Value::as_object)
        .into_iter()
        .flatten()
    {
        for g in gs.as_array().into_iter().flatten() {
            let r = c
                .execute(
                    "INSERT INTO brain_user_groups(user_id, shared_id) VALUES($1,$2)",
                    &[uid, &g.as_str().unwrap_or("")],
                )
                .await;
            refused += usize::from(r.is_err());
        }
    }
    for g in grants {
        let cells: Vec<Option<String>> = match g {
            Value::Array(a) => (0..4)
                .map(|i| a.get(i).and_then(Value::as_str).map(str::to_string))
                .collect(),
            Value::Object(m) => ["subject", "object", "mode", "granted_by"]
                .iter()
                .map(|k| m.get(*k).and_then(Value::as_str).map(str::to_string))
                .collect(),
            _ => {
                refused += 1;
                continue;
            }
        };
        let r = c.execute(
            "INSERT INTO brain_scope_grants(subject, object, mode, granted_by) VALUES($1,$2,$3,$4)",
            &[&cells[0], &cells[1], &cells[2], &cells[3]],
        )
        .await;
        refused += usize::from(r.is_err());
    }
    refused
}

#[tokio::test]
async fn the_snapshot_read_from_postgres_equals_what_the_tables_hold() {
    let Ok(dsn) = std::env::var("ERI_PG_TEST_DSN") else {
        eprintln!("ERI_PG_TEST_DSN not set: realdb_scopes test skipped");
        return;
    };
    let p = pool(&PoolConfig {
        dsn,
        max_size: 2,
        statement_timeout_ms: 20_000,
        read_only: false,
    })
    .expect("pool");
    let c = p.get().await.expect("connection");
    check_schema(&c).await.expect("schema from migrate.py");
    let registries: Value = serde_json::from_str(
        &std::fs::read_to_string(dir().join("registries.json")).expect("registries.json"),
    )
    .unwrap();
    let text = std::fs::read_to_string(dir().join("scopes.jsonl")).expect("scopes.jsonl");

    // the guard: this test truncates `brain_users` (and what hangs from it: 27 tables). It runs only
    // when the table holds nothing or only ids that appear in the golden fixtures (what `realdb.rs`
    // leaves behind) AND `mcp_tokens` holds no token that realdb.rs did not write: the golden ids
    // are alice, bob, family, root, so a developer's seeded database could match the first test
    // alone; a database with any other user or a real token prefix is somebody's, and is left alone
    let mut known: std::collections::HashSet<String> = std::collections::HashSet::new();
    let mut collect = |v: &Value| {
        for (k, u) in v
            .get("users")
            .and_then(Value::as_object)
            .into_iter()
            .flatten()
        {
            known.insert(k.clone());
            if let Some(i) = u.get("user_id").and_then(Value::as_str) {
                known.insert(i.to_string());
            }
        }
    };
    for r in registries["registries"].as_object().unwrap().values() {
        collect(r);
    }
    for line in text.lines().filter(|l| !l.is_empty()) {
        collect(&serde_json::from_str::<Value>(line).unwrap()["registry"]);
    }
    let strangers: Vec<String> = c
        .query("SELECT user_id FROM brain_users", &[])
        .await
        .expect("guard")
        .iter()
        .map(|r| r.get::<_, String>(0))
        .filter(|u| !known.contains(u))
        .collect();
    // and a database somebody uses has tokens with real prefixes: `realdb.rs` writes `'x'` only
    let real_tokens: i64 = c
        .query_one(
            "SELECT count(*) FROM mcp_tokens WHERE token_prefix <> 'x'",
            &[],
        )
        .await
        .expect("guard")
        .get(0);
    assert_eq!(
        real_tokens, 0,
        "refusing to run: mcp_tokens holds tokens that realdb.rs did not write, this is not a throwaway database"
    );
    let (users, left_by_realdb): (i64, i64) = {
        let r = c
            .query_one(
                "SELECT (SELECT count(*) FROM brain_users), (SELECT count(*) FROM mcp_tokens WHERE token_prefix = 'x')",
                &[],
            )
            .await
            .expect("guard");
        (r.get(0), r.get(1))
    };
    assert!(
        users == 0 || left_by_realdb > 0,
        "refusing to run: brain_users holds users and mcp_tokens holds none of the fixture tokens realdb.rs leaves, this is somebody's database"
    );
    assert!(
        strangers.is_empty(),
        "refusing to run: brain_users holds {} user(s) that are not golden fixtures, this is not a throwaway database",
        strangers.len()
    );
    let (mut worlds, mut clean, mut queries, mut order_only, mut same_world, mut bad) =
        (0, 0, 0, 0, 0, Vec::new());
    for line in text.lines().filter(|l| !l.is_empty()) {
        let w: Value = serde_json::from_str(line).unwrap();
        let name = w["name"].as_str().unwrap().to_string();
        let reg_json = match w.get("ref").and_then(Value::as_str) {
            Some(r) => registries["registries"][r].clone(),
            None => w["registry"].clone(),
        };
        if reg_json.as_object().is_none_or(|o| o.is_empty()) {
            continue;
        }
        let grants = w["grants"].as_array().unwrap();
        let whole = representable(&reg_json);
        let refused = load_world(&c, &reg_json, grants).await;
        worlds += 1;

        // 1. the reader against an independent raw read of the same tables
        let db_grants = load_grants(&c).await.expect("grants");
        let raw: Vec<Value> = c
            .query(
                "SELECT subject, object, mode, granted_by FROM brain_scope_grants ORDER BY subject, mode, object",
                &[],
            )
            .await
            .expect("raw")
            .iter()
            .map(|r| {
                json!([r.get::<_, Option<String>>(0), r.get::<_, Option<String>>(1), r.get::<_, Option<String>>(2), r.get::<_, Option<String>>(3)])
            })
            .collect();
        let want: Vec<Grant> = raw.iter().map(|r| Grant::parse(r).unwrap()).collect();
        assert_eq!(db_grants, want, "{name}: the grants reader");

        let snap = load_scope_snapshot(&p, "").await.expect("snapshot");
        // the connection is usable and outside any transaction afterwards
        c.batch_execute("SELECT 1").await.expect("clean session");

        // 2. display names come from the column, not from the id
        for (uid, row) in reg_json["users"].as_object().unwrap() {
            if *uid != uid.trim().to_lowercase() {
                continue;
            }
            if let Some(u) = snap.user(uid)
                && u.display_name != Some(Value::String(format!("Name of {uid}")))
                && row.is_object()
            {
                bad.push(format!(
                    "{name}: display_name of {uid} = {:?}",
                    u.display_name
                ));
            }
        }

        // 3. the same questions of a snapshot assembled by hand from independent reads (the
        // registry of `load_registry`, the raw grants above, the names): the transaction and the
        // row mapping of the reader must add nothing and lose nothing, whatever the world holds
        let mut reg = eri_pg::load_registry(&c, "").await.expect("registry");
        let names: Vec<(String, Option<String>)> = c
            .query("SELECT user_id, display_name FROM brain_users", &[])
            .await
            .expect("names")
            .iter()
            .map(|r| (r.get(0), r.get(1)))
            .collect();
        eri_pg::scopes::apply_display_names(&mut reg, names);
        let by_hand = Snapshot::new(Some(reg), want.clone());
        for q in w["queries"].as_array().unwrap() {
            let (f, a) = (q[0].as_str().unwrap(), q[1].as_array().unwrap());
            if let (Some(x), Some(y)) = (ask(&snap, f, a), ask(&by_hand, f, a)) {
                same_world += 1;
                if x != y {
                    bad.push(format!("{name}: {f}({a:?}) reader {x} by hand {y}"));
                }
            }
        }

        // 4. Python's answers, when the database kept every row exactly
        if refused > 0 || !whole {
            continue;
        }
        clean += 1;
        for q in w["queries"].as_array().unwrap() {
            let (f, a, expect) = (q[0].as_str().unwrap(), q[1].as_array().unwrap(), &q[2]);
            let Some(got) = ask(&snap, f, a) else {
                continue;
            };
            queries += 1;
            if got == *expect {
                continue;
            }
            // `display_name` is the id in the golden registries; the database holds a marked name
            let same_but_names = f == "visible_users" && strip_names(&got) == strip_names(expect);
            // the grants come back in database order, the file keeps the generator's
            let same_set = same_elements(&got, expect);
            if same_but_names || same_set {
                order_only += 1;
            } else {
                bad.push(format!("{name}: {f}({a:?}) want {expect} got {got}"));
            }
        }
    }
    // a request cancelled while the snapshot is being read (a timeout, a client that left) must not
    // hand the pooled connection back inside the REPEATABLE READ, READ ONLY transaction: the next
    // borrower would read a frozen snapshot and could not run the front door's UPDATE. One
    // connection in the pool, so the next borrower is the one the cancelled read used. The future
    // is polled `n` times (a pause between polls lets the network move) and then dropped.
    let one = pool(&PoolConfig {
        dsn: std::env::var("ERI_PG_TEST_DSN").unwrap(),
        max_size: 1,
        statement_timeout_ms: 20_000,
        read_only: false,
    })
    .expect("pool of one");
    for n in 0..14 {
        let mut fut = Box::pin(load_scope_snapshot(&one, ""));
        let mut finished = false;
        for _ in 0..n {
            if finished {
                break;
            }
            std::future::poll_fn(|cx| {
                finished = fut.as_mut().poll(cx).is_ready();
                Poll::Ready(())
            })
            .await;
            tokio::time::sleep(std::time::Duration::from_micros(300)).await;
        }
        drop(fut);
        let b = one.get().await.expect("the connection comes back");
        let ro: String = b
            .query_one("SELECT current_setting('transaction_read_only')", &[])
            .await
            .expect("the connection answers")
            .get(0);
        assert_eq!(
            ro, "off",
            "after a read cut at poll {n} the connection is still inside a read-only transaction"
        );
    }
    assert!(
        bad.is_empty(),
        "{} differences, first ones:\n{}",
        bad.len(),
        bad.iter().take(15).cloned().collect::<Vec<_>>().join("\n")
    );
    assert!(
        worlds >= 90 && clean >= 2 && same_world > 10_000 && queries > 5,
        "{worlds} worlds, {clean} clean, {queries} queries, {same_world} by-hand"
    );
    println!(
        "scopes realdb: {worlds} worlds, {same_world} queries equal to the by-hand snapshot, {clean} worlds the tables hold exactly: {queries} queries, {order_only} differ only by database order or display name"
    );
}

fn strip_names(v: &Value) -> Value {
    let mut v = v.clone();
    for u in v.as_array_mut().into_iter().flatten() {
        if let Some(o) = u.as_object_mut() {
            o.remove("display_name");
        }
    }
    v
}

fn same_elements(a: &Value, b: &Value) -> bool {
    let (Some(x), Some(y)) = (a.as_array(), b.as_array()) else {
        return false;
    };
    let key = |v: &Value| v.to_string();
    let (mut x, mut y): (Vec<_>, Vec<_>) =
        (x.iter().map(key).collect(), y.iter().map(key).collect());
    x.sort();
    y.sort();
    x == y
}
