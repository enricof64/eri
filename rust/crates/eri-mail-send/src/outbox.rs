// SPDX-License-Identifier: MPL-2.0
//! The durable store of the outbox: cards, idempotency claims, rate-limit events, HTTP idempotency and the audit trail.
//!
//! Its OWN SQLite file (`outbox.db`, created here on first use; never inside a mailbox store directory, so no existing store gets
//! DDL). Message content (the draft with its attachments) is sealed with the store's AES-256-GCM row format and bound to the card
//! id. Nothing else in the file is content: audit rows hold opaque refs only (keyed hashes), never an address or a subject.
use crate::message::{Attachment, Draft};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use eri_mail_core::crypto::{mac, open_sealed, seal};
use rusqlite::{Connection, OptionalExtension, params};
use serde::{Deserialize, Serialize};
use std::path::Path;
use std::sync::Mutex;

const SCHEMA: &str = "
CREATE TABLE IF NOT EXISTS cards (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, mailbox TEXT NOT NULL, state TEXT NOT NULL,
  attempt INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0, send_at INTEGER, due_utc INTEGER, tz TEXT NOT NULL DEFAULT '',
  lease_until INTEGER, resolved INTEGER NOT NULL DEFAULT 0, payload BLOB NOT NULL, nonce TEXT NOT NULL DEFAULT '', thread_id TEXT NOT NULL DEFAULT '',
  result TEXT NOT NULL DEFAULT '', created INTEGER NOT NULL, updated INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_cards_state ON cards(state, send_at);
CREATE INDEX IF NOT EXISTS ix_cards_due ON cards(state, due_utc);
CREATE TABLE IF NOT EXISTS idem (key TEXT PRIMARY KEY, status TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS http_idem (person TEXT NOT NULL, scope TEXT NOT NULL, key TEXT NOT NULL, body_hash TEXT NOT NULL,
  answer TEXT NOT NULL, ts INTEGER NOT NULL, PRIMARY KEY (person, scope, key));
CREATE TABLE IF NOT EXISTS events (person TEXT NOT NULL, kind TEXT NOT NULL, ref TEXT NOT NULL DEFAULT '', ts INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_events ON events(person, kind, ts);
CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts INTEGER NOT NULL, card_ref TEXT NOT NULL,
  mailbox_ref TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL, code TEXT NOT NULL, size_class TEXT NOT NULL);
PRAGMA user_version = 1;";

pub struct Outbox {
    db: Mutex<Connection>,
    /// AES-256-GCM key of the sealed payloads.
    seal_key: Vec<u8>,
    /// HMAC key of the opaque references.
    ref_key: Vec<u8>,
}

/// One master key, three purposes: sealing, opaque references, Message-IDs. A subkey never stands in for another.
pub fn subkey(master: &[u8], label: &str) -> Vec<u8> {
    let hk = hkdf::Hkdf::<sha2::Sha256>::new(Some(b"eri-mail-send-v1"), master);
    let mut out = vec![0u8; 32];
    hk.expand(label.as_bytes(), &mut out)
        .expect("32 bytes is a valid HKDF length");
    out
}

#[derive(Debug, Clone)]
pub struct Card {
    pub id: String,
    pub person: String,
    pub mailbox: String,
    pub state: String,
    pub attempt: i64,
    pub tries: i64,
    pub send_at: Option<i64>,
    pub due_utc: Option<i64>,
    pub tz: String,
    pub resolved: bool,
    pub thread_id: String,
    pub result: String,
    pub payload: Vec<u8>,
    pub nonce: String,
}

#[derive(Serialize, Deserialize)]
struct StoredAtt {
    name: String,
    mime: String,
    b64: String,
}

#[derive(Serialize, Deserialize)]
struct Stored {
    from: String,
    to: Vec<String>,
    cc: Vec<String>,
    subject: String,
    body: String,
    in_reply_to: String,
    references: String,
    attachments: Vec<StoredAtt>,
}

pub fn pack(d: &Draft) -> Vec<u8> {
    let s = Stored {
        from: d.from.clone(),
        to: d.to.clone(),
        cc: d.cc.clone(),
        subject: d.subject.clone(),
        body: d.body.clone(),
        in_reply_to: d.in_reply_to.clone(),
        references: d.references.clone(),
        attachments: d
            .attachments
            .iter()
            .map(|a| StoredAtt {
                name: a.name.clone(),
                mime: a.mime.clone(),
                b64: B64.encode(&a.data),
            })
            .collect(),
    };
    serde_json::to_vec(&s).unwrap_or_default()
}

pub fn unpack(b: &[u8]) -> Option<Draft> {
    let s: Stored = serde_json::from_slice(b).ok()?;
    Some(Draft {
        from: s.from,
        to: s.to,
        cc: s.cc,
        subject: s.subject,
        body: s.body,
        in_reply_to: s.in_reply_to,
        references: s.references,
        attachments: s
            .attachments
            .into_iter()
            .map(|a| Attachment {
                name: a.name,
                mime: a.mime,
                data: B64.decode(a.b64).unwrap_or_default(),
            })
            .collect(),
    })
}

fn row(r: &rusqlite::Row<'_>) -> rusqlite::Result<Card> {
    Ok(Card {
        id: r.get("id")?,
        person: r.get("person")?,
        mailbox: r.get("mailbox")?,
        state: r.get("state")?,
        attempt: r.get("attempt")?,
        tries: r.get("tries")?,
        send_at: r.get("send_at")?,
        due_utc: r.get("due_utc")?,
        tz: r.get("tz")?,
        resolved: r.get::<_, i64>("resolved")? != 0,
        thread_id: r.get("thread_id")?,
        result: r.get("result")?,
        payload: r.get("payload")?,
        nonce: r.get("nonce")?,
    })
}

impl Outbox {
    /// Open (and create on first use) the outbox file. `key` is a 32-byte data key.
    pub fn open(path: &Path, key: &[u8]) -> Result<Outbox, &'static str> {
        if key.len() != 32 {
            return Err("outbox.key");
        }
        let c = Connection::open(path).map_err(|_| "outbox.open")?;
        let _ = c.execute_batch(
            "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA busy_timeout=5000;",
        );
        c.execute_batch(SCHEMA).map_err(|_| "outbox.schema")?;
        Ok(Outbox {
            db: Mutex::new(c),
            seal_key: subkey(key, "seal"),
            ref_key: subkey(key, "ref"),
        })
    }

    pub fn with<T>(
        &self,
        f: impl FnOnce(&Connection) -> rusqlite::Result<T>,
    ) -> Result<T, &'static str> {
        let g = self.db.lock().map_err(|_| "outbox.lock")?;
        f(&g).map_err(|_| "outbox.db")
    }

    /// An opaque, stable reference for audit lines (keyed hash, 12 hex).
    pub fn opaque(&self, v: &str) -> String {
        mac(&self.ref_key, v)[..12].to_string()
    }

    pub fn seal_draft(&self, mailbox: &str, id: &str, d: &Draft) -> Result<Vec<u8>, &'static str> {
        seal(&self.seal_key, mailbox, id, &pack(d)).map_err(|_| "outbox.seal")
    }

    pub fn open_draft(&self, c: &Card) -> Option<Draft> {
        unpack(&open_sealed(&self.seal_key, &c.mailbox, &c.id, &c.payload).ok()?)
    }

    pub fn card(&self, id: &str) -> Result<Option<Card>, &'static str> {
        self.with(|c| {
            c.query_row("SELECT * FROM cards WHERE id=?1", params![id], row)
                .optional()
        })
    }

    pub fn cards_where(
        &self,
        sql_where: &str,
        args: &[&dyn rusqlite::ToSql],
    ) -> Result<Vec<Card>, &'static str> {
        self.with(|c| {
            let mut st = c.prepare(&format!("SELECT * FROM cards WHERE {sql_where}"))?;
            st.query_map(args, row)?.collect()
        })
    }

    /// Rate-limit bookkeeping: count within the window, then (when allowed) record. Atomic under the mutex.
    pub fn take(
        &self,
        person: &str,
        kind: &str,
        rf: &str,
        now: i64,
        per_min: u32,
        per_day: u32,
    ) -> Result<bool, &'static str> {
        let t = [Take::new(person, kind, rf, per_min, per_day, "")];
        self.with(|c| take_all_in(c, now, &t).map(|r| r.is_none()))
    }

    /// Run `f` in one `BEGIN IMMEDIATE` transaction under the mutex: it commits when `f` answers `(_, true)` and rolls back on
    /// `(_, false)` or an error. A refused request therefore leaves neither a state change nor a consumed token behind.
    pub fn with_tx<T>(
        &self,
        f: impl FnOnce(&Connection) -> rusqlite::Result<(T, bool)>,
    ) -> Result<T, &'static str> {
        let g = self.db.lock().map_err(|_| "outbox.lock")?;
        g.execute_batch("BEGIN IMMEDIATE")
            .map_err(|_| "outbox.db")?;
        match f(&g) {
            Ok((v, true)) => {
                if g.execute_batch("COMMIT").is_err() {
                    let _ = g.execute_batch("ROLLBACK");
                    return Err("outbox.db");
                }
                Ok(v)
            }
            Ok((v, false)) => {
                let _ = g.execute_batch("ROLLBACK");
                Ok(v)
            }
            Err(_) => {
                let _ = g.execute_batch("ROLLBACK");
                Err("outbox.db")
            }
        }
    }

    #[allow(clippy::too_many_arguments)] // one audit line = these eight facts, all opaque or numeric
    pub fn audit(
        &self,
        now: i64,
        card_id: &str,
        mailbox: &str,
        attempt: i64,
        state: &str,
        code: &str,
        size: usize,
    ) {
        let class = match size {
            0..=100_000 => "s",
            100_001..=2_000_000 => "m",
            _ => "l",
        };
        let (cr, mr) = (self.opaque(card_id), self.opaque(mailbox));
        let _ = self.with(|c| {
            c.execute("INSERT INTO audit(ts, card_ref, mailbox_ref, attempt, state, code, size_class) VALUES (?1,?2,?3,?4,?5,?6,?7)",
                params![now, cr, mr, attempt, state, code, class])
        });
    }

    pub fn idem_get(&self, key: &str) -> Result<Option<String>, &'static str> {
        self.with(|c| {
            c.query_row("SELECT status FROM idem WHERE key=?1", params![key], |r| {
                r.get(0)
            })
            .optional()
        })
    }

    /// Claim `key`: `Ok(None)` = ours (now `running`); `Ok(Some(status))` = it already existed.
    pub fn idem_claim(&self, key: &str, now: i64) -> Result<Option<String>, &'static str> {
        self.with(|c| {
            let n = c.execute(
                "INSERT OR IGNORE INTO idem(key, status, updated) VALUES (?1,'running',?2)",
                params![key, now],
            )?;
            if n == 1 {
                return Ok(None);
            }
            c.query_row("SELECT status FROM idem WHERE key=?1", params![key], |r| {
                r.get(0)
            })
            .map(Some)
        })
    }

    /// When the claim last changed (to tell a live `running` from one a crash left behind).
    pub fn idem_updated(&self, key: &str) -> Result<Option<i64>, &'static str> {
        self.with(|c| {
            c.query_row("SELECT updated FROM idem WHERE key=?1", params![key], |r| {
                r.get(0)
            })
            .optional()
        })
    }

    pub fn idem_set(&self, key: &str, status: &str, now: i64) -> Result<(), &'static str> {
        self.with(|c| {
            c.execute(
                "UPDATE idem SET status=?2, updated=?3 WHERE key=?1",
                params![key, status, now],
            )
            .map(|_| ())
        })
    }
}

/// One rate-limit bucket to consume: who, which counter, the per-minute and per-day ceilings (0 = none), and the error code a
/// refusal answers with.
pub struct Take<'a> {
    pub person: &'a str,
    pub kind: String,
    pub rf: String,
    pub per_min: u32,
    pub per_day: u32,
    pub code: &'static str,
}

impl<'a> Take<'a> {
    pub fn new(
        person: &'a str,
        kind: &str,
        rf: &str,
        per_min: u32,
        per_day: u32,
        code: &'static str,
    ) -> Self {
        Take {
            person,
            kind: kind.to_string(),
            rf: rf.to_string(),
            per_min,
            per_day,
            code,
        }
    }
}

/// All-or-nothing: count every bucket first and record them only when none is full. `Some(i)` = bucket `i` refused, nothing
/// was recorded. Call it inside the transaction that also does the state change.
pub fn take_all_in(c: &Connection, now: i64, ts: &[Take]) -> rusqlite::Result<Option<usize>> {
    c.execute("DELETE FROM events WHERE ts<?1", params![now - 86_400 * 2])?;
    for (i, t) in ts.iter().enumerate() {
        let count = |since: i64| -> rusqlite::Result<u32> {
            c.query_row(
                "SELECT COUNT(*) FROM events WHERE person=?1 AND kind=?2 AND ts>?3",
                params![t.person, t.kind, since],
                |r| r.get(0),
            )
        };
        if (t.per_min > 0 && count(now - 60)? >= t.per_min)
            || (t.per_day > 0 && count(now - 86_400)? >= t.per_day)
        {
            return Ok(Some(i));
        }
    }
    for t in ts {
        c.execute(
            "INSERT INTO events(person, kind, ref, ts) VALUES (?1,?2,?3,?4)",
            params![t.person, t.kind, t.rf, now],
        )?;
    }
    Ok(None)
}
