// SPDX-License-Identifier: MPL-2.0
//! The write path of the migration tooling (docs/operate/pim-migration.md): the SQL that applies a resolved plan, keeps the
//! provenance journal, and undoes a run. Needs migration `0034_pim_import` (and 0033).
//!
//! * **This is the only place the importer writes.** It goes through the same tables, `sync_seq` and change log as a device's
//!   PUT (`changed_by = 'import'`), so a phone that syncs afterwards sees coherent tokens.
//! * **No network, no mail.** The plan arrives as data; nothing here can reach anybody. Attendees are bytes inside `raw`.
//! * **One transaction per run.** Either the whole plan lands or nothing does. Every precondition (`Expect`) is checked
//!   inside the transaction, so a plan made from a stale snapshot fails instead of overwriting.
//! * **Never overwrite an edit made in pim.** The planner skips a record whose current hash is not the one the importer left
//!   (`changed_in_target`); the checks here are the backstop.
//! * Nothing here logs a value. Errors carry a code, never a name, uid or text.

use crate::{Result, Store, StoreError, TS};
use eri_pim_core::{etag, ical, vcard};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};

/// The two areas the cut-over switch covers.
pub const AREAS: [&str; 2] = ["contacts", "calendar"];

/// A target collection: an address book or a calendar of one scope.
#[derive(Debug, Clone, PartialEq, Eq, PartialOrd, Ord, Hash, Serialize, Deserialize)]
pub struct CollRef {
    pub book: bool,
    pub scope: String,
    pub slug: String,
}

impl CollRef {
    pub fn area(&self) -> &'static str {
        if self.book { "contacts" } else { "calendar" }
    }
    fn kind(&self) -> &'static str {
        if self.book { "addressbook" } else { "calendar" }
    }
}

/// What a write expects to find: nothing, or this etag (items) / hash (rows).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum Expect {
    Absent,
    Is(String),
}

/// A row of the Brain's own data about a person.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum RowData {
    Note {
        body: String,
        sensitivity: String,
        favorited: bool,
        created_at: String,
        updated_at: String,
    },
    Interaction {
        summary: String,
        description: String,
        happened_at: String,
        kind: String,
    },
    Reminder {
        title: String,
        initial_date: String,
        frequency_type: String,
        frequency_number: i32,
        next_expected_date: Option<String>,
    },
    Tag {
        tag: String,
    },
    SpecialDate {
        label: String,
        on_date: String,
        yearly: bool,
    },
}

impl RowData {
    pub fn kind(&self) -> &'static str {
        match self {
            RowData::Note { .. } => "note",
            RowData::Interaction { .. } => "interaction",
            RowData::Reminder { .. } => "reminder",
            RowData::Tag { .. } => "tag",
            RowData::SpecialDate { .. } => "special_date",
        }
    }
    /// The hash a stored row is compared by: the same function whether the row comes from a plan or from the database.
    pub fn hash(&self) -> String {
        hash_bytes(&serde_json::to_vec(self).unwrap_or_default())
    }
}

pub fn hash_bytes(b: &[u8]) -> String {
    let d = Sha256::digest(b);
    d.iter().map(|x| format!("{x:02x}")).collect()
}

/// The hash a person is compared by (only what the importer sets: the blurb).
pub fn person_hash(description: &str) -> String {
    hash_bytes(description.as_bytes())
}

/// One resolved step of a plan. The planner orders them: collections, people, items, rows, removals.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub enum Op {
    EnsureCollection {
        c: CollRef,
        name: String,
        components: Vec<String>,
    },
    UpsertPerson {
        key: String,
        /// the id the external CRM used: inserted as is (the sequences are moved above the maximum afterwards)
        id: Option<i64>,
        scope: String,
        description: String,
        display_idx: String,
        expect: Expect,
    },
    PutItem {
        c: CollRef,
        key: String,
        uid: String,
        href: String,
        raw: Vec<u8>,
        /// hash of the source bytes after the deterministic transform
        source_hash: String,
        /// the person this card belongs to (a `UpsertPerson` key); a card without one makes its own
        person: Option<String>,
        expect: Expect,
    },
    RemoveItem {
        c: CollRef,
        key: String,
        href: String,
        expect_etag: String,
    },
    /// Journal a record that is already in the target and equal to what the importer would write (after a `rebuild` the
    /// journal is gone but the data is there): nothing is written to the data, so no sync token moves.
    Adopt {
        kind: String,
        key: String,
        coll: Option<CollRef>,
        /// the href of an item, the id of a row, `<person id>:<tag>` of a tag
        target_ref: String,
        source_hash: String,
        target_hash: String,
    },
    PutRow {
        key: String,
        person: String,
        id: Option<i64>,
        data: RowData,
        source_hash: String,
        expect: Expect,
    },
}

/// Something a person must look at. `key` is the source's own identity; it is written to the database, never to a report.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Review {
    pub code: String,
    pub kind: String,
    pub key: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ProvRec {
    pub source_hash: String,
    pub target_hash: String,
    pub target_ref: String,
    pub coll: Option<CollRef>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ItemState {
    pub href: String,
    pub etag: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Taken {
    pub person: BTreeSet<i64>,
    pub note: BTreeSet<i64>,
    pub interaction: BTreeSet<i64>,
    pub reminder: BTreeSet<i64>,
}

/// What the planner needs to know about the target. Read in one read-only transaction.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Snapshot {
    /// the journal of this source: `(kind, key)` -> what was imported
    pub prov: BTreeMap<(String, String), ProvRec>,
    /// the hash of what the target holds NOW for each journal row; absent = it is gone
    pub current: BTreeMap<(String, String), String>,
    /// rows the target already has under this source's `legacy_ref` but that the journal does not know (a restored mirror):
    /// `(kind, key)` -> (id, hash)
    pub legacy: BTreeMap<(String, String), (i64, String)>,
    /// items in the collections the plan targets, by uid
    pub items: BTreeMap<(CollRef, String), ItemState>,
    /// the collections that exist, with their component sets
    pub collections: BTreeMap<CollRef, Vec<String>>,
    pub taken: Taken,
    /// area -> writer (`external` | `pim`); no row = `external`
    pub writer: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Shadow,
    Final,
}

impl Mode {
    pub fn as_str(self) -> &'static str {
        match self {
            Mode::Shadow => "shadow",
            Mode::Final => "final",
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ApplyStats {
    pub run_id: i64,
    pub created: BTreeMap<String, usize>,
    pub updated: BTreeMap<String, usize>,
    pub removed: BTreeMap<String, usize>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct UndoStats {
    pub undone: usize,
    /// changed after the import: left alone
    pub refused_changed: usize,
    /// a person that now has data of its own: kept
    pub kept: usize,
}

fn bump(m: &mut BTreeMap<String, usize>, k: &str) {
    *m.entry(k.to_string()).or_default() += 1;
}

fn coll_of(
    row_kind: Option<String>,
    scope: Option<String>,
    slug: Option<String>,
) -> Option<CollRef> {
    match (row_kind, scope, slug) {
        (Some(k), Some(scope), Some(slug)) => Some(CollRef {
            book: k == "addressbook",
            scope,
            slug,
        }),
        _ => None,
    }
}

fn bday_of(b: Option<(Option<i32>, u8, u8)>) -> (Option<String>, Option<String>) {
    match b {
        Some((Some(y), m, d)) => (
            Some(format!("{y:04}-{m:02}-{d:02}")),
            Some(format!("{m:02}-{d:02}")),
        ),
        Some((None, m, d)) => (None, Some(format!("{m:02}-{d:02}"))),
        None => (None, None),
    }
}

impl Store {
    /// Migration 0034 must be recorded.
    pub async fn check_import_schema(&self) -> Result<()> {
        self.check_schema().await?;
        let c = self.conn().await?;
        let n: i64 = c
            .query_one(
                "SELECT count(*) FROM schema_migrations WHERE version = '0034_pim_import'",
                &[],
            )
            .await?
            .get(0);
        if n == 0 {
            return Err(StoreError::Schema(
                "migration 0034_pim_import is not applied".into(),
            ));
        }
        Ok(())
    }

    /// Read the target as the planner needs it: one `READ ONLY` transaction, so a dry run cannot write anything.
    pub async fn import_snapshot(&self, source: &str, targets: &[CollRef]) -> Result<Snapshot> {
        let mut c = self.conn().await?;
        let tx = c
            .build_transaction()
            .read_only(true)
            .isolation_level(tokio_postgres::IsolationLevel::RepeatableRead)
            .start()
            .await?;
        let mut s = Snapshot::default();
        for r in tx
            .query(
                "SELECT kind, record_key, coll_kind, coll_scope, coll_slug, target_ref, source_hash, target_hash FROM pim.import_record WHERE source_id = $1",
                &[&source],
            )
            .await?
        {
            let (kind, key): (String, String) = (r.get(0), r.get(1));
            s.prov.insert(
                (kind, key),
                ProvRec {
                    coll: coll_of(r.get(2), r.get(3), r.get(4)),
                    target_ref: r.get(5),
                    source_hash: r.get(6),
                    target_hash: r.get(7),
                },
            );
        }
        let recs: Vec<_> = s.prov.iter().map(|(k, v)| (k.clone(), v.clone())).collect();
        for ((kind, key), rec) in recs {
            if let Some(h) = current_hash(&tx, &kind, &rec).await? {
                s.current.insert((kind, key), h);
            }
        }
        for t in targets {
            let comps = if t.book {
                tx.query_opt(
                    "SELECT '{}'::text[] FROM pim.addressbook WHERE owner_scope = $1 AND slug = $2",
                    &[&t.scope, &t.slug],
                )
                .await?
            } else {
                tx.query_opt(
                    "SELECT components FROM pim.calendar WHERE owner_scope = $1 AND slug = $2",
                    &[&t.scope, &t.slug],
                )
                .await?
            };
            let Some(row) = comps else { continue };
            s.collections.insert(t.clone(), row.get(0));
            let q = if t.book {
                "SELECT i.uid, i.href, i.etag FROM pim.card i JOIN pim.addressbook b ON b.id = i.book_id WHERE b.owner_scope = $1 AND b.slug = $2"
            } else {
                "SELECT i.uid, i.href, i.etag FROM pim.cal_object i JOIN pim.calendar b ON b.id = i.calendar_id WHERE b.owner_scope = $1 AND b.slug = $2"
            };
            for r in tx.query(q, &[&t.scope, &t.slug]).await? {
                s.items.insert(
                    (t.clone(), r.get(0)),
                    ItemState {
                        href: r.get(1),
                        etag: r.get(2),
                    },
                );
            }
        }
        let like = format!(
            "{}:%",
            source
                .replace('\\', "\\\\")
                .replace('%', "\\%")
                .replace('_', "\\_")
        );
        let prefix = format!("{source}:");
        for (kind, table) in [
            ("person", "person"),
            ("note", "person_note"),
            ("interaction", "interaction"),
            ("reminder", "reminder"),
        ] {
            for r in tx
                .query(
                    &format!("SELECT id, legacy_ref FROM pim.{table} WHERE legacy_ref LIKE $1"),
                    &[&like],
                )
                .await?
            {
                let (id, lr): (i64, String) = (r.get(0), r.get(1));
                let key = lr.strip_prefix(&prefix).unwrap_or(&lr).to_string();
                if s.prov.contains_key(&(kind.to_string(), key.clone())) {
                    continue;
                }
                let probe = ProvRec {
                    source_hash: String::new(),
                    target_hash: String::new(),
                    target_ref: id.to_string(),
                    coll: None,
                };
                if let Some(h) = current_hash(&tx, kind, &probe).await? {
                    s.legacy.insert((kind.to_string(), key), (id, h));
                }
            }
        }
        for (table, set) in [
            ("person", &mut s.taken.person),
            ("person_note", &mut s.taken.note),
            ("interaction", &mut s.taken.interaction),
            ("reminder", &mut s.taken.reminder),
        ] {
            for r in tx
                .query(&format!("SELECT id FROM pim.{table}"), &[])
                .await?
            {
                set.insert(r.get(0));
            }
        }
        for r in tx
            .query("SELECT area, writer FROM pim.import_area", &[])
            .await?
        {
            s.writer.insert(r.get(0), r.get(1));
        }
        tx.commit().await?;
        Ok(s)
    }

    /// Set who writes an area: `pim` is the cut-over (the importer then refuses the area), `external` reopens it.
    /// Cutting a calendar area over also turns the imported calendars into ordinary writable ones (in the shadow phase an
    /// imported feed is read-only for everyone).
    pub async fn import_set_writer(&self, area: &str, writer: &str, source: &str) -> Result<()> {
        if !AREAS.contains(&area) || !["external", "pim"].contains(&writer) {
            return Err(StoreError::NotFound);
        }
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        tx.execute(
            "INSERT INTO pim.import_area (area, writer) VALUES ($1, $2) ON CONFLICT (area) DO UPDATE SET writer = EXCLUDED.writer, changed_at = now()",
            &[&area, &writer],
        )
        .await?;
        if area == "calendar" {
            let to = if writer == "pim" { "native" } else { "import" };
            let from = if writer == "pim" { "import" } else { "native" };
            tx.execute(
                "UPDATE pim.calendar k SET source = $1 WHERE k.source = $2 AND EXISTS (SELECT 1 FROM pim.import_record r WHERE r.source_id = $3 AND r.coll_kind = 'calendar' AND r.coll_scope = k.owner_scope AND r.coll_slug = k.slug)",
                &[&to, &from, &source],
            )
            .await?;
        }
        tx.commit().await?;
        Ok(())
    }

    /// Apply a resolved plan in ONE transaction, with the journal and the undo log. The caller holds the writer lock.
    pub async fn import_apply(
        &self,
        source: &str,
        mode: Mode,
        plan_hash: &str,
        counts: &str,
        ops: &[Op],
        reviews: &[Review],
    ) -> Result<ApplyStats> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        for op in ops {
            let area = match op {
                Op::EnsureCollection { c, .. }
                | Op::PutItem { c, .. }
                | Op::RemoveItem { c, .. } => c.area(),
                Op::Adopt { coll: Some(c), .. } => c.area(),
                _ => "contacts",
            };
            let w: Option<String> = tx
                .query_opt(
                    "SELECT writer FROM pim.import_area WHERE area = $1",
                    &[&area],
                )
                .await?
                .map(|r| r.get(0));
            if w.as_deref() == Some("pim") {
                return Err(StoreError::CutOver);
            }
        }
        // explicit ids of the plan: a row that draws a fresh id must never take one the plan is about to insert
        let mut floors: BTreeMap<&str, i64> = BTreeMap::new();
        for op in ops {
            match op {
                Op::UpsertPerson { id: Some(i), .. } => {
                    let e = floors.entry("person").or_default();
                    *e = (*e).max(*i);
                }
                Op::PutRow {
                    id: Some(i), data, ..
                } => {
                    let e = floors.entry(table_of(data.kind())).or_default();
                    *e = (*e).max(*i);
                }
                _ => {}
            }
        }
        let floor = |t: &str| floors.get(t).copied().unwrap_or(0);
        let run: i64 = tx
            .query_one(
                "INSERT INTO pim.import_run (source_id, mode, plan_hash, counts) VALUES ($1, $2, $3, $4::text::jsonb) RETURNING id",
                &[&source, &mode.as_str(), &plan_hash, &counts],
            )
            .await?
            .get(0);
        let mut st = ApplyStats {
            run_id: run,
            ..Default::default()
        };
        let mut seq = 0i32;
        let mut synced: BTreeSet<&str> = BTreeSet::new();
        for op in ops {
            match op {
                Op::EnsureCollection {
                    c,
                    name,
                    components,
                } => {
                    ensure_collection(&tx, c, name, components).await?;
                }
                Op::UpsertPerson {
                    key,
                    id,
                    scope,
                    description,
                    display_idx,
                    expect,
                } => {
                    let prev = prov_row(&tx, source, "person", key).await?;
                    let new_hash = person_hash(description);
                    match (&prev, expect) {
                        (None, Expect::Absent) => {
                            if id.is_none() && synced.insert("person") {
                                setval(&tx, "person", floor("person")).await?;
                            }
                            let legacy = format!("{source}:{key}");
                            let new_id: i64 = match id {
                                Some(i) => {
                                    tx.query_one("INSERT INTO pim.person (id, owner_scope, kind, display_name_idx, description, legacy_ref) VALUES ($1, $2, 'external', $3, $4, $5) RETURNING id",
                                        &[i, scope, display_idx, description, &legacy]).await?.get(0)
                                }
                                None => tx.query_one("INSERT INTO pim.person (owner_scope, kind, display_name_idx, description, legacy_ref) VALUES ($1, 'external', $2, $3, $4) RETURNING id",
                                        &[scope, display_idx, description, &legacy]).await?.get(0),
                            };
                            seq += 1;
                            journal(
                                &tx,
                                source,
                                run,
                                seq,
                                "person",
                                key,
                                "created",
                                None,
                                &new_id.to_string(),
                                &new_hash,
                                &new_hash,
                                None,
                                None,
                                None,
                            )
                            .await?;
                            bump(&mut st.created, "person");
                        }
                        (Some(p), Expect::Is(h)) => {
                            let pid: i64 =
                                p.target_ref.parse().map_err(|_| StoreError::NotFound)?;
                            let cur: Option<String> = tx
                                .query_opt(
                                    "SELECT description FROM pim.person WHERE id = $1",
                                    &[&pid],
                                )
                                .await?
                                .map(|r| r.get::<_, String>(0));
                            if cur.as_deref().map(person_hash).as_deref() != Some(h.as_str()) {
                                return Err(StoreError::Conflict);
                            }
                            if *h == new_hash {
                                continue;
                            }
                            tx.execute("UPDATE pim.person SET description = $2, updated_at = now() WHERE id = $1", &[&pid, description]).await?;
                            seq += 1;
                            journal(
                                &tx,
                                source,
                                run,
                                seq,
                                "person",
                                key,
                                "updated",
                                None,
                                &pid.to_string(),
                                &new_hash,
                                &new_hash,
                                None,
                                Some(serde_json::json!({"description": cur})),
                                Some(&p.clone()),
                            )
                            .await?;
                            bump(&mut st.updated, "person");
                        }
                        _ => return Err(StoreError::Conflict),
                    }
                }
                Op::PutItem {
                    c,
                    key,
                    uid,
                    href,
                    raw,
                    source_hash,
                    person,
                    expect,
                } => {
                    let kind = if c.book { "card" } else { "object" };
                    let prev = prov_row(&tx, source, kind, key).await?;
                    let new_etag = etag(raw);
                    let (coll_id, cur) = item_state(&tx, c, href).await?;
                    match (expect, &cur) {
                        (Expect::Absent, None) => {}
                        (Expect::Is(e), Some((_, ce))) if e == ce => {}
                        _ => return Err(StoreError::Conflict),
                    }
                    let before = cur.as_ref().map(|(r, _)| r.clone());
                    let pid = match person {
                        Some(pk) => prov_row(&tx, source, "person", pk)
                            .await?
                            .and_then(|p| p.target_ref.parse::<i64>().ok()),
                        None => None,
                    };
                    write_item(
                        &tx,
                        c,
                        coll_id,
                        uid,
                        href,
                        raw,
                        pid,
                        floor("person"),
                        &mut synced,
                    )
                    .await?;
                    seq += 1;
                    let action = if cur.is_some() { "updated" } else { "created" };
                    journal(
                        &tx,
                        source,
                        run,
                        seq,
                        kind,
                        key,
                        action,
                        Some(c),
                        href,
                        source_hash,
                        &new_etag,
                        before.as_deref(),
                        None,
                        prev.as_ref(),
                    )
                    .await?;
                    bump(
                        if cur.is_some() {
                            &mut st.updated
                        } else {
                            &mut st.created
                        },
                        kind,
                    );
                }
                Op::Adopt {
                    kind,
                    key,
                    coll,
                    target_ref,
                    source_hash,
                    target_hash,
                } => {
                    let probe = ProvRec {
                        source_hash: String::new(),
                        target_hash: String::new(),
                        target_ref: target_ref.clone(),
                        coll: coll.clone(),
                    };
                    if current_hash(&tx, kind, &probe).await?.as_deref()
                        != Some(target_hash.as_str())
                    {
                        return Err(StoreError::Conflict);
                    }
                    seq += 1;
                    journal(
                        &tx,
                        source,
                        run,
                        seq,
                        kind,
                        key,
                        "adopted",
                        coll.as_ref(),
                        target_ref,
                        source_hash,
                        target_hash,
                        None,
                        None,
                        None,
                    )
                    .await?;
                    bump(&mut st.created, "adopted");
                }
                Op::RemoveItem {
                    c,
                    key,
                    href,
                    expect_etag,
                } => {
                    let kind = if c.book { "card" } else { "object" };
                    let prev = prov_row(&tx, source, kind, key).await?;
                    let (coll_id, cur) = item_state(&tx, c, href).await?;
                    let Some((raw, ce)) = cur else {
                        return Err(StoreError::Conflict);
                    };
                    if &ce != expect_etag {
                        return Err(StoreError::Conflict);
                    }
                    remove_item(&tx, c, coll_id, href).await?;
                    seq += 1;
                    journal(
                        &tx,
                        source,
                        run,
                        seq,
                        kind,
                        key,
                        "removed",
                        Some(c),
                        href,
                        "",
                        &ce,
                        Some(&raw),
                        None,
                        prev.as_ref(),
                    )
                    .await?;
                    tx.execute("DELETE FROM pim.import_record WHERE source_id = $1 AND kind = $2 AND record_key = $3", &[&source, &kind, key]).await?;
                    bump(&mut st.removed, kind);
                }
                Op::PutRow {
                    key,
                    person,
                    id,
                    data,
                    source_hash,
                    expect,
                } => {
                    let kind = data.kind();
                    let prev = prov_row(&tx, source, kind, key).await?;
                    let Some(pid) = prov_row(&tx, source, "person", person)
                        .await?
                        .and_then(|p| p.target_ref.parse::<i64>().ok())
                    else {
                        return Err(StoreError::NotFound);
                    };
                    let new_hash = data.hash();
                    match (&prev, expect) {
                        (None, Expect::Absent) => {
                            if id.is_none() && synced.insert(kind) {
                                setval(&tx, table_of(kind), floor(table_of(kind))).await?;
                            }
                            let rid =
                                insert_row(&tx, pid, *id, data, &format!("{source}:{key}")).await?;
                            let tref = match data {
                                RowData::Tag { tag } => format!("{pid}:{tag}"),
                                _ => rid.to_string(),
                            };
                            seq += 1;
                            journal(
                                &tx,
                                source,
                                run,
                                seq,
                                kind,
                                key,
                                "created",
                                None,
                                &tref,
                                source_hash,
                                &new_hash,
                                None,
                                None,
                                None,
                            )
                            .await?;
                            bump(&mut st.created, kind);
                        }
                        (Some(p), Expect::Is(h)) => {
                            let rid: i64 = p.target_ref.parse().unwrap_or(0);
                            let before = load_row(&tx, kind, rid, pid).await?;
                            if before.as_ref().map(RowData::hash).as_ref() != Some(h) {
                                return Err(StoreError::Conflict);
                            }
                            if *h == new_hash {
                                continue;
                            }
                            update_row(&tx, rid, data).await?;
                            seq += 1;
                            journal(
                                &tx,
                                source,
                                run,
                                seq,
                                kind,
                                key,
                                "updated",
                                None,
                                &rid.to_string(),
                                source_hash,
                                &new_hash,
                                None,
                                serde_json::to_value(&before).ok(),
                                Some(&p.clone()),
                            )
                            .await?;
                            bump(&mut st.updated, kind);
                        }
                        _ => return Err(StoreError::Conflict),
                    }
                }
            }
        }
        for t in ["person", "person_note", "interaction", "reminder"] {
            setval(&tx, t, floor(t)).await?;
        }
        for r in reviews {
            tx.execute(
                "INSERT INTO pim.import_review (run_id, source_id, code, kind, record_key) VALUES ($1, $2, $3, $4, $5)",
                &[&run, &source, &r.code, &r.kind, &r.key],
            )
            .await?;
        }
        tx.execute(
            "UPDATE pim.import_run SET finished_at = now() WHERE id = $1",
            &[&run],
        )
        .await?;
        tx.commit().await?;
        Ok(st)
    }

    /// Undo a run (the LAST applied run of its source only: undoing an older one would put back bytes a newer run replaced).
    /// A record that moved after the import is left alone and counted.
    pub async fn import_rollback(&self, source: &str, run: i64) -> Result<UndoStats> {
        let mut c = self.conn().await?;
        let tx = c.transaction().await?;
        let last: Option<i64> = tx
            .query_one(
                "SELECT max(id) FROM pim.import_run WHERE source_id = $1 AND status = 'applied'",
                &[&source],
            )
            .await?
            .get(0);
        let st: Option<String> = tx
            .query_opt(
                "SELECT status FROM pim.import_run WHERE id = $1 AND source_id = $2",
                &[&run, &source],
            )
            .await?
            .map(|r| r.get(0));
        if st.as_deref() != Some("applied") || last != Some(run) {
            return Err(StoreError::Conflict);
        }
        let rows = tx
            .query(
                "SELECT kind, record_key, action, coll_kind, coll_scope, coll_slug, target_ref, after_hash, before_raw, before_json::text, before_record::text FROM pim.import_undo WHERE run_id = $1 ORDER BY seq DESC",
                &[&run],
            )
            .await?;
        let mut u = UndoStats::default();
        let mut synced: BTreeSet<&str> = BTreeSet::new();
        for r in rows {
            let (kind, key, action): (String, String, String) = (r.get(0), r.get(1), r.get(2));
            let coll = coll_of(r.get(3), r.get(4), r.get(5));
            let target_ref: String = r.get(6);
            let after: String = r.get(7);
            let before_raw: Option<Vec<u8>> = r.get(8);
            let before_json: Option<serde_json::Value> = r
                .get::<_, Option<String>>(9)
                .and_then(|t| serde_json::from_str(&t).ok());
            let before_record: Option<serde_json::Value> = r
                .get::<_, Option<String>>(10)
                .and_then(|t| serde_json::from_str(&t).ok());
            let is_item = matches!(kind.as_str(), "card" | "object");
            // what the target holds now
            let cur_prov = ProvRec {
                source_hash: String::new(),
                target_hash: after.clone(),
                target_ref: target_ref.clone(),
                coll: coll.clone(),
            };
            let now = current_hash(&tx, &kind, &cur_prov).await?;
            match action.as_str() {
                "removed" => {
                    // put the card or object back, if nothing took its place
                    if now.is_some() {
                        u.refused_changed += 1;
                        continue;
                    }
                    let (Some(cc), Some(raw)) = (&coll, &before_raw) else {
                        continue;
                    };
                    let (coll_id, _) = item_state(&tx, cc, &target_ref).await?;
                    let uid = uid_of(cc, raw)?;
                    write_item(
                        &tx,
                        cc,
                        coll_id,
                        &uid,
                        &target_ref,
                        raw,
                        None,
                        0,
                        &mut synced,
                    )
                    .await?;
                    restore_record(&tx, source, &kind, &key, before_record.as_ref()).await?;
                    u.undone += 1;
                }
                "adopted" => {
                    // nothing was written to the data: only the journal row goes
                    drop_record(&tx, source, &kind, &key).await?;
                    u.undone += 1;
                }
                "created" => {
                    if now.as_deref() != Some(after.as_str()) {
                        if now.is_some() {
                            u.refused_changed += 1;
                        }
                        // already gone: only the journal row has to go
                        if now.is_none() {
                            drop_record(&tx, source, &kind, &key).await?;
                        }
                        continue;
                    }
                    if is_item {
                        let cc = coll.as_ref().ok_or(StoreError::NotFound)?;
                        let (coll_id, _) = item_state(&tx, cc, &target_ref).await?;
                        remove_item(&tx, cc, coll_id, &target_ref).await?;
                    } else {
                        let id: i64 = target_ref.parse().unwrap_or(0);
                        if kind == "person" {
                            let n: i64 = tx
                                .query_one(
                                    "SELECT (SELECT count(*) FROM pim.card WHERE person_id = $1) + (SELECT count(*) FROM pim.person_note WHERE person_id = $1) + (SELECT count(*) FROM pim.interaction WHERE person_id = $1) + (SELECT count(*) FROM pim.reminder WHERE person_id = $1)",
                                    &[&id],
                                )
                                .await?
                                .get(0);
                            if n > 0 {
                                u.kept += 1;
                                continue;
                            }
                            tx.execute("DELETE FROM pim.person WHERE id = $1", &[&id])
                                .await?;
                        } else if kind == "tag" {
                            let (pid, tag) = target_ref.split_once(':').unwrap_or(("0", ""));
                            let pid: i64 = pid.parse().unwrap_or(0);
                            tx.execute(
                                "DELETE FROM pim.person_tag WHERE person_id = $1 AND tag = $2",
                                &[&pid, &tag],
                            )
                            .await?;
                        } else {
                            tx.execute(
                                &format!("DELETE FROM pim.{} WHERE id = $1", table_of(&kind)),
                                &[&id],
                            )
                            .await?;
                        }
                    }
                    drop_record(&tx, source, &kind, &key).await?;
                    u.undone += 1;
                }
                _ => {
                    // updated: put the previous version back
                    if now.as_deref() != Some(after.as_str()) {
                        u.refused_changed += 1;
                        continue;
                    }
                    if is_item {
                        let (cc, raw) = (
                            coll.as_ref().ok_or(StoreError::NotFound)?,
                            before_raw.ok_or(StoreError::NotFound)?,
                        );
                        let (coll_id, _) = item_state(&tx, cc, &target_ref).await?;
                        let uid = uid_of(cc, &raw)?;
                        write_item(
                            &tx,
                            cc,
                            coll_id,
                            &uid,
                            &target_ref,
                            &raw,
                            None,
                            0,
                            &mut synced,
                        )
                        .await?;
                    } else if kind == "person" {
                        let d = before_json
                            .as_ref()
                            .and_then(|j| j.get("description"))
                            .and_then(|d| d.as_str())
                            .unwrap_or("")
                            .to_string();
                        let id: i64 = target_ref.parse().unwrap_or(0);
                        tx.execute("UPDATE pim.person SET description = $2, updated_at = now() WHERE id = $1", &[&id, &d]).await?;
                    } else if let Some(Ok(prev)) =
                        before_json.map(serde_json::from_value::<RowData>)
                    {
                        let id: i64 = target_ref.parse().unwrap_or(0);
                        update_row(&tx, id, &prev).await?;
                    }
                    restore_record(&tx, source, &kind, &key, before_record.as_ref()).await?;
                    u.undone += 1;
                }
            }
        }
        tx.execute("DELETE FROM pim.import_review WHERE run_id = $1", &[&run])
            .await?;
        let status = if u.refused_changed + u.kept > 0 {
            "rolled_back_partial"
        } else {
            "rolled_back"
        };
        tx.execute(
            "UPDATE pim.import_run SET status = $2 WHERE id = $1",
            &[&run, &status],
        )
        .await?;
        tx.commit().await?;
        Ok(u)
    }

    /// Counts of the journal per kind, for the verification report (never a key).
    pub async fn import_journal_counts(&self, source: &str) -> Result<BTreeMap<String, usize>> {
        let c = self.conn().await?;
        let mut out = BTreeMap::new();
        for r in c
            .query(
                "SELECT kind, count(*) FROM pim.import_record WHERE source_id = $1 GROUP BY kind",
                &[&source],
            )
            .await?
        {
            out.insert(r.get::<_, String>(0), r.get::<_, i64>(1) as usize);
        }
        Ok(out)
    }

    /// For verification: the journal of a source, each record with the hash the target holds now.
    pub async fn import_verify_rows(
        &self,
        source: &str,
    ) -> Result<Vec<(String, String, ProvRec, Option<String>)>> {
        let mut c = self.conn().await?;
        let tx = c.build_transaction().read_only(true).start().await?;
        let mut out = vec![];
        for r in tx
            .query(
                "SELECT kind, record_key, coll_kind, coll_scope, coll_slug, target_ref, source_hash, target_hash FROM pim.import_record WHERE source_id = $1 ORDER BY kind, record_key",
                &[&source],
            )
            .await?
        {
            let rec = ProvRec {
                coll: coll_of(r.get(2), r.get(3), r.get(4)),
                target_ref: r.get(5),
                source_hash: r.get(6),
                target_hash: r.get(7),
            };
            let kind: String = r.get(0);
            let cur = current_hash(&tx, &kind, &rec).await?;
            out.push((kind, r.get(1), rec, cur));
        }
        tx.commit().await?;
        Ok(out)
    }
}

fn table_of(kind: &str) -> &'static str {
    match kind {
        "person" => "person",
        "note" => "person_note",
        "interaction" => "interaction",
        "reminder" => "reminder",
        "tag" => "person_tag",
        _ => "special_date",
    }
}

fn uid_of(c: &CollRef, raw: &[u8]) -> Result<String> {
    if c.book {
        let card = vcard::parse(raw)?;
        Ok(card.index("").uid.unwrap_or_default())
    } else {
        Ok(ical::parse(raw)?.index()?.uid)
    }
}

async fn setval(tx: &tokio_postgres::Transaction<'_>, table: &str, floor: i64) -> Result<()> {
    let table = match table {
        "person" | "person_note" | "interaction" | "reminder" => table,
        _ => return Ok(()),
    };
    tx.execute(&format!("SELECT setval(pg_get_serial_sequence('pim.{table}', 'id'), greatest(coalesce((SELECT max(id) FROM pim.{table}), 0), {floor}, 1), (SELECT count(*) > 0 FROM pim.{table}) OR {floor} > 0)"), &[]).await?;
    Ok(())
}

async fn prov_row(
    tx: &tokio_postgres::Transaction<'_>,
    source: &str,
    kind: &str,
    key: &str,
) -> Result<Option<ProvRec>> {
    Ok(tx
        .query_opt(
            "SELECT coll_kind, coll_scope, coll_slug, target_ref, source_hash, target_hash FROM pim.import_record WHERE source_id = $1 AND kind = $2 AND record_key = $3",
            &[&source, &kind, &key],
        )
        .await?
        .map(|r| ProvRec {
            coll: coll_of(r.get(0), r.get(1), r.get(2)),
            target_ref: r.get(3),
            source_hash: r.get(4),
            target_hash: r.get(5),
        }))
}

/// The hash the target holds now for a journal row, or `None` when the thing is gone.
async fn current_hash(
    tx: &tokio_postgres::Transaction<'_>,
    kind: &str,
    rec: &ProvRec,
) -> Result<Option<String>> {
    match kind {
        "card" | "object" => {
            let Some(c) = &rec.coll else { return Ok(None) };
            Ok(item_state(tx, c, &rec.target_ref).await?.1.map(|(_, e)| e))
        }
        "person" => {
            let id: i64 = rec.target_ref.parse().unwrap_or(0);
            Ok(tx
                .query_opt("SELECT description FROM pim.person WHERE id = $1", &[&id])
                .await?
                .map(|r| person_hash(&r.get::<_, String>(0))))
        }
        "tag" => {
            // target_ref = "<person id>:<tag>"
            let (pid, tag) = rec.target_ref.split_once(':').unwrap_or(("0", ""));
            let pid: i64 = pid.parse().unwrap_or(0);
            Ok(tx
                .query_opt(
                    "SELECT 1 FROM pim.person_tag WHERE person_id = $1 AND tag = $2",
                    &[&pid, &tag],
                )
                .await?
                .map(|_| {
                    RowData::Tag {
                        tag: tag.to_string(),
                    }
                    .hash()
                }))
        }
        _ => {
            let id: i64 = rec.target_ref.parse().unwrap_or(0);
            Ok(load_row(tx, kind, id, 0).await?.as_ref().map(RowData::hash))
        }
    }
}

/// An item's collection id and, if present, its raw bytes and etag. Absent collection: id 0.
async fn item_state(
    tx: &tokio_postgres::Transaction<'_>,
    c: &CollRef,
    href: &str,
) -> Result<(i64, Option<(Vec<u8>, String)>)> {
    let coll = if c.book {
        tx.query_opt(
            "SELECT id FROM pim.addressbook WHERE owner_scope = $1 AND slug = $2",
            &[&c.scope, &c.slug],
        )
        .await?
    } else {
        tx.query_opt(
            "SELECT id FROM pim.calendar WHERE owner_scope = $1 AND slug = $2",
            &[&c.scope, &c.slug],
        )
        .await?
    };
    let Some(coll) = coll else {
        return Ok((0, None));
    };
    let id: i64 = coll.get(0);
    let q = if c.book {
        "SELECT raw, etag FROM pim.card WHERE book_id = $1 AND href = $2"
    } else {
        "SELECT raw, etag FROM pim.cal_object WHERE calendar_id = $1 AND href = $2"
    };
    Ok((
        id,
        tx.query_opt(q, &[&id, &href])
            .await?
            .map(|r| (r.get(0), r.get(1))),
    ))
}

async fn ensure_collection(
    tx: &tokio_postgres::Transaction<'_>,
    c: &CollRef,
    name: &str,
    components: &[String],
) -> Result<()> {
    if c.book {
        tx.execute("INSERT INTO pim.addressbook (owner_scope, slug, display_name) VALUES ($1, $2, $3) ON CONFLICT (owner_scope, slug) DO NOTHING", &[&c.scope, &c.slug, &name]).await?;
    } else {
        // an imported calendar is a read-only feed until the cut-over (docs/operate/pim-migration.md)
        let comps: Vec<String> = components.to_vec();
        tx.execute("INSERT INTO pim.calendar (owner_scope, slug, display_name, components, source) VALUES ($1, $2, $3, $4, 'import') ON CONFLICT (owner_scope, slug) DO NOTHING", &[&c.scope, &c.slug, &name, &comps]).await?;
        let have: Vec<String> = tx
            .query_one(
                "SELECT components FROM pim.calendar WHERE owner_scope = $1 AND slug = $2",
                &[&c.scope, &c.slug],
            )
            .await?
            .get(0);
        if have != comps {
            return Err(StoreError::Conflict);
        }
    }
    Ok(())
}

/// Write (or replace) an item exactly as given; the indexes are derived from the bytes; `sync_seq` and the change log move.
#[allow(clippy::too_many_arguments)]
async fn write_item(
    tx: &tokio_postgres::Transaction<'_>,
    c: &CollRef,
    coll_id: i64,
    uid: &str,
    href: &str,
    raw: &[u8],
    person: Option<i64>,
    person_floor: i64,
    synced: &mut BTreeSet<&str>,
) -> Result<()> {
    let tag = etag(raw);
    if c.book {
        tx.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
            &[&coll_id],
        )
        .await?;
        let card = vcard::parse(raw)?;
        let ix = card.index("");
        let (bday, bday_md) = bday_of(ix.bday);
        // the person: the one named, else the one this card already has, else a new one of the book's owner
        let existing: Option<Option<i64>> = tx
            .query_opt(
                "SELECT person_id FROM pim.card WHERE book_id = $1 AND href = $2",
                &[&coll_id, &href],
            )
            .await?
            .map(|r| r.get(0));
        let pid = match (person, existing.flatten()) {
            (Some(p), _) => p,
            (None, Some(p)) => p,
            (None, None) => {
                if synced.insert("person") {
                    setval(tx, "person", person_floor).await?;
                }
                tx.query_one("INSERT INTO pim.person (owner_scope, kind, display_name_idx) VALUES ($1, 'external', $2) RETURNING id", &[&c.scope, &ix.fn_.to_lowercase()]).await?.get(0)
            }
        };
        tx.execute(
            "INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn, family_name, given_name, org, job_title, phones_e164, emails, bday, bday_md)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15::text::date, $16)
             ON CONFLICT (book_id, href) DO UPDATE SET person_id = EXCLUDED.person_id, uid = EXCLUDED.uid, raw = EXCLUDED.raw, etag = EXCLUDED.etag,
               vcard_version = EXCLUDED.vcard_version, fn = EXCLUDED.fn, family_name = EXCLUDED.family_name, given_name = EXCLUDED.given_name, org = EXCLUDED.org,
               job_title = EXCLUDED.job_title, phones_e164 = EXCLUDED.phones_e164, emails = EXCLUDED.emails, bday = EXCLUDED.bday, bday_md = EXCLUDED.bday_md, updated_at = now()",
            &[&coll_id, &pid, &uid, &href, &raw, &tag, &card.version.as_str(), &ix.fn_, &ix.family, &ix.given, &ix.org, &ix.title, &ix.phones_e164, &ix.emails, &bday, &bday_md],
        )
        .await?;
        tx.execute("UPDATE pim.person SET display_name_idx = $2, deleted_at = NULL, updated_at = now() WHERE id = $1", &[&pid, &ix.fn_.to_lowercase()]).await?;
    } else {
        tx.query_one(
            "SELECT sync_seq FROM pim.calendar WHERE id = $1 FOR UPDATE",
            &[&coll_id],
        )
        .await?;
        let ix = ical::parse(raw)?.index()?;
        tx.execute(
            "INSERT INTO pim.cal_object (calendar_id, uid, href, raw, etag, component, classification, has_attendees, dtstart_utc, dtend_utc, last_occurrence_utc, unbounded, tzid, all_day, has_rrule)
             VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::text::timestamptz, $10::text::timestamptz, $11::text::timestamptz, $12, $13, $14, $15)
             ON CONFLICT (calendar_id, href) DO UPDATE SET uid = EXCLUDED.uid, raw = EXCLUDED.raw, etag = EXCLUDED.etag, component = EXCLUDED.component,
               classification = EXCLUDED.classification, has_attendees = EXCLUDED.has_attendees, dtstart_utc = EXCLUDED.dtstart_utc, dtend_utc = EXCLUDED.dtend_utc,
               last_occurrence_utc = EXCLUDED.last_occurrence_utc, unbounded = EXCLUDED.unbounded, tzid = EXCLUDED.tzid, all_day = EXCLUDED.all_day,
               has_rrule = EXCLUDED.has_rrule, updated_at = now()",
            &[&coll_id, &uid, &href, &raw, &tag, &ix.kind.as_str(), &ix.classification, &(ix.attendees > 0 || ix.has_organizer),
              &ix.dtstart_utc.map(|d| d.to_rfc3339()), &ix.dtend_utc.map(|d| d.to_rfc3339()), &ix.last_occurrence_utc.map(|d| d.to_rfc3339()),
              &(ix.unbounded || ix.needs_expansion), &ix.tzid, &ix.all_day, &ix.has_rrule],
        )
        .await?;
    }
    bump_log(tx, c, coll_id, href, "put").await
}

async fn remove_item(
    tx: &tokio_postgres::Transaction<'_>,
    c: &CollRef,
    coll_id: i64,
    href: &str,
) -> Result<()> {
    if c.book {
        tx.query_one(
            "SELECT sync_seq FROM pim.addressbook WHERE id = $1 FOR UPDATE",
            &[&coll_id],
        )
        .await?;
        let p: Option<Option<i64>> = tx
            .query_opt(
                "SELECT person_id FROM pim.card WHERE book_id = $1 AND href = $2",
                &[&coll_id, &href],
            )
            .await?
            .map(|r| r.get(0));
        tx.execute(
            "DELETE FROM pim.card WHERE book_id = $1 AND href = $2",
            &[&coll_id, &href],
        )
        .await?;
        if let Some(Some(p)) = p {
            tx.execute("UPDATE pim.person SET deleted_at = now() WHERE id = $1 AND NOT EXISTS (SELECT 1 FROM pim.card WHERE person_id = $1)", &[&p]).await?;
        }
    } else {
        tx.query_one(
            "SELECT sync_seq FROM pim.calendar WHERE id = $1 FOR UPDATE",
            &[&coll_id],
        )
        .await?;
        tx.execute(
            "DELETE FROM pim.cal_object WHERE calendar_id = $1 AND href = $2",
            &[&coll_id, &href],
        )
        .await?;
    }
    bump_log(tx, c, coll_id, href, "delete").await
}

async fn bump_log(
    tx: &tokio_postgres::Transaction<'_>,
    c: &CollRef,
    coll_id: i64,
    href: &str,
    op: &str,
) -> Result<()> {
    let q = if c.book {
        "UPDATE pim.addressbook SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq"
    } else {
        "UPDATE pim.calendar SET sync_seq = sync_seq + 1 WHERE id = $1 RETURNING sync_seq"
    };
    let seq: i64 = tx.query_one(q, &[&coll_id]).await?.get(0);
    tx.execute(
        "INSERT INTO pim.change_log (collection_kind, collection_id, seq, href, op, changed_by) VALUES ($1, $2, $3, $4, $5, 'import')",
        &[&c.kind(), &coll_id, &seq, &href, &op],
    )
    .await?;
    Ok(())
}

async fn insert_row(
    tx: &tokio_postgres::Transaction<'_>,
    pid: i64,
    id: Option<i64>,
    d: &RowData,
    legacy: &str,
) -> Result<i64> {
    Ok(match d {
        RowData::Note { body, sensitivity, favorited, created_at, updated_at } => {
            let q = if id.is_some() {
                "INSERT INTO pim.person_note (person_id, body, sensitivity, favorited, legacy_ref, created_at, updated_at, id) VALUES ($1, $2, $3, $4, $5, $6::text::timestamptz, $7::text::timestamptz, $8) RETURNING id"
            } else {
                "INSERT INTO pim.person_note (person_id, body, sensitivity, favorited, legacy_ref, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6::text::timestamptz, $7::text::timestamptz) RETURNING id"
            };
            match id {
                Some(i) => tx.query_one(q, &[&pid, body, sensitivity, favorited, &legacy, created_at, updated_at, &i]).await?.get(0),
                None => tx.query_one(q, &[&pid, body, sensitivity, favorited, &legacy, created_at, updated_at]).await?.get(0),
            }
        }
        RowData::Interaction { summary, description, happened_at, kind } => match id {
            Some(i) => tx.query_one("INSERT INTO pim.interaction (person_id, summary, description, happened_at, kind, legacy_ref, id) VALUES ($1, $2, $3, $4::text::date, $5, $6, $7) RETURNING id", &[&pid, summary, description, happened_at, kind, &legacy, &i]).await?.get(0),
            None => tx.query_one("INSERT INTO pim.interaction (person_id, summary, description, happened_at, kind, legacy_ref) VALUES ($1, $2, $3, $4::text::date, $5, $6) RETURNING id", &[&pid, summary, description, happened_at, kind, &legacy]).await?.get(0),
        },
        RowData::Reminder { title, initial_date, frequency_type, frequency_number, next_expected_date } => match id {
            Some(i) => tx.query_one("INSERT INTO pim.reminder (person_id, title, initial_date, frequency_type, frequency_number, next_expected_date, legacy_ref, id) VALUES ($1, $2, $3::text::date, $4, $5, $6::text::date, $7, $8) RETURNING id", &[&pid, title, initial_date, frequency_type, frequency_number, next_expected_date, &legacy, &i]).await?.get(0),
            None => tx.query_one("INSERT INTO pim.reminder (person_id, title, initial_date, frequency_type, frequency_number, next_expected_date, legacy_ref) VALUES ($1, $2, $3::text::date, $4, $5, $6::text::date, $7) RETURNING id", &[&pid, title, initial_date, frequency_type, frequency_number, next_expected_date, &legacy]).await?.get(0),
        },
        RowData::Tag { tag } => {
            tx.execute("INSERT INTO pim.person_tag (person_id, tag) VALUES ($1, $2) ON CONFLICT DO NOTHING", &[&pid, tag]).await?;
            pid
        }
        RowData::SpecialDate { label, on_date, yearly } => tx
            .query_one("INSERT INTO pim.special_date (person_id, label, on_date, yearly) VALUES ($1, $2, $3::text::date, $4) RETURNING id", &[&pid, label, on_date, yearly])
            .await?
            .get(0),
    })
}

async fn update_row(tx: &tokio_postgres::Transaction<'_>, id: i64, d: &RowData) -> Result<()> {
    match d {
        RowData::Note {
            body,
            sensitivity,
            favorited,
            updated_at,
            ..
        } => {
            tx.execute("UPDATE pim.person_note SET body = $2, sensitivity = $3, favorited = $4, updated_at = $5::text::timestamptz WHERE id = $1", &[&id, body, sensitivity, favorited, updated_at]).await?;
        }
        RowData::Interaction {
            summary,
            description,
            happened_at,
            kind,
        } => {
            tx.execute("UPDATE pim.interaction SET summary = $2, description = $3, happened_at = $4::text::date, kind = $5 WHERE id = $1", &[&id, summary, description, happened_at, kind]).await?;
        }
        RowData::Reminder {
            title,
            initial_date,
            frequency_type,
            frequency_number,
            next_expected_date,
        } => {
            tx.execute("UPDATE pim.reminder SET title = $2, initial_date = $3::text::date, frequency_type = $4, frequency_number = $5, next_expected_date = $6::text::date WHERE id = $1", &[&id, title, initial_date, frequency_type, frequency_number, next_expected_date]).await?;
        }
        RowData::SpecialDate {
            label,
            on_date,
            yearly,
        } => {
            tx.execute("UPDATE pim.special_date SET label = $2, on_date = $3::text::date, yearly = $4 WHERE id = $1", &[&id, label, on_date, yearly]).await?;
        }
        RowData::Tag { .. } => {}
    }
    Ok(())
}

/// The row as a `RowData`, for the hash. `pid` 0 = do not check the owner.
async fn load_row(
    tx: &tokio_postgres::Transaction<'_>,
    kind: &str,
    id: i64,
    pid: i64,
) -> Result<Option<RowData>> {
    let own = if pid == 0 {
        String::new()
    } else {
        format!(" AND person_id = {pid}")
    };
    Ok(match kind {
        "note" => tx
            .query_opt(&format!("SELECT body, sensitivity, favorited, to_char(created_at AT TIME ZONE 'UTC', {TS}), to_char(updated_at AT TIME ZONE 'UTC', {TS}) FROM pim.person_note WHERE id = $1{own}"), &[&id])
            .await?
            .map(|r| RowData::Note { body: r.get(0), sensitivity: r.get(1), favorited: r.get(2), created_at: r.get(3), updated_at: r.get(4) }),
        "interaction" => tx
            .query_opt(&format!("SELECT summary, description, happened_at::text, kind FROM pim.interaction WHERE id = $1{own}"), &[&id])
            .await?
            .map(|r| RowData::Interaction { summary: r.get(0), description: r.get(1), happened_at: r.get(2), kind: r.get(3) }),
        "reminder" => tx
            .query_opt(&format!("SELECT title, initial_date::text, frequency_type, frequency_number, next_expected_date::text FROM pim.reminder WHERE id = $1{own}"), &[&id])
            .await?
            .map(|r| RowData::Reminder { title: r.get(0), initial_date: r.get(1), frequency_type: r.get(2), frequency_number: r.get(3), next_expected_date: r.get(4) }),
        "special_date" => tx
            .query_opt(&format!("SELECT label, on_date::text, yearly FROM pim.special_date WHERE id = $1{own}"), &[&id])
            .await?
            .map(|r| RowData::SpecialDate { label: r.get(0), on_date: r.get(1), yearly: r.get(2) }),
        _ => None,
    })
}

#[allow(clippy::too_many_arguments)]
async fn journal(
    tx: &tokio_postgres::Transaction<'_>,
    source: &str,
    run: i64,
    seq: i32,
    kind: &str,
    key: &str,
    action: &str,
    coll: Option<&CollRef>,
    target_ref: &str,
    source_hash: &str,
    target_hash: &str,
    before_raw_row: Option<&[u8]>,
    before_json: Option<serde_json::Value>,
    before_record: Option<&ProvRec>,
) -> Result<()> {
    let (ck, cs, cl) = match coll {
        Some(c) => (
            Some(c.kind().to_string()),
            Some(c.scope.clone()),
            Some(c.slug.clone()),
        ),
        None => (None, None, None),
    };
    let before_record = before_record.and_then(|p| serde_json::to_string(p).ok());
    let before_json = before_json.map(|j| j.to_string());
    tx.execute(
        "INSERT INTO pim.import_undo (run_id, seq, kind, record_key, action, coll_kind, coll_scope, coll_slug, target_ref, after_hash, before_raw, before_json, before_record) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12::text::jsonb, $13::text::jsonb)",
        &[&run, &seq, &kind, &key, &action, &ck, &cs, &cl, &target_ref, &target_hash, &before_raw_row, &before_json, &before_record],
    )
    .await?;
    tx.execute(
        "INSERT INTO pim.import_record (source_id, kind, record_key, coll_kind, coll_scope, coll_slug, target_ref, source_hash, target_hash, run_id) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
         ON CONFLICT (source_id, kind, record_key) DO UPDATE SET coll_kind = EXCLUDED.coll_kind, coll_scope = EXCLUDED.coll_scope, coll_slug = EXCLUDED.coll_slug, target_ref = EXCLUDED.target_ref,
           source_hash = EXCLUDED.source_hash, target_hash = EXCLUDED.target_hash, imported_at = now(), run_id = EXCLUDED.run_id",
        &[&source, &kind, &key, &ck, &cs, &cl, &target_ref, &source_hash, &target_hash, &run],
    )
    .await?;
    Ok(())
}

async fn drop_record(
    tx: &tokio_postgres::Transaction<'_>,
    source: &str,
    kind: &str,
    key: &str,
) -> Result<()> {
    tx.execute(
        "DELETE FROM pim.import_record WHERE source_id = $1 AND kind = $2 AND record_key = $3",
        &[&source, &kind, &key],
    )
    .await?;
    Ok(())
}

async fn restore_record(
    tx: &tokio_postgres::Transaction<'_>,
    source: &str,
    kind: &str,
    key: &str,
    rec: Option<&serde_json::Value>,
) -> Result<()> {
    drop_record(tx, source, kind, key).await?;
    let Some(p) = rec.and_then(|v| serde_json::from_value::<ProvRec>(v.clone()).ok()) else {
        return Ok(());
    };
    let (ck, cs, cl) = match &p.coll {
        Some(c) => (
            Some(c.kind().to_string()),
            Some(c.scope.clone()),
            Some(c.slug.clone()),
        ),
        None => (None, None, None),
    };
    // the previous run id is not kept: it is restored under the oldest run of the source that still exists
    tx.execute(
        "INSERT INTO pim.import_record (source_id, kind, record_key, coll_kind, coll_scope, coll_slug, target_ref, source_hash, target_hash, run_id)
         VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, (SELECT min(id) FROM pim.import_run WHERE source_id = $1))",
        &[&source, &kind, &key, &ck, &cs, &cl, &p.target_ref, &p.source_hash, &p.target_hash],
    )
    .await?;
    Ok(())
}
