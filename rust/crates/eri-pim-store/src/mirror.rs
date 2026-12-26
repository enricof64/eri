// SPDX-License-Identifier: MPL-2.0
//! What the plain-file mirror needs from the database: the whole tree to export, the freshness state, and the restore
//! of a tree into an EMPTY schema (`rebuild`). The restore never runs DDL and refuses a schema that holds data.

use crate::{Result, Store, StoreError, TS};
use eri_pim_core::mirror::{CollKind, Collection, Item, Tree};
use eri_pim_core::model::{
    Acl, BrainData, Commitment, Interaction, InteractionMeta, Person, PersonAlias, PersonNote,
    PersonTag, PhotoLink, RelationMeta, Relationship, Reminder, SpecialDate,
};
use eri_pim_core::{etag, ical, vcard};
use serde::de::DeserializeOwned;

fn en<T: DeserializeOwned>(s: &str) -> Result<T> {
    serde_json::from_value(serde_json::Value::String(s.to_string()))
        .map_err(|_| StoreError::Db(format!("unexpected value `{s}` in an enumeration column")))
}

fn text_of<T: serde::Serialize>(v: &T) -> String {
    match serde_json::to_value(v) {
        Ok(serde_json::Value::String(s)) => s,
        _ => String::new(),
    }
}

/// One collection's freshness.
#[derive(Debug, Clone)]
pub struct CollState {
    pub kind: String,
    pub key: String,
    pub sync_seq: i64,
    pub exported_seq: i64,
    /// seconds since the oldest change that is not in the files yet (0 when the files are current)
    pub pending_age_secs: f64,
    pub last_error: Option<String>,
}

impl Store {
    /// Freshness of every address book and calendar (the Brain-data side is tracked by the service itself).
    pub async fn collection_states(&self) -> Result<Vec<CollState>> {
        let c = self.conn().await?;
        let mut out = Vec::new();
        for (kind, table) in [
            ("addressbook", "pim.addressbook"),
            ("calendar", "pim.calendar"),
        ] {
            let rows = c
                .query(
                    &format!("SELECT x.id::text, x.sync_seq, coalesce(e.exported_seq, -1),
                        extract(epoch FROM now() - coalesce((SELECT min(l.at) FROM pim.change_log l WHERE l.collection_kind = '{kind}'
                            AND l.collection_id = x.id AND l.seq > coalesce(e.exported_seq, 0)), x.created_at))::float8, e.last_error
                       FROM {table} x LEFT JOIN pim.export_state e ON e.collection_kind = '{kind}' AND e.collection_key = x.id::text ORDER BY x.id"),
                    &[],
                )
                .await?;
            for r in rows {
                let (seq, ex): (i64, i64) = (r.get(1), r.get(2));
                out.push(CollState {
                    kind: kind.into(),
                    key: r.get(0),
                    sync_seq: seq,
                    exported_seq: ex,
                    pending_age_secs: if seq > ex {
                        r.get::<_, f64>(3).max(0.0)
                    } else {
                        0.0
                    },
                    last_error: r.get(4),
                });
            }
        }
        Ok(out)
    }

    /// Record what the writer put on disk: `seq` per collection (key = id), or the write counter of a scope's Brain data.
    pub async fn mark_exported(
        &self,
        kind: &str,
        key: &str,
        seq: i64,
        error: Option<&str>,
    ) -> Result<()> {
        let c = self.conn().await?;
        c.execute(
            "INSERT INTO pim.export_state (collection_kind, collection_key, exported_seq, exported_at, last_error) VALUES ($1, $2, $3, now(), $4)
             ON CONFLICT (collection_kind, collection_key) DO UPDATE SET exported_seq = EXCLUDED.exported_seq,
               exported_at = CASE WHEN EXCLUDED.last_error IS NULL THEN now() ELSE pim.export_state.exported_at END, last_error = EXCLUDED.last_error",
            &[&kind, &key, &seq, &error],
        )
        .await?;
        Ok(())
    }

    /// Seconds since the last successful export of the oldest-exported thing (None: nothing was ever exported).
    pub async fn oldest_export_age_secs(&self) -> Result<Option<f64>> {
        let c = self.conn().await?;
        let r = c.query_one("SELECT extract(epoch FROM now() - min(exported_at))::float8 FROM pim.export_state WHERE last_error IS NULL", &[]).await?;
        Ok(r.get(0))
    }

    /// The whole database as the mirror's tree. `generated_at` is injected (RFC 3339).
    pub async fn load_tree(&self, generated_at: &str) -> Result<Tree> {
        // ONE snapshot: a write landing between two statements must not export a card whose person is missing
        let mut conn = self.conn().await?;
        let c = conn
            .build_transaction()
            .isolation_level(tokio_postgres::IsolationLevel::RepeatableRead)
            .read_only(true)
            .start()
            .await?;
        let mut collections = Vec::new();
        for (kind, table, acl_table, acl_col, items_table, items_col) in [
            (
                CollKind::AddressBook,
                "pim.addressbook",
                "pim.addressbook_acl",
                "book_id",
                "pim.card",
                "book_id",
            ),
            (
                CollKind::Calendar,
                "pim.calendar",
                "pim.calendar_acl",
                "calendar_id",
                "pim.cal_object",
                "calendar_id",
            ),
        ] {
            let extra = if kind == CollKind::Calendar {
                "components, color, source"
            } else {
                "ARRAY[]::text[], NULL::text, 'native'"
            };
            let rows = c
                .query(&format!("SELECT id, owner_scope, slug, display_name, shared, sync_seq, {extra} FROM {table} ORDER BY owner_scope, slug"), &[])
                .await?;
            for r in rows {
                let id: i64 = r.get(0);
                let acl_rows = c.query(&format!("SELECT user_id, role FROM {acl_table} WHERE {acl_col} = $1 ORDER BY user_id"), &[&id]).await?;
                let mut acl = Vec::new();
                for a in acl_rows {
                    acl.push(Acl {
                        user_id: a.get(0),
                        role: en(&a.get::<_, String>(1))?,
                    });
                }
                let items = c
                    .query(&format!("SELECT href, uid, raw{} FROM {items_table} WHERE {items_col} = $1 ORDER BY href", if kind == CollKind::AddressBook { ", person_id" } else { ", NULL::bigint" }), &[&id])
                    .await?
                    .iter()
                    .map(|i| Item { href: i.get(0), uid: i.get(1), raw: i.get(2), person_id: i.get(3) })
                    .collect();
                collections.push(Collection {
                    kind,
                    slug: r.get(2),
                    display_name: r.get(3),
                    owner_scope: r.get(1),
                    color: r.get(7),
                    components: r.get(6),
                    shared: r.get(4),
                    acl,
                    source: en(&r.get::<_, String>(8))?,
                    sync_seq: r.get::<_, i64>(5) as u64,
                    items,
                });
            }
        }
        let mut brain_data = Vec::new();
        for s in c
            .query(
                "SELECT DISTINCT owner_scope FROM pim.person ORDER BY 1",
                &[],
            )
            .await?
        {
            let scope: String = s.get(0);
            brain_data.push(self.brain_data_of(&c, &scope).await?);
        }
        Ok(Tree {
            generated_at: generated_at.to_string(),
            collections,
            brain_data,
        })
    }

    async fn brain_data_of(
        &self,
        c: &tokio_postgres::Transaction<'_>,
        scope: &str,
    ) -> Result<BrainData> {
        let mut b = BrainData {
            scope: scope.to_string(),
            ..BrainData::default()
        };
        for r in c.query(&format!("SELECT id, kind, display_name_idx, description, brain_user_id, legacy_ref, to_char(deleted_at AT TIME ZONE 'UTC', {TS}) FROM pim.person WHERE owner_scope = $1 ORDER BY id"), &[&scope]).await? {
            b.persons.push(Person { id: r.get(0), owner_scope: scope.to_string(), kind: en(&r.get::<_, String>(1))?, display_name_idx: r.get(2), description: r.get(3), brain_user_id: r.get(4), legacy_ref: r.get(5), deleted_at: r.get(6) });
        }
        for r in c
            .query(
                &format!("SELECT n.id, n.person_id, n.body, n.sensitivity, n.favorited, n.legacy_ref, to_char(n.created_at AT TIME ZONE 'UTC', {TS}), to_char(n.updated_at AT TIME ZONE 'UTC', {TS})
                   FROM pim.person_note n JOIN pim.person p ON p.id = n.person_id WHERE p.owner_scope = $1 ORDER BY n.id"),
                &[&scope],
            )
            .await?
        {
            b.notes.push(PersonNote { id: r.get(0), person_id: r.get(1), body: r.get(2), sensitivity: en(&r.get::<_, String>(3))?, favorited: r.get(4), legacy_ref: r.get(5), created_at: r.get(6), updated_at: r.get(7) });
        }
        for r in c
            .query("SELECT i.id, i.person_id, i.summary, i.description, i.happened_at::text, i.kind, i.legacy_ref FROM pim.interaction i JOIN pim.person p ON p.id = i.person_id WHERE p.owner_scope = $1 ORDER BY i.id", &[&scope])
            .await?
        {
            b.interactions.push(Interaction { id: r.get(0), person_id: r.get(1), summary: r.get(2), description: r.get(3), happened_at: r.get(4), kind: r.get(5), legacy_ref: r.get(6) });
        }
        for r in c
            .query("SELECT r.id, r.person_id, r.title, r.initial_date::text, r.frequency_type, r.frequency_number, r.next_expected_date::text, r.legacy_ref FROM pim.reminder r JOIN pim.person p ON p.id = r.person_id WHERE p.owner_scope = $1 ORDER BY r.id", &[&scope])
            .await?
        {
            b.reminders.push(Reminder { id: r.get(0), person_id: r.get(1), title: r.get(2), initial_date: r.get(3), frequency_type: en(&r.get::<_, String>(4))?, frequency_number: r.get::<_, i32>(5) as u32, next_expected_date: r.get(6), legacy_ref: r.get(7) });
        }
        for r in c.query("SELECT t.person_id, t.tag FROM pim.person_tag t JOIN pim.person p ON p.id = t.person_id WHERE p.owner_scope = $1 ORDER BY t.person_id, t.added_at, t.tag", &[&scope]).await? {
            b.tags.push(PersonTag { person_id: r.get(0), tag: r.get(1) });
        }
        for r in c.query("SELECT r.id, r.person_id, r.other_id, r.kind FROM pim.relationship r JOIN pim.person p ON p.id = r.person_id WHERE p.owner_scope = $1 ORDER BY r.id", &[&scope]).await? {
            b.relationships.push(Relationship { id: r.get(0), person_id: r.get(1), other_id: r.get(2), kind: r.get(3) });
        }
        for r in c.query("SELECT s.id, s.person_id, s.label, s.on_date::text, s.yearly FROM pim.special_date s JOIN pim.person p ON p.id = s.person_id WHERE p.owner_scope = $1 ORDER BY s.id", &[&scope]).await? {
            b.special_dates.push(SpecialDate { id: r.get(0), person_id: r.get(1), label: r.get(2), on_date: r.get(3), yearly: r.get(4) });
        }
        // phase 8 (migration 0036): only when it is applied; a database without it exports what it always did
        if c.query_one("SELECT to_regclass('pim.person_alias') IS NOT NULL", &[])
            .await?
            .get::<_, bool>(0)
        {
            for r in c.query("SELECT r.id, r.type_code, r.side, r.term_gender, r.source FROM pim.relationship r JOIN pim.person p ON p.id = r.person_id WHERE p.owner_scope = $1 AND (r.type_code IS NOT NULL OR r.side IS NOT NULL OR r.term_gender IS NOT NULL OR r.source <> 'manual') ORDER BY r.id", &[&scope]).await? {
                b.relation_meta.push(RelationMeta { relationship_id: r.get(0), type_code: r.get(1), side: r.get(2), term_gender: r.get(3), source: r.get(4) });
            }
            for r in c.query("SELECT i.id, i.source, i.occurred_at::text, i.external_ref, i.recording_consent FROM pim.interaction i JOIN pim.person p ON p.id = i.person_id WHERE p.owner_scope = $1 AND (i.source <> 'manual' OR i.occurred_at IS NOT NULL OR i.external_ref IS NOT NULL OR i.recording_consent <> 'none') ORDER BY i.id", &[&scope]).await? {
                b.interaction_meta.push(InteractionMeta { interaction_id: r.get(0), source: r.get(1), occurred_at: r.get(2), external_ref: r.get(3), recording_consent: r.get(4) });
            }
            for r in c.query("SELECT a.id, a.person_id, a.alias, a.alias_norm, a.kind, a.seen_by_person_id FROM pim.person_alias a JOIN pim.person p ON p.id = a.person_id WHERE p.owner_scope = $1 ORDER BY a.id", &[&scope]).await? {
                b.aliases.push(PersonAlias { id: r.get(0), person_id: r.get(1), alias: r.get(2), alias_norm: r.get(3), kind: r.get(4), seen_by_person_id: r.get(5) });
            }
            for r in c.query("SELECT m.id, m.person_id, m.interaction_id, m.text, m.direction, m.due::text, m.status, m.proposed_by FROM pim.commitment m JOIN pim.person p ON p.id = m.person_id WHERE p.owner_scope = $1 ORDER BY m.id", &[&scope]).await? {
                b.commitments.push(Commitment { id: r.get(0), person_id: r.get(1), interaction_id: r.get(2), text: r.get(3), direction: r.get(4), due: r.get(5), status: r.get(6), proposed_by: r.get(7) });
            }
            for r in c.query("SELECT l.id, l.person_id, l.provider, l.provider_account, l.provider_person_id, l.linked_by FROM pim.photo_link l JOIN pim.person p ON p.id = l.person_id WHERE p.owner_scope = $1 ORDER BY l.id", &[&scope]).await? {
                b.photo_links.push(PhotoLink { id: r.get(0), person_id: r.get(1), provider: r.get(2), provider_account: r.get(3), provider_person_id: r.get(4), linked_by: r.get(5) });
            }
        }
        Ok(b)
    }

    /// Restore a tree into an EMPTY schema, in one transaction: explicit ids (the sequences are moved above the maximum),
    /// the indexes derived again from the raw bytes, each collection's `sync_seq` kept (its change log starts empty: a
    /// client holding an older token does a full re-sync). Refuses a schema that already holds data.
    pub async fn restore_tree(&self, tree: &Tree) -> Result<RestoreStats> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let n: i64 = tx.query_one("SELECT (SELECT count(*) FROM pim.person) + (SELECT count(*) FROM pim.addressbook) + (SELECT count(*) FROM pim.calendar)", &[]).await?.get(0);
        if n > 0 {
            return Err(StoreError::NotEmpty);
        }
        let mut st = RestoreStats::default();
        // people first: cards point at them
        for b in &tree.brain_data {
            for p in &b.persons {
                tx.execute(
                    "INSERT INTO pim.person (id, owner_scope, kind, display_name_idx, description, brain_user_id, legacy_ref, deleted_at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8::text::timestamptz)",
                    &[&p.id, &p.owner_scope, &text_of(&p.kind), &p.display_name_idx, &p.description, &p.brain_user_id, &p.legacy_ref, &p.deleted_at],
                )
                .await?;
                st.people += 1;
            }
        }
        for col in &tree.collections {
            let (acl_table, acl_col) = match col.kind {
                CollKind::AddressBook => ("pim.addressbook_acl", "book_id"),
                CollKind::Calendar => ("pim.calendar_acl", "calendar_id"),
            };
            let seq = col.sync_seq as i64;
            let id: i64 = if col.kind == CollKind::AddressBook {
                tx.query_one("INSERT INTO pim.addressbook (owner_scope, slug, display_name, shared, sync_seq) VALUES ($1, $2, $3, $4, $5) RETURNING id", &[&col.owner_scope, &col.slug, &col.display_name, &col.shared, &seq]).await?.get(0)
            } else {
                tx.query_one(
                    "INSERT INTO pim.calendar (owner_scope, slug, display_name, components, color, shared, source, sync_seq) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING id",
                    &[&col.owner_scope, &col.slug, &col.display_name, &col.components, &col.color, &col.shared, &text_of(&col.source), &seq],
                )
                .await?
                .get(0)
            };
            for a in &col.acl {
                tx.execute(
                    &format!(
                        "INSERT INTO {acl_table} ({acl_col}, user_id, role) VALUES ($1, $2, $3)"
                    ),
                    &[&id, &a.user_id, &text_of(&a.role)],
                )
                .await?;
            }
            for it in &col.items {
                match col.kind {
                    CollKind::AddressBook => {
                        let card = vcard::parse(&it.raw)?;
                        let ix = card.index(&self.default_cc);
                        let (bday, md) = match ix.bday {
                            Some((Some(y), m, d)) => (
                                Some(format!("{y:04}-{m:02}-{d:02}")),
                                Some(format!("{m:02}-{d:02}")),
                            ),
                            Some((None, m, d)) => (None, Some(format!("{m:02}-{d:02}"))),
                            None => (None, None),
                        };
                        tx.execute(
                            "INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn, family_name, given_name, org, job_title, phones_e164, emails, bday, bday_md)
                             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::date, $16)",
                            &[&id, &it.person_id, &it.uid, &it.href, &it.raw, &etag(&it.raw), &card.version.as_str(), &ix.fn_, &ix.family, &ix.given, &ix.org, &ix.title, &ix.phones_e164, &ix.emails, &bday, &md],
                        )
                        .await?;
                    }
                    CollKind::Calendar => {
                        let ix = ical::parse(&it.raw)?.index()?;
                        tx.execute(
                            "INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component, classification, has_attendees, dtstart_utc, dtend_utc, last_occurrence_utc, unbounded, tzid, all_day, has_rrule)
                             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::text::timestamptz, $10::text::timestamptz, $11::text::timestamptz, $12, $13, $14, $15)",
                            &[&id, &it.uid, &it.href, &it.raw, &etag(&it.raw), &ix.kind.as_str(), &ix.classification, &(ix.attendees > 0 || ix.has_organizer),
                              &ix.dtstart_utc.map(|d| d.to_rfc3339()), &ix.dtend_utc.map(|d| d.to_rfc3339()), &ix.last_occurrence_utc.map(|d| d.to_rfc3339()),
                              &(ix.unbounded || ix.needs_expansion), &ix.tzid, &ix.all_day, &ix.has_rrule],
                        )
                        .await?;
                    }
                }
                st.items += 1;
            }
            st.collections += 1;
        }
        for b in &tree.brain_data {
            for n in &b.notes {
                tx.execute(
                    "INSERT INTO pim.person_note (id, person_id, body, sensitivity, favorited, legacy_ref, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7::text::timestamptz, $8::text::timestamptz)",
                    &[&n.id, &n.person_id, &n.body, &text_of(&n.sensitivity), &n.favorited, &n.legacy_ref, &n.created_at, &n.updated_at],
                )
                .await?;
            }
            for i in &b.interactions {
                tx.execute("INSERT INTO pim.interaction (id, person_id, summary, description, happened_at, kind, legacy_ref) VALUES ($1, $2, $3, $4, $5::text::date, $6, $7)", &[&i.id, &i.person_id, &i.summary, &i.description, &i.happened_at, &i.kind, &i.legacy_ref]).await?;
            }
            for r in &b.reminders {
                tx.execute(
                    "INSERT INTO pim.reminder (id, person_id, title, initial_date, frequency_type, frequency_number, next_expected_date, legacy_ref) VALUES ($1, $2, $3, $4::text::date, $5, $6, $7::text::date, $8)",
                    &[&r.id, &r.person_id, &r.title, &r.initial_date, &text_of(&r.frequency_type), &(r.frequency_number as i32), &r.next_expected_date, &r.legacy_ref],
                )
                .await?;
            }
            for t in &b.tags {
                tx.execute(
                    "INSERT INTO pim.person_tag (person_id, tag) VALUES ($1, $2)",
                    &[&t.person_id, &t.tag],
                )
                .await?;
            }
            for r in &b.relationships {
                tx.execute("INSERT INTO pim.relationship (id, person_id, other_id, kind) VALUES ($1, $2, $3, $4)", &[&r.id, &r.person_id, &r.other_id, &r.kind]).await?;
            }
            for s in &b.special_dates {
                tx.execute("INSERT INTO pim.special_date (id, person_id, label, on_date, yearly) VALUES ($1, $2, $3, $4::text::date, $5)", &[&s.id, &s.person_id, &s.label, &s.on_date, &s.yearly]).await?;
            }
            let has_p8 = tx
                .query_one("SELECT to_regclass('pim.person_alias') IS NOT NULL", &[])
                .await?
                .get::<_, bool>(0);
            let any_p8 = !(b.relation_meta.is_empty()
                && b.interaction_meta.is_empty()
                && b.aliases.is_empty()
                && b.commitments.is_empty()
                && b.photo_links.is_empty());
            if any_p8 && !has_p8 {
                // a mirror from a newer schema into an older one: refuse, never drop the family tree silently
                return Err(StoreError::Schema("the mirror carries phase 8 data (migration 0036) and this database does not have it".into()));
            }
            for m in &b.relation_meta {
                tx.execute("UPDATE pim.relationship SET type_code = $2, side = $3, term_gender = $4, source = $5 WHERE id = $1", &[&m.relationship_id, &m.type_code, &m.side, &m.term_gender, &m.source]).await?;
            }
            for m in &b.interaction_meta {
                tx.execute("UPDATE pim.interaction SET source = $2, occurred_at = $3::text::timestamptz, external_ref = $4, recording_consent = $5 WHERE id = $1", &[&m.interaction_id, &m.source, &m.occurred_at, &m.external_ref, &m.recording_consent]).await?;
            }
            for a in &b.aliases {
                tx.execute("INSERT INTO pim.person_alias (id, person_id, alias, alias_norm, kind, seen_by_person_id) VALUES ($1, $2, $3, $4, $5, $6)", &[&a.id, &a.person_id, &a.alias, &a.alias_norm, &a.kind, &a.seen_by_person_id]).await?;
            }
            for m in &b.commitments {
                tx.execute("INSERT INTO pim.commitment (id, person_id, interaction_id, text, direction, due, status, proposed_by) VALUES ($1, $2, $3, $4, $5, $6::text::date, $7, $8)", &[&m.id, &m.person_id, &m.interaction_id, &m.text, &m.direction, &m.due, &m.status, &m.proposed_by]).await?;
            }
            for l in &b.photo_links {
                tx.execute("INSERT INTO pim.photo_link (id, person_id, provider, provider_account, provider_person_id, linked_by) VALUES ($1, $2, $3, $4, $5, $6)", &[&l.id, &l.person_id, &l.provider, &l.provider_account, &l.provider_person_id, &l.linked_by]).await?;
            }
        }
        // identities: above the maximum, so the next row never reuses a restored id
        for t in [
            "person",
            "person_note",
            "interaction",
            "reminder",
            "relationship",
            "special_date",
        ] {
            tx.execute(&format!("SELECT setval(pg_get_serial_sequence('pim.{t}', 'id'), greatest(coalesce((SELECT max(id) FROM pim.{t}), 0), 1), (SELECT count(*) > 0 FROM pim.{t}))"), &[]).await?;
        }
        if tx
            .query_one("SELECT to_regclass('pim.person_alias') IS NOT NULL", &[])
            .await?
            .get::<_, bool>(0)
        {
            for t in ["person_alias", "commitment", "photo_link"] {
                tx.execute(&format!("SELECT setval(pg_get_serial_sequence('pim.{t}', 'id'), greatest(coalesce((SELECT max(id) FROM pim.{t}), 0), 1), (SELECT count(*) > 0 FROM pim.{t}))"), &[]).await?;
            }
        }
        // the links of events to people are derived from the events' bytes: made again here, after the cards and the events are in
        crate::links::reindex_all(&tx).await?;
        tx.commit().await?;
        Ok(st)
    }
}

#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct RestoreStats {
    pub people: usize,
    pub collections: usize,
    pub items: usize,
}
