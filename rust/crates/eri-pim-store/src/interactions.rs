// SPDX-License-Identifier: MPL-2.0
//! Interactions and commitments (roadmap phase C2): the SQL under `/v1/pim/.../interactions` and `/v1/pim/.../commitments`. The rules
//! (who may write what, which status moves are allowed) are `eri_pim_core::interactions_ops`; this file only reads and writes rows,
//! always through the person's `owner_scope`, and never builds an error out of a value it was given (the callers validate dates and
//! instants first, because a database cast error would echo the text).
//!
//! Never DDL: the tables are migration 0036.

use super::{Result, Store, StoreError};

#[derive(Debug, Clone)]
pub struct IxRow {
    pub id: i64,
    pub person_id: i64,
    pub summary: String,
    pub description: String,
    pub happened_at: String,
    pub occurred_at: Option<String>,
    pub kind: String,
    pub source: String,
    pub external_ref: Option<String>,
    pub recording_consent: String,
}

#[derive(Debug, Clone, Default)]
pub struct IxNew {
    pub summary: String,
    pub description: String,
    pub happened_at: String,
    pub occurred_at: Option<String>,
    pub kind: String,
    pub source: String,
    pub external_ref: Option<String>,
    pub recording_consent: String,
}

#[derive(Debug, Clone, Default)]
pub struct IxFilter {
    pub source: Option<String>,
    pub kind: Option<String>,
    /// `YYYY-MM-DD`, inclusive
    pub from: Option<String>,
    pub to: Option<String>,
    pub limit: i64,
}

#[derive(Debug, Clone)]
pub struct CmRow {
    pub id: i64,
    pub person_id: i64,
    pub interaction_id: Option<i64>,
    pub text: String,
    pub direction: String,
    pub due: Option<String>,
    pub status: String,
    pub proposed_by: String,
}

#[derive(Debug, Clone, Default)]
pub struct CmFilter {
    pub person_id: Option<i64>,
    pub status: Option<String>,
    pub direction: Option<String>,
}

const IX_SELECT: &str = "SELECT i.id, i.person_id, i.summary, i.description, i.happened_at::text, i.occurred_at::text, i.kind, i.source, i.external_ref, i.recording_consent
    FROM pim.interaction i JOIN pim.person p ON p.id = i.person_id
   WHERE p.owner_scope = $1 AND p.deleted_at IS NULL";

const CM_SELECT: &str = "SELECT m.id, m.person_id, m.interaction_id, m.text, m.direction, m.due::text, m.status, m.proposed_by
    FROM pim.commitment m JOIN pim.person p ON p.id = m.person_id
   WHERE p.owner_scope = $1 AND p.deleted_at IS NULL";

fn ix_of(r: &tokio_postgres::Row) -> IxRow {
    IxRow {
        id: r.get(0),
        person_id: r.get(1),
        summary: r.get(2),
        description: r.get(3),
        happened_at: r.get(4),
        occurred_at: r.get(5),
        kind: r.get(6),
        source: r.get(7),
        external_ref: r.get(8),
        recording_consent: r.get(9),
    }
}

fn cm_of(r: &tokio_postgres::Row) -> CmRow {
    CmRow {
        id: r.get(0),
        person_id: r.get(1),
        interaction_id: r.get(2),
        text: r.get(3),
        direction: r.get(4),
        due: r.get(5),
        status: r.get(6),
        proposed_by: r.get(7),
    }
}

impl Store {
    /// `pim.interactions` of `brain_settings`. Missing row = off (no migration seeds it: turning it on is an upsert).
    pub async fn interactions_enabled(&self) -> Result<bool> {
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "SELECT coalesce((value->>'enabled')::boolean, false) FROM brain_settings WHERE key = 'pim.interactions'",
                &[],
            )
            .await?;
        Ok(r.is_some_and(|r| r.get::<_, bool>(0)))
    }

    pub async fn ix_list(&self, scope: &str, person: i64, f: &IxFilter) -> Result<Vec<IxRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!(
                    "{IX_SELECT} AND i.person_id = $2
                     AND ($3::text IS NULL OR i.source = $3) AND ($4::text IS NULL OR i.kind = $4)
                     AND ($5::text IS NULL OR coalesce(i.occurred_at::date, i.happened_at) >= $5::text::date)
                     AND ($6::text IS NULL OR coalesce(i.occurred_at::date, i.happened_at) <= $6::text::date)
                   ORDER BY coalesce(i.occurred_at::date, i.happened_at) DESC, i.id DESC LIMIT $7"
                ),
                &[&scope, &person, &f.source, &f.kind, &f.from, &f.to, &f.limit],
            )
            .await?;
        Ok(rows.iter().map(ix_of).collect())
    }

    pub async fn ix_get(&self, scope: &str, id: i64) -> Result<Option<IxRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{IX_SELECT} AND i.id = $2"), &[&scope, &id])
            .await?;
        Ok(rows.first().map(ix_of))
    }

    /// Writes one interaction. `(row, created)`: a second ingest of the same `(person, source, external_ref)` returns the row that is
    /// there and `created = false`, writing nothing.
    pub async fn ix_insert(&self, scope: &str, person: i64, n: &IxNew) -> Result<(IxRow, bool)> {
        if !self.person_in_scope(scope, person).await? {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "INSERT INTO pim.interaction (person_id, summary, description, happened_at, kind, source, occurred_at, external_ref, recording_consent)
                 VALUES ($1, $2, $3, $4::text::date, $5, $6, $7::text::timestamptz, $8, $9)
                 ON CONFLICT DO NOTHING RETURNING id",
                &[&person, &n.summary, &n.description, &n.happened_at, &n.kind, &n.source, &n.occurred_at, &n.external_ref, &n.recording_consent],
            )
            .await?;
        let (id, created) = match r {
            Some(r) => (r.get::<_, i64>(0), true),
            None => {
                let r = c
                    .query_opt(
                        "SELECT id FROM pim.interaction WHERE person_id = $1 AND source = $2 AND external_ref = $3",
                        &[&person, &n.source, &n.external_ref],
                    )
                    .await?;
                (r.ok_or(StoreError::Conflict)?.get(0), false)
            }
        };
        let row = self.ix_get(scope, id).await?.ok_or(StoreError::NotFound)?;
        Ok((row, created))
    }

    /// Replaces the editable fields of a row (the caller merged the change). Moving to another person needs both in the scope.
    pub async fn ix_update(&self, scope: &str, id: i64, to: &IxRow) -> Result<()> {
        let Some(cur) = self.ix_get(scope, id).await? else {
            return Err(StoreError::NotFound);
        };
        if cur.person_id != to.person_id && !self.person_in_scope(scope, to.person_id).await? {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let moved = cur.person_id != to.person_id;
        let n = c
            .execute(
                "UPDATE pim.interaction SET person_id = $2, summary = $3, description = $4, happened_at = $5::text::date, kind = $6, occurred_at = $7::text::timestamptz WHERE id = $1",
                &[&id, &to.person_id, &to.summary, &to.description, &to.happened_at, &to.kind, &to.occurred_at],
            )
            .await
            .map_err(|e| {
                if e.code() == Some(&tokio_postgres::error::SqlState::UNIQUE_VIOLATION) {
                    StoreError::Conflict
                } else {
                    e.into()
                }
            })?;
        if n == 0 {
            return Err(StoreError::NotFound);
        }
        if moved {
            // a commitment points at the interaction it came from, and that must be a thing of the same person
            c.execute(
                "UPDATE pim.commitment SET interaction_id = NULL WHERE interaction_id = $1 AND person_id <> $2",
                &[&id, &to.person_id],
            )
            .await?;
        }
        Ok(())
    }

    pub async fn ix_delete(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "DELETE FROM pim.interaction i USING pim.person p WHERE p.id = i.person_id AND p.owner_scope = $1 AND i.id = $2",
            &[&scope, &id],
        )
        .await?
            > 0)
    }

    /// Every interaction of a person with only what the heatmap needs: no text leaves the database for it.
    pub async fn ix_count(&self, scope: &str, person: i64) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c.query_one(
            "SELECT count(*) FROM pim.interaction i JOIN pim.person p ON p.id = i.person_id WHERE p.owner_scope = $1 AND i.person_id = $2",
            &[&scope, &person],
        )
        .await?
        .get(0))
    }

    // ── commitments ──────────────────────────────────────────────────────────

    pub async fn cm_list(&self, scope: &str, f: &CmFilter) -> Result<Vec<CmRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!(
                    "{CM_SELECT} AND ($2::bigint IS NULL OR m.person_id = $2) AND ($3::text IS NULL OR m.status = $3)
                     AND ($4::text IS NULL OR m.direction = $4)
                   ORDER BY (m.due IS NULL), m.due, m.id"
                ),
                &[&scope, &f.person_id, &f.status, &f.direction],
            )
            .await?;
        Ok(rows.iter().map(cm_of).collect())
    }

    pub async fn cm_get(&self, scope: &str, id: i64) -> Result<Option<CmRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{CM_SELECT} AND m.id = $2"), &[&scope, &id])
            .await?;
        Ok(rows.first().map(cm_of))
    }

    /// The interaction a commitment names must be one of the same person (the foreign key only proves that the row exists).
    async fn interaction_of(&self, person: i64, interaction: Option<i64>) -> Result<()> {
        let Some(i) = interaction else { return Ok(()) };
        let c = self.conn().await?;
        let ok = c
            .query_opt(
                "SELECT 1 FROM pim.interaction WHERE id = $1 AND person_id = $2",
                &[&i, &person],
            )
            .await?
            .is_some();
        if ok {
            Ok(())
        } else {
            Err(StoreError::NotFound)
        }
    }

    pub async fn cm_insert(&self, scope: &str, c: &CmRow) -> Result<i64> {
        if !self.person_in_scope(scope, c.person_id).await? {
            return Err(StoreError::NotFound);
        }
        self.interaction_of(c.person_id, c.interaction_id).await?;
        let db = self.conn().await?;
        let r = db
            .query_one(
                "INSERT INTO pim.commitment (person_id, interaction_id, text, direction, due, status, proposed_by)
                 VALUES ($1, $2, $3, $4, $5::text::date, $6, $7) RETURNING id",
                &[&c.person_id, &c.interaction_id, &c.text, &c.direction, &c.due, &c.status, &c.proposed_by],
            )
            .await?;
        Ok(r.get(0))
    }

    pub async fn cm_update(&self, scope: &str, id: i64, c: &CmRow) -> Result<()> {
        let Some(cur) = self.cm_get(scope, id).await? else {
            return Err(StoreError::NotFound);
        };
        if cur.person_id != c.person_id && !self.person_in_scope(scope, c.person_id).await? {
            return Err(StoreError::NotFound);
        }
        self.interaction_of(c.person_id, c.interaction_id).await?;
        let db = self.conn().await?;
        db.execute(
            "UPDATE pim.commitment SET person_id = $2, interaction_id = $3, text = $4, direction = $5, due = $6::text::date, status = $7 WHERE id = $1",
            &[&id, &c.person_id, &c.interaction_id, &c.text, &c.direction, &c.due, &c.status],
        )
        .await?;
        Ok(())
    }

    pub async fn cm_delete(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "DELETE FROM pim.commitment m USING pim.person p WHERE p.id = m.person_id AND p.owner_scope = $1 AND m.id = $2",
            &[&scope, &id],
        )
        .await?
            > 0)
    }
}
