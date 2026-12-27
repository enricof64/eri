// SPDX-License-Identifier: MPL-2.0
//! A person's review of imported data: the notes that came in as `to_review` and the import review items.
//!
//! * A note is `to_review` until a person says what it is: **confirm** (`ordinary`: it may enter the RAG and the assistant's answers)
//!   or **keep private** (`sensitive`: it stays out, as every note with a sensitive fact header does). Only notes that are still
//!   `to_review` are touched; anything else is counted as skipped, never rewritten.
//! * Every action is one transaction: select (locked), count, optionally compare with the count the person was shown
//!   (`expect`), write, and one row in `pim.review_audit` (ids and counts, never a text). `apply == false` rolls all of it back: a preview.
//! * Always through the person's `owner_scope`. Never DDL (the audit table is migration 0046).

use super::{Result, Store, StoreError};
use crate::people::NoteRow;

/// What a review acts on.
#[derive(Debug, Clone)]
pub enum Selector {
    /// these notes (ids of the scope; the ones not `to_review` are skipped)
    Ids(Vec<i64>),
    /// every note to review of one person
    Person(i64),
    /// every note to review of the scope
    All,
}

impl Selector {
    fn label(&self) -> &'static str {
        match self {
            Selector::Ids(_) => "ids",
            Selector::Person(_) => "person",
            Selector::All => "all",
        }
    }
    fn person(&self) -> Option<i64> {
        match self {
            Selector::Person(p) => Some(*p),
            _ => None,
        }
    }
}

#[derive(Debug)]
pub enum ReviewError {
    /// the count changed since the person saw it: nothing was written
    CountChanged {
        actual: i64,
    },
    Store(StoreError),
}

impl From<StoreError> for ReviewError {
    fn from(e: StoreError) -> Self {
        ReviewError::Store(e)
    }
}
impl From<tokio_postgres::Error> for ReviewError {
    fn from(e: tokio_postgres::Error) -> Self {
        ReviewError::Store(e.into())
    }
}

#[derive(Debug, Clone, Default)]
pub struct Outcome {
    /// how many items the action touches (or would touch, in a preview)
    pub count: i64,
    /// ids asked for that were not eligible (only for `Selector::Ids`)
    pub skipped: i64,
    pub applied: bool,
}

/// An unresolved import review item of a person.
#[derive(Debug, Clone)]
pub struct ImportReview {
    pub id: i64,
    pub person_id: i64,
    pub code: String,
}

const ELIGIBLE_PERSON: &str = "p.owner_scope = $1 AND p.deleted_at IS NULL";
/// The person a review item names (`crm:<id>`): NULL for any other key, so the cast never meets a non-number.
const KEY_PERSON: &str =
    "CASE WHEN r.record_key ~ '^crm:[0-9]{1,18}$' THEN substring(r.record_key from 5)::bigint END";

impl Store {
    /// `(total, [(person, count)])` of the notes still to review, people with the most first.
    pub async fn review_note_counts(&self, scope: &str) -> Result<(i64, Vec<(i64, i64)>)> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT n.person_id, count(*) FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id
                  WHERE {ELIGIBLE_PERSON} AND n.sensitivity = 'to_review' GROUP BY n.person_id ORDER BY count(*) DESC, n.person_id"),
                &[&scope],
            )
            .await?;
        let per: Vec<(i64, i64)> = rows.iter().map(|r| (r.get(0), r.get(1))).collect();
        Ok((per.iter().map(|(_, n)| n).sum(), per))
    }

    /// The notes still to review, oldest import first (stable pages); one person's or the scope's.
    pub async fn review_notes(
        &self,
        scope: &str,
        person: Option<i64>,
        limit: i64,
        offset: i64,
    ) -> Result<Vec<NoteRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT n.id, n.person_id, n.body, n.sensitivity, to_char(n.created_at AT TIME ZONE 'UTC', {ts}), to_char(n.updated_at AT TIME ZONE 'UTC', {ts})
                   FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id
                  WHERE {ELIGIBLE_PERSON} AND n.sensitivity = 'to_review' AND ($2::bigint IS NULL OR n.person_id = $2)
                  ORDER BY n.person_id, n.id LIMIT $3 OFFSET $4", ts = crate::TS),
                &[&scope, &person, &limit, &offset],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| NoteRow {
                id: r.get(0),
                person_id: r.get(1),
                body: r.get(2),
                sensitivity: r.get(3),
                created_at: r.get(4),
                updated_at: r.get(5),
            })
            .collect())
    }

    /// Set the notes picked by `sel` (only those still `to_review`) to `to` (`ordinary` | `sensitive`).
    /// `expect`: the count the person was shown; a different one writes nothing and answers `CountChanged`.
    pub async fn review_set_notes(
        &self,
        scope: &str,
        sel: &Selector,
        to: &str,
        apply: bool,
        expect: Option<i64>,
        who: &str,
    ) -> std::result::Result<Outcome, ReviewError> {
        let action = if to == "ordinary" {
            "note_confirm"
        } else {
            "note_keep_private"
        };
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let (person, ids): (Option<i64>, Option<Vec<i64>>) = match sel {
            Selector::Ids(v) => (None, Some(v.clone())),
            Selector::Person(p) => (Some(*p), None),
            Selector::All => (None, None),
        };
        let rows = tx
            .query(
                &format!("SELECT n.id FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id
                  WHERE {ELIGIBLE_PERSON} AND n.sensitivity = 'to_review'
                    AND ($2::bigint IS NULL OR n.person_id = $2) AND ($3::bigint[] IS NULL OR n.id = ANY($3))
                  ORDER BY n.id FOR UPDATE OF n"),
                &[&scope, &person, &ids],
            )
            .await?;
        let found: Vec<i64> = rows.iter().map(|r| r.get(0)).collect();
        let count = found.len() as i64;
        let skipped = ids.as_ref().map_or(0, |v| {
            let mut d: Vec<i64> = v.clone();
            d.sort_unstable();
            d.dedup();
            d.len() as i64 - count
        });
        if expect.is_some_and(|e| e != count) {
            return Err(ReviewError::CountChanged { actual: count });
        }
        if !apply || count == 0 {
            // nothing to write (or a preview): the transaction is dropped, which rolls back
            return Ok(Outcome {
                count,
                skipped,
                applied: false,
            });
        }
        tx.execute(
            "UPDATE pim.person_note SET sensitivity = $2 WHERE id = ANY($1)",
            &[&found, &to],
        )
        .await?;
        tx.execute(
            "INSERT INTO pim.review_audit (scope, actor, action, selector, person_id, item_ids, item_count) VALUES ($1, $2, $3, $4, $5, $6, $7)",
            &[&scope, &who, &action, &sel.label(), &sel.person(), &found, &(count as i32)],
        )
        .await?;
        tx.commit().await?;
        Ok(Outcome {
            count,
            skipped,
            applied: true,
        })
    }

    /// Unresolved import review items of the scope's live people, as `(code, count)`. Only items that name a person
    /// (`crm:<id>`) are counted: a review item of anything else is not a person's to settle here.
    pub async fn import_review_counts(&self, scope: &str) -> Result<Vec<(String, i64)>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT r.code, count(*) FROM pim.import_review r JOIN pim.person p ON p.id = {KEY_PERSON}
                  WHERE {ELIGIBLE_PERSON} AND r.resolved_at IS NULL GROUP BY r.code ORDER BY r.code"),
                &[&scope],
            )
            .await?;
        Ok(rows.iter().map(|r| (r.get(0), r.get(1))).collect())
    }

    /// The unresolved import review items of one person.
    pub async fn import_reviews_of(&self, scope: &str, person: i64) -> Result<Vec<ImportReview>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT r.id, p.id, r.code FROM pim.import_review r JOIN pim.person p ON p.id = {KEY_PERSON}
                  WHERE {ELIGIBLE_PERSON} AND p.id = $2 AND r.resolved_at IS NULL ORDER BY r.id"),
                &[&scope, &person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| ImportReview {
                id: r.get(0),
                person_id: r.get(1),
                code: r.get(2),
            })
            .collect())
    }

    /// Mark the unresolved import review items of `code` as resolved (one person's, or the scope's). Same contract as
    /// [`Store::review_set_notes`]: preview, `expect`, one audit row.
    pub async fn review_dismiss_imports(
        &self,
        scope: &str,
        code: &str,
        person: Option<i64>,
        apply: bool,
        expect: Option<i64>,
        who: &str,
    ) -> std::result::Result<Outcome, ReviewError> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let rows = tx
            .query(
                &format!(
                    "SELECT r.id FROM pim.import_review r JOIN pim.person p ON p.id = {KEY_PERSON}
                  WHERE {ELIGIBLE_PERSON} AND r.code = $2 AND r.resolved_at IS NULL
                    AND ($3::bigint IS NULL OR p.id = $3) ORDER BY r.id FOR UPDATE OF r"
                ),
                &[&scope, &code, &person],
            )
            .await?;
        let found: Vec<i64> = rows.iter().map(|r| r.get(0)).collect();
        let count = found.len() as i64;
        if expect.is_some_and(|e| e != count) {
            return Err(ReviewError::CountChanged { actual: count });
        }
        if !apply || count == 0 {
            return Ok(Outcome {
                count,
                skipped: 0,
                applied: false,
            });
        }
        tx.execute(
            "UPDATE pim.import_review SET resolved_at = now() WHERE id = ANY($1)",
            &[&found],
        )
        .await?;
        let selector = if person.is_some() { "person" } else { "all" };
        tx.execute(
            "INSERT INTO pim.review_audit (scope, actor, action, selector, person_id, item_ids, item_count) VALUES ($1, $2, 'import_dismiss', $3, $4, $5, $6)",
            &[&scope, &who, &selector, &person, &found, &(count as i32)],
        )
        .await?;
        tx.commit().await?;
        Ok(Outcome {
            count,
            skipped: 0,
            applied: true,
        })
    }
}
