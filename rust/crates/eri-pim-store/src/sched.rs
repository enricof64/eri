// SPDX-License-Identifier: MPL-2.0
//! The SQL of scheduling (migration 0035): the mark on an event, the ledger, confirmed addresses, proposals and the inbox.
//!
//! This module knows nothing about invitations: it stores and counts rows. What may be sent is decided in `eri-pim-sched` and the
//! service. Nothing in `put_object`, `restore_tree` or the importers touches these tables; a row written by them has
//! `sched_mode = 'none'` (the column default), which is the whole point.

use crate::{Result, Store};
use std::collections::HashSet;

#[derive(Debug, Clone, Default)]
pub struct SchedSettings {
    pub enabled: bool,
    /// RFC 3339, written once when scheduling is first turned on
    pub live_since: Option<String>,
}

#[derive(Debug, Clone)]
pub struct LedgerRow {
    pub id: i64,
    pub person: String,
    pub uid: String,
    pub attendee: String,
    pub method: String,
    pub sequence: i32,
    pub status: String,
    pub reason: String,
    pub created_at: String,
}

#[derive(Debug, Clone)]
pub struct InboxRow {
    pub id: i64,
    pub uid: String,
    pub method: String,
    pub sender: String,
    pub status: String,
    pub received_at: String,
    pub raw: Vec<u8>,
}

pub struct NewLedger<'a> {
    pub idem_key: &'a str,
    pub person: &'a str,
    pub calendar_id: i64,
    pub uid: &'a str,
    pub attendee: &'a str,
    pub method: &'a str,
    pub sequence: i32,
    pub status: &'a str,
    pub reason: &'a str,
    pub message_hash: &'a str,
}

impl Store {
    pub async fn sched_settings(&self) -> Result<SchedSettings> {
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "SELECT coalesce((value->>'enabled')::boolean, false), value->>'live_since' FROM brain_settings WHERE key = 'pim.scheduling'",
                &[],
            )
            .await?;
        Ok(r.map_or_else(SchedSettings::default, |r| SchedSettings {
            enabled: r.get(0),
            live_since: r.get(1),
        }))
    }

    pub async fn sched_mode_of(&self, cal: i64, href: &str) -> Result<Option<String>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT sched_mode FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
            &[&cal, &href],
        )
        .await?
        .map(|r| r.get(0)))
    }

    /// The ONLY writer of `sched_mode = 'person'`. Called by the service for an event a person created or enabled, never by
    /// import, restore or rebuild.
    pub async fn set_sched_mode(&self, cal: i64, href: &str, mode: &str) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "UPDATE pim.cal_object SET sched_mode = $3 WHERE calendar_id = $1 AND href = $2",
            &[&cal, &href, &mode],
        )
        .await?;
        Ok(())
    }

    pub async fn sched_uid_known(&self, cal: i64, uid: &str) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.query_one(
            "SELECT EXISTS (SELECT 1 FROM pim.sched_ledger WHERE calendar_id = $1 AND uid = $2)",
            &[&cal, &uid],
        )
        .await?
        .get(0))
    }

    /// How many of `keys` the ledger already has, how many messages this person planned in the last day, and which of
    /// `addresses` they confirmed.
    pub async fn sched_facts(
        &self,
        person: &str,
        keys: &[String],
        addresses: &[String],
    ) -> Result<(HashSet<String>, usize, HashSet<String>)> {
        let c = self.conn().await?;
        let known: HashSet<String> = c
            .query(
                "SELECT idem_key FROM pim.sched_ledger WHERE idem_key = ANY($1)",
                &[&keys],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let n: i64 = c
            .query_one(
                "SELECT count(*) FROM pim.sched_ledger WHERE person = $1 AND created_at > now() - interval '1 day' AND status IN ('planned', 'sent', 'dry_run', 'pending_confirmation')",
                &[&person],
            )
            .await?
            .get(0);
        let confirmed: HashSet<String> = c
            .query(
                "SELECT address FROM pim.sched_address WHERE person = $1 AND address = ANY($2)",
                &[&person, &addresses],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        Ok((known, n as usize, confirmed))
    }

    /// Writes by one actor (a device token, an API caller) in the last `minutes`: the burst breaker's input.
    pub async fn recent_writes_by(&self, changed_by: &str, minutes: i32) -> Result<usize> {
        let c = self.conn().await?;
        let n: i64 = c
            .query_one(
                "SELECT count(*) FROM pim.change_log WHERE collection_kind = 'calendar' AND changed_by = $1 AND at > now() - make_interval(mins => $2::int)",
                &[&changed_by, &minutes],
            )
            .await?
            .get(0);
        Ok(n as usize)
    }

    /// Plan a message: false when the ledger already holds this idempotency key (nothing is done twice).
    pub async fn ledger_insert(&self, n: &NewLedger<'_>) -> Result<bool> {
        let c = self.conn().await?;
        let r = c
            .execute(
                "INSERT INTO pim.sched_ledger (idem_key, person, calendar_id, uid, attendee, method, sequence, status, reason, message_hash)
                 VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) ON CONFLICT (idem_key) DO NOTHING",
                &[&n.idem_key, &n.person, &n.calendar_id, &n.uid, &n.attendee, &n.method, &n.sequence, &n.status, &n.reason, &n.message_hash],
            )
            .await?;
        Ok(r == 1)
    }

    pub async fn ledger_set(&self, idem_key: &str, status: &str, reason: &str) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "UPDATE pim.sched_ledger SET status = $2, reason = $3, updated_at = now() WHERE idem_key = $1",
            &[&idem_key, &status, &reason],
        )
        .await?;
        Ok(())
    }

    pub async fn ledger_list(&self, person: &str, limit: i64) -> Result<Vec<LedgerRow>> {
        let c = self.conn().await?;
        Ok(c
            .query(
                "SELECT id, person, uid, attendee, method, sequence, status, reason, created_at::text FROM pim.sched_ledger WHERE person = $1 ORDER BY id DESC LIMIT $2",
                &[&person, &limit],
            )
            .await?
            .iter()
            .map(|r| LedgerRow {
                id: r.get(0),
                person: r.get(1),
                uid: r.get(2),
                attendee: r.get(3),
                method: r.get(4),
                sequence: r.get(5),
                status: r.get(6),
                reason: r.get(7),
                created_at: r.get(8),
            })
            .collect())
    }

    /// A person's yes to an address. Messages that were waiting for it stay in the ledger as `pending_confirmation`: a person
    /// edits the event again (or approves it) to send; nothing sends on its own later.
    pub async fn confirm_address(&self, person: &str, address: &str) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.sched_address (person, address) VALUES ($1, $2) ON CONFLICT DO NOTHING",
            &[&person, &address],
        )
        .await?;
        Ok(())
    }

    pub async fn proposal_insert(
        &self,
        person: &str,
        cal: i64,
        uid: &str,
        by: &str,
        intents: &serde_json::Value,
    ) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c
            .query_one(
                "INSERT INTO pim.sched_proposal (person, calendar_id, uid, proposed_by, intents) VALUES ($1, $2, $3, $4, $5::text::jsonb) RETURNING id",
                &[&person, &cal, &uid, &by, &intents.to_string()],
            )
            .await?
            .get(0))
    }

    pub async fn proposal_take(
        &self,
        person: &str,
        id: i64,
    ) -> Result<Option<(i64, String, serde_json::Value)>> {
        let c = self.conn().await?;
        Ok(c
            .query_opt(
                "UPDATE pim.sched_proposal SET status = 'approved' WHERE id = $1 AND person = $2 AND status = 'pending' RETURNING calendar_id, uid, intents::text",
                &[&id, &person],
            )
            .await?
            .map(|r| (r.get(0), r.get(1), serde_json::from_str(&r.get::<_, String>(2)).unwrap_or_default())))
    }

    pub async fn inbox_insert(
        &self,
        person: &str,
        uid: &str,
        method: &str,
        sender: &str,
        raw: &[u8],
    ) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c
            .query_one(
                "INSERT INTO pim.sched_inbox (person, uid, method, sender, raw) VALUES ($1, $2, $3, $4, $5) RETURNING id",
                &[&person, &uid, &method, &sender, &raw],
            )
            .await?
            .get(0))
    }

    /// What waits in a person's inbox (newest first). Never another person's.
    pub async fn inbox_list(&self, person: &str, limit: i64) -> Result<Vec<InboxRow>> {
        let c = self.conn().await?;
        Ok(c
            .query(
                "SELECT id, uid, method, sender, status, received_at::text, raw FROM pim.sched_inbox WHERE person = $1 ORDER BY id DESC LIMIT $2",
                &[&person, &limit],
            )
            .await?
            .iter()
            .map(|r| InboxRow {
                id: r.get(0),
                uid: r.get(1),
                method: r.get(2),
                sender: r.get(3),
                status: r.get(4),
                received_at: r.get(5),
                raw: r.get(6),
            })
            .collect())
    }

    pub async fn inbox_get(&self, person: &str, id: i64) -> Result<Option<InboxRow>> {
        let c = self.conn().await?;
        Ok(c
            .query_opt(
                "SELECT id, uid, method, sender, status, received_at::text, raw FROM pim.sched_inbox WHERE person = $1 AND id = $2",
                &[&person, &id],
            )
            .await?
            .map(|r| InboxRow {
                id: r.get(0),
                uid: r.get(1),
                method: r.get(2),
                sender: r.get(3),
                status: r.get(4),
                received_at: r.get(5),
                raw: r.get(6),
            }))
    }

    /// `new` -> `applied` or `dismissed`, once: false when it was not `new` any more (two clicks do one thing).
    pub async fn inbox_close(&self, person: &str, id: i64, status: &str) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "UPDATE pim.sched_inbox SET status = $3 WHERE person = $1 AND id = $2 AND status = 'new'",
            &[&person, &id, &status],
        )
        .await?
            == 1)
    }

    /// Whether this person accepted an invitation to `uid` that came from `sender`: an address they already deal with.
    pub async fn inbox_correspondent(&self, person: &str, uid: &str, sender: &str) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT 1 FROM pim.sched_inbox WHERE person = $1 AND uid = $2 AND sender = $3 AND status = 'applied' LIMIT 1",
            &[&person, &uid, &sender],
        )
        .await?
        .is_some())
    }

    /// Whether this exact message (same sender, method, bytes) is already waiting or was handled: a mail delivered twice is one item.
    pub async fn inbox_seen(
        &self,
        person: &str,
        sender: &str,
        method: &str,
        raw: &[u8],
    ) -> Result<Option<i64>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT id FROM pim.sched_inbox WHERE person = $1 AND sender = $2 AND method = $3 AND raw = $4 LIMIT 1",
            &[&person, &sender, &method, &raw],
        )
        .await?
        .map(|r| r.get(0)))
    }
}
