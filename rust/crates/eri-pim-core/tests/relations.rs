// SPDX-License-Identifier: MPL-2.0
//! Relationships, held to `shared/pim-golden/relations/` (invented people): the types and their inverses (and the migration's seed), a
//! reciprocal import collapsing to one edge, "who do you mean?" including the cases that must ask, kinship relative to the caller, the
//! `RELATED` lines of a card, and the heatmap summaries.
use chrono::NaiveDate;
use eri_pim_core::heatmap::{self, DayRow};
use eri_pim_core::relations::*;
use serde_json::Value;
use std::path::PathBuf;

fn load(name: &str) -> Value {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/pim-golden/relations")
        .join(name);
    serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
}

fn edge(v: &Value) -> Edge {
    Edge {
        from: v["from"].as_i64().unwrap(),
        to: v["to"].as_i64().unwrap(),
        code: v["code"].as_str().unwrap().to_string(),
        side: v["side"].as_str().map(String::from),
        term_gender: v["term_gender"].as_str().and_then(|s| s.chars().next()),
    }
}

fn edges(v: &Value) -> Vec<Edge> {
    v.as_array().unwrap().iter().map(edge).collect()
}

#[test]
fn the_types_the_inverses_and_the_migration_seed_agree() {
    let f = load("types.json");
    let fixture: Vec<(String, String, bool)> = f["types"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| {
            (
                t["code"].as_str().unwrap().into(),
                t["inverse"].as_str().unwrap().into(),
                t["symmetric"].as_bool().unwrap(),
            )
        })
        .collect();
    let code: Vec<(String, String, bool)> = TYPES
        .iter()
        .map(|t| (t.code.into(), t.inverse.into(), t.symmetric))
        .collect();
    assert_eq!(code, fixture);
    // every type has a valid inverse that points back, a symmetric one is its own, exactly one half of a pair is canonical
    for t in TYPES {
        let i = rel(t.inverse).expect("the inverse is a type");
        assert_eq!(i.inverse, t.code, "{}", t.code);
        assert_eq!(t.symmetric, t.code == t.inverse);
        if t.symmetric {
            assert!(t.canonical);
        } else {
            assert_ne!(
                t.canonical, i.canonical,
                "one half of {} is canonical",
                t.code
            );
        }
        assert_eq!(t.sided, i.sided, "{}", t.code);
    }
    // the migration seeds the same rows
    let sql = std::fs::read_to_string(
        PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../../../packages/brain_core/db/migrations/0036_pim_relations.sql"),
    )
    .unwrap();
    let mut seeded = Vec::new();
    for l in sql.lines().filter(|l| l.trim_start().starts_with("('")) {
        let parts: Vec<&str> = l
            .trim()
            .trim_start_matches('(')
            .split(',')
            .map(|x| x.trim().trim_matches(|c| c == '\'' || c == ')' || c == ';'))
            .collect();
        if parts.len() >= 6 && rel(parts[0]).is_some() {
            seeded.push((
                parts[0].to_string(),
                parts[1].to_string(),
                parts[2] == "true",
                parts[3] == "true",
                parts[5] == "true",
            ));
        }
    }
    let want: Vec<(String, String, bool, bool, bool)> = TYPES
        .iter()
        .map(|t| {
            (
                t.code.into(),
                t.inverse.into(),
                t.symmetric,
                t.canonical,
                t.sided,
            )
        })
        .collect();
    assert_eq!(seeded, want);
}

#[test]
fn an_import_that_wrote_both_directions_gives_one_edge_each() {
    let f = load("reciprocal-import.json");
    let got = dedupe(&edges(&f["written"]));
    assert_eq!(got, edges(&f["canonical"]));
    // the other readings are derived, and say the same things
    assert_eq!(both(&got).len(), got.len() * 2);
    for r in f["refused"].as_array().unwrap() {
        assert!(canonical(&edge(r)).is_err(), "{}", r["why"]);
    }
}

fn people(f: &Value) -> Vec<PersonRef> {
    f["people"]
        .as_array()
        .unwrap()
        .iter()
        .map(|p| PersonRef {
            id: p["id"].as_i64().unwrap(),
            names: p["names"]
                .as_array()
                .unwrap()
                .iter()
                .map(|n| n.as_str().unwrap().to_string())
                .collect(),
        })
        .collect()
}

fn aliases(f: &Value) -> Vec<Alias> {
    f["aliases"]
        .as_array()
        .unwrap()
        .iter()
        .map(|a| Alias {
            person_id: a["person_id"].as_i64().unwrap(),
            alias_norm: norm(a["alias"].as_str().unwrap()),
            seen_by: a["seen_by"].as_i64(),
        })
        .collect()
}

fn langs(v: &Value) -> Vec<Kinship> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|l| kinship(l.as_str().unwrap()).unwrap())
        .collect()
}

fn expected(v: &Value) -> Resolved {
    match v {
        Value::String(s) if s == "not_found" => Resolved::NotFound,
        v if v.get("unique").is_some() => Resolved::Unique(v["unique"].as_i64().unwrap()),
        v => Resolved::Ask(
            v["ask"]
                .as_array()
                .unwrap()
                .iter()
                .map(|x| x.as_i64().unwrap())
                .collect(),
        ),
    }
}

#[test]
fn who_do_you_mean() {
    let f = load("tree.json");
    let (p, a, e) = (people(&f), aliases(&f), edges(&f["edges"]));
    for c in f["cases"].as_array().unwrap() {
        let got = resolve(
            c["query"].as_str().unwrap(),
            c["ego"].as_i64().unwrap(),
            &p,
            &a,
            &e,
            &langs(&c["langs"]),
        );
        assert_eq!(got, expected(&c["expect"]), "{}", c["name"]);
    }
    for c in f["follow_ups"].as_array().unwrap() {
        let choices: Vec<i64> = c["choices"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x.as_i64().unwrap())
            .collect();
        let got = follow_up(
            c["answer"].as_str().unwrap(),
            c["ego"].as_i64().unwrap(),
            &choices,
            &p,
            &a,
            &e,
            &langs(&c["langs"]),
        );
        assert_eq!(got, expected(&c["expect"]), "{}", c["name"]);
    }
}

#[test]
fn a_grandmother_with_no_known_word_is_never_guessed_for_either() {
    // one grandparent, edge without a gendered word: "nonna" and "nonno" both reach it (nothing to ask: there is one), and with a
    // second the same words ask
    let p = vec![
        PersonRef {
            id: 1,
            names: vec!["Alice".into()],
        },
        PersonRef {
            id: 2,
            names: vec!["Dora".into()],
        },
        PersonRef {
            id: 3,
            names: vec!["Frank".into()],
        },
    ];
    let one = vec![Edge {
        from: 2,
        to: 1,
        code: "grandparent".into(),
        side: None,
        term_gender: None,
    }];
    let it = vec![kinship("it").unwrap()];
    assert_eq!(resolve("nonna", 1, &p, &[], &one, &it), Resolved::Unique(2));
    let two = vec![
        one[0].clone(),
        Edge {
            from: 3,
            to: 1,
            code: "grandparent".into(),
            side: None,
            term_gender: None,
        },
    ];
    assert_eq!(
        resolve("nonna", 1, &p, &[], &two, &it),
        Resolved::Ask(vec![2, 3])
    );
    assert_eq!(
        resolve("nonno", 1, &p, &[], &two, &it),
        Resolved::Ask(vec![2, 3])
    );
    // a person who is not the caller's grandparent is never a candidate
    assert_eq!(resolve("nonna", 3, &p, &[], &two, &it), Resolved::NotFound);
}

#[test]
fn related_lines_say_the_family_tree_and_read_back_as_proposals_only() {
    let f = load("tree.json");
    let e = edges(&f["edges"]);
    let uid = |id: i64| Some(format!("card-{id}"));
    // Alice's card: everybody who is something of her
    let lines = related_lines(1, &e, &uid);
    let text: Vec<String> = lines
        .iter()
        .map(|l| {
            let mut s = String::new();
            eri_pim_core::content::write_line(&mut s, l);
            s.trim_end().replace("\r\n ", "")
        })
        .collect();
    assert!(text.contains(&"RELATED;TYPE=kin;X-ERI-RELATION=grandparent;X-ERI-SIDE=maternal;X-ERI-TERM=f:urn:eri:person:card-3".to_string()), "{text:#?}");
    assert!(
        text.contains(
            &"RELATED;TYPE=spouse;X-ERI-RELATION=spouse:urn:eri:person:card-2".to_string()
        )
    );
    assert!(text.contains(
        &"RELATED;TYPE=colleague;X-ERI-RELATION=colleague:urn:eri:person:card-10".to_string()
    ));
    // and back: the exact relation when ours, the nearest one when a client only knows the standard words
    let back = from_related(&lines);
    assert!(back.contains(&(
        "grandparent".to_string(),
        Some("maternal".to_string()),
        Some('f'),
        "card-3".to_string()
    )));
    let foreign = vec![{
        let mut l = eri_pim_core::content::Line::new("RELATED", "urn:eri:person:card-9");
        l.params.push(("TYPE".into(), vec!["co-worker".into()]));
        l
    }];
    assert_eq!(
        from_related(&foreign),
        vec![("colleague".to_string(), None, None, "card-9".to_string())]
    );
    // a value that is not one of our person references, or a made-up relation, is nothing
    let junk = vec![
        eri_pim_core::content::Line::new("RELATED", "mailto:x@example.test"),
        {
            let mut l = eri_pim_core::content::Line::new("RELATED", "urn:eri:person:c");
            l.params
                .push(("X-ERI-RELATION".into(), vec!["made-up".into()]));
            l
        },
    ];
    assert!(from_related(&junk).is_empty());
}

#[test]
fn the_heatmap_has_levels_a_last_contact_and_streaks() {
    let d = |m: u32, day: u32| NaiveDate::from_ymd_opt(2026, m, day).unwrap();
    let rows = vec![
        DayRow {
            day: d(12, 20),
            kind: "call".into(),
            n: 1,
        },
        DayRow {
            day: d(12, 21),
            kind: "message".into(),
            n: 4,
        },
        DayRow {
            day: d(12, 22),
            kind: "photo".into(),
            n: 2,
        },
        DayRow {
            day: d(12, 22),
            kind: "meeting".into(),
            n: 1,
        },
        DayRow {
            day: d(12, 10),
            kind: "mail".into(),
            n: 1,
        },
        DayRow {
            day: d(12, 30),
            kind: "event".into(),
            n: 1,
        }, // in the future: not contact yet
        DayRow {
            day: NaiveDate::from_ymd_opt(2025, 6, 1).unwrap(),
            kind: "call".into(),
            n: 1,
        },
    ];
    let y = heatmap::year(&rows, 2026, &[]);
    assert_eq!(y.len(), 365);
    let at = |m, day| y.iter().find(|x| x.day == d(m, day)).unwrap();
    assert_eq!(at(12, 22).weight, 6); // two photos (1 each) and a meeting (4)
    assert_eq!(at(12, 21).weight, 8);
    assert_eq!(at(1, 1).level, 0);
    assert!(at(12, 21).level >= at(12, 20).level && at(12, 20).level >= 1);
    // a kind filter
    let calls = heatmap::year(&rows, 2026, &["call"]);
    assert_eq!(calls.iter().filter(|x| x.weight > 0).count(), 1);
    // last contact, today is the 22nd: the 30th is ahead; the streak is 20, 21, 22
    let s = heatmap::summary(&rows, d(12, 22), &[]);
    assert_eq!(
        (
            s.last_contact,
            s.days_since,
            s.current_streak,
            s.longest_streak
        ),
        (Some(d(12, 22)), Some(0), 3, 3)
    );
    // two days of silence: the streak is over
    let s = heatmap::summary(&rows, d(12, 25), &[]);
    assert_eq!(
        (s.days_since, s.current_streak, s.longest_streak),
        (Some(3), 0, 3)
    );
    assert_eq!(heatmap::summary(&[], d(12, 25), &[]).last_contact, None);
    assert_eq!(heatmap::kind_of_interaction("manual", "lunch"), "meeting");
    assert_eq!(heatmap::kind_of_interaction("call_note", "other"), "call");
}

#[test]
fn an_event_linked_to_people_round_trips_and_has_no_attendee() {
    use eri_pim_core::ical;
    let dir =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../shared/pim-golden/relations");
    let bytes = std::fs::read(dir.join("linked-person.ics")).unwrap();
    let want = load("linked-person.json");
    let cal = ical::parse(&bytes).unwrap();
    let ix = cal.index().unwrap();
    let linked: Vec<String> = want["linked_persons"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().to_string())
        .collect();
    assert_eq!(ix.linked_persons, linked);
    assert_eq!(ix.attendees as i64, want["attendees"].as_i64().unwrap());
    assert!(!ix.has_organizer);
    // the writer and the parser agree on the property, with its parameters: parse(write(parse(x))) == parse(x)
    let again = ical::parse(cal.to_string_canonical().as_bytes()).unwrap();
    assert_eq!(again, cal);
    assert_eq!(again.index().unwrap().linked_persons, linked);
}
