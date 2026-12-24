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
}

impl Refusal {
    pub fn as_str(self) -> &'static str {
        match self {
            Refusal::CapDaily => "cap_daily",
            Refusal::CapMonthly => "cap_monthly",
            Refusal::Budget => "budget_reached",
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
#[derive(Clone, Copy, Debug, Default)]
pub struct Limits {
    pub daily_cap: u64,
    pub monthly_cap: u64,
    /// a hard cap can be lifted per provider by the operator (`allow_over_cap`)
    pub enforce_caps: bool,
    pub cost_micro: u64,
    /// monthly spend ceiling over all quota providers, 0 = none
    pub ceiling_micro: u64,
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
