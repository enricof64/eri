// SPDX-License-Identifier: MPL-2.0
//! The Postgres side of ERI PIM: every read and write of schema `pim` that the service makes, as plain SQL.
//!
//! * **Never DDL.** The schema is migration `0033_pim_schema` of the Brain's Python tooling; [`Store::check_schema`]
//!   refuses to start without it.
//! * **One writer.** The service holds a session advisory lock ([`WRITER_LOCK_KEY`]); this crate does not enforce it,
//!   the binary does, before it builds a [`Store`].
//! * **Per scope.** Every function that touches people takes the scope (`owner_scope`) and joins on it: a person never
//!   reaches another person's rows.
//! * The driver is built without date types: dates and instants cross as text with explicit casts.
//! * Nothing here logs a value; errors carry a kind and the database's own message text only (never parameters).

pub mod cal;
pub mod dav;
pub mod erase;
pub mod forget;
pub mod import;
pub mod interactions;
pub mod links;
pub mod merge;
pub mod mirror;
pub mod note_review;
pub mod ops;
pub mod people;
pub mod photos;
pub mod relations;
pub mod sched;
pub mod sync;

use deadpool_postgres::Pool;

/// `pg_advisory_lock` key of the single writer ("pim" in ASCII, then a counter).
pub const WRITER_LOCK_KEY: i64 = 0x7069_6d00_0000_0001;

#[derive(Debug)]
pub enum StoreError {
    Db(String),
    Pool(String),
    /// The schema is not there (or too old): migration names.
    Schema(String),
    /// A restore into a database that already holds PIM data.
    NotEmpty,
    /// The caller asked for something that does not exist or is not theirs.
    NotFound,
    /// the thing changed since it was read (an edit made from a stale ETag)
    Conflict,
    /// the area was cut over to the native service: the importer refuses it
    CutOver,
    Core(eri_pim_core::Error),
}

impl std::fmt::Display for StoreError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            StoreError::Db(m) => write!(f, "database error: {m}"),
            StoreError::Pool(m) => write!(f, "database pool: {m}"),
            StoreError::Schema(m) => write!(f, "schema: {m}"),
            StoreError::NotEmpty => {
                f.write_str("the pim schema is not empty: a restore needs an empty one")
            }
            StoreError::NotFound => f.write_str("not found"),
            StoreError::Conflict => f.write_str("it changed meanwhile"),
            StoreError::CutOver => f.write_str(
                "this area was cut over to the native service: the importer no longer writes it",
            ),
            StoreError::Core(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for StoreError {}

impl From<tokio_postgres::Error> for StoreError {
    fn from(e: tokio_postgres::Error) -> Self {
        StoreError::Db(
            e.as_db_error()
                .map_or_else(|| "(no detail)".to_string(), |d| d.message().to_string()),
        )
    }
}

impl From<deadpool_postgres::PoolError> for StoreError {
    fn from(e: deadpool_postgres::PoolError) -> Self {
        StoreError::Pool(e.to_string())
    }
}

impl From<eri_pim_core::Error> for StoreError {
    fn from(e: eri_pim_core::Error) -> Self {
        StoreError::Core(e)
    }
}

pub type Result<T> = std::result::Result<T, StoreError>;

/// RFC 3339 UTC, whole seconds, as the Brain's routes print instants.
pub(crate) const TS: &str = "'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'";

#[derive(Clone)]
pub struct Store {
    pub(crate) pool: Pool,
    /// default country code (digits) for national phone numbers in the card indexes
    pub(crate) default_cc: String,
}

impl Store {
    pub fn new(pool: Pool, default_cc: &str) -> Store {
        Store {
            pool,
            default_cc: default_cc.to_string(),
        }
    }

    /// The default country code (digits) the card indexes use for national numbers.
    pub fn default_cc(&self) -> &str {
        &self.default_cc
    }

    pub(crate) async fn conn(&self) -> Result<deadpool_postgres::Object> {
        Ok(self.pool.get().await?)
    }

    /// The migration this crate's SQL needs must be recorded.
    pub async fn check_schema(&self) -> Result<()> {
        let c = self.conn().await?;
        let row = c
            .query_one(
                "SELECT count(*) FROM schema_migrations WHERE version = '0033_pim_schema'",
                &[],
            )
            .await
            .map_err(|_| StoreError::Schema("schema_migrations is missing".into()))?;
        if row.get::<_, i64>(0) == 0 {
            return Err(StoreError::Schema(
                "migration 0033_pim_schema is not applied".into(),
            ));
        }
        // the change journal columns of 0038_pim_sync: the calendar writers record who made each change
        let col = c
            .query_one(
                "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'pim' AND table_name = 'change_log' AND column_name = 'origin'",
                &[],
            )
            .await?;
        if col.get::<_, i64>(0) == 0 {
            return Err(StoreError::Schema(
                "migration 0038_pim_sync is not applied".into(),
            ));
        }
        Ok(())
    }

    /// `pim.enabled` of `brain_settings` (the flag the migration writes as false). Missing row = off.
    pub async fn flag_enabled(&self) -> Result<bool> {
        let c = self.conn().await?;
        let r = c.query_opt("SELECT coalesce((value->>'value')::boolean, false) FROM brain_settings WHERE key = 'pim.enabled'", &[]).await?;
        Ok(r.is_some_and(|r| r.get::<_, bool>(0)))
    }

    /// Give a scope its default address book (idempotent). Returns the book id.
    pub async fn provision_scope(&self, scope: &str) -> Result<i64> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.addressbook (owner_scope, slug, display_name) VALUES ($1, 'contacts', 'Contacts') ON CONFLICT (owner_scope, slug) DO NOTHING",
            &[&scope],
        )
        .await?;
        // a person also gets a calendar and a task list
        c.execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components) VALUES ($1, 'calendar', 'Calendar', '{VEVENT}') ON CONFLICT (owner_scope, slug) DO NOTHING", &[&scope]).await?;
        c.execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components) VALUES ($1, 'tasks', 'Tasks', '{VTODO}') ON CONFLICT (owner_scope, slug) DO NOTHING", &[&scope]).await?;
        let r = c
            .query_one(
                "SELECT id FROM pim.addressbook WHERE owner_scope = $1 AND slug = 'contacts'",
                &[&scope],
            )
            .await?;
        Ok(r.get(0))
    }

    /// The default book of a scope, if it has one (a scope without one has no contacts service: 503 in the routes).
    pub async fn default_book(&self, scope: &str) -> Result<Option<i64>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT id FROM pim.addressbook WHERE owner_scope = $1 AND slug = 'contacts'",
            &[&scope],
        )
        .await?
        .map(|r| r.get(0)))
    }
}
