// SPDX-License-Identifier: MPL-2.0
//! People, their cards, and the Brain's data about them (notes, interactions, reminders, tags, relationships).

use crate::{Result, Store, StoreError, TS};
use eri_pim_core::{etag, vcard};

#[derive(Debug, Clone)]
pub struct PersonView {
    pub id: i64,
    pub description: String,
    pub updated_at: String,
    pub card_raw: Option<Vec<u8>>,
    pub tags: Vec<String>,
    /// the ETag of the card as read: an edit passes it back so that a device write in between is never overwritten
    pub card_etag: Option<String>,
    /// `self` (the person "I" am, in a personal scope), `member` or `external`
    pub kind: String,
}

#[derive(Debug, Clone)]
pub struct NoteRow {
    pub id: i64,
    pub person_id: i64,
    pub body: String,
    /// `ordinary` | `sensitive` | `to_review` (an imported note without a fact marker is `to_review`)
    pub sensitivity: String,
    pub created_at: String,
    pub updated_at: String,
}

#[derive(Debug, Clone)]
pub struct ActivityRow {
    pub id: i64,
    pub summary: String,
    pub description: String,
    pub happened_at: String,
}

#[derive(Debug, Clone)]
pub struct ReminderRow {
    pub id: i64,
    pub person_id: i64,
    pub title: String,
    pub initial_date: String,
    pub frequency_type: String,
    pub frequency_number: i32,
}

#[derive(Debug, Clone)]
pub struct RelationRow {
    pub person_id: i64,
    pub other_id: i64,
    pub kind: String,
}

const PERSON_SELECT: &str = "SELECT p.id, p.description, to_char(p.updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), c.raw,
        coalesce((SELECT array_agg(t.tag ORDER BY t.added_at, t.tag) FROM pim.person_tag t WHERE t.person_id = p.id), '{}'), c.etag, p.kind
   FROM pim.person p LEFT JOIN pim.card c ON c.person_id = p.id
        AND c.book_id = (SELECT b.id FROM pim.addressbook b WHERE b.owner_scope = p.owner_scope AND b.slug = 'contacts')
  WHERE p.owner_scope = $1 AND p.deleted_at IS NULL";

fn person_of(r: &tokio_postgres::Row) -> PersonView {
    PersonView {
        id: r.get(0),
        description: r.get(1),
        updated_at: r.get(2),
        card_raw: r.get(3),
        tags: r.get(4),
        card_etag: r.get(5),
        kind: r.get(6),
    }
}

impl Store {
    /// Every person of the scope, in id order.
    pub async fn people(&self, scope: &str) -> Result<Vec<PersonView>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{PERSON_SELECT} ORDER BY p.id"), &[&scope])
            .await?;
        Ok(rows.iter().map(person_of).collect())
    }

    pub async fn person(&self, scope: &str, id: i64) -> Result<Option<PersonView>> {
        let c = self.conn().await?;
        let rows = c
            .query(&format!("{PERSON_SELECT} AND p.id = $2"), &[&scope, &id])
            .await?;
        Ok(rows.first().map(person_of))
    }

    /// Notes of a person, newest first. The caller filters sensitive ones.
    pub async fn notes(&self, scope: &str, person: i64) -> Result<Vec<NoteRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT n.id, n.person_id, n.body, n.sensitivity, to_char(n.created_at AT TIME ZONE 'UTC', {TS}), to_char(n.updated_at AT TIME ZONE 'UTC', {TS})
                   FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id
                  WHERE p.owner_scope = $1 AND p.deleted_at IS NULL AND n.person_id = $2 ORDER BY n.created_at DESC, n.id ASC"),
                &[&scope, &person],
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

    pub async fn note(&self, scope: &str, id: i64) -> Result<Option<NoteRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("SELECT n.id, n.person_id, n.body, n.sensitivity, to_char(n.created_at AT TIME ZONE 'UTC', {TS}), to_char(n.updated_at AT TIME ZONE 'UTC', {TS})
                   FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id WHERE p.owner_scope = $1 AND n.id = $2"),
                &[&scope, &id],
            )
            .await?;
        Ok(rows.first().map(|r| NoteRow {
            id: r.get(0),
            person_id: r.get(1),
            body: r.get(2),
            sensitivity: r.get(3),
            created_at: r.get(4),
            updated_at: r.get(5),
        }))
    }

    pub async fn add_note(
        &self,
        scope: &str,
        person: i64,
        body: &str,
        sensitivity: &str,
    ) -> Result<NoteRow> {
        if self.person(scope, person).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let r = c
            .query_one(
                &format!("INSERT INTO pim.person_note (person_id, body, sensitivity) VALUES ($1, $2, $3)
                  RETURNING id, to_char(created_at AT TIME ZONE 'UTC', {TS}), to_char(updated_at AT TIME ZONE 'UTC', {TS})"),
                &[&person, &body, &sensitivity],
            )
            .await?;
        Ok(NoteRow {
            id: r.get(0),
            person_id: person,
            body: body.to_string(),
            sensitivity: sensitivity.to_string(),
            created_at: r.get(1),
            updated_at: r.get(2),
        })
    }

    pub async fn set_note_body(
        &self,
        scope: &str,
        id: i64,
        body: &str,
        sensitivity: &str,
    ) -> Result<bool> {
        let c = self.conn().await?;
        let n = c
            .execute(
                "UPDATE pim.person_note n SET body = $3, sensitivity = $4, updated_at = now() FROM pim.person p
                  WHERE n.id = $2 AND p.id = n.person_id AND p.owner_scope = $1",
                &[&scope, &id, &body, &sensitivity],
            )
            .await?;
        Ok(n > 0)
    }

    pub async fn delete_note(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        let n = c
            .execute("DELETE FROM pim.person_note n USING pim.person p WHERE n.id = $2 AND p.id = n.person_id AND p.owner_scope = $1", &[&scope, &id])
            .await?;
        Ok(n > 0)
    }

    /// Interactions of a person, newest first.
    pub async fn activities(&self, scope: &str, person: i64) -> Result<Vec<ActivityRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT i.id, i.summary, i.description, i.happened_at::text FROM pim.interaction i JOIN pim.person p ON p.id = i.person_id
                  WHERE p.owner_scope = $1 AND i.person_id = $2 ORDER BY i.happened_at DESC, i.id ASC",
                &[&scope, &person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| ActivityRow {
                id: r.get(0),
                summary: r.get(1),
                description: r.get(2),
                happened_at: r.get(3),
            })
            .collect())
    }

    pub async fn add_activity(
        &self,
        scope: &str,
        person: i64,
        summary: &str,
        description: &str,
        happened_at: &str,
    ) -> Result<ActivityRow> {
        if self.person(scope, person).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let r = c
            .query_one(
                "INSERT INTO pim.interaction (person_id, summary, description, happened_at) VALUES ($1, $2, $3, $4::text::date) RETURNING id, happened_at::text",
                &[&person, &summary, &description, &happened_at],
            )
            .await?;
        Ok(ActivityRow {
            id: r.get(0),
            summary: summary.to_string(),
            description: description.to_string(),
            happened_at: r.get(1),
        })
    }

    pub async fn delete_activity(&self, scope: &str, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        let n = c
            .execute("DELETE FROM pim.interaction i USING pim.person p WHERE i.id = $2 AND p.id = i.person_id AND p.owner_scope = $1", &[&scope, &id])
            .await?;
        Ok(n > 0)
    }

    /// Reminders of the whole scope (or of one person), in id order.
    pub async fn reminders(&self, scope: &str, person: Option<i64>) -> Result<Vec<ReminderRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT r.id, r.person_id, r.title, r.initial_date::text, r.frequency_type, r.frequency_number FROM pim.reminder r
                   JOIN pim.person p ON p.id = r.person_id WHERE p.owner_scope = $1 AND p.deleted_at IS NULL AND ($2::bigint IS NULL OR r.person_id = $2) ORDER BY r.id",
                &[&scope, &person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| ReminderRow {
                id: r.get(0),
                person_id: r.get(1),
                title: r.get(2),
                initial_date: r.get(3),
                frequency_type: r.get(4),
                frequency_number: r.get(5),
            })
            .collect())
    }

    pub async fn add_reminder(
        &self,
        scope: &str,
        person: i64,
        title: &str,
        initial_date: &str,
        frequency_type: &str,
        frequency_number: i32,
    ) -> Result<ReminderRow> {
        if self.person(scope, person).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let r = c
            .query_one(
                "INSERT INTO pim.reminder (person_id, title, initial_date, frequency_type, frequency_number, next_expected_date)
                 VALUES ($1, $2, $3::text::date, $4, $5, $3::text::date) RETURNING id, initial_date::text",
                &[&person, &title, &initial_date, &frequency_type, &frequency_number],
            )
            .await?;
        Ok(ReminderRow {
            id: r.get(0),
            person_id: person,
            title: title.to_string(),
            initial_date: r.get(1),
            frequency_type: frequency_type.to_string(),
            frequency_number,
        })
    }

    pub async fn set_tag(&self, scope: &str, person: i64, tag: &str, on: bool) -> Result<()> {
        if self.person(scope, person).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        if on {
            c.execute("INSERT INTO pim.person_tag (person_id, tag) VALUES ($1, $2) ON CONFLICT DO NOTHING", &[&person, &tag]).await?;
        } else {
            c.execute(
                "DELETE FROM pim.person_tag WHERE person_id = $1 AND tag = $2",
                &[&person, &tag],
            )
            .await?;
        }
        Ok(())
    }

    pub async fn relations(&self, scope: &str, person: i64) -> Result<Vec<RelationRow>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT r.person_id, r.other_id, r.kind FROM pim.relationship r JOIN pim.person p ON p.id = r.person_id
                  WHERE p.owner_scope = $1 AND r.person_id = $2 ORDER BY r.id",
                &[&scope, &person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| RelationRow {
                person_id: r.get(0),
                other_id: r.get(1),
                kind: r.get(2),
            })
            .collect())
    }

    /// Create a person with their card in the scope's default book. One transaction: the card, the change-log row and the
    /// collection's sync token move together. Returns the new person id.
    pub async fn create_person(
        &self,
        scope: &str,
        description: &str,
        uid: &str,
        raw: &[u8],
    ) -> Result<i64> {
        let book = self
            .default_book(scope)
            .await?
            .ok_or(StoreError::NotFound)?;
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let pid: i64 = tx
            .query_one("INSERT INTO pim.person (owner_scope, kind, description) VALUES ($1, 'external', $2) RETURNING id", &[&scope, &description])
            .await?
            .get(0);
        put_card_tx(&tx, book, Some(pid), uid, raw, &self.default_cc, scope).await?;
        tx.execute("UPDATE pim.person SET display_name_idx = (SELECT lower(fn) FROM pim.card WHERE person_id = $1 LIMIT 1) WHERE id = $1", &[&pid]).await?;
        tx.commit().await?;
        Ok(pid)
    }

    /// Make `id` the person "I" am in the personal scope `scope`. One transaction: whoever was `self` before goes back to `external`
    /// (a scope has at most one), then the person is marked. Returns the previous self, if any. A `member` (a person of a shared
    /// book that is a user) is never touched.
    pub async fn set_self(&self, scope: &str, id: i64) -> Result<Option<i64>> {
        if !self.person_in_scope(scope, id).await? {
            return Err(StoreError::NotFound);
        }
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let kind: String = tx
            .query_one(
                "SELECT kind FROM pim.person WHERE id = $1 FOR UPDATE",
                &[&id],
            )
            .await?
            .get(0);
        if kind == "member" {
            return Err(StoreError::Conflict);
        }
        let prev: Option<i64> = tx
            .query_opt(
                "SELECT id FROM pim.person WHERE owner_scope = $1 AND kind = 'self' AND id <> $2 AND deleted_at IS NULL ORDER BY id LIMIT 1",
                &[&scope, &id],
            )
            .await?
            .map(|r| r.get(0));
        tx.execute(
            "UPDATE pim.person SET kind = 'external', updated_at = now() WHERE owner_scope = $1 AND kind = 'self' AND id <> $2",
            &[&scope, &id],
        )
        .await?;
        tx.execute(
            "UPDATE pim.person SET kind = 'self', updated_at = now() WHERE id = $1 AND kind <> 'self'",
            &[&id],
        )
        .await?;
        tx.commit().await?;
        Ok(prev)
    }

    /// Take the mark off `id` (it only matters when it is the `self` person). True when something changed.
    pub async fn clear_self(&self, scope: &str, id: i64) -> Result<bool> {
        if !self.person_in_scope(scope, id).await? {
            return Err(StoreError::NotFound);
        }
        let c = self.conn().await?;
        let n = c
            .execute(
                "UPDATE pim.person SET kind = 'external', updated_at = now() WHERE id = $1 AND owner_scope = $2 AND kind = 'self'",
                &[&id, &scope],
            )
            .await?;
        Ok(n > 0)
    }

    /// Replace a person's card (the caller built the new bytes) and/or their description, in one transaction.
    pub async fn update_person(
        &self,
        scope: &str,
        id: i64,
        description: Option<&str>,
        card: Option<(&str, &[u8])>,
        expect_etag: Option<&str>,
    ) -> Result<()> {
        let book = self
            .default_book(scope)
            .await?
            .ok_or(StoreError::NotFound)?;
        if self.person(scope, id).await?.is_none() {
            return Err(StoreError::NotFound);
        }
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        // order against the devices: lock the book, then the card must still be the one the edit was made from
        tx.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
            &[&book],
        )
        .await?;
        if card.is_some()
            && let Some(e) = expect_etag
        {
            let cur: Option<String> = tx
                .query_opt(
                    "SELECT etag FROM pim.card WHERE book_id = $1 AND person_id = $2",
                    &[&book, &id],
                )
                .await?
                .map(|r| r.get(0));
            if cur.as_deref() != Some(e) {
                return Err(StoreError::Conflict);
            }
        }
        if let Some(d) = description {
            tx.execute(
                "UPDATE pim.person SET description = $2, updated_at = now() WHERE id = $1",
                &[&id, &d],
            )
            .await?;
        }
        if let Some((uid, raw)) = card {
            put_card_tx(&tx, book, Some(id), uid, raw, &self.default_cc, scope).await?;
            tx.execute("UPDATE pim.person SET display_name_idx = (SELECT lower(fn) FROM pim.card WHERE person_id = $1 LIMIT 1), updated_at = now() WHERE id = $1", &[&id]).await?;
        }
        tx.commit().await?;
        Ok(())
    }
}

/// Insert or replace a card inside a transaction: lock the book, bump its `sync_seq`, write the change log. The href is
/// `<uid>.vcf`. The indexes are derived from the bytes.
pub(crate) async fn put_card_tx(
    tx: &tokio_postgres::Transaction<'_>,
    book: i64,
    person: Option<i64>,
    uid: &str,
    raw: &[u8],
    cc: &str,
    who: &str,
) -> Result<()> {
    let card = vcard::parse(raw)?;
    let ix = card.index(cc);
    let tag = etag(raw);
    let href = format!("{}.vcf", uid.replace(['/', '\\'], "_"));
    let seq: i64 = tx
        .query_one(
            "UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq",
            &[&book],
        )
        .await?
        .get(0);
    let (bday, bday_md) = match ix.bday {
        Some((Some(y), m, d)) => (
            Some(format!("{y:04}-{m:02}-{d:02}")),
            Some(format!("{m:02}-{d:02}")),
        ),
        Some((None, m, d)) => (None, Some(format!("{m:02}-{d:02}"))),
        None => (None, None),
    };
    let href: String = tx
        .query_one(
            "INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn, family_name, given_name, org, job_title, phones_e164, emails, bday, bday_md)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::date, $16)
             ON CONFLICT (book_id, uid) DO UPDATE SET raw = EXCLUDED.raw, etag = EXCLUDED.etag, vcard_version = EXCLUDED.vcard_version, fn = EXCLUDED.fn,
               family_name = EXCLUDED.family_name, given_name = EXCLUDED.given_name, org = EXCLUDED.org, job_title = EXCLUDED.job_title,
               phones_e164 = EXCLUDED.phones_e164, emails = EXCLUDED.emails, bday = EXCLUDED.bday, bday_md = EXCLUDED.bday_md, updated_at = now()
             RETURNING href",
            &[&book, &person, &uid, &href, &raw, &tag, &card.version.as_str(), &ix.fn_, &ix.family, &ix.given, &ix.org, &ix.title, &ix.phones_e164, &ix.emails, &bday, &bday_md],
        )
        .await?
        .get(0);
    tx.execute("INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ('addressbook', $1, $2, $3, 'put', $4)", &[&book, &seq, &href, &who]).await?;
    Ok(())
}
