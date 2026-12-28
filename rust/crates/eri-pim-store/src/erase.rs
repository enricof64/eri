// SPDX-License-Identifier: MPL-2.0
//! Hard delete for the right to erasure: every row a scope has in schema `pim`, in ONE transaction, with exact counts.
//!
//! * `erase_scopes`: everything a person (and the agents they own) holds: people with their notes, timeline, commitments,
//!   photo links, special dates, relations, aliases, reminders and tags; address books with their cards; calendars with their
//!   events and sync links; device tokens; scheduling rows; the change journal and the mirror bookkeeping of those
//!   collections; the traces the importer kept; photo bytes nobody else uses.
//!
//! A dry run executes the very same statements and rolls the transaction back, so the preview cannot drift from the
//! deletion. Counts only: nothing here returns, logs or errors with a name, a note or a card. Never DDL: tables of later
//! migrations are looked up with `to_regclass` and skipped when absent.

use crate::{Result, Store};
use eri_pim_core::mirror::Tree;
use tokio_postgres::Transaction;

/// What was (or, in a dry run, would be) removed, layer by layer, in a stable order.
pub type Counts = Vec<(&'static str, i64)>;

pub(crate) async fn has(tx: &Transaction<'_>, table: &str) -> Result<bool> {
    Ok(tx
        .query_one("SELECT to_regclass($1) IS NOT NULL", &[&table])
        .await?
        .get(0))
}

pub(crate) fn add(out: &mut Counts, name: &'static str, n: i64) {
    out.push((name, n));
}

pub(crate) async fn count(
    tx: &Transaction<'_>,
    sql: &str,
    p: &[&(dyn tokio_postgres::types::ToSql + Sync)],
) -> Result<i64> {
    Ok(tx.query_one(sql, p).await?.get(0))
}

pub(crate) async fn del(
    tx: &Transaction<'_>,
    sql: &str,
    p: &[&(dyn tokio_postgres::types::ToSql + Sync)],
) -> Result<i64> {
    Ok(tx.execute(sql, p).await? as i64)
}

/// The ids (as text: the importer's `target_ref`) of the rows of a person-bound table.
pub(crate) async fn ids_of(
    tx: &Transaction<'_>,
    table: &str,
    people: &[i64],
) -> Result<Vec<String>> {
    Ok(tx
        .query(
            &format!("SELECT id FROM pim.{table} WHERE person_id = ANY($1)"),
            &[&people],
        )
        .await?
        .iter()
        .map(|r| r.get::<_, i64>(0).to_string())
        .collect())
}

/// The traces the importer kept about records: the undo log holds the PREVIOUS bytes of a card or the previous row of a note.
/// `colls` are the scopes whose collections go entirely; `people` the person ids whose records go (with their children).
pub(crate) async fn purge_import_traces(
    tx: &Transaction<'_>,
    colls: &[String],
    people: &[i64],
    out: &mut Counts,
) -> Result<()> {
    if !has(tx, "pim.import_record").await? {
        add(out, "import_traces", 0);
        return Ok(());
    }
    // target_ref of the person-bound kinds is the row id as text
    let persons: Vec<String> = people.iter().map(i64::to_string).collect();
    let notes = ids_of(tx, "person_note", people).await?;
    let inter = ids_of(tx, "interaction", people).await?;
    let rem = ids_of(tx, "reminder", people).await?;
    let dates = ids_of(tx, "special_date", people).await?;
    // a card of one of these people: its href in its book's scope
    let hrefs: Vec<String> = tx
        .query(
            "SELECT c.href FROM pim.card c WHERE c.person_id = ANY($1)",
            &[&people],
        )
        .await?
        .iter()
        .map(|r| r.get::<_, String>(0))
        .collect();
    let mut n = 0i64;
    for table in ["pim.import_undo", "pim.import_record"] {
        n += del(
            tx,
            &format!(
                "DELETE FROM {table} WHERE (coll_scope = ANY($1))
                 OR (kind = 'person' AND target_ref = ANY($2))
                 OR (kind = 'note' AND target_ref = ANY($3))
                 OR (kind = 'interaction' AND target_ref = ANY($4))
                 OR (kind = 'reminder' AND target_ref = ANY($5))
                 OR (kind = 'special_date' AND target_ref = ANY($6))
                 OR (kind = 'card' AND target_ref = ANY($7))"
            ),
            &[&colls, &persons, &notes, &inter, &rem, &dates, &hrefs],
        )
        .await?;
    }
    add(out, "import_traces", n);
    Ok(())
}

/// Photo bytes that no card points at any more.
pub(crate) async fn purge_orphan_blobs(tx: &Transaction<'_>, blobs: &[i64]) -> Result<i64> {
    del(
        tx,
        "DELETE FROM pim.photo_blob b WHERE b.id = ANY($1) AND NOT EXISTS (SELECT 1 FROM pim.card c WHERE c.photo_blob_id = b.id)",
        &[&blobs],
    )
    .await
}

impl Store {
    /// Remove everything the scopes hold in schema `pim`. `dry_run` runs the same statements and rolls back.
    pub async fn erase_scopes(&self, scopes: &[String], dry_run: bool) -> Result<Counts> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let mut out: Counts = Vec::new();
        let scopes: Vec<String> = scopes.to_vec();

        let people: Vec<i64> = tx
            .query(
                "SELECT id FROM pim.person WHERE owner_scope = ANY($1)",
                &[&scopes],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let books: Vec<i64> = tx
            .query(
                "SELECT id FROM pim.addressbook WHERE owner_scope = ANY($1)",
                &[&scopes],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let cals: Vec<i64> = tx
            .query(
                "SELECT id FROM pim.calendar WHERE owner_scope = ANY($1)",
                &[&scopes],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let blobs: Vec<i64> = tx
            .query(
                "SELECT DISTINCT photo_blob_id FROM pim.card WHERE book_id = ANY($1) AND photo_blob_id IS NOT NULL",
                &[&books],
            )
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let p8 = has(&tx, "pim.person_alias").await?;

        // counts of what the person delete takes with it (the cascades), read before they go
        let by_person =
            |t: &'static str| format!("SELECT count(*) FROM pim.{t} WHERE person_id = ANY($1)");
        add(&mut out, "people", people.len() as i64);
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
        add(
            &mut out,
            "cards",
            count(
                &tx,
                "SELECT count(*) FROM pim.card WHERE book_id = ANY($1)",
                &[&books],
            )
            .await?,
        );
        add(
            &mut out,
            "events",
            count(
                &tx,
                "SELECT count(*) FROM pim.cal_object WHERE calendar_id = ANY($1)",
                &[&cals],
            )
            .await?,
        );
        add(&mut out, "address_books", books.len() as i64);
        add(&mut out, "calendars", cals.len() as i64);

        // what is not reached by a cascade, or must go first
        purge_import_traces(&tx, &scopes, &people, &mut out).await?;
        if has(&tx, "pim.sync_link").await? {
            add(
                &mut out,
                "sync_links",
                del(&tx, "DELETE FROM pim.sync_link WHERE owner_scope = ANY($1) OR calendar_id = ANY($2)", &[&scopes, &cals]).await?,
            );
        }
        if has(&tx, "pim.sched_ledger").await? {
            let mut n = 0;
            n += del(
                &tx,
                "DELETE FROM pim.sched_ledger WHERE person = ANY($1) OR calendar_id = ANY($2)",
                &[&scopes, &cals],
            )
            .await?;
            n += del(
                &tx,
                "DELETE FROM pim.sched_address WHERE person = ANY($1)",
                &[&scopes],
            )
            .await?;
            n += del(
                &tx,
                "DELETE FROM pim.sched_proposal WHERE person = ANY($1) OR calendar_id = ANY($2)",
                &[&scopes, &cals],
            )
            .await?;
            n += del(
                &tx,
                "DELETE FROM pim.sched_inbox WHERE person = ANY($1)",
                &[&scopes],
            )
            .await?;
            add(&mut out, "scheduling", n);
        }
        if has(&tx, "pim.review_audit").await? {
            add(
                &mut out,
                "review_audit",
                del(
                    &tx,
                    "DELETE FROM pim.review_audit WHERE scope = ANY($1)",
                    &[&scopes],
                )
                .await?,
            );
        }
        add(
            &mut out,
            "device_tokens",
            del(
                &tx,
                "DELETE FROM pim.device_token WHERE person = ANY($1)",
                &[&scopes],
            )
            .await?,
        );
        // the grants the person holds on somebody else's collections (their own collections' grants go with the collection)
        let mut grants = del(
            &tx,
            "DELETE FROM pim.addressbook_acl WHERE user_id = ANY($1)",
            &[&scopes],
        )
        .await?;
        grants += del(
            &tx,
            "DELETE FROM pim.calendar_acl WHERE user_id = ANY($1)",
            &[&scopes],
        )
        .await?;
        add(&mut out, "access_grants", grants);
        let mut journal = del(
            &tx,
            "DELETE FROM pim.change_log WHERE (collection_kind = 'addressbook' AND collection_id = ANY($1)) OR (collection_kind = 'calendar' AND collection_id = ANY($2))",
            &[&books, &cals],
        )
        .await?;
        let keys: Vec<String> = books
            .iter()
            .chain(cals.iter())
            .map(i64::to_string)
            .collect();
        journal += del(
            &tx,
            "DELETE FROM pim.export_state WHERE (collection_kind IN ('addressbook', 'calendar') AND collection_key = ANY($1)) OR (collection_kind = 'brain_data' AND collection_key = ANY($2))",
            &[&keys, &scopes],
        )
        .await?;
        add(&mut out, "journal", journal);

        // the rows themselves; the cascades take the children counted above
        del(
            &tx,
            "DELETE FROM pim.person WHERE owner_scope = ANY($1)",
            &[&scopes],
        )
        .await?;
        del(
            &tx,
            "DELETE FROM pim.addressbook WHERE owner_scope = ANY($1)",
            &[&scopes],
        )
        .await?;
        del(
            &tx,
            "DELETE FROM pim.calendar WHERE owner_scope = ANY($1)",
            &[&scopes],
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
        Ok(out)
    }

    /// The mirror tree reduced to the given scopes: their collections and their Brain data. For a person's export.
    pub async fn export_tree_of(&self, scopes: &[String], generated_at: &str) -> Result<Tree> {
        let mut t = self.load_tree(generated_at).await?;
        t.collections
            .retain(|c| scopes.iter().any(|s| s == &c.owner_scope));
        t.brain_data
            .retain(|b| scopes.iter().any(|s| s == &b.scope));
        Ok(t)
    }
}
