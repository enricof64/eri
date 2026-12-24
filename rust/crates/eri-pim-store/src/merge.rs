// SPDX-License-Identifier: MPL-2.0
//! Merging two people of a scope into one (`POST /v1/pim/people/merge`).
//!
//! The survivor keeps its id and its card; the other person ("the merged one") is **soft-deleted** (`deleted_at`), never dropped, so
//! nothing that was not re-pointed can cascade away. Everything that referred to the merged person is re-pointed to the survivor in
//! ONE transaction, and a preview is the very same transaction rolled back: what it counts is what a real merge does.
//!
//! * Re-pointed: notes, interactions, commitments, reminders, tags, special dates, aliases (the merged person's own name becomes a
//!   `former_name` alias), relations (both ends), the link to the photo service, the events linked to the person.
//! * Collisions are counted, not hidden: a relation between the two people (it would be a loop), an edge, tag, alias, photo link, event
//!   link or special date the survivor already has, an interaction with the same source pointer.
//! * Cards: a card of the merged person in a book where the survivor has one is deleted through the DAV path (a `delete` row in the
//!   change log, so a phone sees the tombstone); one in a book where the survivor has none moves to the survivor. The survivor's card
//!   gets `X-ERI-MERGED-UID:<old card uid>` for every deleted one (the **redirect**: an event that names the old card in
//!   `X-ERI-LINKED-PERSON` keeps resolving, also after a rebuild: its bytes are never rewritten), plus the e-mail addresses and
//!   numbers it lacked.
//! * No undo: the store keeps no copy of the deleted card's bytes and no record of the moved rows. Said, not faked.
//! * The heatmap of the survivor is made again from its interactions and linked events (an event linked to both people is ONE meeting);
//!   photo days take the larger of the two counts per day, and the next photo sync corrects them.
//!
//! Never DDL; nothing is logged.

use crate::{Result, Store, StoreError};
use eri_pim_core::content::{Line, unescape_text};
use eri_pim_core::vcard;

/// The property that carries the redirect on the survivor's card.
pub const MERGED_UID_PROP: &str = "X-ERI-MERGED-UID";

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MergeReport {
    pub winner: i64,
    pub loser: i64,
    pub moved_notes: u64,
    pub moved_interactions: u64,
    pub dropped_interactions: u64,
    pub moved_commitments: u64,
    pub moved_reminders: u64,
    pub moved_tags: u64,
    pub dropped_tags: u64,
    pub moved_special_dates: u64,
    pub dropped_special_dates: u64,
    pub moved_aliases: u64,
    pub dropped_aliases: u64,
    pub name_alias_added: bool,
    pub moved_relations: u64,
    pub dropped_relations: u64,
    /// relations between the two people themselves (they would be a loop)
    pub loop_relations: u64,
    pub moved_photo_links: u64,
    pub dropped_photo_links: u64,
    pub moved_event_links: u64,
    pub dropped_event_links: u64,
    pub cards_deleted: u64,
    pub cards_moved: u64,
    pub emails_added: u64,
    pub phones_added: u64,
    pub redirects: Vec<String>,
}

#[derive(Debug)]
pub enum MergeError {
    /// one of the two is not a live person of the scope
    NotFound,
    /// the same person twice
    SamePerson,
    /// the merged person is the account's own person or a member of the scope
    Protected,
    Store(StoreError),
}

impl From<StoreError> for MergeError {
    fn from(e: StoreError) -> Self {
        MergeError::Store(e)
    }
}
impl From<tokio_postgres::Error> for MergeError {
    fn from(e: tokio_postgres::Error) -> Self {
        MergeError::Store(e.into())
    }
}

async fn n(tx: &tokio_postgres::Transaction<'_>, sql: &str, w: i64, l: i64) -> Result<u64> {
    Ok(tx.execute(sql, &[&w, &l]).await?)
}

/// A statement that names only the merged person (`$1`).
async fn n1(tx: &tokio_postgres::Transaction<'_>, sql: &str, l: i64) -> Result<u64> {
    Ok(tx.execute(sql, &[&l]).await?)
}

impl Store {
    /// Merge `loser` into `winner` (both of `scope`). With `apply == false` everything is done and rolled back: a preview.
    /// `who` is the change-log tag of a device-visible write.
    pub async fn merge_people(
        &self,
        scope: &str,
        winner: i64,
        loser: i64,
        apply: bool,
        who: &str,
    ) -> std::result::Result<MergeReport, MergeError> {
        if winner == loser {
            return Err(MergeError::SamePerson);
        }
        let mut c = self.conn().await.map_err(MergeError::Store)?;
        let tx = c.transaction().await?;
        // lock both people (in id order: two merges can never wait on each other)
        let mut kinds = std::collections::BTreeMap::new();
        for id in [winner.min(loser), winner.max(loser)] {
            let r = tx
                .query_opt(
                    "SELECT kind FROM pim.person WHERE id = $1 AND owner_scope = $2 AND deleted_at IS NULL FOR UPDATE",
                    &[&id, &scope],
                )
                .await?;
            let Some(r) = r else {
                return Err(MergeError::NotFound);
            };
            kinds.insert(id, r.get::<_, String>(0));
        }
        if kinds[&loser] != "external" {
            return Err(MergeError::Protected);
        }
        let (w, l) = (winner, loser);
        let mut rep = MergeReport {
            winner: w,
            loser: l,
            ..MergeReport::default()
        };

        // ── cards ─────────────────────────────────────────────────────────────────
        let w_card = tx
            .query_opt(
                "SELECT c.book_id, c.raw FROM pim.card c WHERE c.person_id = $1 ORDER BY (c.book_id = (SELECT b.id FROM pim.addressbook b
                  WHERE b.owner_scope = $2 AND b.slug = 'contacts')) DESC, c.id LIMIT 1",
                &[&w, &scope],
            )
            .await?;
        let w_books: Vec<i64> = tx
            .query("SELECT book_id FROM pim.card WHERE person_id = $1", &[&w])
            .await?
            .iter()
            .map(|r| r.get(0))
            .collect();
        let mut taken_from: Vec<Vec<u8>> = Vec::new(); // the merged person's cards that the survivor absorbs
        let l_name: String;
        {
            let rows = tx
                .query(
                    "SELECT id, book_id, href, uid, raw FROM pim.card WHERE person_id = $1 ORDER BY id",
                    &[&l],
                )
                .await?;
            l_name = rows
                .first()
                .and_then(|r| vcard::parse(&r.get::<_, Vec<u8>>(4)).ok())
                .map(|v| v.index("").fn_)
                .unwrap_or_default();
            for r in rows {
                let (id, book, href, uid, raw): (i64, i64, String, String, Vec<u8>) =
                    (r.get(0), r.get(1), r.get(2), r.get(3), r.get(4));
                if w_books.contains(&book) {
                    tx.query_one(
                        "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
                        &[&book],
                    )
                    .await?;
                    tx.execute("DELETE FROM pim.card WHERE id = $1", &[&id])
                        .await?;
                    let seq: i64 = tx
                        .query_one("UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq", &[&book])
                        .await?
                        .get(0);
                    tx.execute(
                        "INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ('addressbook', $1, $2, $3, 'delete', $4)",
                        &[&book, &seq, &href, &who],
                    )
                    .await?;
                    rep.cards_deleted += 1;
                    rep.redirects.push(uid);
                    taken_from.push(raw);
                } else {
                    tx.execute(
                        "UPDATE pim.card SET person_id = $2 WHERE id = $1",
                        &[&id, &w],
                    )
                    .await?;
                    rep.cards_moved += 1;
                }
            }
        }
        // the survivor's card: the redirects, and the e-mail addresses and numbers it lacked
        if let Some(wc) = w_card
            && (!rep.redirects.is_empty() || !taken_from.is_empty())
        {
            let book: i64 = wc.get(0);
            let raw: Vec<u8> = wc.get(1);
            if let Ok(mut card) = vcard::parse(&raw) {
                let uid = card.index("").uid.unwrap_or_default();
                for old in &rep.redirects {
                    let line = Line::new(MERGED_UID_PROP, old);
                    if !card
                        .lines
                        .iter()
                        .any(|x| x.name == MERGED_UID_PROP && x.value == line.value)
                    {
                        card.lines.push(line);
                    }
                }
                for other in &taken_from {
                    let Ok(o) = vcard::parse(other) else { continue };
                    for l in o
                        .lines
                        .iter()
                        .filter(|x| x.name == "EMAIL" || x.name == "TEL")
                    {
                        let v = unescape_text(&l.value).trim().to_string();
                        if v.is_empty() {
                            continue;
                        }
                        let same = |x: &Line| {
                            x.name == l.name
                                && if l.name == "EMAIL" {
                                    unescape_text(&x.value).trim().eq_ignore_ascii_case(&v)
                                } else {
                                    digits(&unescape_text(&x.value)) == digits(&v)
                                }
                        };
                        if card.lines.iter().any(same) {
                            continue;
                        }
                        card.lines.push(l.clone());
                        if l.name == "EMAIL" {
                            rep.emails_added += 1;
                        } else {
                            rep.phones_added += 1;
                        }
                    }
                }
                if !uid.is_empty() {
                    tx.query_one(
                        "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
                        &[&book],
                    )
                    .await?;
                    crate::people::put_card_tx(
                        &tx,
                        book,
                        Some(w),
                        &uid,
                        card.to_string_canonical().as_bytes(),
                        &self.default_cc,
                        who,
                    )
                    .await
                    .map_err(MergeError::Store)?;
                }
            }
        }

        // ── the Brain's data ───────────────────────────────────────────────────────
        rep.moved_notes = n(
            &tx,
            "UPDATE pim.person_note SET person_id = $1 WHERE person_id = $2",
            w,
            l,
        )
        .await?;
        rep.moved_commitments = n(
            &tx,
            "UPDATE pim.commitment SET person_id = $1 WHERE person_id = $2",
            w,
            l,
        )
        .await?;
        rep.moved_reminders = n(
            &tx,
            "UPDATE pim.reminder SET person_id = $1 WHERE person_id = $2",
            w,
            l,
        )
        .await?;
        rep.moved_interactions = n(
            &tx,
            "UPDATE pim.interaction i SET person_id = $1 WHERE i.person_id = $2 AND NOT (i.external_ref IS NOT NULL AND EXISTS
               (SELECT 1 FROM pim.interaction x WHERE x.person_id = $1 AND x.source = i.source AND x.external_ref = i.external_ref))",
            w,
            l,
        )
        .await?;
        rep.dropped_interactions =
            n1(&tx, "DELETE FROM pim.interaction WHERE person_id = $1", l).await?;
        rep.moved_tags = n(
            &tx,
            "UPDATE pim.person_tag t SET person_id = $1 WHERE t.person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.person_tag x WHERE x.person_id = $1 AND x.tag = t.tag)",
            w,
            l,
        )
        .await?;
        rep.dropped_tags = n1(&tx, "DELETE FROM pim.person_tag WHERE person_id = $1", l).await?;
        rep.moved_special_dates = n(
            &tx,
            "UPDATE pim.special_date s SET person_id = $1 WHERE s.person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.special_date x WHERE x.person_id = $1 AND x.label = s.label AND x.on_date = s.on_date)",
            w,
            l,
        )
        .await?;
        rep.dropped_special_dates =
            n1(&tx, "DELETE FROM pim.special_date WHERE person_id = $1", l).await?;

        // aliases: the merged person's own, and the labels they were the speaker of
        rep.moved_aliases = n(
            &tx,
            "UPDATE pim.person_alias a SET person_id = $1 WHERE a.person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.person_alias x WHERE x.person_id = $1 AND x.alias_norm = a.alias_norm
                               AND coalesce(x.seen_by_person_id, 0) = coalesce(a.seen_by_person_id, 0))",
            w,
            l,
        )
        .await?;
        rep.dropped_aliases =
            n1(&tx, "DELETE FROM pim.person_alias WHERE person_id = $1", l).await?;
        n(
            &tx,
            "UPDATE pim.person_alias a SET seen_by_person_id = $1 WHERE a.seen_by_person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.person_alias x WHERE x.person_id = a.person_id AND x.alias_norm = a.alias_norm AND x.seen_by_person_id = $1)",
            w,
            l,
        )
        .await?;
        n1(
            &tx,
            "DELETE FROM pim.person_alias WHERE seen_by_person_id = $1",
            l,
        )
        .await?;
        // the merged person's name is how somebody may still say it
        let langs: Vec<_> = ["it", "en"]
            .iter()
            .filter_map(|x| eri_pim_core::relations::kinship(x))
            .collect();
        // a kinship word as a name ("nonna") would answer "call grandma" without asking which: such a name is not kept
        if let Ok(name) = eri_pim_core::relations_ops::alias_norm(&l_name, &langs) {
            let added = tx
                .execute(
                    "INSERT INTO pim.person_alias (person_id, alias, alias_norm, kind, seen_by_person_id)
                     SELECT $1, $2, $3, 'former_name', NULL
                      WHERE NOT EXISTS (SELECT 1 FROM pim.card c WHERE c.person_id = $1 AND lower(c.fn) = $3)
                     ON CONFLICT DO NOTHING",
                    &[&w, &l_name.trim(), &name],
                )
                .await?;
            rep.name_alias_added = added > 0;
        }

        // relations: the ones between the two are a loop; the others move, unless the survivor already has the same edge
        rep.loop_relations = n(
            &tx,
            "DELETE FROM pim.relationship WHERE (person_id = $1 AND other_id = $2) OR (person_id = $2 AND other_id = $1)",
            w,
            l,
        )
        .await?;
        let before = tx
            .query_one(
                "SELECT count(*) FROM pim.relationship WHERE person_id = $1 OR other_id = $1",
                &[&l],
            )
            .await?
            .get::<_, i64>(0) as u64;
        for (col, other) in [("person_id", "other_id"), ("other_id", "person_id")] {
            tx.execute(
                &format!(
                    "UPDATE pim.relationship r SET {col} = $1 WHERE r.{col} = $2
                       AND NOT EXISTS (SELECT 1 FROM pim.relationship x WHERE x.{col} = $1 AND x.{other} = r.{other}
                                        AND (x.kind = r.kind
                                          OR (x.type_code = r.type_code AND coalesce(x.side, '') = coalesce(r.side, ''))))"
                ),
                &[&w, &l],
            )
            .await?;
        }
        let left = tx
            .query_one(
                "SELECT count(*) FROM pim.relationship WHERE person_id = $1 OR other_id = $1",
                &[&l],
            )
            .await?
            .get::<_, i64>(0) as u64;
        tx.execute(
            "DELETE FROM pim.relationship WHERE person_id = $1 OR other_id = $1",
            &[&l],
        )
        .await?;
        (rep.moved_relations, rep.dropped_relations) = (before - left, left);

        // the link to the photo service, and the events linked to the person
        rep.moved_photo_links = n(
            &tx,
            "UPDATE pim.photo_link p SET person_id = $1 WHERE p.person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.photo_link x WHERE x.person_id = $1 AND x.provider = p.provider
                               AND x.provider_account = p.provider_account AND x.provider_person_id = p.provider_person_id)",
            w,
            l,
        )
        .await?;
        rep.dropped_photo_links =
            n1(&tx, "DELETE FROM pim.photo_link WHERE person_id = $1", l).await?;
        rep.moved_event_links = n(
            &tx,
            "UPDATE pim.event_person_link e SET person_id = $1 WHERE e.person_id = $2
               AND NOT EXISTS (SELECT 1 FROM pim.event_person_link x WHERE x.person_id = $1 AND x.calendar_id = e.calendar_id AND x.uid = e.uid)",
            w,
            l,
        )
        .await?;
        rep.dropped_event_links = n1(
            &tx,
            "DELETE FROM pim.event_person_link WHERE person_id = $1",
            l,
        )
        .await?;

        // photo days: the larger of the two per day (the next photo sync makes them exact); the other days are derived below
        tx.execute(
            "INSERT INTO pim.interaction_day (person_id, day, kind, n)
             SELECT $1, day, kind, n FROM pim.interaction_day WHERE person_id = $2 AND kind = 'photo'
             ON CONFLICT (person_id, day, kind) DO UPDATE SET n = greatest(pim.interaction_day.n, excluded.n)",
            &[&w, &l],
        )
        .await?;
        tx.execute(
            "DELETE FROM pim.interaction_day WHERE person_id = $1",
            &[&l],
        )
        .await?;

        // the merged person is gone: soft-deleted, never dropped
        tx.execute(
            "UPDATE pim.person SET deleted_at = now(), updated_at = now() WHERE id = $1",
            &[&l],
        )
        .await?;
        tx.execute(
            "UPDATE pim.person SET updated_at = now() WHERE id = $1",
            &[&w],
        )
        .await?;

        if apply {
            tx.commit().await?;
            // derived: the survivor's days from its interactions and linked events (an event linked to both is one meeting)
            self.refresh_interaction_days(w)
                .await
                .map_err(MergeError::Store)?;
        } else {
            tx.rollback().await?;
        }
        Ok(rep)
    }
}

fn digits(s: &str) -> String {
    s.chars().filter(char::is_ascii_digit).collect()
}
