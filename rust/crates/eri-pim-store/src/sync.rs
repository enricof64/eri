// SPDX-License-Identifier: MPL-2.0
//! The store side of two-way calendar sync (docs/dev/eri-pim-twoway-sync.md): the change journal with its origin, the links, the
//! engine's state and the audit of runs.
//!
//! * **Origin is decided here, from who wrote**, and fails closed: only a person's own route (`api:`, `device:`) and an approved agent
//!   proposal (`agent:`) are origins that may ever leave for a remote calendar. An import, an iTIP message, a rebuild and any writer
//!   that does not say who it is are data movement. (This crate does not name the sync engine: the origin is plain text.)
//! * The journal is `pim.change_log`; this module only reads it, and applies a remote change with an origin that is never pushed back.
//! * Nothing here logs a value; the state and the audit hold ids and hashes, never an event's text.

use crate::dav::Cond;
use crate::{Result, Store, StoreError, TS};
use serde_json::Value;

/// The origin of a change from the `changed_by` tag of the writer: `person`, `agent`, `sync`, `conflict`, `rebuild` or `import`.
/// Anything not recognised is `import`: never pushed.
pub fn origin_of(who: &str) -> &'static str {
    let w = who.trim();
    let head = w.split(':').next().unwrap_or("");
    match head {
        "api" | "device" => "person",
        "agent" => "agent",
        "sync" => "sync",
        "conflict" => "conflict",
        "rebuild" | "restore" | "replay" => "rebuild",
        _ => "import",
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct JournalRow {
    pub seq: i64,
    pub uid: String,
    /// `put` or `delete`
    pub op: String,
    pub origin: String,
    /// RFC 3339 UTC
    pub at: String,
    /// the object's bytes now (None for a delete, or when the object has been deleted since)
    pub raw: Option<Vec<u8>>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinkRow {
    pub id: String,
    pub calendar_id: i64,
    pub owner_scope: String,
    pub kind: String,
    pub remote_ref: String,
    pub account_ref: String,
    pub base_url: String,
    pub enabled: bool,
    pub direction: String,
    pub notify: String,
    pub invited: String,
    pub window_back_days: i32,
    pub max_writes_per_run: i32,
    pub interval_secs: i32,
    pub dry_run: bool,
}

const LINK_COLS: &str = "id, calendar_id, owner_scope, kind, remote_ref, account_ref, base_url, enabled, direction, notify, invited, window_back_days, max_writes_per_run, interval_secs, dry_run";

fn link_of(r: &tokio_postgres::Row) -> LinkRow {
    LinkRow {
        id: r.get(0),
        calendar_id: r.get(1),
        owner_scope: r.get(2),
        kind: r.get(3),
        remote_ref: r.get(4),
        account_ref: r.get(5),
        base_url: r.get(6),
        enabled: r.get(7),
        direction: r.get(8),
        notify: r.get(9),
        invited: r.get(10),
        window_back_days: r.get(11),
        max_writes_per_run: r.get(12),
        interval_secs: r.get(13),
        dry_run: r.get(14),
    }
}

/// What a person may change on a link. `None` = leave as it is.
#[derive(Debug, Clone, Default)]
pub struct LinkPatch {
    pub enabled: Option<bool>,
    pub direction: Option<String>,
    pub notify: Option<String>,
    pub invited: Option<String>,
    pub window_back_days: Option<i32>,
    pub max_writes_per_run: Option<i32>,
    pub interval_secs: Option<i32>,
    pub dry_run: Option<bool>,
}

#[derive(Debug, Clone)]
pub struct NewLink {
    pub id: String,
    pub calendar_id: i64,
    pub owner_scope: String,
    pub kind: String,
    pub remote_ref: String,
    pub account_ref: String,
    pub base_url: String,
}

fn href_of(uid: &str) -> String {
    format!(
        "{}.ics",
        uid.replace(['/', '\\', ':', '?', '#', '%', ' '], "_")
    )
}

impl Store {
    /// `pim.sync` of `brain_settings` (the switch the migration writes as off). Missing row = off.
    pub async fn sync_flag(&self) -> Result<bool> {
        let c = self.conn().await?;
        let r = c
            .query_opt("SELECT coalesce((value->>'enabled')::boolean, false) FROM brain_settings WHERE key = 'pim.sync'", &[])
            .await?;
        Ok(r.is_some_and(|r| r.get::<_, bool>(0)))
    }

    /// Journal rows of a calendar after `after`, in order, with the object's current bytes.
    pub async fn sync_journal(&self, cal: i64, after: i64, limit: i64) -> Result<Vec<JournalRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!(
                    "SELECT l.seq, l.uid, l.op, l.origin, to_char(l.at AT TIME ZONE 'UTC', {TS}), o.raw
                       FROM pim.change_log l LEFT JOIN pim.cal_object o ON o.calendar_id = l.collection_id AND o.href = l.href
                      WHERE l.collection_kind = 'calendar' AND l.collection_id = $1 AND l.seq > $2
                      ORDER BY l.seq LIMIT $3"
                ),
                &[&cal, &after, &limit],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| JournalRow {
                seq: r.get(0),
                uid: r.get(1),
                op: r.get(2),
                origin: r.get(3),
                at: r.get(4),
                raw: r.get(5),
            })
            .collect())
    }

    /// The bytes of the object with this UID in the calendar.
    pub async fn sync_get(&self, cal: i64, uid: &str) -> Result<Option<Vec<u8>>> {
        Ok(self.object_by_uid(cal, uid).await?.map(|o| o.raw))
    }

    /// Create or replace an object as a change of `origin` `sync` (never pushed back). Returns the journal position after it.
    pub async fn sync_apply_upsert(
        &self,
        cal: i64,
        uid: &str,
        ics: &[u8],
        link: &str,
    ) -> Result<i64> {
        let href = match self.object_by_uid(cal, uid).await? {
            Some(o) => o.href,
            None => href_of(uid),
        };
        self.put_object(cal, &href, ics, &Cond::default(), &format!("sync:{link}"))
            .await?;
        self.cal_seq(cal).await
    }

    /// Delete an object as a change of `origin` `sync`. A missing object is a success.
    pub async fn sync_apply_delete(&self, cal: i64, uid: &str, link: &str) -> Result<i64> {
        if let Some(o) = self.object_by_uid(cal, uid).await? {
            self.delete_object(cal, &o.href, None, &format!("sync:{link}"))
                .await?;
        }
        self.cal_seq(cal).await
    }

    /// A conflict copy: a new object, origin `conflict`, which is never pushed.
    pub async fn sync_conflict_copy(
        &self,
        cal: i64,
        uid: &str,
        ics: &[u8],
        link: &str,
    ) -> Result<i64> {
        self.put_object(
            cal,
            &href_of(uid),
            ics,
            &Cond::default(),
            &format!("conflict:{link}"),
        )
        .await?;
        self.cal_seq(cal).await
    }

    /// The objects of a calendar that are conflict copies (`X-ERI-CONFLICT-OF`): (uid, uid of the original).
    pub async fn sync_conflict_copies(&self, cal: i64) -> Result<Vec<(String, String)>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT uid, raw FROM pim.cal_object WHERE calendar_id = $1 AND position('X-ERI-CONFLICT-OF:' in convert_from(raw, 'UTF8')) > 0 ORDER BY uid",
                &[&cal],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| {
                let raw: Vec<u8> = r.get(1);
                let text = String::from_utf8_lossy(&raw);
                let of = text
                    .lines()
                    .find_map(|l| l.trim_end().strip_prefix("X-ERI-CONFLICT-OF:"))
                    .unwrap_or("")
                    .to_string();
                (r.get(0), of)
            })
            .collect())
    }

    // ------------------------------------------------------------------------------------------------------------ links

    pub async fn sync_links(
        &self,
        scope: Option<&str>,
        only_enabled: bool,
    ) -> Result<Vec<LinkRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!(
                    "SELECT {LINK_COLS} FROM pim.sync_link WHERE ($1::text IS NULL OR owner_scope = $1) AND (NOT $2 OR enabled) ORDER BY id"
                ),
                &[&scope, &only_enabled],
            )
            .await?;
        Ok(rows.iter().map(link_of).collect())
    }

    /// The enabled link that WRITES to a remote from this calendar (direction `write` or `both`), if any. Without the sync table (a database
    /// that has not run that migration) there is none.
    pub async fn calendar_write_link(&self, cal: i64) -> Result<Option<LinkRow>> {
        let c = self.conn().await?;
        if !c
            .query_one("SELECT to_regclass('pim.sync_link') IS NOT NULL", &[])
            .await?
            .get::<_, bool>(0)
        {
            return Ok(None);
        }
        Ok(c.query_opt(
            &format!("SELECT {LINK_COLS} FROM pim.sync_link WHERE calendar_id = $1 AND enabled AND direction IN ('write', 'both') ORDER BY id LIMIT 1"),
            &[&cal],
        )
        .await?
        .map(|r| link_of(&r)))
    }

    pub async fn sync_link(&self, id: &str) -> Result<Option<LinkRow>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            &format!("SELECT {LINK_COLS} FROM pim.sync_link WHERE id = $1"),
            &[&id],
        )
        .await?
        .map(|r| link_of(&r)))
    }

    /// A new link is disabled, read-only, with the remote told to stay quiet, guests held, and in preview.
    pub async fn sync_link_create(&self, n: &NewLink) -> Result<LinkRow> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.sync_link (id, calendar_id, owner_scope, kind, remote_ref, account_ref, base_url) VALUES ($1, $2, $3, $4, $5, $6, $7)",
            &[&n.id, &n.calendar_id, &n.owner_scope, &n.kind, &n.remote_ref, &n.account_ref, &n.base_url],
        )
        .await
        .map_err(|e| {
            if e.as_db_error().is_some_and(|d| d.code().code() == "23505") {
                StoreError::Conflict
            } else {
                StoreError::from(e)
            }
        })?;
        self.sync_link(&n.id).await?.ok_or(StoreError::NotFound)
    }

    pub async fn sync_link_patch(&self, id: &str, p: &LinkPatch) -> Result<LinkRow> {
        let c = self.conn().await?;
        let n = c
            .execute(
                "UPDATE pim.sync_link SET
                   enabled = coalesce($2, enabled), direction = coalesce($3, direction), notify = coalesce($4, notify),
                   invited = coalesce($5, invited), window_back_days = coalesce($6, window_back_days),
                   max_writes_per_run = coalesce($7, max_writes_per_run), interval_secs = coalesce($8, interval_secs),
                   dry_run = coalesce($9, dry_run), updated_at = now()
                 WHERE id = $1",
                &[&id, &p.enabled, &p.direction, &p.notify, &p.invited, &p.window_back_days, &p.max_writes_per_run, &p.interval_secs, &p.dry_run],
            )
            .await?;
        if n == 0 {
            return Err(StoreError::NotFound);
        }
        self.sync_link(id).await?.ok_or(StoreError::NotFound)
    }

    pub async fn sync_link_delete(&self, id: &str) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute("DELETE FROM pim.sync_link WHERE id = $1", &[&id])
            .await?
            > 0)
    }

    // ------------------------------------------------------------------------------------------------------------ state, audit

    pub async fn sync_state_get(&self, link: &str) -> Result<Option<Value>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT state::text FROM pim.sync_state WHERE link_id = $1",
            &[&link],
        )
        .await?
        .and_then(|r| serde_json::from_str(&r.get::<_, String>(0)).ok()))
    }

    pub async fn sync_state_put(&self, link: &str, state: &Value) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.sync_state (link_id, state) VALUES ($1, $2::text::jsonb) ON CONFLICT (link_id) DO UPDATE SET state = EXCLUDED.state, updated_at = now()",
            &[&link, &state.to_string()],
        )
        .await?;
        Ok(())
    }

    pub async fn sync_run_add(
        &self,
        link: &str,
        mode: &str,
        report: &Value,
        error: Option<&str>,
    ) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.sync_run (link_id, mode, report, error) VALUES ($1, $2, $3::text::jsonb, $4)",
            &[&link, &mode, &report.to_string(), &error],
        )
        .await?;
        // the audit is a window, not an archive
        c.execute(
            "DELETE FROM pim.sync_run WHERE link_id = $1 AND id NOT IN (SELECT id FROM pim.sync_run WHERE link_id = $1 ORDER BY id DESC LIMIT 200)",
            &[&link],
        )
        .await?;
        Ok(())
    }

    /// (at, mode, report, error) of the latest runs, newest first.
    pub async fn sync_runs(
        &self,
        link: &str,
        limit: i64,
    ) -> Result<Vec<(String, String, Value, Option<String>)>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!(
                    "SELECT to_char(at AT TIME ZONE 'UTC', {TS}), mode, report::text, error FROM pim.sync_run WHERE link_id = $1 ORDER BY id DESC LIMIT $2"
                ),
                &[&link, &limit],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| {
                (
                    r.get(0),
                    r.get(1),
                    serde_json::from_str(&r.get::<_, String>(2)).unwrap_or(Value::Null),
                    r.get(3),
                )
            })
            .collect())
    }

    pub async fn sync_has_dry_run(&self, link: &str) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.query_one(
            "SELECT EXISTS (SELECT 1 FROM pim.sync_run WHERE link_id = $1 AND mode = 'dry_run' AND error IS NULL)",
            &[&link],
        )
        .await?
        .get(0))
    }

    pub async fn sync_confirm_add(
        &self,
        link: &str,
        uid: &str,
        what: &str,
        by: &str,
    ) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.sync_confirm (link_id, uid, what, confirmed_by) VALUES ($1, $2, $3, $4) ON CONFLICT DO NOTHING",
            &[&link, &uid, &what, &by],
        )
        .await?;
        Ok(())
    }

    pub async fn sync_confirmed(&self, link: &str) -> Result<Vec<(String, String)>> {
        let c = self.conn().await?;
        Ok(c.query(
            "SELECT uid, what FROM pim.sync_confirm WHERE link_id = $1 ORDER BY uid, what",
            &[&link],
        )
        .await?
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect())
    }

    /// A confirmation is for one change: once it has been used it goes.
    pub async fn sync_confirm_used(&self, link: &str, uid: &str, what: &str) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "DELETE FROM pim.sync_confirm WHERE link_id = $1 AND uid = $2 AND what = $3",
            &[&link, &uid, &what],
        )
        .await?;
        Ok(())
    }
}
