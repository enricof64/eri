// SPDX-License-Identifier: MPL-2.0
//! Connectors -> bundle -> plan -> (simulated apply) -> second plan: what the importer decides, on invented fixtures.
mod support;

use eri_pim_import::plan::{Options, build_plan, verify};
use eri_pim_import::transport::Method;
use eri_pim_store::import::{Op, Snapshot};
use support::*;

fn plan_of(snap: &Snapshot) -> eri_pim_import::Plan {
    let (b1, b2, _, _) = pull_all();
    build_plan(
        &[b1, b2],
        &mapping(),
        snap,
        &Options {
            salt: "s".into(),
            default_cc: "39".into(),
            dry_run: true,
            prune: false,
            ..Default::default()
        },
    )
}

fn count(p: &eri_pim_import::Plan, k: &str) -> u64 {
    p.report.counts.get(k).copied().unwrap_or(0)
}

#[test]
fn connectors_only_read_and_only_on_their_own_origin() {
    let (_, _, dav, crm) = pull_all();
    for (m, url) in dav.log.borrow().iter() {
        assert!(matches!(m, Method::Propfind | Method::Report), "{m:?}");
        assert!(url.starts_with(ORIGIN));
    }
    for (m, url) in crm.log.borrow().iter() {
        assert_eq!(*m, Method::Get);
        assert!(url.starts_with(CRM_ORIGIN));
    }
    assert!(dav.log.borrow().len() > 10 && crm.log.borrow().len() > 10);
}

#[test]
fn the_plan_counts_what_the_fixtures_hold() {
    let p = plan_of(&Snapshot::default());
    // cards: 6 + 1 big in `main`, 2 in `extra` (one repeats a UID of `main`)
    assert_eq!(count(&p, "cards.in"), 9);
    assert_eq!(count(&p, "cards.duplicate_uid"), 1);
    assert_eq!(
        count(&p, "cards.rejected.pim.unsupported_version"),
        1,
        "vCard 2.1"
    );
    assert_eq!(count(&p, "cards.rejected.pim.missing_uid"), 1);
    // the fake avatar is dropped, the inline photo kept, the 300 KB one dropped and reviewed
    assert_eq!(count(&p, "photos.placeholder_dropped"), 1);
    assert_eq!(count(&p, "photos.inline_kept"), 1);
    assert_eq!(count(&p, "photos.too_large_dropped"), 1);
    assert_eq!(
        count(&p, "photos.crm_avatar_dropped"),
        4,
        "every CRM contact had a placeholder avatar URL"
    );
    // the generated birthday calendar is derived data: skipped
    assert_eq!(count(&p, "collections.skipped_derived"), 1);
    // mixed calendar: events and tasks split, the journal skipped, METHOD and inline attachment stripped
    assert_eq!(count(&p, "objects.skipped_journal"), 1);
    assert_eq!(count(&p, "objects.method_stripped"), 1);
    assert_eq!(count(&p, "objects.attach_stripped"), 1);
    assert_eq!(
        count(&p, "objects.tasks"),
        2,
        "one in the mixed calendar, one in the shared task list"
    );
    assert_eq!(count(&p, "objects.with_attendees"), 4);
    assert_eq!(count(&p, "objects.with_rrule"), 1);
    assert_eq!(count(&p, "objects.with_alarm"), 1);
    assert_eq!(count(&p, "objects.with_tzid"), 1);
    assert_eq!(count(&p, "objects.all_day"), 1);
}

#[test]
fn people_links_birthdays_and_notes() {
    let p = plan_of(&Snapshot::default());
    assert_eq!(count(&p, "people.crm_in"), 4);
    assert_eq!(
        count(&p, "people.linked"),
        3,
        "anna and clara by uuid, bruno by a shared key"
    );
    assert_eq!(count(&p, "people.crm_only"), 1);
    assert_eq!(count(&p, "review.crm_only_contact"), 1);
    // the card has a birthday: it wins; bruno's card has none: the CRM fills it; dario has his own and no CRM contact
    assert_eq!(count(&p, "bday.filled_from_crm"), 1);
    // the yearly reminder on the birthday date repeats the birthday: not imported; the one-time reminder is
    assert_eq!(count(&p, "reminders.birthday_duplicate_skipped"), 1);
    assert_eq!(count(&p, "reminders.total"), 1);
    // notes: only the two with the fact marker are classified; the WhatsApp one without it is to_review like the other plain one
    assert_eq!(count(&p, "notes.total"), 4);
    assert_eq!(count(&p, "notes.to_review"), 2);
    assert_eq!(count(&p, "notes.sensitive"), 1);
    assert_eq!(count(&p, "notes.ordinary"), 1);
    assert_eq!(count(&p, "notes.messaging_mention"), 1);
    // ids are the CRM's
    let ids: Vec<i64> = p
        .ops
        .iter()
        .filter_map(|o| {
            if let Op::UpsertPerson { id: Some(i), .. } = o {
                Some(*i)
            } else {
                None
            }
        })
        .collect();
    assert_eq!(ids, vec![1, 2, 3, 7]);
    // the unmapped owner is reviewed, never silently imported
    let (b1, b2, _, _) = pull_all();
    let mut m = mapping();
    m.owners.clear();
    let q = build_plan(&[b1, b2], &m, &Snapshot::default(), &Options::default());
    assert!(
        q.report
            .counts
            .get("collections.unmapped")
            .copied()
            .unwrap_or(0)
            == 2
    );
}

#[test]
fn a_second_run_changes_nothing() {
    let mut snap = Snapshot::default();
    let first = plan_of(&snap);
    assert!(first.ops.len() > 25);
    apply_to_snapshot(&mut snap, &first.ops);
    let second = plan_of(&snap);
    assert!(
        second.ops.is_empty(),
        "second run planned {} writes",
        second.ops.len()
    );
    assert_eq!(
        count(&second, "cards.created")
            + count(&second, "objects.created")
            + count(&second, "notes.created"),
        0
    );
    assert!(count(&second, "cards.unchanged") > 0 && count(&second, "objects.unchanged") > 0);
    assert_eq!(
        first.plan_hash,
        plan_of(&Snapshot::default()).plan_hash,
        "the plan is deterministic"
    );
    let v = verify(&second, &snap);
    assert!(v.ok, "{v:?}");
    assert_eq!(v.missing_items, 0);
}

#[test]
fn an_edit_made_in_pim_is_never_overwritten() {
    let mut snap = Snapshot::default();
    let first = plan_of(&snap);
    apply_to_snapshot(&mut snap, &first.ops);
    // somebody edited Anna's card in pim
    let key = snap
        .prov
        .keys()
        .find(|k| k.0 == "card" && k.1.ends_with("uid-anna"))
        .unwrap()
        .clone();
    snap.current.insert(key.clone(), "\"edited\"".into());
    // and deleted one event
    let ekey = snap
        .prov
        .keys()
        .find(|k| k.0 == "object" && k.1.ends_with("ev-plain"))
        .unwrap()
        .clone();
    snap.current.remove(&ekey);
    let second = plan_of(&snap);
    assert!(second.ops.is_empty());
    assert_eq!(count(&second, "cards.changed_in_target"), 1);
    assert_eq!(count(&second, "objects.deleted_in_target"), 1);
    assert_eq!(second.report.reviews.get("changed_in_target"), Some(&1));
}

#[test]
fn a_changed_source_updates_only_what_changed_and_prune_removes_what_is_gone() {
    let mut snap = Snapshot::default();
    let first = plan_of(&snap);
    apply_to_snapshot(&mut snap, &first.ops);
    let (mut b1, b2, _, _) = pull_all();
    // one event edited at the source, one removed
    for c in b1
        .collections
        .iter_mut()
        .filter(|c| !c.book && c.name == "Personal")
    {
        c.items
            .iter_mut()
            .find(|i| i.raw.contains("ev-plain"))
            .unwrap()
            .raw = event("ev-plain", "Plain lunch, moved", "");
        c.items.retain(|i| !i.raw.contains("td-1"));
    }
    let opt = Options {
        prune: true,
        salt: "s".into(),
        default_cc: "39".into(),
        dry_run: true,
        ..Default::default()
    };
    let p = build_plan(&[b1.clone(), b2.clone()], &mapping(), &snap, &opt);
    assert_eq!(count(&p, "objects.updated"), 1);
    assert_eq!(count(&p, "objects.removed"), 1);
    assert_eq!(count(&p, "objects.created"), 0);
    let q = build_plan(
        &[b1, b2],
        &mapping(),
        &snap,
        &Options {
            prune: false,
            ..opt
        },
    );
    assert_eq!(count(&q, "objects.missing_in_source"), 1);
    assert_eq!(count(&q, "objects.removed"), 0);
}

#[test]
fn records_already_in_the_target_after_a_rebuild_are_adopted_not_duplicated() {
    // the journal is lost (a restored mirror) but the data is there
    let mut snap = Snapshot::default();
    let first = plan_of(&snap);
    apply_to_snapshot(&mut snap, &first.ops);
    snap.prov.clear();
    snap.current.clear();
    let p = plan_of(&snap);
    assert!(
        !p.ops.iter().any(|o| matches!(o, Op::PutItem { .. })),
        "nothing is written again"
    );
    assert!(count(&p, "cards.adopted") > 0 && count(&p, "objects.adopted") > 0);
}

#[test]
fn a_contact_whose_card_has_the_name_written_differently_is_linked_not_duplicated() {
    let (mut b1, b2, _, _) = pull_all();
    for c in b1.collections.iter_mut().filter(|c| c.book) {
        for i in c.items.iter_mut().filter(|i| i.raw.contains("uid-bruno")) {
            i.raw = i.raw.replace("FN:Bruno Bianchi", "FN:Bianchi Bruno Maria");
        }
    }
    let p = build_plan(
        &[b1, b2],
        &mapping(),
        &Snapshot::default(),
        &Options {
            default_cc: "39".into(),
            ..Default::default()
        },
    );
    assert_eq!(count(&p, "people.linked"), 3);
    assert_eq!(count(&p, "people.name_differs"), 1);
    assert_eq!(
        count(&p, "people.crm_only"),
        1,
        "only the contact with no card at all"
    );
}

#[test]
fn several_cards_that_could_be_the_contact_are_reviewed_and_no_card_is_made() {
    let (mut b1, b2, _, _) = pull_all();
    let shared = |uid: &str, who: &str| {
        vcard(
            uid,
            who,
            "Landline",
            "+39 345 000 0006",
            &format!("{who}@example.test"),
            "",
        )
    };
    b1.collections
        .iter_mut()
        .find(|c| c.book && c.name == "Main")
        .unwrap()
        .items
        .extend([
            eri_pim_import::bundle::SrcItem {
                id: "l1.vcf".into(),
                etag: None,
                raw: shared("uid-l1", "Lia"),
            },
            eri_pim_import::bundle::SrcItem {
                id: "l2.vcf".into(),
                etag: None,
                raw: shared("uid-l2", "Leo"),
            },
        ]);
    let p = build_plan(
        &[b1, b2],
        &mapping(),
        &Snapshot::default(),
        &Options {
            default_cc: "39".into(),
            ..Default::default()
        },
    );
    assert_eq!(count(&p, "people.ambiguous_match"), 1);
    assert_eq!(
        count(&p, "people.crm_only"),
        0,
        "no second card for an ambiguous contact"
    );
    assert!(
        !p.ops
            .iter()
            .any(|o| matches!(o, Op::UpsertPerson { key, .. } if key == "crm:7"))
    );
}

#[test]
fn nothing_is_planned_for_an_area_that_was_cut_over() {
    let mut snap = Snapshot::default();
    let first = plan_of(&snap);
    apply_to_snapshot(&mut snap, &first.ops);
    snap.writer.insert("calendar".into(), "pim".into());
    let (mut b1, b2, _, _) = pull_all();
    for c in b1.collections.iter_mut().filter(|c| c.name == "Personal") {
        c.items
            .iter_mut()
            .find(|i| i.raw.contains("ev-plain"))
            .unwrap()
            .raw = event("ev-plain", "moved", "");
    }
    let p = build_plan(&[b1, b2], &mapping(), &snap, &Options::default());
    assert!(p.ops.is_empty());
    assert!(count(&p, "area.cut_over.calendar") > 0);
}

fn dated(uid: &str, day: &str, rrule: &str) -> String {
    format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:{day}T100000Z\r\nDTEND:{day}T110000Z\r\n{rrule}SUMMARY:Invented {uid}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
}

#[test]
fn old_events_go_to_the_archive_and_series_that_continue_are_kept_and_marked() {
    use eri_pim_import::bundle::{Bundle, SourceKind, SrcCollection, SrcItem};
    // now = 2026-12-23: 29 days ago = 2026-11-24, 31 days = 2026-11-22, 400 days = 2025-11-18
    let items = [
        ("d29", dated("d29", "20261124", "")),
        ("d31", dated("d31", "20261122", "")),
        ("d400", dated("d400", "20251118", "")),
        (
            "weekly-on",
            dated("weekly-on", "20251118", "RRULE:FREQ=WEEKLY\r\n"),
        ),
        (
            "weekly-done",
            dated(
                "weekly-done",
                "20251118",
                "RRULE:FREQ=WEEKLY;UNTIL=20251201T000000Z\r\n",
            ),
        ),
        ("future", dated("future", "20270105", "")),
    ];
    let mut b = Bundle::new("src-a", SourceKind::Dav, "2026-12-23T00:00:00Z");
    b.collections.push(SrcCollection {
        key: "/dav/calendars/alice/work/".into(),
        owner: "alice".into(),
        name: "Work".into(),
        book: false,
        components: vec!["VEVENT".into()],
        items: items
            .iter()
            .map(|(id, raw)| SrcItem {
                id: id.to_string(),
                etag: None,
                raw: raw.clone(),
            })
            .collect(),
    });
    let opt = Options {
        window_days: Some(30),
        now: "2026-12-23T00:00:00Z".into(),
        ..Default::default()
    };
    let p = build_plan(&[b.clone()], &mapping(), &Snapshot::default(), &opt);
    let kept: Vec<String> = p
        .ops
        .iter()
        .filter_map(|o| {
            if let Op::PutItem { uid, .. } = o {
                Some(uid.clone())
            } else {
                None
            }
        })
        .collect();
    assert_eq!(kept.len(), 3, "{kept:?}");
    for u in ["d29", "weekly-on", "future"] {
        assert!(kept.iter().any(|k| k == u), "{u} must be imported");
    }
    assert_eq!(
        count(&p, "objects.archived"),
        3,
        "31 days, 400 days, a series that ended long ago"
    );
    assert_eq!(
        count(&p, "objects.series_kept_started_before_window"),
        1,
        "the open series that began 400 days ago is kept and marked"
    );
    assert_eq!(count(&p, "objects.no_scheduling"), 3);
    // the archive holds the bytes as served, under names that are hashes
    assert_eq!(p.archive.len(), 3);
    assert!(
        p.archive
            .iter()
            .all(|(n, _)| n.len() == 20 && n.ends_with(".ics") && !n.contains("d4"))
    );
    assert!(
        p.archive.iter().any(|(_, raw)| raw.contains("UID:d31\r\n"))
            && p.archive.iter().all(|(_, raw)| !raw.contains("UID:d29"))
    );
    // no window = everything is imported
    let all = build_plan(
        &[b],
        &mapping(),
        &Snapshot::default(),
        &Options {
            window_days: None,
            ..Default::default()
        },
    );
    assert!(all.archive.is_empty() && count(&all, "objects.archived") == 0);
}
