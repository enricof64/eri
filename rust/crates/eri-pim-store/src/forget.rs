// SPDX-License-Identifier: MPL-2.0
//! Hard delete of ONE person ("forget this person") and the list of people the trash window has expired for.
//!
//! The same machinery as `erase`: one transaction, exact counts, a dry run that runs the very same statements and rolls back.
//! The person's cards leave a delete tombstone in the change log (with a sync token bump) so phones and Macs drop them at their next
//! sync; the rows about the person go with the person (the cascades of migrations 0033 and 0036); photo bytes nobody else uses and
//! the importer's undo traces go too. Counts only: nothing here returns, logs or errors with a name, a note or a card.

use crate::erase::{Counts, add, count, del, has, purge_import_traces, purge_orphan_blobs};
use crate::{Result, Store};

/// What `forget_person` did.
#[derive(Debug)]
pub enum Forgotten {
    /// no such person in that scope
    NotFound,
    /// the person is not ours to forget (`self`: the person the account is)
    Refused(&'static str),
    /// the caller asked for a trash purge and the person is no longer expired in the trash (restored, or trashed again
    /// later): nothing was touched
    NotInTrash,
    Done(Counts),
}

/// What the other stores need to know about a person BEFORE the pim rows are gone.
#[derive(Debug, Clone)]
pub struct PersonRefs {
    pub kind: String,
    pub deleted: bool,
    /// `<source>:crm:<id>` of the importer: the key the old CRM's documents carry
    pub legacy_ref: Option<String>,
}

impl Store {
    /// What the other stores need before the pim rows of a person are gone.
    pub async fn person_refs(&self, scope: &str, id: i64) -> Result<Option<PersonRefs>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT kind, deleted_at IS NOT NULL, legacy_ref FROM pim.person WHERE id = $1 AND owner_scope = $2",
            &[&id, &scope],
        )
        .await?
        .map(|r| PersonRefs {
            kind: r.get(0),
            deleted: r.get(1),
            legacy_ref: r.get(2),
        }))
    }

    /// Hard delete of ONE person of a scope: the person, every row about them and their cards (with a delete tombstone for
    /// the devices). `dry_run` rolls back.
    pub async fn forget_person(
        &self,
        scope: &str,
        id: i64,
        who: &str,
        dry_run: bool,
    ) -> Result<Forgotten> {
        self.forget_person_if_trashed(scope, id, who, dry_run, None)
            .await
    }

    /// [`Store::forget_person`], and with `trashed_days` set (the trash retention purge) the person must STILL be in the
    /// trash for at least that many days at the moment of deletion: the check runs in the same transaction, under the row
    /// lock, so a person restored after the listing is not deleted (`Forgotten::NotInTrash`).
    pub async fn forget_person_if_trashed(
        &self,
        scope: &str,
        id: i64,
        who: &str,
        dry_run: bool,
        trashed_days: Option<i64>,
    ) -> Result<Forgotten> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let Some(row) = tx
            .query_opt(
                "SELECT kind, deleted_at IS NOT NULL AND ($3::int IS NULL OR deleted_at < now() - make_interval(days => $3::int))
                   FROM pim.person WHERE id = $1 AND owner_scope = $2 FOR UPDATE",
                &[&id, &scope, &trashed_days.map(|d| d.clamp(0, 36_500) as i32)],
            )
            .await?
        else {
            return Ok(Forgotten::NotFound);
        };
        if trashed_days.is_some() && !row.get::<_, bool>(1) {
            return Ok(Forgotten::NotInTrash);
        }
        if row.get::<_, String>(0) == "self" {
            return Ok(Forgotten::Refused("pim.person_is_self"));
        }
        let people = vec![id];
        let mut out: Counts = Vec::new();
        let p8 = has(&tx, "pim.person_alias").await?;
        add(&mut out, "people", 1);
        let by_person =
            |t: &'static str| format!("SELECT count(*) FROM pim.{t} WHERE person_id = ANY($1)");
        for (name, t) in [
            ("notes", "person_note"),
            ("interactions", "interaction"),
            ("reminders", "reminder"),
            ("tags", "person_tag"),
            ("special_dates", "special_date"),
        ] {
            add(&mut out, name, count(&tx, &by_person(t), &[&people]).await?);
        }
        add(
            &mut out,
            "relations",
            count(
                &tx,
                "SELECT count(*) FROM pim.relationship WHERE person_id = ANY($1) OR other_id = ANY($1)",
                &[&people],
            )
            .await?,
        );
        if p8 {
            for (name, t) in [
                ("commitments", "commitment"),
                ("photo_links", "photo_link"),
                ("aliases", "person_alias"),
                ("interaction_days", "interaction_day"),
            ] {
                add(&mut out, name, count(&tx, &by_person(t), &[&people]).await?);
            }
        }
        // traces first: they read the person's rows and cards, which are still there
        purge_import_traces(&tx, &[], &people, &mut out).await?;

        if has(&tx, "pim.review_audit").await? {
            add(
                &mut out,
                "review_audit",
                del(
                    &tx,
                    "DELETE FROM pim.review_audit WHERE scope = $1 AND person_id = $2",
                    &[&scope, &id],
                )
                .await?,
            );
        }

        // the cards: gone, with one delete tombstone each so a phone drops them at its next sync
        let cards = tx
            .query(
                "SELECT book_id, href, uid, photo_blob_id FROM pim.card WHERE person_id = $1 ORDER BY book_id, id",
                &[&id],
            )
            .await?;
        let mut blobs: Vec<i64> = Vec::new();
        let mut last_book: Option<i64> = None;
        for card in &cards {
            let (book, href, uid): (i64, String, String) = (card.get(0), card.get(1), card.get(2));
            if let Some(b) = card.get::<_, Option<i64>>(3) {
                blobs.push(b);
            }
            if last_book != Some(book) {
                tx.query_one(
                    "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
                    &[&book],
                )
                .await?;
                last_book = Some(book);
            }
            tx.execute(
                "DELETE FROM pim.card WHERE book_id = $1 AND href = $2",
                &[&book, &href],
            )
            .await?;
            let seq: i64 = tx
                .query_one(
                    "UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq",
                    &[&book],
                )
                .await?
                .get(0);
            tx.execute(
                "INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by, uid) VALUES ('addressbook', $1, $2, $3, 'delete', $4, $5)",
                &[&book, &seq, &href, &who, &uid],
            )
            .await?;
        }
        add(&mut out, "cards", cards.len() as i64);

        // the person; the cascades take the notes, the timeline, the commitments, the photo links, the special dates, the
        // relations, the aliases, the reminders, the tags, the heatmap days and the event links
        del(
            &tx,
            "DELETE FROM pim.person WHERE id = $1 AND owner_scope = $2",
            &[&id, &scope],
        )
        .await?;
        add(
            &mut out,
            "photo_blobs",
            purge_orphan_blobs(&tx, &blobs).await?,
        );

        if dry_run {
            tx.rollback().await?;
        } else {
            tx.commit().await?;
        }
        Ok(Forgotten::Done(out))
    }

    /// The people moved to the trash (soft-deleted) before `now() - days`, oldest first: `(scope, id)`.
    pub async fn deleted_people(&self, days: i64, limit: i64) -> Result<Vec<(String, i64)>> {
        let c = self.conn().await?;
        Ok(c.query(
            "SELECT owner_scope, id FROM pim.person WHERE deleted_at IS NOT NULL AND kind <> 'self'
               AND deleted_at < now() - make_interval(days => $1::int) ORDER BY deleted_at, id LIMIT $2",
            &[&(days.clamp(0, 36_500) as i32), &limit.clamp(1, 10_000)],
        )
        .await?
        .iter()
        .map(|r| (r.get(0), r.get(1)))
        .collect())
    }
}
