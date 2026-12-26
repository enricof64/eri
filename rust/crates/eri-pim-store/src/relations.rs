// SPDX-License-Identifier: MPL-2.0
//! Relations and aliases (roadmap phase C1): the SQL under `/v1/pim/relations`. The rules (what an add means, which rows are one edge,
//! what an alias may be) are `eri_pim_core::relations_ops`; this file only reads and writes rows, always inside one scope.
//!
//! Never DDL: the tables are migration 0036, and every function here answers `Schema` when it is missing.

use super::{Result, Store, StoreError};
use eri_pim_core::relations::{Alias, Edge};
use eri_pim_core::relations_ops::Row;

/// A stored relationship row that has a type.
#[derive(Debug, Clone)]
pub struct RelRow {
    pub id: i64,
    pub edge: Edge,
    /// `manual` | `import` | `proposed`
    pub source: String,
}

#[derive(Debug, Clone)]
pub struct AliasRow {
    pub id: i64,
    pub person_id: i64,
    pub alias: String,
    pub alias_norm: String,
    pub kind: String,
    pub seen_by: Option<i64>,
}

impl RelRow {
    pub fn row(&self) -> Row {
        Row {
            id: self.id,
            edge: self.edge.clone(),
        }
    }
}

fn rel_of(r: &tokio_postgres::Row) -> RelRow {
    RelRow {
        id: r.get(0),
        edge: Edge {
            from: r.get(1),
            to: r.get(2),
            code: r.get(3),
            side: r.get(4),
            term_gender: r.get::<_, Option<String>>(5).and_then(|g| g.chars().next()),
        },
        source: r.get(6),
    }
}

const REL_SELECT: &str = "SELECT r.id, r.person_id, r.other_id, r.type_code, r.side, r.term_gender, r.source
    FROM pim.relationship r JOIN pim.person a ON a.id = r.person_id JOIN pim.person b ON b.id = r.other_id
   WHERE r.type_code IS NOT NULL AND a.owner_scope = $1 AND b.owner_scope = $1 AND a.deleted_at IS NULL AND b.deleted_at IS NULL";

impl Store {
    /// `pim.relations` of `brain_settings` (the switch migration 0036 writes as false). Missing row = off.
    pub async fn relations_enabled(&self) -> Result<bool> {
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "SELECT coalesce((value->>'enabled')::boolean, false) FROM brain_settings WHERE key = 'pim.relations'",
                &[],
            )
            .await?;
        Ok(r.is_some_and(|r| r.get::<_, bool>(0)))
    }

    /// The person "I" am inside `scope`, for the caller `who`: in the caller's own scope their `self` person; in a shared scope the
    /// `member` person that is them. Kinship is read from here and only from here.
    pub async fn ego(&self, scope: &str, who: &str) -> Result<Option<i64>> {
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "SELECT id FROM pim.person WHERE owner_scope = $1 AND deleted_at IS NULL
                    AND ((kind = 'self' AND $1 = $2) OR (kind = 'member' AND brain_user_id = $2))
                  ORDER BY (kind = 'self') DESC, id LIMIT 1",
                &[&scope, &who],
            )
            .await?;
        Ok(r.map(|r| r.get(0)))
    }

    pub async fn person_in_scope(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT 1 FROM pim.person WHERE id = $1 AND owner_scope = $2 AND deleted_at IS NULL",
            &[&id, &scope],
        )
        .await?
        .is_some())
    }

    /// Every typed relationship of the scope, as stored, oldest first.
    pub async fn rel_rows(&self, scope: &str) -> Result<Vec<RelRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{REL_SELECT} ORDER BY r.id"), &[&scope])
            .await?;
        Ok(rows.iter().map(rel_of).collect())
    }

    pub async fn rel_row(&self, scope: &str, id: i64) -> Result<Option<RelRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{REL_SELECT} AND r.id = $2"), &[&scope, &id])
            .await?;
        Ok(rows.first().map(rel_of))
    }

    /// Writes one canonical edge. `kind` (the free text of the old contract) holds the type code, so a native row reads the same in
    /// `/v1/crm`. Both people must be in the scope.
    pub async fn rel_insert(&self, scope: &str, e: &Edge, source: &str) -> Result<i64> {
        if !self.person_in_scope(scope, e.from).await? || !self.person_in_scope(scope, e.to).await?
        {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let g = e.term_gender.map(|g| g.to_string());
        let r = c
            .query_one(
                "INSERT INTO pim.relationship (person_id, other_id, kind, type_code, side, term_gender, source)
                 VALUES ($1, $2, $3, $3, $4, $5, $6) RETURNING id",
                &[&e.from, &e.to, &e.code, &e.side, &g, &source],
            )
            .await
            .map_err(|err| {
                // the unique index: somebody wrote the same row between the check and the insert
                if err.code() == Some(&tokio_postgres::error::SqlState::UNIQUE_VIOLATION) {
                    StoreError::Conflict
                } else {
                    err.into()
                }
            })?;
        Ok(r.get(0))
    }

    /// Replaces row `id` with another edge (a changed type, side or word) in one statement. A person confirming a proposal passes
    /// `source = manual`.
    pub async fn rel_replace(&self, scope: &str, id: i64, e: &Edge, source: &str) -> Result<()> {
        if self.rel_row(scope, id).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let g = e.term_gender.map(|g| g.to_string());
        let n = c
            .execute(
                "UPDATE pim.relationship SET person_id = $2, other_id = $3, kind = $4, type_code = $4, side = $5, term_gender = $6, source = $7 WHERE id = $1",
                &[&id, &e.from, &e.to, &e.code, &e.side, &g, &source],
            )
            .await
            .map_err(|err| {
                if err.code() == Some(&tokio_postgres::error::SqlState::UNIQUE_VIOLATION) {
                    StoreError::Conflict
                } else {
                    err.into()
                }
            })?;
        if n == 0 {
            return Err(StoreError::NotFound);
        }
        Ok(())
    }

    /// Deletes rows by id, inside the scope. Returns how many went.
    pub async fn rel_delete(&self, scope: &str, ids: &[i64]) -> Result<u64> {
        let c = self.conn().await?;
        Ok(c.execute(
            "DELETE FROM pim.relationship r USING pim.person a WHERE a.id = r.person_id AND a.owner_scope = $1 AND r.id = ANY($2)",
            &[&scope, &ids],
        )
        .await?)
    }

    pub async fn aliases(&self, scope: &str, person: Option<i64>) -> Result<Vec<AliasRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT a.id, a.person_id, a.alias, a.alias_norm, a.kind, a.seen_by_person_id
                   FROM pim.person_alias a JOIN pim.person p ON p.id = a.person_id
                  WHERE p.owner_scope = $1 AND p.deleted_at IS NULL AND ($2::bigint IS NULL OR a.person_id = $2) ORDER BY a.id",
                &[&scope, &person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| AliasRow {
                id: r.get(0),
                person_id: r.get(1),
                alias: r.get(2),
                alias_norm: r.get(3),
                kind: r.get(4),
                seen_by: r.get(5),
            })
            .collect())
    }

    /// `seen_by` is the caller's own person (a label) or none (a nickname anybody uses). The same alias twice is `Conflict`.
    pub async fn alias_insert(
        &self,
        scope: &str,
        person: i64,
        alias: &str,
        alias_norm: &str,
        kind: &str,
        seen_by: Option<i64>,
    ) -> Result<i64> {
        if !self.person_in_scope(scope, person).await? {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let r = c
            .query_opt(
                "INSERT INTO pim.person_alias (person_id, alias, alias_norm, kind, seen_by_person_id) VALUES ($1, $2, $3, $4, $5)
                 ON CONFLICT DO NOTHING RETURNING id",
                &[&person, &alias, &alias_norm, &kind, &seen_by],
            )
            .await?;
        r.map(|r| r.get(0)).ok_or(StoreError::Conflict)
    }

    pub async fn alias_delete(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "DELETE FROM pim.person_alias a USING pim.person p WHERE p.id = a.person_id AND p.owner_scope = $1 AND a.id = $2",
            &[&scope, &id],
        )
        .await?
            > 0)
    }
}

/// The aliases a request may use, in the shape the resolver reads.
pub fn as_aliases(rows: &[AliasRow]) -> Vec<Alias> {
    rows.iter()
        .map(|a| Alias {
            person_id: a.person_id,
            alias_norm: a.alias_norm.clone(),
            seen_by: a.seen_by,
        })
        .collect()
}
