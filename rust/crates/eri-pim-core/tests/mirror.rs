// SPDX-License-Identifier: MPL-2.0
//! The plain-file mirror: export then rebuild gives back the same bytes; the files can be damaged and say so.
mod common;
use common::corpus;
use eri_pim_core::mirror::{self, CollKind, Collection, File, Item, Tree};
use eri_pim_core::{etag, ical, vcard};

fn tree() -> Tree {
    let mut book = Vec::new();
    let mut events = Vec::new();
    let mut tasks = Vec::new();
    for (name, raw) in corpus() {
        if name.starts_with("card_") {
            let uid = vcard::parse(&raw)
                .unwrap()
                .index("39")
                .uid
                .unwrap_or_else(|| format!("generated-{name}"));
            book.push(Item {
                href: format!("{uid}.vcf"),
                uid,
                raw,
            });
        } else if name.starts_with("todo_") {
            let uid = ical::parse(&raw).unwrap().index().unwrap().uid;
            tasks.push(Item {
                href: format!("{uid}.ics"),
                uid,
                raw,
            });
        } else {
            let uid = ical::parse(&raw).unwrap().index().unwrap().uid;
            events.push(Item {
                href: format!("{uid}.ics"),
                uid,
                raw,
            });
        }
    }
    // a hostile href: path separators, spaces, a dot-file, an emoji
    let raw = corpus()
        .into_iter()
        .find(|(n, _)| n == "card_v3_ios.vcf")
        .unwrap()
        .1;
    book.push(Item {
        href: "../.hidden name/ü🎉 ?.vcf".into(),
        uid: "hostile-1".into(),
        raw,
    });
    for v in [&mut book, &mut events, &mut tasks] {
        v.sort_by(|a, b| a.href.cmp(&b.href));
    }
    let coll = |kind, slug: &str, name: &str, comps: &[&str], items| Collection {
        kind,
        slug: slug.into(),
        display_name: name.into(),
        owner_scope: "alice".into(),
        color: Some("#3366CC".into()),
        components: comps.iter().map(|s| s.to_string()).collect(),
        shared: slug == "family",
        sync_seq: 42,
        items,
    };
    Tree {
        generated_at: "2026-12-23T00:00:00Z".into(),
        collections: vec![
            coll(CollKind::AddressBook, "family", "Family", &[], book),
            coll(CollKind::Calendar, "home", "Home", &["VEVENT"], events),
            coll(CollKind::Calendar, "tasks", "Tasks", &["VTODO"], tasks),
        ],
        brain_data: vec![(
            "alice".into(),
            serde_json::json!({"notes": [{"id": 7, "person_id": 3, "body": "invented note", "sensitivity": "ordinary"}],
                               "reminders": [{"id": 1, "title": "Call back", "initial_date": "2026-12-30"}]}),
        )],
    }
}

#[test]
fn export_then_rebuild_gives_back_the_same_data() {
    let t = tree();
    let files = mirror::export(&t).unwrap();
    // deterministic
    assert_eq!(files, mirror::export(&t).unwrap());
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(back, t);
    assert_eq!(
        rep,
        mirror::Report {
            restored: files
                .iter()
                .filter(|f| f.path.ends_with(".vcf") && !f.path.contains("_all.")
                    || f.path.ends_with(".ics") && !f.path.contains("_all."))
                .count(),
            ..Default::default()
        }
    );
    assert_eq!(
        rep.restored,
        t.collections.iter().map(|c| c.items.len()).sum::<usize>()
    );
}

#[test]
fn zip_and_disk_round_trip() {
    let t = tree();
    let files = mirror::export(&t).unwrap();
    let z = mirror::to_zip(&files).unwrap();
    assert_eq!(
        z,
        mirror::to_zip(&files).unwrap(),
        "same tree, same zip bytes"
    );
    let (back, _) = mirror::rebuild(&mirror::from_zip(&z).unwrap(), false).unwrap();
    assert_eq!(back, t);

    let dir = std::env::temp_dir().join(format!("eri-pim-mirror-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    assert_eq!(mirror::apply(&dir, &files).unwrap(), files.len());
    assert_eq!(
        mirror::apply(&dir, &files).unwrap(),
        0,
        "a second pass touches nothing"
    );
    let (back, _) = mirror::rebuild(&mirror::read_dir(&dir).unwrap(), false).unwrap();
    assert_eq!(back, t);
    // nothing but the files themselves (no temporary names left behind) and no path escapes the root
    for f in mirror::read_dir(&dir).unwrap() {
        assert!(
            !f.path.contains("tmp-") && !f.path.starts_with(".."),
            "{}",
            f.path
        );
    }
    // removing a card removes its file; the combined file is refreshed
    let mut t2 = t.clone();
    t2.collections[0].items.pop();
    let files2 = mirror::export(&t2).unwrap();
    mirror::apply(&dir, &files2).unwrap();
    assert_eq!(mirror::read_dir(&dir).unwrap(), files2);
    let _ = std::fs::remove_dir_all(&dir);
}

#[test]
fn the_files_open_without_eri() {
    let files = mirror::export(&tree()).unwrap();
    let get = |p: &str| {
        files
            .iter()
            .find(|f| f.path == p)
            .unwrap_or_else(|| panic!("{p}"))
            .bytes
            .clone()
    };
    // the combined contact file is every card back to back: it parses card by card
    let all = String::from_utf8(get("addressbooks/family/_all.vcf")).unwrap();
    assert_eq!(
        all.matches("BEGIN:VCARD").count(),
        tree().collections[0].items.len()
    );
    // the combined calendar is ONE valid calendar holding every event, with each time zone once
    let all = get("calendars/home/_all.ics");
    let cal = ical::parse(&all).expect("the combined calendar parses");
    let text = String::from_utf8(all).unwrap();
    assert_eq!(text.matches("BEGIN:VTIMEZONE").count(), 1);
    assert_eq!(
        cal.root
            .children
            .iter()
            .filter(|c| c.name == "VEVENT")
            .count(),
        text.matches("BEGIN:VEVENT").count()
    );
    assert!(text.contains("UID:ev-0004@example.test") && text.contains("RECURRENCE-ID"));
    // a README tells a person what to do
    assert!(
        String::from_utf8(get("README.txt"))
            .unwrap()
            .contains("do not need ERI")
    );
    // every file name is portable
    for f in &files {
        assert!(
            f.path
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || "/._@+=-~".contains(c)),
            "{}",
            f.path
        );
    }
}

#[test]
fn damage_is_reported_never_silent() {
    let files = mirror::export(&tree()).unwrap();
    let pick = |ext: &str| {
        files
            .iter()
            .position(|f| {
                f.path.starts_with("addressbooks/family/")
                    && f.path.ends_with(ext)
                    && !f.path.contains("_all.")
            })
            .unwrap()
    };

    // edited by hand: skipped by default, imported with accept_edited
    let mut f = files.clone();
    let i = pick(".vcf");
    let edited_path = f[i].path.clone();
    // keep the card well-formed: put the edit before END
    let s = String::from_utf8(files[i].bytes.clone())
        .unwrap()
        .replace("END:VCARD", "X-EDITED:yes\r\nEND:VCARD");
    f[i].bytes = s.into_bytes();
    let (t, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(rep.edited, vec![edited_path.clone()]);
    assert_eq!(
        t.collections[0].items.len(),
        tree().collections[0].items.len() - 1
    );
    let (t, rep) = mirror::rebuild(&f, true).unwrap();
    assert_eq!(rep.edited, vec![edited_path]);
    assert_eq!(
        t.collections[0].items.len(),
        tree().collections[0].items.len()
    );

    // a file deleted, a file corrupted, a stray file
    let mut f = files.clone();
    let gone = f.remove(pick(".vcf")).path;
    let j = pick(".vcf");
    f[j].bytes = b"garbage".to_vec();
    let bad = f[j].path.clone();
    f.push(File {
        path: "addressbooks/family/dropped-in.vcf".into(),
        bytes: files[pick(".vcf")].bytes.clone(),
    });
    let (_, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(rep.missing, vec![gone]);
    assert_eq!(rep.unparsable, vec![bad]);
    assert_eq!(
        rep.orphans,
        vec!["addressbooks/family/dropped-in.vcf".to_string()]
    );

    // no manifest at all is an error, not an empty restore
    let f: Vec<File> = files
        .iter()
        .filter(|f| f.path != "manifest.json")
        .cloned()
        .collect();
    assert!(mirror::rebuild(&f, false).is_err());
    // a path that tries to leave the root is refused when writing
    let evil = [File {
        path: "../escape".into(),
        bytes: vec![],
    }];
    assert!(mirror::apply(&std::env::temp_dir(), &evil).is_err());
}

#[test]
fn the_etag_is_a_hash_of_the_bytes() {
    assert_eq!(etag(b"a"), etag(b"a"));
    assert_ne!(etag(b"a"), etag(b"b"));
    assert!(etag(b"a").starts_with('"') && etag(b"a").len() == 66);
}
