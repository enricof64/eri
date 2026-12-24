// SPDX-License-Identifier: MPL-2.0
//! The gateway's own SQLite file (the service owns it: no other service reads or writes it). It holds the usage counters behind the
//! caps (per provider, per UTC day and month, in one transaction with the check so two requests cannot both take the last unit),
//! the spend of the quota providers, and, when enabled, the persisted cache. `:memory:` gives a volatile store for tests.

use crate::time::{day_key, month_key};
use rusqlite::{Connection, OptionalExtension, params};
use std::sync::Mutex;

/// Spend is counted in millionths of the configured cost unit, as integers.
pub const MICRO: f64 = 1_000_000.0;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    CapDaily,
    CapMonthly,
    Budget,
    ClientBudget,
}

impl Refusal {
    pub fn as_str(self) -> &'static str {
        match self {
            Refusal::CapDaily => "cap_daily",
            Refusal::CapMonthly => "cap_monthly",
            Refusal::Budget => "budget_reached",
            Refusal::ClientBudget => "client_budget",
        }
    }
}

/// What a provider has used in the current day and month.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Used {
    pub day: u64,
    pub month: u64,
}

pub struct Store {
    db: Mutex<Connection>,
}

/// The limits of one reservation (0 = none).
#[derive(Clone, Debug, Default)]
pub struct Limits {
    pub daily_cap: u64,
    pub monthly_cap: u64,
    /// a hard cap can be lifted per provider by the operator (`allow_over_cap`)
    pub enforce_caps: bool,
    pub cost_micro: u64,
    /// monthly spend ceiling over all quota providers, 0 = none
    pub ceiling_micro: u64,
    /// (client name, calls it may make this month) for a quota provider; counted in the same transaction
    pub client: Option<(String, u64)>,
}

impl Store {
    pub fn open(path: &str) -> Result<Store, String> {
        let db = if path == ":memory:" {
            Connection::open_in_memory()
        } else {
            Connection::open(path)
        }
        .map_err(|e| format!("state database: {e}"))?;
        db.busy_timeout(std::time::Duration::from_secs(5)).ok();
        db.execute_batch(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
             CREATE TABLE IF NOT EXISTS usage(provider TEXT NOT NULL, period TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0,
                 micro INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(provider, period));
             CREATE TABLE IF NOT EXISTS tokens(name TEXT PRIMARY KEY, hash TEXT NOT NULL UNIQUE, created INTEGER NOT NULL,
                 revoked INTEGER, rate_per_min INTEGER, monthly_budget INTEGER);
             CREATE TABLE IF NOT EXISTS config_versions(id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER NOT NULL,
                 note TEXT NOT NULL, overlay TEXT NOT NULL);
             CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, expires INTEGER NOT NULL, body TEXT NOT NULL);",
        )
        .map_err(|e| format!("state database: {e}"))?;
        Ok(Store { db: Mutex::new(db) })
    }

    fn conn(&self) -> std::sync::MutexGuard<'_, Connection> {
        self.db.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// Forget usage rows older than the current and the previous month.
    pub fn prune(&self, now: i64) {
        let keep = month_key(now - 40 * 86_400);
        let _ = self.conn().execute(
            "DELETE FROM usage WHERE period < ?1 AND period NOT LIKE 'd:%'",
            params![format!("m:{keep}")],
        );
        let _ = self.conn().execute(
            "DELETE FROM usage WHERE period LIKE 'd:%' AND period < ?1",
            params![format!("d:{}", day_key(now - 40 * 86_400))],
        );
        let _ = self
            .conn()
            .execute("DELETE FROM cache WHERE expires < ?1", params![now]);
    }

    /// Check the limits and take one unit, atomically. A refusal takes nothing.
    pub fn reserve(&self, provider: &str, now: i64, l: &Limits) -> Result<Used, Refusal> {
        let (dk, mk) = (
            format!("d:{}", day_key(now)),
            format!("m:{}", month_key(now)),
        );
        let mut db = self.conn();
        let tx = match db.transaction() {
            Ok(t) => t,
            // a store that cannot be written must not become unlimited spending: refuse
            Err(_) => return Err(Refusal::CapDaily),
        };
        let get = |p: &str, k: &str| -> (u64, u64) {
            tx.query_row(
                "SELECT n, micro FROM usage WHERE provider=?1 AND period=?2",
                params![p, k],
                |r| Ok((r.get::<_, i64>(0)? as u64, r.get::<_, i64>(1)? as u64)),
            )
            .optional()
            .ok()
            .flatten()
            .unwrap_or((0, 0))
        };
        let (d, _) = get(provider, &dk);
        let (m, _) = get(provider, &mk);
        if l.enforce_caps {
            if l.daily_cap > 0 && d >= l.daily_cap {
                return Err(Refusal::CapDaily);
            }
            if l.monthly_cap > 0 && m >= l.monthly_cap {
                return Err(Refusal::CapMonthly);
            }
        }
        let client_key = l.client.as_ref().map(|(n, _)| format!("client:{n}"));
        if let (Some(k), Some((_, budget))) = (&client_key, &l.client)
            && *budget > 0
            && get(k, &mk).0 >= *budget
        {
            return Err(Refusal::ClientBudget);
        }
        if l.cost_micro > 0 && l.ceiling_micro > 0 {
            let (_, spent) = get("_spend", &mk);
            if spent + l.cost_micro > l.ceiling_micro {
                return Err(Refusal::Budget);
            }
        }
        let bump = |p: &str, k: &str, micro: u64| {
            tx.execute(
                "INSERT INTO usage(provider, period, n, micro) VALUES(?1, ?2, 1, ?3)
                 ON CONFLICT(provider, period) DO UPDATE SET n = n + 1, micro = micro + ?3",
                params![p, k, micro as i64],
            )
        };
        let ok = bump(provider, &dk, l.cost_micro).is_ok()
            && bump(provider, &mk, l.cost_micro).is_ok()
            && (l.cost_micro == 0 || bump("_spend", &mk, l.cost_micro).is_ok())
            && client_key
                .as_deref()
                .is_none_or(|k| bump(k, &mk, 0).is_ok())
            && tx.commit().is_ok();
        if ok {
            Ok(Used {
                day: d + 1,
                month: m + 1,
            })
        } else {
            Err(Refusal::CapDaily)
        }
    }

    pub fn used(&self, provider: &str, now: i64) -> Used {
        let db = self.conn();
        let n = |k: String| -> u64 {
            db.query_row(
                "SELECT n FROM usage WHERE provider=?1 AND period=?2",
                params![provider, k],
                |r| r.get::<_, i64>(0),
            )
            .optional()
            .ok()
            .flatten()
            .unwrap_or(0) as u64
        };
        Used {
            day: n(format!("d:{}", day_key(now))),
            month: n(format!("m:{}", month_key(now))),
        }
    }

    /// Spend of the current month, in cost units.
    pub fn spent(&self, now: i64) -> f64 {
        let micro: i64 = self
            .conn()
            .query_row(
                "SELECT micro FROM usage WHERE provider='_spend' AND period=?1",
                params![format!("m:{}", month_key(now))],
                |r| r.get(0),
            )
            .optional()
            .ok()
            .flatten()
            .unwrap_or(0);
        micro as f64 / MICRO
    }

    pub fn cache_put(&self, key: &str, expires: i64, body: &str) {
        let _ = self.conn().execute(
            "INSERT INTO cache(key, expires, body) VALUES(?1, ?2, ?3) ON CONFLICT(key) DO UPDATE SET expires=?2, body=?3",
            params![key, expires, body],
        );
    }

    pub fn cache_load(&self, now: i64, limit: usize) -> Vec<(String, i64, String)> {
        let db = self.conn();
        let Ok(mut st) = db.prepare("SELECT key, expires, body FROM cache WHERE expires > ?1 ORDER BY expires DESC LIMIT ?2") else {
            return vec![];
        };
        st.query_map(params![now, limit as i64], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })
        .map(|rows| rows.flatten().collect())
        .unwrap_or_default()
    }

    pub fn cache_clear(&self) {
        let _ = self.conn().execute("DELETE FROM cache", []);
    }
}

/// A client token row. The token itself is never stored, only its SHA-256.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct TokenRow {
    pub name: String,
    pub hash: String,
    pub created: i64,
    pub revoked: Option<i64>,
    pub rate_per_min: Option<u64>,
    pub monthly_budget: Option<u64>,
}

impl Store {
    pub fn token_add(
        &self,
        name: &str,
        hash: &str,
        now: i64,
        rate: Option<u64>,
        budget: Option<u64>,
    ) -> Result<(), String> {
        self.conn()
            .execute(
                "INSERT INTO tokens(name, hash, created, rate_per_min, monthly_budget) VALUES(?1, ?2, ?3, ?4, ?5)",
                params![name, hash, now, rate.map(|x| x as i64), budget.map(|x| x as i64)],
            )
            .map(|_| ())
            .map_err(|e| match e {
                rusqlite::Error::SqliteFailure(f, _) if f.code == rusqlite::ErrorCode::ConstraintViolation => {
                    "a token with this name exists".to_string()
                }
                _ => "the state database could not be written".to_string(),
            })
    }

    pub fn token_revoke(&self, name: &str, now: i64) -> bool {
        self.conn()
            .execute(
                "UPDATE tokens SET revoked=?2 WHERE name=?1 AND revoked IS NULL",
                params![name, now],
            )
            .map(|n| n > 0)
            .unwrap_or(false)
    }

    fn row(r: &rusqlite::Row<'_>) -> rusqlite::Result<TokenRow> {
        Ok(TokenRow {
            name: r.get(0)?,
            hash: r.get(1)?,
            created: r.get(2)?,
            revoked: r.get(3)?,
            rate_per_min: r.get::<_, Option<i64>>(4)?.map(|x| x as u64),
            monthly_budget: r.get::<_, Option<i64>>(5)?.map(|x| x as u64),
        })
    }

    pub fn token_by_hash(&self, hash: &str) -> Option<TokenRow> {
        self.conn()
            .query_row(
                "SELECT name, hash, created, revoked, rate_per_min, monthly_budget FROM tokens WHERE hash=?1",
                params![hash],
                Self::row,
            )
            .optional()
            .ok()
            .flatten()
    }

    pub fn token_list(&self) -> Vec<TokenRow> {
        let db = self.conn();
        let Ok(mut st) = db.prepare("SELECT name, hash, created, revoked, rate_per_min, monthly_budget FROM tokens ORDER BY name") else {
            return vec![];
        };
        st.query_map([], Self::row)
            .map(|r| r.flatten().collect())
            .unwrap_or_default()
    }

    /// Quota calls a client has made this month.
    pub fn client_used(&self, name: &str, now: i64) -> u64 {
        self.used(&format!("client:{name}"), now).month
    }
}

/// One stored version of the overrides edited from the settings page.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ConfigVersion {
    pub id: i64,
    pub created: i64,
    pub note: String,
}

impl Store {
    /// The newest version and its overrides (a JSON object as text).
    pub fn config_active(&self) -> Option<(i64, String)> {
        self.conn()
            .query_row(
                "SELECT id, overlay FROM config_versions ORDER BY id DESC LIMIT 1",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()
            .ok()
            .flatten()
    }

    pub fn config_get(&self, id: i64) -> Option<String> {
        self.conn()
            .query_row(
                "SELECT overlay FROM config_versions WHERE id=?1",
                params![id],
                |r| r.get(0),
            )
            .optional()
            .ok()
            .flatten()
    }

    /// Store a new version and keep the last 50. Returns its id.
    pub fn config_put(&self, now: i64, note: &str, overlay: &str) -> Result<i64, String> {
        let db = self.conn();
        db.execute(
            "INSERT INTO config_versions(created, note, overlay) VALUES(?1, ?2, ?3)",
            params![now, note, overlay],
        )
        .map_err(|_| "the state database could not be written".to_string())?;
        let id = db.last_insert_rowid();
        let _ = db.execute(
            "DELETE FROM config_versions WHERE id <= ?1 - 50",
            params![id],
        );
        Ok(id)
    }

    pub fn config_versions(&self) -> Vec<ConfigVersion> {
        let db = self.conn();
        let Ok(mut st) =
            db.prepare("SELECT id, created, note FROM config_versions ORDER BY id DESC LIMIT 50")
        else {
            return vec![];
        };
        st.query_map([], |r| {
            Ok(ConfigVersion {
                id: r.get(0)?,
                created: r.get(1)?,
                note: r.get(2)?,
            })
        })
        .map(|r| r.flatten().collect())
        .unwrap_or_default()
    }

    /// Change the limits of an existing, active token. False when there is no such token.
    pub fn token_update(&self, name: &str, rate: Option<u64>, budget: Option<u64>) -> bool {
        self.conn()
            .execute(
                "UPDATE tokens SET rate_per_min=?2, monthly_budget=?3 WHERE name=?1 AND revoked IS NULL",
                params![name, rate.map(|x| x as i64), budget.map(|x| x as i64)],
            )
            .map(|n| n > 0)
            .unwrap_or(false)
    }
}
