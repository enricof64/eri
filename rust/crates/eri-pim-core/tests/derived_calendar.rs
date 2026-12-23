// SPDX-License-Identifier: MPL-2.0
//! The derived special-dates calendar in the plain-file mirror: exported with the others (its `.ics` files and `_all.ics`),
//! never restored by `rebuild` (it is generated again from the cards), and reported, not silently dropped.
use eri_pim_core::mirror::{self, CollKind, Collection, DERIVED_CALENDAR_SLUG, Item, Tree};
use eri_pim_core::model::Source;

fn event(uid: &str) -> Item {
    let raw = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ERI//PIM special dates//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20260101T000000Z\r\n\
DTSTART;VALUE=DATE:19850314\r\nDTEND;VALUE=DATE:19850315\r\nRRULE:FREQ=YEARLY\r\nSUMMARY:Birthday: Daria Neri\r\nTRANSP:TRANSPARENT\r\n\
X-ERI-NO-SCHEDULING:TRUE\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    .into_bytes();
    Item {
        href: format!("{uid}.ics"),
        uid: uid.into(),
        person_id: None,
        raw,
    }
}

fn calendar(slug: &str, source: Source, items: Vec<Item>) -> Collection {
    Collection {
        kind: CollKind::Calendar,
        slug: slug.into(),
        display_name: "Birthdays and special dates".into(),
        owner_scope: "enrico".into(),
        color: None,
        components: vec!["VEVENT".into()],
        shared: false,
        acl: vec![],
        source,
        sync_seq: 3,
        items,
    }
}

fn tree(cols: Vec<Collection>) -> Tree {
    Tree {
        generated_at: "2026-12-23T10:00:00Z".into(),
        collections: cols,
        brain_data: vec![],
    }
}

#[test]
fn the_derived_calendar_is_in_the_files_and_not_in_the_rebuilt_tree() {
    let normal = calendar("calendar", Source::Native, vec![event("ev-1")]);
    let derived = calendar(
        DERIVED_CALENDAR_SLUG,
        Source::Import,
        vec![event("birthday-1"), event("birthday-2")],
    );
    let files = mirror::export(&tree(vec![normal.clone(), derived])).unwrap();
    let paths: Vec<&str> = files.iter().map(|f| f.path.as_str()).collect();
    for p in [
        "calendars/enrico/special-dates/birthday-1.ics",
        "calendars/enrico/special-dates/birthday-2.ics",
        "calendars/enrico/special-dates/_all.ics",
        "calendars/enrico/special-dates/manifest.json",
    ] {
        assert!(paths.contains(&p), "{p} is in the mirror");
    }
    let all = files
        .iter()
        .find(|f| f.path.ends_with("special-dates/_all.ics"))
        .unwrap();
    let all = String::from_utf8(all.bytes.clone()).unwrap();
    assert_eq!(
        all.matches("BEGIN:VEVENT").count(),
        2,
        "both events in the combined file"
    );
    assert!(!all.contains("ATTENDEE"));

    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(
        back.collections,
        vec![normal],
        "only the stored calendar comes back"
    );
    assert_eq!(rep.restored, 1);
    assert_eq!(
        rep.derived_skipped,
        vec!["calendars/enrico/special-dates".to_string()]
    );
    assert!(rep.orphans.is_empty() && rep.missing.is_empty() && rep.edited.is_empty());
    // exporting what was rebuilt gives the files without the derived part; the generator adds it again from the cards
    let again = mirror::export(&back).unwrap();
    assert!(!again.iter().any(|f| f.path.contains("special-dates")));
}

#[test]
fn a_collection_a_person_made_with_that_slug_is_restored_like_any_other() {
    let mine = calendar(DERIVED_CALENDAR_SLUG, Source::Native, vec![event("mine-1")]);
    let files = mirror::export(&tree(vec![mine.clone()])).unwrap();
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(back.collections, vec![mine]);
    assert!(rep.derived_skipped.is_empty());
}

#[test]
fn the_export_is_deterministic_with_the_derived_calendar() {
    let t = tree(vec![calendar(
        DERIVED_CALENDAR_SLUG,
        Source::Import,
        vec![event("birthday-1")],
    )]);
    assert_eq!(mirror::export(&t).unwrap(), mirror::export(&t).unwrap());
    let z = mirror::to_zip(&mirror::export(&t).unwrap()).unwrap();
    assert_eq!(mirror::from_zip(&z).unwrap(), mirror::export(&t).unwrap());
}
