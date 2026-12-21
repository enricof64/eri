// SPDX-License-Identifier: MPL-2.0
//! `eri-pg` against a real, throwaway Postgres whose schema was built by the Python migration
//! runner (`packages/brain_core/db/migrate.py`). Set `ERI_PG_TEST_DSN` to its DSN; without it the
//! test says so and does nothing, so the default `cargo test` never needs a database.
//!
//! All data is invented (the golden `registries.json`). NEVER point this at a real database: it
//! inserts and deletes rows.

use std::path::PathBuf;

use eri_authz::registry::Registry;
use eri_authz::spaces::{SpaceRequest, resolve_active_space, space_scope_ids};
use eri_authz::tokens::{TokenRow, hash_token, verdict};
use eri_pg::{
    PoolConfig, SessionStore, check_schema, front_door_lookup, load_registry, pool, token_row,
};
use serde_json::Value;

const NOW_MICROS: i128 = 1_796_083_200_000_000;

fn world() -> Value {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/registries.json");
    serde_json::from_str(&std::fs::read_to_string(p).expect("registries.json")).expect("json")
}

fn st(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(Value::as_str).map(str::to_string)
}

const DDL: &[&str] = &[
    "CREATE TABLE IF NOT EXISTS brain_impersonation (id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, admin TEXT NOT NULL, target TEXT NOT NULL, started_at DOUBLE PRECISION NOT NULL, last_seen DOUBLE PRECISION NOT NULL, hard_expires_at DOUBLE PRECISION NOT NULL, ended_at DOUBLE PRECISION, end_reason TEXT NOT NULL DEFAULT '')",
    "CREATE TABLE IF NOT EXISTS brain_admin_audit (id BIGSERIAL PRIMARY KEY, at TIMESTAMPTZ NOT NULL DEFAULT now(), actor TEXT NOT NULL, via TEXT NOT NULL DEFAULT '', target TEXT NOT NULL, action TEXT NOT NULL, detail JSONB NOT NULL DEFAULT '{}')",
];

#[tokio::test]
async fn the_loaded_registry_and_the_token_rows_give_the_golden_verdicts() {
    let Ok(dsn) = std::env::var("ERI_PG_TEST_DSN") else {
        eprintln!("ERI_PG_TEST_DSN not set: realdb test skipped");
        return;
    };
    let pool = pool(&PoolConfig {
        dsn,
        max_size: 2,
        statement_timeout_ms: 20_000,
        read_only: false,
    })
    .expect("pool");
    let mut c = pool.get().await.expect("connection");
    check_schema(&c).await.expect("schema from migrate.py");
    for s in DDL {
        c.batch_execute(s).await.expect("ddl");
    }
    c.batch_execute("TRUNCATE brain_users CASCADE; TRUNCATE mcp_tokens; TRUNCATE brain_impersonation; TRUNCATE brain_admin_audit").await.expect("clean");

    // ── fixtures: the `base` registry of the golden world ──
    let w = world();
    let base = &w["registries"]["base"];
    for (uid, u) in base["users"].as_object().expect("users") {
        let emails: Vec<String> = u["emails"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            })
            .unwrap_or_default();
        c.execute(
            "INSERT INTO brain_users(user_id, display_name, kind, emails, is_primary, active, is_admin) VALUES($1,$1,$2,$3,$4,$5,$6)",
            &[uid, &st(u, "kind").unwrap_or_default(), &emails, &u["is_primary"].as_bool().unwrap_or(false), &u["active"].as_bool().unwrap_or(true), &u["is_admin"].as_bool().unwrap_or(false)],
        )
        .await
        .expect("user");
    }
    for (uid, u) in base["users"].as_object().expect("users") {
        if let Some(o) = st(u, "owner_id") {
            c.execute(
                "UPDATE brain_users SET owner_id=$1 WHERE user_id=$2",
                &[&o, uid],
            )
            .await
            .expect("owner");
        }
    }
    for (uid, gs) in base["groups"].as_object().expect("groups") {
        for g in gs.as_array().expect("g") {
            c.execute(
                "INSERT INTO brain_user_groups(user_id, shared_id) VALUES($1,$2)",
                &[uid, &g.as_str().expect("g")],
            )
            .await
            .expect("group");
        }
    }
    for g in base["grants"].as_array().expect("grants") {
        // the table refuses an unknown mode (CHECK): such a row only exists in the JSON, where it is ignored
        if g.as_array()
            .is_some_and(|a| a.get(2).and_then(Value::as_str) == Some("bogus"))
        {
            continue;
        }
        let g: Vec<&str> = g
            .as_array()
            .expect("grant")
            .iter()
            .map(|x| x.as_str().unwrap_or(""))
            .collect();
        c.execute(
            "INSERT INTO brain_scope_grants(subject, object, mode, granted_by) VALUES($1,$2,$3,$4)",
            &[&g[0], &g[1], &g[2], &g[3]],
        )
        .await
        .expect("grant");
    }
    for (id, s) in base["spaces"].as_object().expect("spaces") {
        c.execute(
            "INSERT INTO brain_spaces(id, kind, scope_id, name) VALUES($1,$2,$3,$4)",
            &[id, &st(s, "kind"), &st(s, "scope_id"), &st(s, "name")],
        )
        .await
        .expect("space");
    }
    for (sid, ms) in base["space_members"].as_object().expect("members") {
        for (uid, m) in ms.as_object().expect("m") {
            c.execute(
                "INSERT INTO brain_space_members(space_id, user_id, role, project_scope, expires_at) VALUES($1,$2,$3,$4,$5::text::timestamptz)",
                &[sid, uid, &st(m, "role"), &st(m, "project_scope"), &st(m, "expires_at")],
            )
            .await
            .expect("member");
        }
    }
    for (pid, p) in base["projects"].as_object().expect("projects") {
        c.execute(
            "INSERT INTO brain_projects(id, space_id, slug, name) VALUES($1,$2,$3,$3)",
            &[pid, &st(p, "space_id"), &st(p, "slug")],
        )
        .await
        .expect("project");
    }
    for (sid, ms) in base["space_members"].as_object().expect("members") {
        for (uid, m) in ms.as_object().expect("m") {
            for (pid, role) in m["projects"].as_object().into_iter().flatten() {
                let _ = sid;
                c.execute(
                    "INSERT INTO brain_project_members(project_id, user_id, role) VALUES($1,$2,$3)",
                    &[pid, uid, &role.as_str()],
                )
                .await
                .expect("pm");
            }
        }
    }

    // ── the registry read from the database behaves like the JSON one ──
    let json_reg: Registry =
        serde_json::from_value::<Registry>(base.clone()).expect("registry json");
    let db_reg = load_registry(&c, "owner").await.expect("load_registry");
    assert_eq!(db_reg.primary_user(), json_reg.primary_user());
    assert_eq!(space_scope_ids(&db_reg), space_scope_ids(&json_reg));
    for uid in base["users"].as_object().expect("users").keys() {
        assert_eq!(
            db_reg.expand_scopes(uid),
            json_reg.expand_scopes(uid),
            "expand_scopes"
        );
        assert_eq!(
            db_reg.writable_scopes(uid),
            json_reg.writable_scopes(uid),
            "writable_scopes"
        );
        for e in json_reg.users[uid].emails.iter().flatten() {
            assert_eq!(db_reg.by_email(e), json_reg.by_email(e), "by_email");
        }
    }
    for sid in base["spaces"].as_object().expect("spaces").keys() {
        for person in ["bob", "dave", "alice", "carol"] {
            let rq = SpaceRequest {
                person,
                requested: sid,
                enabled: true,
                now: Some(NOW_MICROS),
                ..SpaceRequest::default()
            };
            let (a, b) = (
                resolve_active_space(&db_reg, &rq),
                resolve_active_space(&json_reg, &rq),
            );
            assert_eq!(a.is_ok(), b.is_ok(), "space {sid} for {person}");
            if let (Ok(Some(a)), Ok(Some(b))) = (&a, &b) {
                assert_eq!(
                    (&a.context, &a.readable, &a.writable),
                    (&b.context, &b.readable, &b.writable)
                );
            }
        }
    }

    // ── token rows: what the database returns gives the golden verdict ──
    let mut n = 0usize;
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
        let name = format!("{}-{i}", cols[0].as_str().unwrap_or("t")); // names are UNIQUE in mcp_tokens
        cols[0] = Value::String(name.clone());
        let caps: Option<Vec<String>> = cols[5].as_array().map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        });
        let h = hash_token(tok);
        c.execute(
            "INSERT INTO mcp_tokens(name, token_hash, token_prefix, user_scope, created_by, space_id, project_id, capabilities) VALUES($1,$2,'x',$3,$4,$5,$6,$7)",
            &[&name, &h, &st_i(&cols, 1), &st_i(&cols, 3).unwrap_or_default(), &st_i(&cols, 2), &st_i(&cols, 4), &caps],
        )
        .await
        .expect("token");
        let want_row = TokenRow { cols: cols.clone() };
        for enabled in [false, true] {
            let got = token_row(&c, &h, false)
                .await
                .expect("row")
                .expect("live token");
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
            assert_eq!(a, b, "verdict of token #{i} (spaces {enabled})");
        }
        n += 1;
    }
    assert!(n > 40, "the token fixtures were read ({n})");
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

    // the lookup uses the unique index on token_hash (§5.6), even on an empty-ish table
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
            "SELECT count(*) FROM brain_admin_audit WHERE action='impersonation.end'",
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

fn st_i(cols: &[Value], i: usize) -> Option<String> {
    cols.get(i).and_then(Value::as_str).map(str::to_string)
}
