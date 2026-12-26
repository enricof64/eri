// SPDX-License-Identifier: MPL-2.0
//! What the CardDAV listener needs from the database: which address books a person may reach, the cards and their
//! metadata, the change log for `sync-collection`, conditional writes, and the device tokens.
//!
//! Every write of a card is one transaction that locks the book row, so two clients writing the same book are ordered, the
//! `sync_seq` moves by exactly one per change and the change log row is written with it.

use crate::{Result, Store};
use eri_pim_core::{etag, vcard};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Access {
    Owner,
    Manage,
    Write,
    Read,
}

impl Access {
    pub fn can_write(self) -> bool {
        !matches!(self, Access::Read)
    }
}

#[derive(Debug, Clone)]
pub struct BookInfo {
    pub id: i64,
    pub owner: String,
    pub slug: String,
    pub display_name: String,
    pub sync_seq: i64,
    pub access: Access,
    /// the person looking at it (a book shared with them is listed under their home)
    pub viewer: String,
}

#[derive(Debug, Clone)]
pub struct CardMeta {
    pub href: String,
    pub uid: String,
    pub etag: String,
    pub version: String,
    pub fn_: String,
    pub org: String,
    pub emails: Vec<String>,
    pub phones: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct CardRow {
    pub href: String,
    pub etag: String,
    pub version: String,
    pub raw: Vec<u8>,
}

#[derive(Debug, Clone)]
pub struct Change {
    pub href: String,
    pub deleted: bool,
    pub seq: i64,
}

/// What a sync-collection answer needs, read in ONE snapshot: the oldest token still served, the current one, and (for an incremental
/// answer) what happened after `since`. Reading them one by one could pair a newer token with an older list.
#[derive(Debug, Clone, Default)]
pub struct SyncView {
    pub floor: i64,
    pub head: i64,
    pub changes: Vec<Change>,
}

#[derive(Debug, Clone, Default)]
pub struct Cond {
    /// `If-Match`: an etag or `*`
    pub if_match: Option<String>,
    /// `If-None-Match: *`
    pub if_none_match_star: bool,
}

#[derive(Debug)]
pub enum PutOutcome {
    Created(String),
    Updated(String),
    PreconditionFailed,
    /// another card of the book has this UID: its href
    UidConflict(String),
}

#[derive(Debug, PartialEq, Eq)]
pub enum DeleteOutcome {
    Deleted,
    NotFound,
    PreconditionFailed,
}

#[derive(Debug, Clone)]
pub struct TokenInfo {
    pub id: i64,
    pub person: String,
    pub name: String,
    pub created_at: String,
    pub last_used_at: Option<String>,
    pub revoked: bool,
}

fn access_of(s: &str) -> Access {
    match s {
        "owner" => Access::Owner,
        "manage" => Access::Manage,
        "write" => Access::Write,
        _ => Access::Read,
    }
}

const BOOK_SELECT: &str = "SELECT b.id, b.owner_scope, b.slug, b.display_name, b.sync_seq,
        CASE WHEN b.owner_scope = $1 THEN 'owner' ELSE a.role END
   FROM pim.addressbook b LEFT JOIN pim.addressbook_acl a ON a.book_id = b.id AND a.user_id = $1
  WHERE (b.owner_scope = $1 OR a.user_id = $1)";

fn book_of(r: &tokio_postgres::Row, viewer: &str) -> BookInfo {
    BookInfo {
        id: r.get(0),
        owner: r.get(1),
        slug: r.get(2),
        display_name: r.get(3),
        sync_seq: r.get(4),
        access: access_of(&r.get::<_, String>(5)),
        viewer: viewer.to_string(),
    }
}

fn meta_of(r: &tokio_postgres::Row) -> CardMeta {
    CardMeta {
        href: r.get(0),
        uid: r.get(1),
        etag: r.get(2),
        version: r.get(3),
        fn_: r.get(4),
        org: r.get(5),
        emails: r.get(6),
        phones: r.get(7),
    }
}

const META_SELECT: &str =
    "SELECT href, uid, etag, vcard_version, fn, org, emails, phones_e164 FROM pim.card";

impl Store {
    /// The address books a person reaches: their own first, then the ones shared with them.
    pub async fn books_for(&self, person: &str) -> Result<Vec<BookInfo>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("{BOOK_SELECT} ORDER BY (b.owner_scope = $1) DESC, b.owner_scope, b.slug"),
                &[&person],
            )
            .await?;
        Ok(rows.iter().map(|r| book_of(r, person)).collect())
    }

    pub async fn book_at(&self, person: &str, owner: &str, slug: &str) -> Result<Option<BookInfo>> {
        let c = self.conn().await?;
        let q = format!("{BOOK_SELECT} AND b.owner_scope = $2 AND b.slug = $3");
        let rows = c.query(&q, &[&person, &owner, &slug]).await?;
        if let Some(r) = rows.first() {
            return Ok(Some(book_of(r, person)));
        }
        // a book shared with the person is addressed inside their home as `<owner>~<slug>`
        if owner == person
            && let Some((o, s)) = slug.split_once('~')
        {
            let rows = c.query(&q, &[&person, &o, &s]).await?;
            return Ok(rows.first().map(|r| book_of(r, person)));
        }
        Ok(None)
    }

    pub async fn book_seq(&self, book: i64) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1",
            &[&book],
        )
        .await?
        .get(0))
    }

    /// Metadata of every card of the book, by href.
    pub async fn card_metas(&self, book: i64) -> Result<Vec<CardMeta>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("{META_SELECT} WHERE book_id = $1 ORDER BY href"),
                &[&book],
            )
            .await?;
        Ok(rows.iter().map(meta_of).collect())
    }

    pub async fn card_metas_by_hrefs(&self, book: i64, hrefs: &[String]) -> Result<Vec<CardMeta>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                &format!("{META_SELECT} WHERE book_id = $1 AND href = ANY($2) ORDER BY href"),
                &[&book, &hrefs],
            )
            .await?;
        Ok(rows.iter().map(meta_of).collect())
    }

    /// A page of the book's cards after `after` (exclusive), for the first synchronisation of a large book.
    pub async fn card_metas_after(
        &self,
        book: i64,
        after: Option<&str>,
        limit: i64,
    ) -> Result<Vec<CardMeta>> {
        let c = self.conn().await?;
        let rows = c.query(&format!("{META_SELECT} WHERE book_id = $1 AND ($2::text IS NULL OR href > $2) ORDER BY href LIMIT $3"), &[&book, &after, &limit]).await?;
        Ok(rows.iter().map(meta_of).collect())
    }

    pub async fn cards_raw(&self, book: i64, hrefs: &[String]) -> Result<Vec<CardRow>> {
        let c = self.conn().await?;
        let rows = c.query("SELECT href, etag, vcard_version, raw FROM pim.card WHERE book_id = $1 AND href = ANY($2) ORDER BY href", &[&book, &hrefs]).await?;
        Ok(rows
            .iter()
            .map(|r| CardRow {
                href: r.get(0),
                etag: r.get(1),
                version: r.get(2),
                raw: r.get(3),
            })
            .collect())
    }

    pub async fn card_row(&self, book: i64, href: &str) -> Result<Option<CardRow>> {
        Ok(self
            .cards_raw(book, &[href.to_string()])
            .await?
            .into_iter()
            .next())
    }

    /// The oldest token a client may still hold: below it the change log no longer reaches back (a pruned tombstone, or a
    /// log that starts at a rebuild), so the client must start over.
    pub async fn sync_floor(&self, book: i64) -> Result<i64> {
        let c = self.conn().await?;
        let r = c
            .query_one(
                "SELECT coalesce((SELECT min(seq) - 1 FROM pim.change_log WHERE collection_kind = 'addressbook' AND collection_id = $1),
                                 (SELECT sync_seq FROM pim.addressbook WHERE id = $1))",
                &[&book],
            )
            .await?;
        Ok(r.get(0))
    }

    /// Floor, head and (when `since` is given) the changes after it, in a single read-only `REPEATABLE READ` transaction.
    /// `kind` is `addressbook` or `calendar`.
    pub async fn sync_view(&self, kind: &str, id: i64, since: Option<i64>) -> Result<SyncView> {
        let mut c = self.conn().await?;
        let tx = c
            .build_transaction()
            .isolation_level(deadpool_postgres::tokio_postgres::IsolationLevel::RepeatableRead)
            .read_only(true)
            .start()
            .await?;
        let table = if kind == "calendar" {
            "calendar"
        } else {
            "addressbook"
        };
        let r = tx
            .query_one(
                &format!(
                    "SELECT coalesce((SELECT min(seq) - 1 FROM pim.change_log WHERE collection_kind = $2 AND collection_id = $1),
                                     (SELECT sync_seq FROM pim.{table} WHERE id = $1)),
                            (SELECT sync_seq FROM pim.{table} WHERE id = $1)"
                ),
                &[&id, &kind],
            )
            .await?;
        let (floor, head) = (r.get(0), r.get(1));
        let mut changes = Vec::new();
        if let Some(since) = since {
            let rows = tx
                .query(
                    "SELECT href, op, seq FROM (SELECT DISTINCT ON (href) href, op, seq FROM pim.change_log
                       WHERE collection_kind = $3 AND collection_id = $1 AND seq > $2 ORDER BY href, seq DESC) last ORDER BY seq",
                    &[&id, &since, &kind],
                )
                .await?;
            changes = rows
                .iter()
                .map(|r| Change {
                    href: r.get(0),
                    deleted: r.get::<_, String>(1) == "delete",
                    seq: r.get(2),
                })
                .collect();
        }
        tx.commit().await?;
        Ok(SyncView {
            floor,
            head,
            changes,
        })
    }

    /// What changed after `since`, one entry per href (the last thing that happened to it), oldest change first.
    pub async fn changes_since(&self, book: i64, since: i64) -> Result<Vec<Change>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT href, op, seq FROM (SELECT DISTINCT ON (href) href, op, seq FROM pim.change_log
                   WHERE collection_kind = 'addressbook' AND collection_id = $1 AND seq > $2 ORDER BY href, seq DESC) last
                 ORDER BY seq",
                &[&book, &since],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| Change {
                href: r.get(0),
                deleted: r.get::<_, String>(1) == "delete",
                seq: r.get(2),
            })
            .collect())
    }

    /// Write a card at `href`, honouring `If-Match` / `If-None-Match: *`. The bytes are stored exactly as sent.
    pub async fn put_card_dav(
        &self,
        book: i64,
        owner: &str,
        href: &str,
        raw: &[u8],
        cond: &Cond,
        who: &str,
    ) -> Result<PutOutcome> {
        let card = vcard::parse(raw)?;
        let ix = card.index(&self.default_cc);
        let uid = ix.uid.clone().unwrap_or_else(|| format!("href:{href}"));
        let new_etag = etag(raw);
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
            &[&book],
        )
        .await?;
        let existing = tx
            .query_opt(
                "SELECT etag, person_id FROM pim.card WHERE book_id = $1 AND href = $2",
                &[&book, &href],
            )
            .await?;
        let cur = existing
            .as_ref()
            .map(|r| (r.get::<_, String>(0), r.get::<_, Option<i64>>(1)));
        if cond.if_none_match_star && cur.is_some() {
            return Ok(PutOutcome::PreconditionFailed);
        }
        if let Some(m) = &cond.if_match {
            let ok = match (&cur, m.trim()) {
                (Some(_), "*") => true,
                (Some((e, _)), m) => m.trim_start_matches("W/") == e,
                (None, _) => false,
            };
            if !ok {
                return Ok(PutOutcome::PreconditionFailed);
            }
        }
        if let Some(r) = tx
            .query_opt(
                "SELECT href FROM pim.card WHERE book_id = $1 AND uid = $2 AND href <> $3",
                &[&book, &uid, &href],
            )
            .await?
        {
            return Ok(PutOutcome::UidConflict(r.get(0)));
        }
        // the same bytes again (a device that uploads what the server already has): nothing changes, so nothing is logged and no
        // other client is told to download it again
        if cur.as_ref().is_some_and(|(e, _)| *e == new_etag) {
            return Ok(PutOutcome::Updated(new_etag));
        }
        let (bday, bday_md) = match ix.bday {
            Some((Some(y), m, d)) => (
                Some(format!("{y:04}-{m:02}-{d:02}")),
                Some(format!("{m:02}-{d:02}")),
            ),
            Some((None, m, d)) => (None, Some(format!("{m:02}-{d:02}"))),
            None => (None, None),
        };
        let created = cur.is_none();
        let person = match cur.and_then(|(_, p)| p) {
            Some(p) => p,
            None => tx.query_one("INSERT INTO pim.person (owner_scope, kind, display_name_idx) VALUES ($1, 'external', $2) RETURNING id", &[&owner, &ix.fn_.to_lowercase()]).await?.get(0),
        };
        tx.execute(
            "INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn, family_name, given_name, org, job_title, phones_e164, emails, bday, bday_md)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::date, $16)
             ON CONFLICT (book_id, href) DO UPDATE SET person_id = EXCLUDED.person_id, uid = EXCLUDED.uid, raw = EXCLUDED.raw, etag = EXCLUDED.etag,
               vcard_version = EXCLUDED.vcard_version, fn = EXCLUDED.fn, family_name = EXCLUDED.family_name, given_name = EXCLUDED.given_name, org = EXCLUDED.org,
               job_title = EXCLUDED.job_title, phones_e164 = EXCLUDED.phones_e164, emails = EXCLUDED.emails, bday = EXCLUDED.bday, bday_md = EXCLUDED.bday_md, updated_at = now()",
            &[&book, &person, &uid, &href, &raw, &new_etag, &card.version.as_str(), &ix.fn_, &ix.family, &ix.given, &ix.org, &ix.title, &ix.phones_e164, &ix.emails, &bday, &bday_md],
        )
        .await?;
        tx.execute("UPDATE pim.person SET updated_at = now(), deleted_at = NULL, display_name_idx = $2 WHERE id = $1", &[&person, &ix.fn_.to_lowercase()]).await?;
        let seq: i64 = tx.query_one("UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq", &[&book]).await?.get(0);
        tx.execute("INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ('addressbook', $1, $2, $3, 'put', $4)", &[&book, &seq, &href, &who]).await?;
        tx.commit().await?;
        Ok(if created {
            PutOutcome::Created(new_etag)
        } else {
            PutOutcome::Updated(new_etag)
        })
    }

    /// Delete a card. The person stays (with their notes) unless this was their last card, in which case they are marked
    /// deleted, not dropped.
    pub async fn delete_card_dav(
        &self,
        book: i64,
        href: &str,
        if_match: Option<&str>,
        who: &str,
    ) -> Result<DeleteOutcome> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
            &[&book],
        )
        .await?;
        let Some(row) = tx
            .query_opt(
                "SELECT etag, person_id FROM pim.card WHERE book_id = $1 AND href = $2",
                &[&book, &href],
            )
            .await?
        else {
            return Ok(DeleteOutcome::NotFound);
        };
        let (e, person): (String, Option<i64>) = (row.get(0), row.get(1));
        if let Some(m) = if_match
            && m.trim() != "*"
            && m.trim().trim_start_matches("W/") != e
        {
            return Ok(DeleteOutcome::PreconditionFailed);
        }
        tx.execute(
            "DELETE FROM pim.card WHERE book_id = $1 AND href = $2",
            &[&book, &href],
        )
        .await?;
        if let Some(p) = person {
            tx.execute("UPDATE pim.person SET deleted_at = now() WHERE id = $1 AND NOT EXISTS (SELECT 1 FROM pim.card WHERE person_id = $1)", &[&p]).await?;
        }
        let seq: i64 = tx.query_one("UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq", &[&book]).await?.get(0);
        tx.execute("INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ('addressbook', $1, $2, $3, 'delete', $4)", &[&book, &seq, &href, &who]).await?;
        tx.commit().await?;
        Ok(DeleteOutcome::Deleted)
    }

    // ── device tokens ────────────────────────────────────────────────────────────

    /// Record a device token (only its hash). Returns the id.
    pub async fn token_create(&self, person: &str, name: &str, token_hash: &str) -> Result<i64> {
        let c = self.conn().await?;
        Ok(c.query_one("INSERT INTO pim.device_token (person, name, token_hash) VALUES ($1, $2, $3) RETURNING id", &[&person, &name, &token_hash]).await?.get(0))
    }

    /// The live token behind a hash: (id, person).
    pub async fn token_lookup(&self, token_hash: &str) -> Result<Option<(i64, String)>> {
        let c = self.conn().await?;
        Ok(c.query_opt(
            "SELECT id, person FROM pim.device_token WHERE token_hash = $1 AND revoked_at IS NULL",
            &[&token_hash],
        )
        .await?
        .map(|r| (r.get(0), r.get(1))))
    }

    pub async fn token_touch(&self, id: i64) -> Result<()> {
        let c = self.conn().await?;
        c.execute("UPDATE pim.device_token SET last_used_at = now() WHERE id = $1 AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')", &[&id]).await?;
        Ok(())
    }

    pub async fn token_revoke(&self, id: i64) -> Result<bool> {
        let c = self.conn().await?;
        Ok(c.execute(
            "UPDATE pim.device_token SET revoked_at = now() WHERE id = $1 AND revoked_at IS NULL",
            &[&id],
        )
        .await?
            > 0)
    }

    pub async fn token_list(&self, person: Option<&str>) -> Result<Vec<TokenInfo>> {
        let c = self.conn().await?;
        let rows = c
            .query(
                "SELECT id, person, name, to_char(created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'),
                        to_char(last_used_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), revoked_at IS NOT NULL
                   FROM pim.device_token WHERE ($1::text IS NULL OR person = $1) ORDER BY id",
                &[&person],
            )
            .await?;
        Ok(rows
            .iter()
            .map(|r| TokenInfo {
                id: r.get(0),
                person: r.get(1),
                name: r.get(2),
                created_at: r.get(3),
                last_used_at: r.get(4),
                revoked: r.get(5),
            })
            .collect())
    }
}
