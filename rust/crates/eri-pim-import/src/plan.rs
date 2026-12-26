// SPDX-License-Identifier: MPL-2.0
//! Reconciliation: bundles + mapping + a snapshot of the target -> a resolved, ordered list of writes and a report.
//!
//! Pure and deterministic: no clock, no randomness (the run salt of the opaque ids is an argument), no I/O. The dry run IS this
//! function; `apply` only executes what it returns. A second run against the state the first one produced gives an empty
//! plan (every record `unchanged`).
//!
//! The rules (docs/operate/pim-migration.md):
//!
//! * identity of an item = its UID inside the target collection; a record already imported is compared by the hash of the
//!   transformed bytes; a record that was edited in pim since is NEVER overwritten (`changed_in_target`);
//! * the card's fields come from the address book, the Brain's data (notes, interactions, reminders, tags) from the CRM, and
//!   a CRM contact is linked to a card by the CRM's UUID, else by a single shared normalised key AND the same name; an
//!   ambiguous match is never merged, it goes to review;
//! * a birthday has ONE source, the card's `BDAY`; the CRM's birthdate fills it only when the card has none; CRM reminders that
//!   repeat a birthday are not imported;
//! * every note without the fact marker is `to_review` (sensitive until a person reviews it);
//! * a CRM avatar is a placeholder: never imported.

use crate::bundle::{
    Bundle, GoogleMode, Mapping, SourceKind, SrcCollection, SrcPerson, Target, is_google,
};
use crate::report::{CollReport, Report, opaque, sha_hex};
use crate::transform;
use eri_pim_core::facts;
use eri_pim_store::import::{
    CollRef, Expect, Op, Review, RowData, Snapshot, hash_bytes, person_hash,
};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, Clone, Default)]
pub struct Options {
    /// remove from the target what the source no longer has (only records the importer made and nobody edited)
    pub prune: bool,
    /// salt of the opaque ids in the report (a per-run random value; empty = deterministic)
    pub salt: String,
    /// digits added to a national phone number when matching (`ERI_PIM_DEFAULT_CC`)
    pub default_cc: String,
    /// a dry run: only the `dry_run` field of the report
    pub dry_run: bool,
    /// events that ended more than this many days before `now` are archived as files, not imported (None = no window)
    pub window_days: Option<i64>,
    /// RFC 3339 instant the window is measured from (the caller's clock; this crate reads none)
    pub now: String,
}

#[derive(Debug, Clone)]
pub struct Plan {
    pub ops: Vec<Op>,
    pub reviews: Vec<Review>,
    pub report: Report,
    pub plan_hash: String,
    /// the collections the plan touches (the snapshot needs them)
    pub targets: Vec<CollRef>,
    /// what will be stored, per collection: (uid, etag). Kept in memory for the verification, never written anywhere
    pub expected: BTreeMap<CollRef, Vec<(String, String)>>,
    /// events outside the window: (file name from a hash of the UID, bytes). Written as read-only files, never into the live calendar
    pub archive: Vec<(String, String)>,
}

struct DItem {
    c: CollRef,
    key: String,
    uid: String,
    href: String,
    raw: String,
    person: Option<String>,
}

struct DPerson {
    key: String,
    id: Option<i64>,
    scope: String,
    description: String,
    display_idx: String,
}

struct DRow {
    key: String,
    person: String,
    id: Option<i64>,
    data: RowData,
}

fn slugify(s: &str) -> String {
    let mut o = String::new();
    for ch in s.chars() {
        if ch.is_ascii_alphanumeric() {
            o.push(ch.to_ascii_lowercase());
        } else if !o.ends_with('-') {
            o.push('-');
        }
    }
    let o = o.trim_matches('-').to_string();
    if o.is_empty() {
        "imported".into()
    } else {
        o.chars().take(60).collect()
    }
}

/// The href of an item in the target: derived from the UID only, so it is the same on every run.
fn href_of(uid: &str, ext: &str) -> String {
    let safe: String = uid
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || "._@-".contains(c) {
                c
            } else {
                '_'
            }
        })
        .take(100)
        .collect();
    if safe == uid {
        format!("{safe}.{ext}")
    } else {
        format!("{safe}-{}.{ext}", &hash_bytes(uid.as_bytes())[..8])
    }
}

fn norm_ts(s: &str) -> String {
    // RFC 3339 whole seconds, UTC: the form the database prints (a hash must not depend on the source's formatting)
    match chrono::DateTime::parse_from_rfc3339(s) {
        Ok(d) => d
            .with_timezone(&chrono::Utc)
            .format("%Y-%m-%dT%H:%M:%SZ")
            .to_string(),
        Err(_) => match chrono::NaiveDate::parse_from_str(s.get(..10).unwrap_or(s), "%Y-%m-%d") {
            Ok(d) => format!("{}T00:00:00Z", d.format("%Y-%m-%d")),
            Err(_) => "1970-01-01T00:00:00Z".to_string(),
        },
    }
}

fn norm_date(s: &str) -> String {
    s.get(..10).unwrap_or(s).to_string()
}

struct Ctx {
    report: Report,
    reviews: Vec<Review>,
}

impl Ctx {
    fn review(&mut self, code: &str, kind: &str, key: &str) {
        self.report.inc(&format!("review.{code}"));
        *self.report.reviews.entry(code.to_string()).or_default() += 1;
        self.reviews.push(Review {
            code: code.into(),
            kind: kind.into(),
            key: key.into(),
        });
    }
}

fn skipped_collection(map: &Mapping, c: &SrcCollection) -> bool {
    let (k, n) = (c.key.to_lowercase(), c.name.to_lowercase());
    map.skip_collections
        .iter()
        .any(|s| !s.is_empty() && (k.contains(&s.to_lowercase()) || n.contains(&s.to_lowercase())))
}

/// Where a collection goes: `None` = not mapped (review).
fn target_of(map: &Mapping, c: &SrcCollection) -> Option<Target> {
    let explicit = if c.book {
        map.books.get(&c.key)
    } else {
        map.calendars.get(&c.key)
    };
    if let Some(t) = explicit {
        return Some(t.clone());
    }
    let scope = map.owners.get(&c.owner)?.clone();
    Some(Target {
        scope: Some(scope),
        slug: if c.book {
            "contacts".into()
        } else {
            slugify(if c.name.is_empty() { &c.key } else { &c.name })
        },
        ..Default::default()
    })
}

pub fn build_plan(bundles: &[Bundle], map: &Mapping, snap: &Snapshot, opt: &Options) -> Plan {
    let mut cx = Ctx {
        report: Report::new(opt.dry_run),
        reviews: vec![],
    };
    let source = map.source_id.clone();
    let mut colls: BTreeMap<CollRef, (String, Vec<String>)> = BTreeMap::new(); // target -> (display name, components)
    let mut items: Vec<DItem> = vec![];
    let mut archive: Vec<(String, String)> = vec![];
    let cutoff = opt.window_days.and_then(|d| {
        chrono::DateTime::parse_from_rfc3339(&opt.now)
            .ok()
            .map(|n| n.with_timezone(&chrono::Utc) - chrono::Duration::days(d))
    });
    let mut seen_uid: BTreeMap<(CollRef, String), (i32, String)> = BTreeMap::new();
    // per target collection: how many source items were seen / kept, for the report
    let mut coll_in: BTreeMap<CollRef, u64> = BTreeMap::new();
    let mut card_ix: Vec<usize> = vec![]; // indexes into `items` that are cards, with their keys
    let mut card_meta: BTreeMap<usize, (Vec<String>, String, bool)> = BTreeMap::new(); // keys, name key, has_bday

    for b in bundles {
        for (k, n) in &b.skipped {
            cx.report.add(&format!("source.skipped.{k}"), *n as u64);
        }
    }

    // ── A. collections and their items ──────────────────────────────────────────────────────────────────────────────
    let mut srcs: Vec<(bool, &SrcCollection)> = bundles
        .iter()
        .filter(|b| b.kind == SourceKind::Dav)
        .flat_map(|b| {
            b.collections
                .iter()
                .map(|c| (!c.book && is_google(&b.origin, &c.key), c))
        })
        .collect();
    let prio_of = |c: &SrcCollection| target_of(map, c).map_or(0, |t| t.priority);
    srcs.sort_by(|(_, a), (_, b)| (a.book, prio_of(a), &a.key).cmp(&(b.book, prio_of(b), &b.key)));
    for (google, c) in srcs {
        cx.report.inc(if c.book {
            "books.seen"
        } else {
            "calendars.seen"
        });
        if skipped_collection(map, c) {
            cx.report.inc("collections.skipped_derived");
            continue;
        }
        if google {
            // Google keeps sending its own invitations: its calendars stay on Google unless a read-only copy was asked for
            if map.google == GoogleMode::Skip {
                cx.report.inc("google.skipped");
                cx.review("google_stays_on_google", "calendar", &c.key);
                continue;
            }
            cx.report.inc("google.mirrored");
        }
        let Some(t) = target_of(map, c) else {
            cx.report.inc("collections.unmapped");
            cx.review(
                "unmapped_collection",
                if c.book { "book" } else { "calendar" },
                &c.key,
            );
            continue;
        };
        let scope = t.scope.clone().unwrap_or_else(|| map.scope.clone());
        if scope.is_empty() {
            cx.review("unmapped_collection", "collection", &c.key);
            continue;
        }
        let events = CollRef {
            book: c.book,
            scope: scope.clone(),
            slug: t.slug.clone(),
        };
        let tasks = CollRef {
            book: false,
            scope: scope.clone(),
            slug: t
                .tasks_slug
                .clone()
                .unwrap_or_else(|| format!("{}-tasks", t.slug)),
        };
        let display = if c.name.is_empty() {
            t.slug.clone()
        } else {
            c.name.clone()
        };
        // a book is declared at once; a calendar's collections appear as items need them (or as the source declared them)
        if c.book {
            colls
                .entry(events.clone())
                .or_insert((display.clone(), vec![]));
        } else {
            if c.components.is_empty() || c.components.iter().any(|x| x == "VEVENT") {
                colls
                    .entry(events.clone())
                    .or_insert((display.clone(), vec!["VEVENT".into()]));
            }
            if c.components.iter().any(|x| x == "VTODO")
                && !c.components.iter().any(|x| x == "VEVENT")
            {
                colls
                    .entry(tasks.clone())
                    .or_insert((format!("{display} (tasks)"), vec!["VTODO".into()]));
            }
        }
        for it in &c.items {
            cx.report
                .inc(if c.book { "cards.in" } else { "objects.in" });
            if c.book {
                match transform::card(&it.raw, map, &opt.default_cc) {
                    Err(code) => {
                        cx.report.inc(&format!("cards.rejected.{code}"));
                        cx.review(code, "card", &format!("{}|{}", c.key, it.id));
                    }
                    Ok(card) => {
                        let f = &card.flags;
                        cx.report.add(
                            "photos.placeholder_dropped",
                            u64::from(f.photo_placeholder_dropped),
                        );
                        cx.report
                            .add("photos.uri_kept", u64::from(f.photo_uri_kept));
                        cx.report
                            .add("photos.inline_kept", u64::from(f.photo_inline_kept));
                        if f.photo_too_large_dropped > 0 {
                            cx.report.inc("photos.too_large_dropped");
                            cx.review(
                                "photo_too_large",
                                "card",
                                &format!("{}/{}", events.slug, card.uid),
                            );
                        }
                        let k = (events.clone(), card.uid.clone());
                        if seen_uid.contains_key(&k) {
                            // two books of the same target with one UID: the lower priority number came first and wins
                            cx.report.inc("cards.duplicate_uid");
                            cx.review(
                                "duplicate_uid",
                                "card",
                                &format!("{}/{}", events.slug, card.uid),
                            );
                            continue;
                        }
                        seen_uid.insert(k, (0, String::new()));
                        *coll_in.entry(events.clone()).or_default() += 1;
                        card_meta.insert(
                            items.len(),
                            (
                                card.keys.clone(),
                                card.name_key.clone(),
                                card.bday.is_some(),
                            ),
                        );
                        card_ix.push(items.len());
                        items.push(DItem {
                            c: events.clone(),
                            key: format!("{}/{}/{}", events.scope, events.slug, card.uid),
                            href: href_of(&card.uid, "vcf"),
                            uid: card.uid,
                            raw: card.raw,
                            person: None,
                        });
                    }
                }
            } else {
                match transform::object(&it.raw) {
                    Err(code) => {
                        if code == "journal" {
                            cx.report.inc("objects.skipped_journal");
                        } else {
                            cx.report.inc(&format!("objects.rejected.{code}"));
                            cx.review(code, "object", &format!("{}|{}", c.key, it.id));
                        }
                    }
                    Ok(o) => {
                        if o.flags.method_stripped {
                            cx.report.inc("objects.method_stripped");
                        }
                        if o.flags.attach_stripped {
                            cx.report.inc("objects.attach_stripped");
                            cx.review(
                                "attachment_stripped",
                                "object",
                                &format!("{}/{}", events.slug, o.uid),
                            );
                        }
                        // the window: an event that is over, and was over before the cutoff, goes to the archive, not the calendar.
                        // A series with no known end, or whose last occurrence is inside the window, is KEPT whole (and marked) even if
                        // it began long ago: cutting it would break a series the phones still show.
                        if let (Some(cut), false) = (cutoff, o.task) {
                            if o.latest.is_some_and(|l| l < cut) {
                                cx.report.inc("objects.archived");
                                archive.push((
                                    format!("{}.ics", &hash_bytes(o.uid.as_bytes())[..16]),
                                    o.raw.clone(),
                                ));
                                continue;
                            }
                            if o.rrule && o.started.is_some_and(|s| s < cut) {
                                cx.report.inc("objects.series_kept_started_before_window");
                            }
                        }
                        cx.report.inc("objects.no_scheduling");
                        let dest = if o.task {
                            tasks.clone()
                        } else {
                            events.clone()
                        };
                        if !colls.contains_key(&dest) {
                            let (n, comp) = if o.task {
                                (format!("{display} (tasks)"), "VTODO")
                            } else {
                                (display.clone(), "VEVENT")
                            };
                            colls.insert(dest.clone(), (n, vec![comp.into()]));
                        }
                        let k = (dest.clone(), o.uid.clone());
                        if seen_uid.contains_key(&k) {
                            cx.report.inc("objects.duplicate_uid");
                            cx.review(
                                "duplicate_uid",
                                "object",
                                &format!("{}/{}", dest.slug, o.uid),
                            );
                            continue;
                        }
                        seen_uid.insert(k, (0, String::new()));
                        *coll_in.entry(dest.clone()).or_default() += 1;
                        cx.report.inc(if o.task {
                            "objects.tasks"
                        } else {
                            "objects.events"
                        });
                        for (cond, name) in [
                            (o.rrule, "objects.with_rrule"),
                            (o.attendees, "objects.with_attendees"),
                            (o.organizer, "objects.with_organizer"),
                            (o.alarms > 0, "objects.with_alarm"),
                            (o.tzid, "objects.with_tzid"),
                            (o.all_day, "objects.all_day"),
                        ] {
                            if cond {
                                cx.report.inc(name);
                            }
                        }
                        items.push(DItem {
                            c: dest.clone(),
                            key: format!("{}/{}/{}", dest.scope, dest.slug, o.uid),
                            href: href_of(&o.uid, "ics"),
                            uid: o.uid,
                            raw: o.raw,
                            person: None,
                        });
                    }
                }
            }
        }
    }

    // ── B. people from the CRM, linked to cards ─────────────────────────────────────────────────────────────────────
    let default_scope = map.scope.clone();
    let mut people: Vec<DPerson> = vec![];
    let mut rows: Vec<DRow> = vec![];
    let crm: Vec<&SrcPerson> = bundles
        .iter()
        .filter(|b| b.kind == SourceKind::Crm)
        .flat_map(|b| b.people.iter())
        .collect();
    // the address-book card index: uid -> card position; key -> card positions
    let mut by_uid: BTreeMap<String, usize> = BTreeMap::new();
    let mut by_key: BTreeMap<String, Vec<usize>> = BTreeMap::new();
    for &i in &card_ix {
        by_uid.insert(items[i].uid.to_lowercase(), i);
        for k in &card_meta[&i].0 {
            by_key.entry(k.clone()).or_default().push(i);
        }
    }
    let mut linked: BTreeSet<usize> = BTreeSet::new();
    let book_target = items
        .iter()
        .find(|i| i.c.book && i.c.scope == default_scope)
        .map(|i| i.c.clone());
    for p in &crm {
        cx.report.inc("people.crm_in");
        if default_scope.is_empty() {
            cx.review("unmapped_collection", "person", &format!("crm:{}", p.id));
            continue;
        }
        let key = format!("crm:{}", p.id);
        let pkeys: Vec<String> = {
            let mut v: Vec<String> = p
                .phones
                .iter()
                .filter_map(|t| eri_pim_core::phone::normalize_e164(t, &opt.default_cc))
                .map(|t| format!("p:{t}"))
                .collect();
            v.extend(p.emails.iter().map(|e| format!("e:{}", e.to_lowercase())));
            v.sort();
            v.dedup();
            v
        };
        let pname = transform::norm_name(&format!("{} {}", p.first_name, p.last_name));
        let mut hit: Option<usize> = p
            .uuid
            .as_ref()
            .and_then(|u| by_uid.get(&u.to_lowercase()).copied());
        if hit.is_none() {
            // candidates: unlinked cards that share any phone or e-mail key
            let mut cands: BTreeSet<usize> = BTreeSet::new();
            for k in &pkeys {
                for &i in by_key.get(k).into_iter().flatten() {
                    if !linked.contains(&i) {
                        cands.insert(i);
                    }
                }
            }
            let same_name = |i: &usize| {
                card_meta[i].1 == pname || pname.is_empty() || card_meta[i].1.is_empty()
            };
            let narrowed: Vec<usize> = cands.iter().copied().filter(same_name).collect();
            match (cands.len(), narrowed.len()) {
                (0, _) => {}
                // one card shares a key: it is the person's, even when the names are written differently
                (1, _) => {
                    let i = *cands.iter().next().unwrap_or(&0);
                    hit = Some(i);
                    if !same_name(&i) {
                        cx.report.inc("people.name_differs");
                        cx.review("name_differs", "person", &key);
                    }
                }
                (_, 1) => hit = Some(narrowed[0]),
                _ => {
                    // several cards could be this person: never guess, never make another card; a person decides
                    cx.report.inc("people.ambiguous_match");
                    cx.review("ambiguous_match", "person", &key);
                    continue;
                }
            }
        }
        if p.has_avatar_url {
            cx.report.inc("photos.crm_avatar_dropped");
        }
        let display_idx = if pname.is_empty() {
            transform::norm_name(&p.nickname)
        } else {
            pname.clone()
        };
        people.push(DPerson {
            key: key.clone(),
            id: Some(p.id),
            scope: default_scope.clone(),
            description: p.description.clone(),
            display_idx,
        });
        let crm_bday = p.birthdate.as_deref().and_then(transform::parse_bday);
        let mut has_bday = crm_bday.is_some();
        match hit {
            Some(i) => {
                linked.insert(i);
                cx.report.inc("people.linked");
                items[i].person = Some(key.clone());
                if card_meta[&i].2 {
                    has_bday = true;
                    if let (Some(cb), Some(card)) = (
                        crm_bday,
                        eri_pim_core::vcard::parse(items[i].raw.as_bytes())
                            .ok()
                            .and_then(|c| c.index(&opt.default_cc).bday),
                    ) && cb != card
                        && !(cb.0.is_none() && cb.1 == card.1 && cb.2 == card.2)
                    {
                        cx.report.inc("bday.conflict_card_wins");
                        cx.review("birthday_conflict", "person", &key);
                    }
                } else if let Some(b) = crm_bday {
                    let v4 = items[i].raw.contains("VERSION:4.0");
                    items[i].raw = transform::inject_bday(&items[i].raw, b, v4);
                    cx.report.inc("bday.filled_from_crm");
                }
            }
            None => {
                // a CRM contact with no card: a card is made from its fields, and a person looks at it
                let Some(book) = book_target.clone().or_else(|| {
                    Some(CollRef {
                        book: true,
                        scope: default_scope.clone(),
                        slug: "contacts".into(),
                    })
                }) else {
                    continue;
                };
                colls
                    .entry(book.clone())
                    .or_insert(("Contacts".into(), vec![]));
                let uid = p.uuid.clone().unwrap_or_else(|| format!("crm-{}", p.id));
                let mut raw = transform::crm_card(p, &uid);
                if let Some(b) = crm_bday {
                    raw = transform::inject_bday(&raw, b, false);
                }
                cx.report.inc("people.crm_only");
                cx.review("crm_only_contact", "person", &key);
                *coll_in.entry(book.clone()).or_default() += 1;
                items.push(DItem {
                    c: book.clone(),
                    key: format!("{}/{}/{}", book.scope, book.slug, uid),
                    href: href_of(&uid, "vcf"),
                    uid,
                    raw,
                    person: Some(key.clone()),
                });
            }
        }
        // Brain data
        for n in &p.notes {
            let marked = facts::has_marker(&n.body);
            let sens = if marked {
                if facts::is_sensitive(&n.body) {
                    "sensitive"
                } else {
                    "ordinary"
                }
            } else {
                // a note without the fact marker is not known to be safe: sensitive until a person reviews it
                "to_review"
            };
            cx.report.inc("notes.total");
            cx.report.inc(&format!("notes.{sens}"));
            let low = n.body.to_lowercase();
            if !marked
                && map
                    .messaging_markers
                    .iter()
                    .any(|m| !m.is_empty() && low.contains(&m.to_lowercase()))
            {
                cx.report.inc("notes.messaging_mention");
            }
            rows.push(DRow {
                key: format!("note:{}", n.id),
                person: key.clone(),
                id: Some(n.id),
                data: RowData::Note {
                    body: n.body.clone(),
                    sensitivity: sens.into(),
                    favorited: n.favorited,
                    created_at: norm_ts(&n.created_at),
                    updated_at: norm_ts(if n.updated_at.is_empty() {
                        &n.created_at
                    } else {
                        &n.updated_at
                    }),
                },
            });
        }
        for a in &p.activities {
            cx.report.inc("interactions.total");
            rows.push(DRow {
                key: format!("interaction:{}", a.id),
                person: key.clone(),
                id: Some(a.id),
                data: RowData::Interaction {
                    summary: a.summary.clone(),
                    description: a.description.clone(),
                    happened_at: norm_date(&a.happened_at),
                    kind: "other".into(),
                },
            });
        }
        for r in &p.reminders {
            let yearly = r.frequency_type == "year";
            let md = r.initial_date.get(5..10).unwrap_or("");
            let repeats_birthday = has_bday
                && yearly
                && (crm_bday.is_some_and(|b| format!("{:02}-{:02}", b.1, b.2) == md)
                    || map.birthday_words.iter().any(|w| {
                        !w.is_empty() && r.title.to_lowercase().contains(&w.to_lowercase())
                    }));
            if repeats_birthday {
                cx.report.inc("reminders.birthday_duplicate_skipped");
                continue;
            }
            let freq = match r.frequency_type.as_str() {
                "one_time" | "week" | "month" | "year" => r.frequency_type.clone(),
                _ => {
                    cx.report.inc("reminders.unsupported_frequency");
                    cx.review(
                        "unsupported_frequency",
                        "reminder",
                        &format!("reminder:{}", r.id),
                    );
                    continue;
                }
            };
            cx.report.inc("reminders.total");
            rows.push(DRow {
                key: format!("reminder:{}", r.id),
                person: key.clone(),
                id: Some(r.id),
                data: RowData::Reminder {
                    title: r.title.clone(),
                    initial_date: norm_date(&r.initial_date),
                    frequency_type: freq,
                    frequency_number: r.frequency_number.max(1),
                    next_expected_date: r.next_expected_date.as_deref().map(norm_date),
                },
            });
        }
        for t in &p.tags {
            let t = t.trim();
            if t.is_empty() {
                continue;
            }
            cx.report.inc("tags.total");
            rows.push(DRow {
                key: format!("tag:{}:{t}", p.id),
                person: key.clone(),
                id: None,
                data: RowData::Tag { tag: t.to_string() },
            });
        }
    }
    // every card not linked to a CRM contact has its own person (journaled, so an undo removes it)
    for &i in &card_ix {
        if items[i].person.is_none() {
            let key = format!("card:{}/{}", items[i].c.slug, items[i].uid);
            people.push(DPerson {
                key: key.clone(),
                id: None,
                scope: items[i].c.scope.clone(),
                description: String::new(),
                display_idx: card_meta[&i].1.clone(),
            });
            items[i].person = Some(key);
            cx.report.inc("people.card_only");
        }
    }
    cx.report.add("people.total", people.len() as u64);

    // ── C. diff against the target ─────────────────────────────────────────────────────────────────────────────────
    let mut ops: Vec<Op> = vec![];
    for (c, (name, comps)) in &colls {
        if !snap.collections.contains_key(c) {
            ops.push(Op::EnsureCollection {
                c: c.clone(),
                name: name.clone(),
                components: comps.clone(),
            });
            cx.report.inc(if c.book {
                "books.created"
            } else {
                "calendars.created"
            });
        } else if !c.book && snap.collections[c] != *comps {
            cx.report.inc("calendars.component_mismatch");
            cx.review(
                "component_mismatch",
                "calendar",
                &format!("{}/{}", c.scope, c.slug),
            );
        }
    }
    let mut mismatched: BTreeSet<CollRef> = BTreeSet::new();
    for (c, comps) in &snap.collections {
        if !c.book && colls.get(c).is_some_and(|(_, w)| w != comps) {
            mismatched.insert(c.clone());
        }
    }
    let _ = &source;
    // persons first (explicit ids), then the rest; the store keeps the order
    let mut person_ops: Vec<Op> = vec![];
    let mut person_state: BTreeMap<String, bool> = BTreeMap::new(); // key -> usable (the rows and cards may point at it)
    let mut explicit_taken: BTreeSet<i64> = snap.taken.person.clone();
    for p in &people {
        let pk = ("person".to_string(), p.key.clone());
        let new_hash = person_hash(&p.description);
        match snap.prov.get(&pk) {
            None => {
                if let Some((_, h)) = snap.legacy.get(&pk) {
                    person_ops.push(Op::Adopt {
                        kind: "person".into(),
                        key: p.key.clone(),
                        coll: None,
                        target_ref: snap.legacy[&pk].0.to_string(),
                        source_hash: new_hash.clone(),
                        target_hash: h.clone(),
                    });
                    cx.report.inc("people.adopted");
                    person_state.insert(p.key.clone(), true);
                    continue;
                }
                let mut id = p.id;
                if let Some(i) = id
                    && explicit_taken.contains(&i)
                {
                    cx.report.inc("people.id_not_preserved");
                    cx.review("id_not_preserved", "person", &p.key);
                    id = None;
                }
                if let Some(i) = id {
                    explicit_taken.insert(i);
                }
                person_ops.push(Op::UpsertPerson {
                    key: p.key.clone(),
                    id,
                    scope: p.scope.clone(),
                    description: p.description.clone(),
                    display_idx: p.display_idx.clone(),
                    expect: Expect::Absent,
                });
                cx.report.inc("people.created");
                person_state.insert(p.key.clone(), true);
            }
            Some(rec) => match snap.current.get(&pk) {
                None => {
                    cx.report.inc("people.deleted_in_target");
                    cx.review("deleted_in_target", "person", &p.key);
                    person_state.insert(p.key.clone(), false);
                }
                Some(cur) if *cur != rec.target_hash => {
                    cx.report.inc("people.changed_in_target");
                    cx.review("changed_in_target", "person", &p.key);
                    person_state.insert(p.key.clone(), true);
                }
                Some(cur) => {
                    person_state.insert(p.key.clone(), true);
                    if *cur == new_hash {
                        cx.report.inc("people.unchanged");
                    } else {
                        person_ops.push(Op::UpsertPerson {
                            key: p.key.clone(),
                            id: p.id,
                            scope: p.scope.clone(),
                            description: p.description.clone(),
                            display_idx: p.display_idx.clone(),
                            expect: Expect::Is(cur.clone()),
                        });
                        cx.report.inc("people.updated");
                    }
                }
            },
        }
    }
    ops.extend(person_ops);

    let mut out_by_coll: BTreeMap<CollRef, Vec<(String, String)>> = BTreeMap::new();
    let mut item_ops: Vec<Op> = vec![];
    let mut wanted: BTreeSet<(String, String)> = BTreeSet::new();
    for it in &items {
        let kind = if it.c.book { "card" } else { "object" };
        let cname = if it.c.book { "cards" } else { "objects" };
        let etag = eri_pim_core::etag(it.raw.as_bytes());
        out_by_coll
            .entry(it.c.clone())
            .or_default()
            .push((it.uid.clone(), etag.clone()));
        wanted.insert((kind.to_string(), it.key.clone()));
        if mismatched.contains(&it.c)
            || snap.writer.get(it.c.area()).map(String::as_str) == Some("pim")
        {
            continue;
        }
        let sh = hash_bytes(it.raw.as_bytes());
        let pk = (kind.to_string(), it.key.clone());
        let person = it
            .person
            .clone()
            .filter(|p| person_state.get(p).copied().unwrap_or(true));
        let put = |expect: Expect| Op::PutItem {
            c: it.c.clone(),
            key: it.key.clone(),
            uid: it.uid.clone(),
            href: it.href.clone(),
            raw: it.raw.clone().into_bytes(),
            source_hash: sh.clone(),
            person: person.clone(),
            expect,
        };
        match snap.prov.get(&pk) {
            None => match snap.items.get(&(it.c.clone(), it.uid.clone())) {
                None => {
                    item_ops.push(put(Expect::Absent));
                    cx.report.inc(&format!("{cname}.created"));
                }
                Some(ex) if ex.etag == etag => {
                    item_ops.push(Op::Adopt {
                        kind: kind.into(),
                        key: it.key.clone(),
                        coll: Some(it.c.clone()),
                        target_ref: ex.href.clone(),
                        source_hash: sh.clone(),
                        target_hash: etag.clone(),
                    });
                    cx.report.inc(&format!("{cname}.adopted"));
                }
                Some(_) => {
                    cx.report.inc(&format!("{cname}.uid_taken_native"));
                    cx.review("uid_taken_native", kind, &it.key);
                }
            },
            Some(rec) => match snap.current.get(&pk) {
                None => {
                    cx.report.inc(&format!("{cname}.deleted_in_target"));
                    cx.review("deleted_in_target", kind, &it.key);
                }
                Some(cur) if *cur != rec.target_hash => {
                    cx.report.inc(&format!("{cname}.changed_in_target"));
                    cx.review("changed_in_target", kind, &it.key);
                }
                Some(cur) => {
                    if *cur == etag {
                        cx.report.inc(&format!("{cname}.unchanged"));
                    } else {
                        item_ops.push(put(Expect::Is(cur.clone())));
                        cx.report.inc(&format!("{cname}.updated"));
                    }
                }
            },
        }
    }
    ops.extend(item_ops);

    let mut row_ops: Vec<Op> = vec![];
    for r in &rows {
        if !person_state.get(&r.person).copied().unwrap_or(false) {
            continue;
        }
        let kind = r.data.kind();
        let pk = (kind.to_string(), r.key.clone());
        wanted.insert(pk.clone());
        let h = r.data.hash();
        let counts = format!("{kind}s");
        match snap.prov.get(&pk) {
            None => {
                if let Some((id, cur)) = snap.legacy.get(&pk) {
                    row_ops.push(Op::Adopt {
                        kind: kind.into(),
                        key: r.key.clone(),
                        coll: None,
                        target_ref: id.to_string(),
                        source_hash: h.clone(),
                        target_hash: cur.clone(),
                    });
                    cx.report.inc(&format!("{counts}.adopted"));
                    continue;
                }
                let taken = match kind {
                    "note" => &snap.taken.note,
                    "interaction" => &snap.taken.interaction,
                    "reminder" => &snap.taken.reminder,
                    _ => &BTreeSet::new(),
                };
                let mut id = r.id;
                if id.is_some_and(|i| taken.contains(&i)) {
                    cx.report.inc(&format!("{counts}.id_not_preserved"));
                    cx.review("id_not_preserved", kind, &r.key);
                    id = None;
                }
                row_ops.push(Op::PutRow {
                    key: r.key.clone(),
                    person: r.person.clone(),
                    id,
                    data: r.data.clone(),
                    source_hash: h,
                    expect: Expect::Absent,
                });
                cx.report.inc(&format!("{counts}.created"));
            }
            Some(rec) => match snap.current.get(&pk) {
                None => {
                    cx.report.inc(&format!("{counts}.deleted_in_target"));
                    cx.review("deleted_in_target", kind, &r.key);
                }
                Some(cur) if *cur != rec.target_hash => {
                    cx.report.inc(&format!("{counts}.changed_in_target"));
                    cx.review("changed_in_target", kind, &r.key);
                }
                Some(cur) => {
                    if *cur == h || kind == "tag" {
                        cx.report.inc(&format!("{counts}.unchanged"));
                    } else {
                        row_ops.push(Op::PutRow {
                            key: r.key.clone(),
                            person: r.person.clone(),
                            id: r.id,
                            data: r.data.clone(),
                            source_hash: h,
                            expect: Expect::Is(cur.clone()),
                        });
                        cx.report.inc(&format!("{counts}.updated"));
                    }
                }
            },
        }
    }
    ops.extend(row_ops);

    // an area that was cut over belongs to the native service: nothing is planned for it
    for area in ["contacts", "calendar"] {
        if snap.writer.get(area).map(String::as_str) == Some("pim") {
            let before = ops.len();
            ops.retain(|o| {
                let a = match o {
                    Op::EnsureCollection { c, .. }
                    | Op::PutItem { c, .. }
                    | Op::RemoveItem { c, .. } => c.area(),
                    Op::Adopt { coll: Some(c), .. } => c.area(),
                    _ => "contacts",
                };
                a != area
            });
            cx.report.add(
                &format!("area.cut_over.{area}"),
                (before - ops.len()) as u64 + 1,
            );
        }
    }

    // what the importer made and the source no longer has
    let mut gone: Vec<(&(String, String), &eri_pim_store::import::ProvRec)> = snap
        .prov
        .iter()
        .filter(|(k, _)| matches!(k.0.as_str(), "card" | "object") && !wanted.contains(*k))
        .collect();
    gone.sort_by(|a, b| a.0.cmp(b.0));
    for (k, rec) in gone {
        let cname = if k.0 == "card" { "cards" } else { "objects" };
        cx.report.inc(&format!("{cname}.missing_in_source"));
        if !opt.prune {
            continue;
        }
        let (Some(c), Some(cur)) = (&rec.coll, snap.current.get(k)) else {
            continue;
        };
        if *cur != rec.target_hash {
            cx.report.inc(&format!("{cname}.changed_in_target"));
            cx.review("changed_in_target", &k.0, &k.1);
            continue;
        }
        ops.push(Op::RemoveItem {
            c: c.clone(),
            key: k.1.clone(),
            href: rec.target_ref.clone(),
            expect_etag: cur.clone(),
        });
        cx.report.inc(&format!("{cname}.removed"));
    }

    // ── D. the report ───────────────────────────────────────────────────────────────────────────────────────────────
    let expected = out_by_coll.clone();
    for (c, mut v) in out_by_coll {
        v.sort();
        let uids: Vec<&str> = v.iter().map(|x| x.0.as_str()).collect();
        let pairs: Vec<String> = v.iter().map(|x| format!("{}={}", x.0, x.1)).collect();
        cx.report.collections.push(CollReport {
            id: opaque(
                "c",
                &opt.salt,
                &format!("{}/{}/{}", c.scope, c.slug, c.book),
            ),
            book: c.book,
            items_in: coll_in.get(&c).copied().unwrap_or(0),
            items_out: v.len() as u64,
            uid_set: sha_hex(&uids),
            content: sha_hex(&pairs.iter().map(String::as_str).collect::<Vec<_>>()),
        });
    }
    cx.report.add("ops.total", ops.len() as u64);
    let plan_hash = hash_bytes(&serde_json::to_vec(&(&ops, &cx.reviews)).unwrap_or_default());
    cx.report.plan_hash = plan_hash.clone();
    let targets: Vec<CollRef> = colls.keys().cloned().collect();
    Plan {
        ops,
        reviews: cx.reviews,
        report: cx.report,
        plan_hash,
        targets,
        expected,
        archive,
    }
}

/// The outcome of comparing what a fresh plan expects with what the target holds (run it AFTER an apply, with a new snapshot).
#[derive(Debug, Clone, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct Verify {
    pub ok: bool,
    pub expected_items: u64,
    /// items present with exactly the expected bytes
    pub matching_items: u64,
    pub missing_items: u64,
    pub different_items: u64,
    /// per collection: the aggregate hash of the expected (uid, etag) pairs equals the target's
    pub collections_equal: u64,
    pub collections_total: u64,
    /// the plan still has writes to do (an import that is complete has none)
    pub pending_ops: u64,
    /// records edited in pim since the import (not an error: reported)
    pub changed_in_target: u64,
}

/// Counts and checksums, source against target: for every collection the sorted (UID, ETag) pairs the source would store
/// against what the target holds under those UIDs.
pub fn verify(plan: &Plan, snap: &Snapshot) -> Verify {
    let mut v = Verify::default();
    for (c, exp) in &plan.expected {
        if snap.writer.get(c.area()).map(String::as_str) == Some("pim") {
            continue;
        }
        v.collections_total += 1;
        let mut found: Vec<String> = vec![];
        let mut want: Vec<String> = vec![];
        for (uid, etag) in exp {
            v.expected_items += 1;
            want.push(format!("{uid}={etag}"));
            match snap.items.get(&(c.clone(), uid.clone())) {
                None => v.missing_items += 1,
                Some(i) if i.etag == *etag => {
                    v.matching_items += 1;
                    found.push(format!("{uid}={}", i.etag));
                }
                Some(i) => {
                    v.different_items += 1;
                    found.push(format!("{uid}={}", i.etag));
                }
            }
        }
        want.sort();
        found.sort();
        if want == found {
            v.collections_equal += 1;
        }
    }
    v.pending_ops = plan.ops.len() as u64;
    v.changed_in_target = plan
        .report
        .counts
        .iter()
        .filter(|(k, _)| k.ends_with(".changed_in_target"))
        .map(|(_, n)| *n)
        .sum();
    v.ok = v.missing_items == 0
        && v.different_items == 0
        && v.collections_equal == v.collections_total
        && v.pending_ops == 0;
    v
}
