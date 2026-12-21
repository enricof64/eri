// SPDX-License-Identifier: MPL-2.0
//! `eri-pg` against a real, throwaway Postgres whose schema was built by the Python migration
//! runner (`packages/brain_core/db/migrate.py`). Set `ERI_PG_TEST_DSN` to its DSN; without it the
//! test says so and does nothing, so the default `cargo test` never needs a database.
//!
//! All data is invented (the golden `registries.json`). The test inserts and TRUNCATEs: it refuses
//! to start unless `brain_users` and `mcp_tokens` are empty, so a database that holds anything is
//! left alone.

use std::path::PathBuf;

use eri_authz::registry::Registry;
use eri_authz::spaces::{SpaceRequest, resolve_active_space, space_scope_ids};
use eri_authz::tokens::{TokenRow, hash_token, verdict};
use eri_pg::{
    PoolConfig, SessionStore, check_schema, front_door_lookup, load_registry, pool, token_row,
};
use serde_json::Value;
use tokio_postgres::Client;

const NOW_MICROS: i128 = 1_796_083_200_000_000;

/// The tests of this file share one database and one pair of session tables (CREATE TABLE IF NOT
/// EXISTS also races with itself): they take this lock first and count only their own session ids.
static DB_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

fn world() -> Value {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/registries.json");
    serde_json::from_str(&std::fs::read_to_string(p).expect("registries.json")).expect("json")
}

fn st(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}

fn st_i(cols: &[Value], i: usize) -> Option<String> {
    cols.get(i).and_then(Value::as_str).map(str::to_string)
}

const DDL: &[&str] = &[
    "CREATE TABLE IF NOT EXISTS brain_impersonation (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, admin TEXT NOT NULL, target TEXT NOT NULL, started_at DOUBLE PRECISION NOT NULL, last_seen DOUBLE PRECISION NOT NULL, hard_expires_at DOUBLE PRECISION NOT NULL, ended_at DOUBLE PRECISION, end_reason TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS brain_admin_audit (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(), actor TEXT NOT NULL, via TEXT NOT NULL DEFAULT '', target TEXT NOT NULL, action TEXT NOT NULL, detail JSONB NOT NULL DEFAULT '{}')",
];

/// Insert a statement; a row the CHECK constraints refuse is recorded, not fatal (such a row only
/// exists in the JSON snapshot, where it is ignored).
async fn try_insert(
    c: &Client,
    refused: &mut Vec<String>,
    what: String,
    sql: &str,
    params: &[&(dyn tokio_postgres::types::ToSql + Sync)],
) {
    if c.execute(sql, params).await.is_err() {
        refused.push(what);
    }
}

/// Load one golden registry into the (empty) tables; returns what the schema refused.
async fn load_fixture(c: &Client, reg: &Value) -> Vec<String> {
    c.batch_execute("TRUNCATE brain_users CASCADE; TRUNCATE brain_user_groups")
        .await
        .expect("clean");
    let mut refused = Vec::new();
    for (uid, u) in reg["users"].as_object().expect("users") {
        let emails: Vec<String> = u["emails"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        try_insert(
            c,
            &mut refused,
            format!("user {uid}"),
            "INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, active, is_admin) VALUES($1,$1,$2,$3,$4,$5,$6)",
            &[uid, &st(u, "kind").unwrap_or_default(), &emails, &u["is_primary"].as_bool().unwrap_or(false), &u["active"].as_bool().unwrap_or(true), &u["is_admin"].as_bool().unwrap_or(false)],
        )
        .await;
    }
    for (uid, u) in reg["users"].as_object().expect("users") {
        if let Some(o) = st(u, "owner_id") {
            try_insert(
                c,
                &mut refused,
                format!("owner of {uid}"),
                "UPDATE brain_users SET owner_id=$1 WHERE user_id=$2",
                &[&o, uid],
            )
            .await;
        }
    }
    for (uid, gs) in reg["groups"].as_object().expect("groups") {
        for g in gs.as_array().expect("g") {
            try_insert(
                c,
                &mut refused,
                format!("group {uid}"),
                "INSERT INTO brain_user_groups(user_id, shared_id) VALUES($1,$2)",
                &[uid, &g.as_str().expect("g")],
            )
            .await;
        }
    }
    for g in reg["grants"].as_array().expect("grants") {
        let g: Vec<&str> = g
            .as_array()
            .expect("grant")
            .iter()
            .map(|x| x.as_str().unwrap_or(""))
            .collect();
        try_insert(
            c,
            &mut refused,
            format!("grant {}>{} ({})", g[0], g[1], g[2]),
            "INSERT INTO brain_scope_grants(subject, object, mode, granted_by) VALUES($1,$2,$3,$4)",
            &[&g[0], &g[1], &g[2], &g[3]],
        )
        .await;
    }
    for (id, s) in reg["spaces"].as_object().expect("spaces") {
        try_insert(
            c,
            &mut refused,
            format!("space {id}"),
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES($1,$2,$3,$4)",
            &[id, &st(s, "kind"), &st(s, "scope_id"), &st(s, "name")],
        )
        .await;
    }
    for (sid, ms) in reg["space_members"].as_object().expect("members") {
        for (uid, m) in ms.as_object().expect("m") {
            try_insert(
                c,
                &mut refused,
                format!("member {uid} of {sid} (role {})", st(m, "role").unwrap_or_default()),
                "INSERT INTO brain_space_members(space_id, user_id, role, project_scope, expires_at) VALUES($1,$2,$3,$4,$5::text::timestamptz)",
                &[sid, uid, &st(m, "role"), &st(m, "project_scope"), &st(m, "expires_at")],
            )
            .await;
        }
    }
    for (pid, p) in reg["projects"].as_object().expect("projects") {
        try_insert(
            c,
            &mut refused,
            format!("project {pid}"),
            "INSERT INTO brain_projects(id, space_id, slug, name) VALUES($1,$2,$3,$3)",
            &[pid, &st(p, "space_id"), &st(p, "slug")],
        )
        .await;
    }
    for (sid, ms) in reg["space_members"].as_object().expect("members") {
        for (uid, m) in ms.as_object().expect("m") {
            for (pid, role) in m["projects"].as_object().into_iter().flatten() {
                try_insert(
                    c,
                    &mut refused,
                    format!("project member {uid} of {pid} in {sid}"),
                    "INSERT INTO brain_project_members(project_id, user_id, role) VALUES($1,$2,$3)",
                    &[pid, uid, &role.as_str()],
                )
                .await;
            }
        }
    }
    refused
}

/// The registry read from the database behaves like the JSON one (scopes, spaces, e-mails).
fn assert_same_registry(db: &Registry, json: &Registry, label: &str) {
    assert_eq!(db.primary_user(), json.primary_user(), "{label}: primary");
    assert_eq!(
        space_scope_ids(db),
        space_scope_ids(json),
        "{label}: space scopes"
    );
    let people: Vec<&String> = json.users.keys().collect();
    for uid in &people {
        assert_eq!(
            db.expand_scopes(uid),
            json.expand_scopes(uid),
            "{label}: expand_scopes of {uid}"
        );
        assert_eq!(
            db.writable_scopes(uid),
            json.writable_scopes(uid),
            "{label}: writable_scopes of {uid}"
        );
        for e in json.users[*uid].emails.iter().flatten() {
            assert_eq!(db.by_email(e), json.by_email(e), "{label}: by_email");
        }
    }
    let mut resolved = 0;
    for sid in json.spaces.keys() {
        for person in &people {
            let rq = SpaceRequest {
                person,
                requested: sid,
                enabled: true,
                now: Some(NOW_MICROS),
                ..SpaceRequest::default()
            };
            let (a, b) = (
                resolve_active_space(db, &rq),
                resolve_active_space(json, &rq),
            );
            assert_eq!(a.is_ok(), b.is_ok(), "{label}: space {sid} for {person}");
            if let (Ok(Some(a)), Ok(Some(b))) = (&a, &b) {
                assert_eq!(
                    (&a.context, &a.readable, &a.writable),
                    (&b.context, &b.readable, &b.writable),
                    "{label}: {sid} for {person}"
                );
                resolved += 1;
            }
        }
    }
    assert!(
        resolved > 0,
        "{label}: no space resolved: the comparison would prove nothing"
    );
}

#[tokio::test]
async fn the_loaded_registry_and_the_token_rows_give_the_golden_verdicts() {
    let Ok(dsn) = std::env::var("ERI_PG_TEST_DSN") else {
        eprintln!("ERI_PG_TEST_DSN not set: realdb test skipped");
        return;
    };
    let _db = DB_LOCK.lock().await;
    let pool = pool(&PoolConfig {
        dsn,
        max_size: 2,
        statement_timeout_ms: 20_000,
        read_only: false,
    })
    .expect("pool");
    let mut c = pool.get().await.expect("connection");
    check_schema(&c).await.expect("schema from migrate.py");
    // the guard: this test truncates tables, so it only ever runs on an empty database
    let busy: i64 = c
        .query_one(
            "SELECT (SELECT count(*) FROM brain_users) + (SELECT count(*) FROM mcp_tokens)",
            &[],
        )
        .await
        .expect("guard")
        .get(0);
    assert_eq!(
        busy, 0,
        "refusing to run: this database holds users or tokens, it is not a throwaway one"
    );
    for s in DDL {
        c.batch_execute(s).await.expect("ddl");
    }

    let w = world();
    // ── tokens, inserted once (names are UNIQUE in mcp_tokens) ──
    let mut token_cols: Vec<(String, Vec<Value>)> = Vec::new();
    for (i, (tok, row)) in w["token_rows"]
        .as_object()
        .expect("rows")
        .iter()
        .enumerate()
    {
        let Some(mut cols) = row.as_array().cloned() else {
            continue;
        };
        if tok.chars().count() > 512 || !cols.get(1).is_some_and(Value::is_string) {
            continue;
        }
        cols.resize(6, Value::Null);
        let name = format!("{}-{i}", cols[0].as_str().unwrap_or("t"));
        cols[0] = Value::String(name.clone());
        let caps: Option<Vec<String>> = cols[5].as_array().map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        });
        c.execute(
            "INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by, space_id, project_id, capabilities) VALUES($1,$2,'x',$3,$4,$5,$6,$7)",
            &[&name, &hash_token(tok), &st_i(&cols, 1), &st_i(&cols, 3).unwrap_or_default(), &st_i(&cols, 2), &st_i(&cols, 4), &caps],
        )
        .await
        .expect("token");
        token_cols.push((tok.clone(), cols));
    }
    assert!(
        token_cols.len() > 40,
        "the token fixtures were read ({})",
        token_cols.len()
    );

    for name in ["base", "members"] {
        let reg_json = &w["registries"][name];
        let refused = load_fixture(&c, reg_json).await;
        println!(
            "registry {name}: rows the schema refused (kept out of the database): {refused:?}"
        );
        let json_reg: Registry = serde_json::from_value(reg_json.clone()).expect("registry json");

        for session in ["default", "other-datestyle-and-timezone"] {
            if session != "default" {
                // a session that prints dates differently must not change one verdict
                c.batch_execute("SET DateStyle = 'SQL, DMY'; SET TimeZone = 'Asia/Kolkata'")
                    .await
                    .expect("set");
            }
            let db_reg = load_registry(&c, "owner").await.expect("load_registry");
            assert_same_registry(&db_reg, &json_reg, &format!("{name}/{session}"));
            for (i, (tok, cols)) in token_cols.iter().enumerate() {
                let want_row = TokenRow { cols: cols.clone() };
                let got = token_row(&c, &hash_token(tok), false)
                    .await
                    .expect("row")
                    .expect("live token");
                for enabled in [false, true] {
                    let (a, b) = (
                        verdict(Some(&got), &db_reg, enabled, "owner", Some(NOW_MICROS)),
                        verdict(
                            Some(&want_row),
                            &json_reg,
                            enabled,
                            "owner",
                            Some(NOW_MICROS),
                        ),
                    );
                    assert_eq!(
                        a, b,
                        "{name}/{session}: verdict of token #{i} (spaces {enabled})"
                    );
                }
            }
        }
        c.batch_execute("RESET DateStyle; RESET TimeZone")
            .await
            .expect("reset");
    }

    assert!(
        token_row(&c, &hash_token("sbmcp_nope"), false)
            .await
            .expect("row")
            .is_none()
    );
    let h = hash_token("sbmcp_fd_capture");
    c.execute("INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, capabilities) VALUES('cap',$1,'x','bob',ARRAY['code.capture'])", &[&h]).await.expect("cap token");
    let l = front_door_lookup(&c, &h)
        .await
        .expect("lookup")
        .expect("live");
    assert_eq!(
        (l.user_scope.as_deref(), l.capabilities),
        (Some("bob"), Some(vec!["code.capture".to_string()]))
    );
    // the statement that stamps last_used_at also returns the row
    let touched = token_row(&c, &h, true).await.expect("touch").expect("live");
    assert_eq!(touched.cols[1], Value::String("bob".into()));
    let stamped: bool = c
        .query_one(
            "SELECT last_used_at IS NOT NULL FROM mcp_tokens WHERE token_hash=$1",
            &[&h],
        )
        .await
        .expect("stamp")
        .get(0);
    assert!(stamped);

    // the lookup uses the unique index on token_hash (§5.6)
    c.batch_execute("SET enable_seqscan = off")
        .await
        .expect("set");
    c.batch_execute(&format!("PREPARE tq(text) AS {}", eri_pg::TOKEN_READ_SQL))
        .await
        .expect("prepare");
    let plan: Vec<String> = c
        .query("EXPLAIN EXECUTE tq('x')", &[])
        .await
        .expect("explain")
        .iter()
        .map(|r| r.get::<_, String>(0))
        .collect();
    let text = plan.join("\n");
    assert!(
        text.contains("mcp_tokens_token_hash_key"),
        "token lookup must use the token_hash index:\n{text}"
    );

    // ── impersonation sessions ──
    let store = SessionStore::default();
    let hs = hash_token("imp_live");
    c.execute("INSERT INTO brain_impersonation(id, token_hash, admin, target, started_at, last_seen, hard_expires_at) VALUES('s1',$1,'alice','bob',1000,1000,100000)", &[&hs]).await.expect("session");
    let live = store
        .verify(&mut c, "imp_live", "alice", 1500.0)
        .await
        .expect("verify")
        .expect("live session");
    assert_eq!(
        (live.target.as_str(), live.session_id.as_str()),
        ("bob", "s1")
    );
    assert!(
        store
            .verify(&mut c, "imp_live", "bob", 1500.0)
            .await
            .expect("verify")
            .is_none(),
        "only its own admin"
    );
    assert!(
        store
            .verify(&mut c, "imp_unknown", "alice", 1500.0)
            .await
            .expect("verify")
            .is_none()
    );
    assert!(
        store
            .verify(&mut c, "imp_live", "alice", 1500.0 + 3700.0)
            .await
            .expect("verify")
            .is_none(),
        "idle window"
    );
    let ended: Option<String> = c
        .query_one(
            "SELECT end_reason FROM brain_impersonation WHERE id='s1' AND ended_at IS NOT NULL",
            &[],
        )
        .await
        .expect("ended")
        .get(0);
    assert_eq!(ended.as_deref(), Some("idle"));
    let audits: i64 = c
        .query_one(
            "SELECT count(*) FROM brain_admin_audit WHERE action='impersonation.end' AND detail->>'session'='s1'",
            &[],
        )
        .await
        .expect("audit")
        .get(0);
    assert_eq!(audits, 1);
    assert!(
        store
            .verify(&mut c, "imp_live", "alice", 1500.0)
            .await
            .expect("verify")
            .is_none(),
        "an ended session stays ended"
    );
}

/// The two tables the session store touches, nothing else: this test runs on a bare throwaway
/// Postgres (no migrations) as well as on a migrated one, and never touches users or tokens. Its
/// sessions have their own ids (`out-1`, `out-2`); it clears those and nothing else, and counts
/// only those.
#[tokio::test]
async fn a_session_ended_during_an_outage_is_closed_once_by_its_own_administrator() {
    let Ok(dsn) = std::env::var("ERI_PG_TEST_DSN") else {
        eprintln!("ERI_PG_TEST_DSN not set: realdb test skipped");
        return;
    };
    let _db = DB_LOCK.lock().await;
    let pool = pool(&PoolConfig {
        dsn,
        max_size: 2,
        statement_timeout_ms: 20_000,
        read_only: false,
    })
    .expect("pool");
    let mut c = pool.get().await.expect("connection");
    for s in DDL {
        c.batch_execute(s).await.expect("ddl");
    }
    c.batch_execute("DELETE FROM brain_admin_audit WHERE detail->>'session' IN ('out-1','out-2'); DELETE FROM brain_impersonation WHERE id IN ('out-1','out-2')")
        .await
        .expect("clear own rows");

    let (store, h) = (SessionStore::default(), hash_token("outage_tok"));
    c.execute("INSERT INTO brain_impersonation(id, token_hash, admin, target, started_at, last_seen, hard_expires_at) VALUES('out-1',$1,'alice','bob',1000,1000,100000)", &[&h]).await.expect("session");
    // another administrator naming the token closes nothing, and the entry is "done"
    store
        .end_after_outage(&mut c, &h, "carol", 2000.0)
        .await
        .expect("mismatch");
    let open: i64 = c
        .query_one(
            "SELECT count(*) FROM brain_impersonation WHERE id='out-1' AND ended_at IS NULL",
            &[],
        )
        .await
        .expect("open")
        .get(0);
    assert_eq!(open, 1);
    // the owner closes it, with the end audit row flagged as closed after the outage
    store
        .end_after_outage(&mut c, &h, "alice", 2000.0)
        .await
        .expect("close");
    let (reason, detail): (String, String) = {
        let r = c
            .query_one(
                "SELECT s.end_reason, a.detail::text FROM brain_impersonation s, brain_admin_audit a WHERE s.id='out-1' AND a.action='impersonation.end' AND a.detail->>'session'='out-1'",
                &[],
            )
            .await
            .expect("closed");
        (r.get(0), r.get(1))
    };
    assert_eq!(reason, "exit");
    let d: Value = serde_json::from_str(&detail).expect("detail");
    assert_eq!(d["closed_after_store_outage"], Value::Bool(true));
    assert_eq!(d["seconds"], Value::from(1000));
    assert_eq!(d["session"], Value::from("out-1"));
    // and again, or for a token nobody knows: nothing happens, no second audit row
    store
        .end_after_outage(&mut c, &h, "alice", 2100.0)
        .await
        .expect("again");
    store
        .end_after_outage(&mut c, &hash_token("nobody"), "alice", 2100.0)
        .await
        .expect("unknown");
    let audits: i64 = c
        .query_one(
            "SELECT count(*) FROM brain_admin_audit WHERE action='impersonation.end' AND detail->>'session' IN ('out-1','out-2')",
            &[],
        )
        .await
        .expect("audits")
        .get(0);
    assert_eq!(audits, 1);

    // flush_pending: the entries it closes are forgotten, the lock is free afterwards
    c.execute("INSERT INTO brain_impersonation(id, token_hash, admin, target, started_at, last_seen, hard_expires_at) VALUES('out-2',$1,'alice','bob',1000,1000,100000)", &[&hash_token("second")]).await.expect("session 2");
    let pending = std::sync::Mutex::new(eri_authz::outage_end::PendingEnds::default());
    let admin = eri_authz::Actor {
        user_id: "alice".into(),
        is_admin: true,
        via: "oidc".into(),
        ..Default::default()
    };
    pending.lock().expect("lock").note_end(&admin, "second");
    store.flush_pending(&pending, &mut c, 3000.0).await;
    assert!(pending.lock().expect("lock").is_empty());
    let closed: i64 = c
        .query_one(
            "SELECT count(*) FROM brain_impersonation WHERE id IN ('out-1','out-2') AND ended_at IS NOT NULL",
            &[],
        )
        .await
        .expect("closed")
        .get(0);
    assert_eq!(closed, 2);
}
