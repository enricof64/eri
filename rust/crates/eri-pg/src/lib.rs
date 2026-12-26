// SPDX-License-Identifier: MPL-2.0
//! The Postgres side of `eri-authz`: a pool, the registry snapshot, token rows, the front door's
//! lookup and the impersonation session store.
//!
//! Rules (data-plane plan, §5.5, §5.6, §5.12):
//!
//! - **SQL is copied 1:1** from the Python services and kept as constants, so a "tidy-up" cannot
//!   change a plan. The only differences are `%s` -> `$1` and the `to_char` of `expires_at` and the `::text::jsonb` of the audit detail (the driver is built
//!   without date types; the value is parsed by `eri-authz`).
//! - **No fallbacks for old schemas** (no 0005/0006/0009 `try/except`): [`check_schema`] refuses to
//!   start under the migrations the SQL needs. Rust never runs DDL: the schema is the Python
//!   runner's.
//! - Nothing here logs a token, a hash or an identity.

pub mod scopes;

use std::sync::Mutex;

use deadpool_postgres::{Manager, ManagerConfig, Pool, RecyclingMethod, Runtime};
use eri_authz::frontdoor::LookupRow;
use eri_authz::registry::{GrantRow, MemberRow, ProjectRow, Registry, SpaceRow, UserRow};
use eri_authz::tokens::TokenRow;
use indexmap::IndexMap;
use serde_json::Value;
use tokio_postgres::{Client, GenericClient, NoTls};

/// Anything that can go wrong. The text never holds a credential.
#[derive(Debug)]
pub enum PgError {
    Config(String),
    Db(tokio_postgres::Error),
    Pool(String),
    /// The schema is older than the SQL of this crate: the names of the missing migrations.
    Schema(Vec<String>),
}

impl std::fmt::Display for PgError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PgError::Config(m) => write!(f, "database configuration: {m}"),
            PgError::Db(e) => write!(
                f,
                "database error: {}",
                e.as_db_error().map_or("(no detail)", |d| d.message())
            ),
            PgError::Pool(m) => write!(f, "database pool: {m}"),
            PgError::Schema(m) => write!(f, "schema too old, missing migrations: {}", m.join(", ")),
        }
    }
}

impl std::error::Error for PgError {}

impl From<tokio_postgres::Error> for PgError {
    fn from(e: tokio_postgres::Error) -> PgError {
        PgError::Db(e)
    }
}

// ── pool ────────────────────────────────────────────────────────────────────────

/// Pool settings. `Debug` hides the DSN (it holds the password).
#[derive(Clone)]
pub struct PoolConfig {
    pub dsn: String,
    pub max_size: usize,
    /// `statement_timeout` of every session, in milliseconds (0: none).
    pub statement_timeout_ms: u32,
    /// A session that cannot write (`default_transaction_read_only=on`): for shadow readers.
    pub read_only: bool,
}

impl std::fmt::Debug for PoolConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("PoolConfig")
            .field("max_size", &self.max_size)
            .field("read_only", &self.read_only)
            .finish_non_exhaustive()
    }
}

/// Build the pool. Connections are made lazily; no TLS (the database sits on an internal network,
/// as it does for the Python services).
pub fn pool(cfg: &PoolConfig) -> Result<Pool, PgError> {
    let mut pg: tokio_postgres::Config = cfg
        .dsn
        .parse()
        .map_err(|_| PgError::Config("the DSN does not parse".into()))?;
    let mut options = String::new();
    if cfg.statement_timeout_ms > 0 {
        options.push_str(&format!(
            "-c statement_timeout={} ",
            cfg.statement_timeout_ms
        ));
    }
    if cfg.read_only {
        options.push_str("-c default_transaction_read_only=on");
    }
    if !options.trim().is_empty() {
        pg.options(options.trim());
    }
    let mgr = Manager::from_config(
        pg,
        NoTls,
        ManagerConfig {
            recycling_method: RecyclingMethod::Fast,
        },
    );
    Pool::builder(mgr)
        .max_size(cfg.max_size.max(1))
        .runtime(Runtime::Tokio1)
        .build()
        .map_err(|e| PgError::Pool(e.to_string()))
}

// ── schema ──────────────────────────────────────────────────────────────────────

/// The migrations whose objects the SQL below reads: grants (0003), agent owner (0005), spaces
/// (0006), token binding (0009). Matched by number, so a renamed file does not matter.
pub const REQUIRED_MIGRATIONS: [&str; 4] = ["0003", "0005", "0006", "0009"];

/// `schema_migrations` of `packages/brain_core/db/migrate.py`: one row per applied version
/// (`NNNN_name`).
pub const SCHEMA_SQL: &str = "SELECT version FROM schema_migrations";

/// Refuse to start under an older schema. Pure reading: no DDL, ever.
pub async fn check_schema(c: &Client) -> Result<(), PgError> {
    let rows = c.query(SCHEMA_SQL, &[]).await?;
    let applied: Vec<String> = rows.iter().map(|r| r.get::<_, String>(0)).collect();
    missing_migrations(&applied).map_or(Ok(()), |m| Err(PgError::Schema(m)))
}

/// The required migrations absent from `applied` (`None` when all are there).
pub fn missing_migrations(applied: &[String]) -> Option<Vec<String>> {
    let missing: Vec<String> = REQUIRED_MIGRATIONS
        .iter()
        .filter(|n| !applied.iter().any(|v| v.starts_with(&format!("{n}_"))))
        .map(|n| (*n).to_string())
        .collect();
    (!missing.is_empty()).then_some(missing)
}

// ── the registry snapshot ───────────────────────────────────────────────────────

pub const USERS_SQL: &str =
    "SELECT user_id, kind, emails, is_primary, active, is_admin, owner_id FROM brain_users";
pub const GROUPS_SQL: &str = "SELECT user_id, shared_id FROM brain_user_groups";
pub const GRANTS_SQL: &str = "SELECT subject, object, mode, granted_by FROM brain_scope_grants ORDER BY subject, mode, object";
pub const SPACES_SQL: &str = "SELECT id, kind, scope_id, name, status FROM brain_spaces";
/// `expires_at` comes back as ISO-8601 UTC text built by `to_char`, which does not depend on the
/// session's `DateStyle` or `TimeZone` (a plain `::text` does, and an unreadable expiry would mean
/// "never expires"). The one change to the Python statement besides `%s` -> `$1`.
pub const MEMBERS_SQL: &str = "SELECT space_id, user_id, role, project_scope, to_char(expires_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US\"+00:00\"') FROM brain_space_members";
pub const PROJECTS_SQL: &str = "SELECT id, space_id, slug FROM brain_projects";
pub const PROJECT_MEMBERS_SQL: &str = "SELECT p.space_id, pm.project_id, pm.user_id, pm.role FROM brain_project_members pm JOIN brain_projects p ON p.id = pm.project_id";

/// The registry snapshot, as eri-rag-api's `registry()` builds it. `primary_fallback` is who stands in
/// when nobody is primary (`BRAIN_DEFAULT_USER` for eri-brain-api, `""` for eri-rag-api).
pub async fn load_registry(c: &Client, primary_fallback: &str) -> Result<Registry, PgError> {
    load_registry_in(c, primary_fallback).await
}

/// [`load_registry`] on anything that runs queries: a client, or a transaction (the snapshot of
/// `scopes::load_scope_snapshot` reads inside one). A separate name, so that a pooled connection
/// still dereferences to a `Client` at the existing call sites.
pub async fn load_registry_in<C: GenericClient>(
    c: &C,
    primary_fallback: &str,
) -> Result<Registry, PgError> {
    let mut reg = Registry::default();
    let mut is_primary: IndexMap<String, bool> = IndexMap::new();
    for r in c.query(USERS_SQL, &[]).await? {
        let uid: String = r.try_get(0)?;
        let emails: Option<Vec<String>> = r.try_get(2)?;
        is_primary.insert(uid.clone(), r.try_get(3)?);
        reg.users.insert(
            uid,
            UserRow {
                kind: r.try_get(1)?,
                emails: emails.unwrap_or_default().into_iter().map(Some).collect(),
                active: r.try_get(4)?,
                is_admin: r.try_get(5)?,
                owner_id: r.try_get(6)?,
                // the Actor never reads it: only `scopes::Snapshot::visible_users` does, and the
                // selector listing is wired with the resolver (USERS_SQL then gains display_name)
                display_name: None,
                is_primary: r.try_get(3)?,
            },
        );
    }
    for r in c.query(GROUPS_SQL, &[]).await? {
        let (uid, sid): (String, String) = (r.try_get(0)?, r.try_get(1)?);
        reg.groups
            .entry(uid)
            .or_insert_with(|| Some(Vec::new()))
            .get_or_insert_with(Vec::new)
            .push(sid);
    }
    let mut grants = Vec::new();
    for r in c.query(GRANTS_SQL, &[]).await? {
        let (s, o, m): (Option<String>, Option<String>, Option<String>) =
            (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?);
        grants.extend(GrantRow::new(
            &s.unwrap_or_default(),
            &o.unwrap_or_default(),
            &m.unwrap_or_default(),
        ));
    }
    reg.grants = Some(grants);
    for r in c.query(SPACES_SQL, &[]).await? {
        let id: String = r.try_get(0)?;
        reg.spaces.insert(
            id.clone(),
            Some(SpaceRow {
                id: Some(id),
                kind: r.try_get(1)?,
                scope_id: r.try_get(2)?,
            }),
        );
    }
    for r in c.query(MEMBERS_SQL, &[]).await? {
        let (sid, uid): (String, String) = (r.try_get(0)?, r.try_get(1)?);
        let row = MemberRow {
            role: r.try_get(2)?,
            project_scope: r.try_get(3)?,
            expires_at: r.try_get(4)?,
            projects: IndexMap::new(),
        };
        reg.space_members
            .entry(sid)
            .or_insert_with(|| Some(IndexMap::new()))
            .get_or_insert_with(IndexMap::new)
            .insert(uid, Some(row));
    }
    for r in c.query(PROJECTS_SQL, &[]).await? {
        let id: String = r.try_get(0)?;
        reg.projects.insert(
            id,
            Some(ProjectRow {
                space_id: r.try_get(1)?,
                slug: r.try_get(2)?,
            }),
        );
    }
    for r in c.query(PROJECT_MEMBERS_SQL, &[]).await? {
        let (sid, pid, uid, role): (String, String, String, Option<String>) =
            (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?, r.try_get(3)?);
        if let Some(Some(m)) = reg
            .space_members
            .get_mut(&sid)
            .and_then(|s| s.as_mut())
            .and_then(|s| s.get_mut(&uid))
        {
            m.projects.insert(pid, role);
        }
    }
    // the primary person: the first active primary, else the first active human, else the fallback
    let first = |pred: &dyn Fn(&String, &UserRow) -> bool| {
        reg.users
            .iter()
            .find(|(u, d)| pred(u, d))
            .map(|(u, _)| u.clone())
    };
    let primary = first(&|u, d| is_primary.get(u).copied().unwrap_or(false) && d.active)
        .or_else(|| first(&|_, d| d.kind.as_deref() == Some("human") && d.active))
        .unwrap_or_else(|| primary_fallback.to_string());
    reg.primary = Some(primary);
    Ok(reg)
}

// ── token rows ──────────────────────────────────────────────────────────────────

/// Read a live token by hash: `(name, user_scope, space_id, created_by, project_id, capabilities)`.
/// The newest column list only (0009); `eri-rag-api` reads without touching `last_used_at`.
pub const TOKEN_READ_SQL: &str = "SELECT name, user_scope, space_id, created_by, project_id, capabilities FROM mcp_tokens WHERE token_hash=$1 AND (expires_at IS NULL OR expires_at > now())";
/// Same, stamping `last_used_at` (eri-brain-api, the table's owner).
pub const TOKEN_TOUCH_SQL: &str = "UPDATE mcp_tokens SET last_used_at=now() WHERE token_hash=$1 AND (expires_at IS NULL OR expires_at > now()) RETURNING name, user_scope, space_id, created_by, project_id, capabilities";
/// The front door's lookup (`shared/rest_auth.py::_verify_hash`).
pub const FRONTDOOR_SQL: &str = "UPDATE mcp_tokens SET last_used_at=now() WHERE token_hash=$1 AND (expires_at IS NULL OR expires_at > now()) RETURNING user_scope, capabilities";

fn opt(s: Option<String>) -> Value {
    s.map_or(Value::Null, Value::String)
}

/// The row of a live token for [`eri_authz::tokens::verdict`].
pub async fn token_row(
    c: &Client,
    token_hash: &str,
    touch: bool,
) -> Result<Option<TokenRow>, PgError> {
    let sql = if touch {
        TOKEN_TOUCH_SQL
    } else {
        TOKEN_READ_SQL
    };
    let Some(r) = c.query_opt(sql, &[&token_hash]).await? else {
        return Ok(None);
    };
    let caps: Option<Vec<String>> = r.try_get(5)?;
    let cols = vec![
        opt(r.try_get(0)?),
        opt(r.try_get(1)?),
        opt(r.try_get(2)?),
        opt(r.try_get(3)?),
        opt(r.try_get(4)?),
        caps.map_or(Value::Null, |v| {
            Value::Array(v.into_iter().map(Value::String).collect())
        }),
    ];
    Ok(Some(TokenRow { cols }))
}

/// The front door's lookup: the scope and the capabilities of a live token.
pub async fn front_door_lookup(c: &Client, token_hash: &str) -> Result<Option<LookupRow>, PgError> {
    let Some(r) = c.query_opt(FRONTDOOR_SQL, &[&token_hash]).await? else {
        return Ok(None);
    };
    Ok(Some(LookupRow {
        user_scope: r.try_get(0)?,
        capabilities: r.try_get(1)?,
    }))
}

// ── impersonation sessions ──────────────────────────────────────────────────────

pub const IDLE_TTL_S: f64 = eri_authz::impersonation::IDLE_TTL_S as f64;
const TOUCH_EVERY_S: f64 = 30.0;
const TOUCHED_MAX: usize = 2048;

const SESSION_SQL: &str = "SELECT id, admin, target, last_seen, hard_expires_at, ended_at, started_at FROM brain_impersonation WHERE token_hash=$1";
const SESSION_END_SQL: &str = "UPDATE brain_impersonation SET ended_at=$1, end_reason=$2 WHERE id=$3 AND ended_at IS NULL RETURNING id";
const SESSION_TOUCH_SQL: &str = "UPDATE brain_impersonation SET last_seen=$1 WHERE id=$2";
const AUDIT_SQL: &str = "INSERT INTO brain_admin_audit(actor,via,target,action,detail) VALUES($1,$2,$3,$4,$5::text::jsonb)";

/// A live «configura come» session.
#[derive(Debug, Clone, PartialEq)]
pub struct Session {
    pub session_id: String,
    pub target: String,
    pub admin: String,
    pub idle_expires_at: f64,
    pub hard_expires_at: f64,
    pub started_at: f64,
}

/// The session store (`brain_core.auth.impersonation.verify_session`): expiry is enforced lazily,
/// the sliding window is refreshed at most every 30 s.
#[derive(Debug, Default)]
pub struct SessionStore {
    touched: Mutex<IndexMap<String, f64>>,
}

impl SessionStore {
    /// The live session of `admin` for `token`, or `None`. `now` is seconds since the epoch.
    pub async fn verify(
        &self,
        c: &mut Client,
        token: &str,
        admin: &str,
        now: f64,
    ) -> Result<Option<Session>, PgError> {
        let h = eri_authz::tokens::hash_token(token);
        let Some(r) = c.query_opt(SESSION_SQL, &[&h]).await? else {
            return Ok(None);
        };
        let (sid, adm, target): (String, String, String) =
            (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?);
        let (last_seen, hard, started): (f64, f64, f64) =
            (r.try_get(3)?, r.try_get(4)?, r.try_get(6)?);
        let ended: Option<f64> = r.try_get(5)?;
        if ended.is_some() || adm != admin {
            return Ok(None);
        }
        if now >= hard || now - last_seen >= IDLE_TTL_S {
            let reason = if now >= hard { "hard_cap" } else { "idle" };
            let tx = c.transaction().await?;
            if tx
                .query_opt(SESSION_END_SQL, &[&now, &reason, &sid])
                .await?
                .is_some()
            {
                let detail = serde_json::json!({"session": sid, "reason": reason, "seconds": (now - started) as i64}).to_string();
                tx.execute(
                    AUDIT_SQL,
                    &[
                        &adm,
                        &"impersonation",
                        &target,
                        &"impersonation.end",
                        &detail,
                    ],
                )
                .await?;
            }
            tx.commit().await?;
            return Ok(None);
        }
        let due = {
            let mut t = self
                .touched
                .lock()
                .map_err(|_| PgError::Pool("poisoned lock".into()))?;
            let due = now - t.get(&sid).copied().unwrap_or(0.0) >= TOUCH_EVERY_S;
            if due {
                t.insert(sid.clone(), now);
                while t.len() > TOUCHED_MAX {
                    t.shift_remove_index(0);
                }
            }
            due
        };
        if due {
            c.execute(SESSION_TOUCH_SQL, &[&now, &sid]).await?;
        }
        Ok(Some(Session {
            session_id: sid,
            target,
            admin: adm,
            idle_expires_at: last_seen + IDLE_TTL_S,
            hard_expires_at: hard,
            started_at: started,
        }))
    }
}

/// The audit detail of a row closed after an outage of the store (`closed_after_store_outage`).
fn outage_end_detail(sid: &str, seconds: i64) -> String {
    serde_json::json!({"session": sid, "reason": "exit", "seconds": seconds, "closed_after_store_outage": true})
        .to_string()
}

impl SessionStore {
    /// Close the row of a session an administrator ended while the store was down
    /// (`_flush_pending_end` of eri-brain-api, one entry). Only the row's own administrator closes it,
    /// and only an open row: anything else is "nothing left to close" and returns `Ok`, so the caller
    /// forgets the entry. An error means the store is still not answering: keep the entry.
    pub async fn end_after_outage(
        &self,
        c: &mut Client,
        token_hash: &str,
        admin: &str,
        now: f64,
    ) -> Result<(), PgError> {
        let tx = c.transaction().await?;
        if let Some(r) = tx.query_opt(SESSION_SQL, &[&token_hash]).await? {
            let (sid, owner, target): (String, String, String) =
                (r.try_get(0)?, r.try_get(1)?, r.try_get(2)?);
            let started: f64 = r.try_get(6)?;
            let ended: Option<f64> = r.try_get(5)?;
            if ended.is_none()
                && owner == admin
                && tx
                    .query_opt(SESSION_END_SQL, &[&now, &"exit", &sid])
                    .await?
                    .is_some()
            {
                let detail = outage_end_detail(&sid, (now - started) as i64);
                tx.execute(
                    AUDIT_SQL,
                    &[
                        &admin,
                        &"impersonation",
                        &target,
                        &"impersonation.end",
                        &detail,
                    ],
                )
                .await?;
            }
        }
        tx.commit().await?;
        Ok(())
    }

    /// Try every pending end, oldest first; the first refusal stops the loop and leaves the rest
    /// (what was closed is forgotten). The lock is never held across a store call.
    pub async fn flush_pending(
        &self,
        pending: &Mutex<eri_authz::outage_end::PendingEnds>,
        c: &mut Client,
        now: f64,
    ) {
        let entries = match pending.lock() {
            Ok(p) => p.snapshot(),
            Err(_) => return,
        };
        for (h, admin) in entries {
            if self.end_after_outage(c, &h, &admin, now).await.is_err() {
                return;
            }
            if let Ok(mut p) = pending.lock() {
                p.settled(&h);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_outage_audit_detail_is_the_python_one() {
        let v: serde_json::Value = serde_json::from_str(&outage_end_detail("s1", 42)).unwrap();
        assert_eq!(
            v,
            serde_json::json!({"session": "s1", "reason": "exit", "seconds": 42,
                               "closed_after_store_outage": true})
        );
    }

    #[test]
    fn schema_check_matches_by_number() {
        let applied: Vec<String> = [
            "0001_baseline",
            "0003_scope_grants",
            "0005_agent_owner",
            "0006_spaces",
            "0009_token_binding",
        ]
        .map(String::from)
        .to_vec();
        assert_eq!(missing_migrations(&applied), None);
        assert_eq!(
            missing_migrations(&applied[..4]),
            Some(vec!["0009".to_string()])
        );
    }

    #[test]
    fn the_dsn_is_not_in_the_debug_output() {
        let c = PoolConfig {
            dsn: "postgresql://u:secret@h/db".into(),
            max_size: 2,
            statement_timeout_ms: 0,
            read_only: false,
        };
        assert!(!format!("{c:?}").contains("secret"));
    }
}
