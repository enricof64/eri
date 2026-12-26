// SPDX-License-Identifier: MPL-2.0
//! The plain-file mirror: export then rebuild gives back the same bytes; the files can be damaged and say so.
mod common;
use common::corpus;
use eri_pim_core::mirror::{self, CollKind, Collection, File, Item, Tree};
use eri_pim_core::model::{
    Acl, BrainData, Frequency, Interaction, Person, PersonKind, PersonNote, PersonTag, Reminder,
    Role, Sensitivity, Source,
};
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
                href: format!("{}.vcf", uid.replace('@', "-")),
                uid,
                person_id: Some(book.len() as i64 + 1),
                raw,
            });
        } else if name.starts_with("todo_") {
            let uid = ical::parse(&raw).unwrap().index().unwrap().uid;
            tasks.push(Item {
                href: format!("{}.ics", uid.replace('@', "-")),
                uid,
                person_id: None,
                raw,
            });
        } else {
            let uid = ical::parse(&raw).unwrap().index().unwrap().uid;
            events.push(Item {
                href: format!("{}.ics", uid.replace('@', "-")),
                uid,
                person_id: None,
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
        person_id: None,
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
        acl: if slug == "family" {
            vec![Acl {
                user_id: "bob".into(),
                role: Role::Write,
            }]
        } else {
            vec![]
        },
        source: if slug == "tasks" {
            Source::Import
        } else {
            Source::Native
        },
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
        brain_data: vec![BrainData {
            scope: "alice".into(),
            persons: vec![Person {
                id: 3,
                owner_scope: "alice".into(),
                kind: PersonKind::External,
                display_name_idx: "clara verdi".into(),
                description: "Neighbour".into(),
                brain_user_id: None,
                legacy_ref: Some("ext:3".into()),
                deleted_at: None,
            }],
            notes: vec![PersonNote {
                id: 7,
                person_id: 3,
                body: "invented note".into(),
                sensitivity: Sensitivity::ToReview,
                favorited: false,
                legacy_ref: None,
                created_at: "2026-12-01T10:00:00Z".into(),
                updated_at: "2026-12-01T10:00:00Z".into(),
            }],
            interactions: vec![Interaction {
                id: 4,
                person_id: 3,
                summary: "Coffee".into(),
                description: String::new(),
                happened_at: "2026-12-02".into(),
                kind: "meeting".into(),
                legacy_ref: None,
            }],
            reminders: vec![Reminder {
                id: 1,
                person_id: 3,
                title: "Call back".into(),
                initial_date: "2026-12-30".into(),
                frequency_type: Frequency::OneTime,
                frequency_number: 1,
                next_expected_date: Some("2026-12-30".into()),
                legacy_ref: None,
            }],
            tags: vec![PersonTag {
                person_id: 3,
                tag: "notifica-compleanno".into(),
            }],
            ..BrainData::default()
        }],
    }
}

#[test]
fn export_then_rebuild_gives_back_the_same_data() {
    let t = tree();
    let files = mirror::export(&t).unwrap();
    // deterministic
    assert_eq!(files, mirror::export(&t).unwrap());
    let (back, rep) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(
        back, t,
        "every stored byte, share, source, person link and Brain datum comes back"
    );
    assert_eq!(
        rep,
        mirror::Report {
            restored: t.collections.iter().map(|c| c.items.len()).sum(),
            ..Default::default()
        }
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
    let t = tree();
    let files = mirror::export(&t).unwrap();
    let get = |p: &str| {
        files
            .iter()
            .find(|f| f.path == p)
            .unwrap_or_else(|| panic!("{p}"))
            .bytes
            .clone()
    };
    // every card file is a vCard 4.0 that says the same as the card the client sent
    let book = &t.collections[0];
    let mut v3 = 0;
    for f in files.iter().filter(|f| {
        f.path.starts_with("addressbooks/alice/family/")
            && f.path.ends_with(".vcf")
            && !f.path.contains("_all.")
            && !f.path.contains("/original/")
    }) {
        let shown = vcard::parse(&f.bytes).unwrap_or_else(|e| panic!("{}: {e}", f.path));
        assert_eq!(shown.version, vcard::Version::V4, "{}", f.path);
        let name = f.path.rsplit('/').next().unwrap();
        let orig = files
            .iter()
            .find(|o| o.path == format!("addressbooks/alice/family/original/{name}"));
        if let Some(o) = orig {
            v3 += 1;
            let a = vcard::parse(&o.bytes).unwrap().index("39");
            let mut b = shown.index("39");
            let mut a2 = a.clone();
            // the Apple group properties become KIND/MEMBER: same group, fewer X- properties
            (a2.x_props, b.x_props) = (0, 0);
            assert_eq!(a2, b, "{}: the 4.0 file and the original disagree", f.path);
            assert_ne!(o.bytes, f.bytes);
        } else {
            // a 4.0 card is stored and shown as the same bytes
            assert!(book.items.iter().any(|i| i.raw == f.bytes), "{}", f.path);
        }
    }
    assert!(v3 >= 5, "the corpus has several 3.0 cards");
    // the combined contact file is every card back to back (4.0): one BEGIN per card
    let all = String::from_utf8(get("addressbooks/alice/family/_all.vcf")).unwrap();
    assert_eq!(all.matches("BEGIN:VCARD").count(), book.items.len());
    assert_eq!(all.matches("VERSION:4.0").count(), book.items.len());
    // the combined calendar is ONE valid calendar holding every event, with each time zone once
    let all = get("calendars/alice/home/_all.ics");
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

fn family(files: &[File]) -> Vec<&File> {
    files
        .iter()
        .filter(|f| {
            f.path.starts_with("addressbooks/alice/family/")
                && f.path.ends_with(".vcf")
                && !f.path.contains("_all.")
                && !f.path.contains("/original/")
        })
        .collect()
}

#[test]
fn damage_is_reported_never_silent() {
    let t = tree();
    let files = mirror::export(&t).unwrap();
    let n = t.collections[0].items.len();
    let find = |name: &str| files.iter().position(|f| f.path == name).unwrap();
    let v3_shown = family(&files)
        .into_iter()
        .find(|f| {
            files
                .iter()
                .any(|o| o.path == f.path.replace("family/", "family/original/"))
        })
        .unwrap()
        .path
        .clone();
    let v3_orig = v3_shown.replace("family/", "family/original/");
    let v4_shown = family(&files)
        .into_iter()
        .find(|f| {
            !files
                .iter()
                .any(|o| o.path == f.path.replace("family/", "family/original/"))
        })
        .unwrap()
        .path
        .clone();
    let restored_bytes = |tree: &Tree, name: &str| {
        tree.collections[0]
            .items
            .iter()
            .find(|i| name.ends_with(&format!("/{}", mirror::safe_name(&i.href, "vcf"))))
            .map(|i| i.raw.clone())
    };

    // 1. the 4.0 file was edited by hand: the original wins unless the edit is accepted
    let mut f = files.clone();
    let i = find(&v3_shown);
    f[i].bytes = String::from_utf8(f[i].bytes.clone())
        .unwrap()
        .replace("END:VCARD", "X-EDITED:yes\r\nEND:VCARD")
        .into_bytes();
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (
            rep.edited_rendering.clone(),
            back.collections[0].items.len()
        ),
        (vec![v3_shown.clone()], n)
    );
    assert_eq!(
        restored_bytes(&back, &v3_shown),
        restored_bytes(&t, &v3_shown),
        "the stored bytes are untouched"
    );
    let (back, _) = mirror::rebuild(&f, true).unwrap();
    assert!(
        String::from_utf8(restored_bytes(&back, &v3_shown).unwrap())
            .unwrap()
            .contains("X-EDITED")
    );

    // 2. the original is gone: the 4.0 rendering is restored and the report says the bytes differ
    let mut f = files.clone();
    f.remove(find(&v3_orig));
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (
            rep.from_rendering.clone(),
            rep.missing.len(),
            back.collections[0].items.len()
        ),
        (vec![v3_shown.clone()], 0, n)
    );
    assert_ne!(
        restored_bytes(&back, &v3_shown),
        restored_bytes(&t, &v3_shown)
    );

    // 3. the original was edited: reported, the untouched rendering is used; accepted, the edit is used
    let mut f = files.clone();
    let i = find(&v3_orig);
    f[i].bytes = String::from_utf8(f[i].bytes.clone())
        .unwrap()
        .replace("END:VCARD", "X-EDITED:yes\r\nEND:VCARD")
        .into_bytes();
    let (_, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (rep.edited.clone(), rep.from_rendering.clone()),
        (vec![v3_orig.clone()], vec![v3_shown.clone()])
    );
    let (back, rep) = mirror::rebuild(&f, true).unwrap();
    assert!(
        rep.from_rendering.is_empty()
            && String::from_utf8(restored_bytes(&back, &v3_shown).unwrap())
                .unwrap()
                .contains("X-EDITED")
    );

    // 4. both copies gone: missing; the original corrupted: unparsable, and the rendering still saves the card
    let mut f = files.clone();
    f.retain(|x| x.path != v3_orig && x.path != v3_shown);
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (rep.missing.clone(), back.collections[0].items.len()),
        (vec![v3_orig.clone()], n - 1)
    );
    let mut f = files.clone();
    let i = find(&v3_orig);
    f[i].bytes = b"garbage".to_vec();
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (
            rep.unparsable.clone(),
            rep.from_rendering.clone(),
            back.collections[0].items.len()
        ),
        (vec![v3_orig.clone()], vec![v3_shown.clone()], n)
    );

    // 5. a 4.0 card (stored bytes shown as they are): edited -> reported and skipped; accepted -> imported
    let mut f = files.clone();
    let i = find(&v4_shown);
    f[i].bytes = String::from_utf8(f[i].bytes.clone())
        .unwrap()
        .replace("END:VCARD", "X-EDITED:yes\r\nEND:VCARD")
        .into_bytes();
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (rep.edited.clone(), back.collections[0].items.len()),
        (vec![v4_shown.clone()], n - 1)
    );
    let (back, _) = mirror::rebuild(&f, true).unwrap();
    assert_eq!(back.collections[0].items.len(), n);

    // 6. a stray file is an orphan and is not imported; no manifest is an error, not an empty restore
    let mut f = files.clone();
    f.push(File {
        path: "addressbooks/alice/family/dropped-in.vcf".into(),
        bytes: files[find(&v4_shown)].bytes.clone(),
    });
    let (back, rep) = mirror::rebuild(&f, false).unwrap();
    assert_eq!(
        (rep.orphans.clone(), back.collections[0].items.len()),
        (
            vec!["addressbooks/alice/family/dropped-in.vcf".to_string()],
            n
        )
    );
    let f: Vec<File> = files
        .iter()
        .filter(|f| f.path != "manifest.json")
        .cloned()
        .collect();
    assert!(mirror::rebuild(&f, false).is_err());
    // a Brain file with an unknown field or a bad enumeration is refused
    let mut f = files.clone();
    let i = find("brain-data/alice.json");
    f[i].bytes = String::from_utf8(f[i].bytes.clone())
        .unwrap()
        .replace("to_review", "maybe")
        .into_bytes();
    assert!(mirror::rebuild(&f, false).is_err());
    // a path that tries to leave the root is refused when writing
    let evil = [File {
        path: "../escape".into(),
        bytes: vec![],
    }];
    assert!(mirror::apply(&std::env::temp_dir(), &evil).is_err());
}

#[test]
fn a_scope_that_needs_a_hashed_file_name_comes_back_intact() {
    let mut t = tree();
    t.brain_data[0].scope = "../odd scope ü".into();
    let files = mirror::export(&t).unwrap();
    assert!(
        files
            .iter()
            .any(|f| f.path.starts_with("brain-data/") && f.path.contains('~'))
    );
    let (back, _) = mirror::rebuild(&files, false).unwrap();
    assert_eq!(back.brain_data[0].scope, "../odd scope ü");
}

#[test]
fn the_etag_is_a_hash_of_the_bytes() {
    assert_eq!(etag(b"a"), etag(b"a"));
    assert_ne!(etag(b"a"), etag(b"b"));
    assert!(etag(b"a").starts_with('"') && etag(b"a").len() == 66);
}

fn sample_dir() -> std::path::PathBuf {
    std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/pim-golden/mirror-sample")
}

/// The committed export of the corpus (`shared/pim-golden/mirror-sample/`): what a person would find on disk. Python
/// (`eri-brain-api/tests/test_pim_golden.py`) opens it with an independent iCalendar parser. Regenerate with
/// `cargo test -p eri-pim-core --test mirror -- --ignored write_sample`.
#[test]
fn the_committed_sample_is_the_current_export() {
    let want = mirror::export(&tree()).unwrap();
    let have = mirror::read_dir(&sample_dir()).expect("the committed sample exists");
    assert_eq!(
        have.iter().map(|f| &f.path).collect::<Vec<_>>(),
        want.iter().map(|f| &f.path).collect::<Vec<_>>(),
        "file list differs: regenerate the sample"
    );
    assert!(have == want, "a sample file differs: regenerate the sample");
}

#[test]
#[ignore]
fn write_sample() {
    let dir = sample_dir();
    let _ = std::fs::remove_dir_all(&dir);
    mirror::apply(&dir, &mirror::export(&tree()).unwrap()).unwrap();
}
