// SPDX-License-Identifier: MPL-2.0
//! The link between a person and a person of a photo service (roadmap phase C4): the SQL under `/v1/pim/.../photo-links` and
//! `.../photo-days`. **Only the link is kept**: the service's person id inside the service's account, and the *count* of photos a day
//! (the heatmap's `photo` rows). No photo, thumbnail, face data, asset id or caption is stored here.
//!
//! Always through the person's `owner_scope`; never DDL (the table is migration 0036).

use super::{Result, Store, StoreError};

#[derive(Debug, Clone)]
pub struct LinkRow {
    pub id: i64,
    pub person_id: i64,
    pub provider: String,
    pub provider_account: String,
    pub provider_person_id: String,
    pub linked_by: String,
    pub created_at: String,
}

fn row(r: &tokio_postgres::Row) -> LinkRow {
    LinkRow {
        id: r.get(0),
        person_id: r.get(1),
        provider: r.get(2),
        provider_account: r.get(3),
        provider_person_id: r.get(4),
        linked_by: r.get(5),
        created_at: r.get(6),
    }
}

const COLS: &str = "l.id, l.person_id, l.provider, l.provider_account, l.provider_person_id, l.linked_by, l.created_at::text";

/// What `add_photo_link` found.
#[derive(Debug)]
pub enum Linked {
    Created(LinkRow),
    /// The same link was already there: nothing was written.
    Exists(LinkRow),
    /// That person of the photo service is already linked to ANOTHER person of the scope.
    Taken,
}

impl Store {
    /// `pim.photos` of `brain_settings`. Missing row = off (no migration seeds it: turning it on is an upsert).
    pub async fn photos_enabled(&self) -> Result<bool> {
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "SELECT coalesce((value->>'enabled')::boolean, false) FROM brain_settings WHERE key = 'pim.photos'",
                &[],
            )
            .await?;
        Ok(r.is_some_and(|r| r.get::<_, bool>(0)))
    }

    /// The links of the scope, oldest first; filtered by person and/or by the service's person.
    pub async fn photo_links(
        &self,
        scope: &str,
        person: Option<i64>,
        provider_person_id: Option<&str>,
    ) -> Result<Vec<LinkRow>> {
        let c = self.conn().await?;
        Ok(c.query(
            &format!(
                "SELECT {COLS} FROM pim.photo_link l JOIN pim.person p ON p.id = l.person_id
                  WHERE p.owner_scope = $1 AND p.deleted_at IS NULL
                    AND ($2::bigint IS NULL OR l.person_id = $2) AND ($3::text IS NULL OR l.provider_person_id = $3)
                  ORDER BY l.id"
            ),
            &[&scope, &person, &provider_person_id],
        )
        .await?
        .iter()
        .map(row)
        .collect())
    }

    pub async fn add_photo_link(
        &self,
        scope: &str,
        person: i64,
        provider: &str,
        account: &str,
        provider_person_id: &str,
        linked_by: &str,
    ) -> Result<Linked> {
        if !self.person_in_scope(scope, person).await? {
            return Err(StoreError::NotFound);
        }
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        // one person of the photo service belongs to one person of the scope (serialised: two writers of the same pair)
        tx.execute(
            "SELECT pg_advisory_xact_lock(hashtext($1))",
            &[&format!(
                "photo-link:{scope}:{provider}:{account}:{provider_person_id}"
            )],
        )
        .await?;
        let theirs = tx
            .query(
                &format!(
                    "SELECT {COLS} FROM pim.photo_link l JOIN pim.person p ON p.id = l.person_id
                      WHERE p.owner_scope = $1 AND l.provider = $2 AND l.provider_account = $3 AND l.provider_person_id = $4 FOR UPDATE OF l"
                ),
                &[&scope, &provider, &account, &provider_person_id],
            )
            .await?;
        if let Some(r) = theirs.first() {
            let r = row(r);
            tx.commit().await?;
            return Ok(if r.person_id == person {
                Linked::Exists(r)
            } else {
                Linked::Taken
            });
        }
        let r = tx
            .query_one(
                &format!(
                    "WITH ins AS (INSERT INTO pim.photo_link (person_id, provider, provider_account, provider_person_id, linked_by)
                                  VALUES ($1, $2, $3, $4, $5) RETURNING *)
                     SELECT {COLS} FROM ins l"
                ),
                &[&person, &provider, &account, &provider_person_id, &linked_by],
            )
            .await?;
        tx.commit().await?;
        Ok(Linked::Created(row(&r)))
    }

    /// Removes a link of the scope and the photo days that came from it (the heatmap must not keep counting photos of a link that is
    /// gone) when it was the person's last one.
    pub async fn remove_photo_link(&self, scope: &str, id: i64) -> Result<bool> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let Some(r) = tx
            .query_opt(
                "DELETE FROM pim.photo_link l USING pim.person p WHERE l.id = $1 AND p.id = l.person_id AND p.owner_scope = $2 RETURNING l.person_id",
                &[&id, &scope],
            )
            .await?
        else {
            return Ok(false);
        };
        let person: i64 = r.get(0);
        let left: i64 = tx
            .query_one(
                "SELECT count(*) FROM pim.photo_link WHERE person_id = $1",
                &[&person],
            )
            .await?
            .get(0);
        if left == 0 {
            tx.execute(
                "DELETE FROM pim.interaction_day WHERE person_id = $1 AND kind = 'photo'",
                &[&person],
            )
            .await?;
        }
        tx.commit().await?;
        Ok(true)
    }
}
