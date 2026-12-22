// SPDX-License-Identifier: MPL-2.0
//! The grants reader: who may see what, read from Postgres into an [`eri_authz::scopes::Snapshot`].
//!
//! Read-only. This is the Rust twin of what `eri-brain-api` hands to
//! `brain_core.scopes.ScopeResolver` in production (`brain_api/identity.py`, `_scope_resolver`):
//!
//! - the registry is `registry()` there, with `display_name` (the selector listing shows it);
//! - the grants are `registry()["grants"]`, i.e. [`crate::GRANTS_SQL`]: four columns, ordered
//!   `ORDER BY subject, mode, object`, `created_at` absent. They are **not** `SELECT_GRANTS_SQL` of
//!   `brain_core.scopes` (`ORDER BY created_at, ...`): nothing in production calls that one, and
//!   `merge_scopes` keeps the order it reads, so the other query would hand an actor the same scopes
//!   in another order and the D2 actor digest would differ. The database decides the order (its
//!   collation); nothing here re-sorts.
//!
//! Registry and grants are read inside ONE `REPEATABLE READ, READ ONLY` transaction (the driver's
//! own, rolled back on drop), so a grant written between two statements cannot show a person with a
//! grant to a user the registry read does not have yet.
//!
//! Point 3 of the authz divergences (one verdict at the front door) is **not** touched here.

use deadpool_postgres::Pool;
use eri_authz::registry::Registry;
use eri_authz::scopes::{Grant, Snapshot};
use serde_json::Value;
use tokio_postgres::{Client, GenericClient, IsolationLevel, Row};

use crate::{GRANTS_SQL, PgError, load_registry_in};

/// `identity.py` selects `user_id, display_name, kind, emails, is_primary, persona_prompt, active,
/// is_admin, owner_id`. Same statement without `persona_prompt` (free text the resolver never
/// reads, and that does not belong in a snapshot that may be logged).
pub const SCOPE_USERS_SQL: &str = "SELECT user_id, display_name, kind, emails, is_primary, active, is_admin, owner_id FROM brain_users";

/// One `brain_scope_grants` row of [`GRANTS_SQL`] as a [`Grant`]. A NULL cell is an empty string,
/// like Python's `str(v or "")`; ids are normalised by [`Grant::new`]; a row Python's resolver
/// would drop (no subject, no object, a mode other than `member`/`reader`) is dropped later by
/// [`Snapshot::new`], not here, so there is a single rule.
pub fn grant_from_cells(
    subject: Option<&str>,
    object: Option<&str>,
    mode: Option<&str>,
    granted_by: Option<&str>,
) -> Grant {
    Grant::new(
        subject.unwrap_or_default(),
        object.unwrap_or_default(),
        mode.unwrap_or_default(),
        granted_by.unwrap_or_default(),
    )
}

/// The `brain_scope_grants` rows, in the order the database returns them.
pub async fn load_grants(c: &Client) -> Result<Vec<Grant>, PgError> {
    load_grants_in(c).await
}

async fn load_grants_in<C: GenericClient>(c: &C) -> Result<Vec<Grant>, PgError> {
    let mut out = Vec::new();
    for r in c.query(GRANTS_SQL, &[]).await? {
        out.push(grant_from_row(&r)?);
    }
    Ok(out)
}

fn grant_from_row(r: &Row) -> Result<Grant, PgError> {
    let cell = |i: usize| r.try_get::<_, Option<String>>(i);
    let (s, o, m, g) = (cell(0)?, cell(1)?, cell(2)?, cell(3)?);
    Ok(grant_from_cells(
        s.as_deref(),
        o.as_deref(),
        m.as_deref(),
        g.as_deref(),
    ))
}

/// The display name of every user (key as stored), from [`SCOPE_USERS_SQL`].
async fn display_names<C: GenericClient>(c: &C) -> Result<Vec<(String, Option<String>)>, PgError> {
    let mut out = Vec::new();
    for r in c.query(SCOPE_USERS_SQL, &[]).await? {
        out.push((r.try_get(0)?, r.try_get(1)?));
    }
    Ok(out)
}

/// Put each display name on its row. A name for a user the registry read does not hold is ignored
/// (cannot happen inside one snapshot transaction; kept total anyway).
pub fn apply_display_names(reg: &mut Registry, names: Vec<(String, Option<String>)>) {
    for (uid, name) in names {
        if let Some(row) = reg.users.get_mut(&uid) {
            row.display_name = name.map(Value::String);
        }
    }
}

/// The registry and the grants at one instant, as the resolver reads them.
///
/// `primary_fallback` is who stands in when nobody is primary, as for [`crate::load_registry`]
/// (`BRAIN_DEFAULT_USER` for eri-brain-api).
///
/// **Cancel-safe.** The read runs in a task of its own that owns the connection, so a caller whose
/// future is dropped half way (a cancelled request, a timeout) cannot return a pooled connection
/// that is still inside the transaction: `RecyclingMethod::Fast` would not clean it, and the next
/// borrower would read a frozen snapshot, or fail on the front door's `UPDATE`. The task finishes
/// its read and hands the connection back clean.
pub async fn load_scope_snapshot(pool: &Pool, primary_fallback: &str) -> Result<Snapshot, PgError> {
    let mut c = pool.get().await.map_err(|e| PgError::Pool(e.to_string()))?;
    let fallback = primary_fallback.to_string();
    tokio::spawn(async move { read_snapshot(&mut c, &fallback).await })
        .await
        .map_err(|_| PgError::Pool("the snapshot task ended abnormally".into()))?
}

/// [`load_scope_snapshot`] on a connection the caller owns: not cancel-safe on its own (a future
/// dropped between the `BEGIN` and its answer leaves the connection in the transaction), use it
/// where the caller cannot be cancelled, and the pooled version everywhere else.
pub async fn read_snapshot(c: &mut Client, primary_fallback: &str) -> Result<Snapshot, PgError> {
    // the driver's own transaction: if the future is dropped after the `BEGIN` was answered, its
    // Drop rolls back
    let tx = c
        .build_transaction()
        .isolation_level(IsolationLevel::RepeatableRead)
        .read_only(true)
        .start()
        .await?;
    let mut reg = load_registry_in(&tx, primary_fallback).await?;
    apply_display_names(&mut reg, display_names(&tx).await?);
    let grants = load_grants_in(&tx).await?;
    // nothing was written: ending it is the same either way
    tx.rollback().await?;
    Ok(Snapshot::new(Some(reg), grants))
}

#[cfg(test)]
mod tests {
    use super::*;
    use eri_authz::scopes::{MODE_MEMBER, MODE_READER};

    #[test]
    fn null_cells_are_empty_and_ids_are_normalised() {
        let g = grant_from_cells(Some("  Alice "), Some("FAMILY"), Some(" Member"), None);
        assert_eq!(
            (g.subject.as_str(), g.object.as_str(), g.mode.as_str()),
            ("alice", "family", MODE_MEMBER)
        );
        assert_eq!(g.granted_by, "");
        assert!(g.created_at.is_null());
        let g = grant_from_cells(None, None, None, None);
        assert_eq!(
            (g.subject, g.object, g.mode, g.granted_by),
            (String::new(), String::new(), String::new(), String::new())
        );
    }

    #[test]
    fn rows_the_resolver_ignores_never_reach_a_scope() {
        let rows = vec![
            grant_from_cells(Some("alice"), Some("bob"), Some(MODE_READER), Some("root")),
            grant_from_cells(Some("alice"), Some("family"), Some("owner"), None),
            grant_from_cells(None, Some("family"), Some(MODE_MEMBER), None),
            grant_from_cells(Some("alice"), None, Some(MODE_MEMBER), None),
        ];
        let reg: Registry = serde_json::from_value(serde_json::json!({
            "users": {
                "alice": {"kind": "human", "active": true, "emails": []},
                "bob": {"kind": "human", "active": true, "emails": []},
                "family": {"kind": "shared", "active": true, "emails": []}
            },
            "groups": {}, "grants": [], "primary": "alice"
        }))
        .unwrap();
        let snap = Snapshot::new(Some(reg), rows);
        assert_eq!(snap.outgoing("alice", None).len(), 1);
        let scopes = snap.scopes_of("alice");
        assert!(scopes.contains("bob") && !scopes.contains("family"));
    }

    #[test]
    fn display_names_land_on_their_rows_and_strangers_are_ignored() {
        let mut reg: Registry = serde_json::from_value(serde_json::json!({
            "users": {"alice": {"kind": "human", "active": true, "emails": []}},
            "groups": {}, "grants": [], "primary": "alice"
        }))
        .unwrap();
        apply_display_names(
            &mut reg,
            vec![
                ("alice".into(), Some("Alice Example".into())),
                ("ghost".into(), Some("Nobody".into())),
            ],
        );
        assert_eq!(
            reg.users["alice"].display_name,
            Some(Value::String("Alice Example".into()))
        );
        assert!(!reg.users.contains_key("ghost"));
    }

    fn py(path: &str) -> String {
        let p = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../..")
            .join(path);
        // Python splits a long statement over several string literals: join them before comparing
        std::fs::read_to_string(p)
            .expect("python source")
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ")
            .replace("\" \"", "")
    }

    #[test]
    fn the_grants_sql_is_the_one_both_python_services_run() {
        assert!(
            GRANTS_SQL.ends_with("FROM brain_scope_grants ORDER BY subject, mode, object"),
            "the order is part of the contract"
        );
        let want = "ORDER BY subject, mode, object";
        for f in [
            "eri-brain-api/brain_api/identity.py",
            "eri-rag-api/server.py",
        ] {
            let src = py(f);
            assert!(
                src.contains("SELECT subject, object, mode, granted_by FROM brain_scope_grants ORDER BY subject, mode, object"),
                "{f} no longer runs the grants query this crate copies ({want})"
            );
        }
    }

    #[test]
    fn the_users_sql_is_identity_py_without_persona_prompt() {
        let src = py("eri-brain-api/brain_api/identity.py");
        assert!(src.contains(
            "SELECT user_id, display_name, kind, emails, is_primary, persona_prompt, active, is_admin, owner_id FROM brain_users"
        ));
        assert_eq!(
            SCOPE_USERS_SQL,
            "SELECT user_id, display_name, kind, emails, is_primary, active, is_admin, owner_id FROM brain_users"
        );
    }

    #[test]
    fn select_grants_sql_of_brain_core_is_not_what_production_feeds() {
        // the other query exists in Python (README, tests); the ordering is the reason this crate
        // does not use it. If someone makes production use it, this must be revisited, not edited.
        let src = py("packages/brain_core/scopes/resolver.py");
        assert!(src.contains("ORDER BY created_at, subject, object"));
        assert!(!GRANTS_SQL.contains("created_at"));
    }
}
