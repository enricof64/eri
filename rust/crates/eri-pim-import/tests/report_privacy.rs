// SPDX-License-Identifier: MPL-2.0
//! A report can be pasted into a ticket: it never carries a name, a UID, an href, a slug, a number, an address or a text.
//! Every invented value of the fixtures is searched for in the report JSON and in the review summary.
mod support;

use eri_pim_import::plan::{Options, build_plan};
use eri_pim_store::import::Snapshot;
use support::*;

#[test]
fn the_report_holds_no_personal_content() {
    let (b1, b2, _, _) = pull_all();
    let plan = build_plan(
        &[b1.clone(), b2.clone()],
        &mapping(),
        &Snapshot::default(),
        &Options {
            salt: "run-1".into(),
            default_cc: "39".into(),
            ..Default::default()
        },
    );
    let json = plan.report.to_json();
    assert!(json.len() > 500 && json.contains("\"cards.in\""));
    // every value of the fixtures, taken from the bundles themselves so a new fixture is covered at once
    let mut needles: Vec<String> = vec![];
    for c in &b1.collections {
        needles.push(c.key.clone());
        needles.push(c.name.clone());
        for i in &c.items {
            needles.push(i.id.clone());
            for l in i.raw.lines() {
                for (k, v) in l
                    .split_once(':')
                    .map(|(a, b)| (a.split(';').next().unwrap_or(""), b))
                    .into_iter()
                {
                    if [
                        "UID",
                        "FN",
                        "TEL",
                        "EMAIL",
                        "SUMMARY",
                        "DESCRIPTION",
                        "ATTENDEE",
                        "ORGANIZER",
                        "N",
                        "ORG",
                        "TITLE",
                        "BDAY",
                    ]
                    .contains(&k)
                    {
                        needles.push(v.trim().to_string());
                    }
                }
            }
        }
    }
    for p in &b2.people {
        needles.extend([
            p.first_name.clone(),
            p.last_name.clone(),
            p.description.clone(),
            p.company.clone(),
        ]);
        needles.extend(p.phones.iter().cloned());
        needles.extend(p.emails.iter().cloned());
        needles.extend(p.notes.iter().map(|n| n.body.clone()));
        needles.extend(p.activities.iter().map(|a| a.summary.clone()));
        needles.extend(p.reminders.iter().map(|r| r.title.clone()));
        needles.extend(p.uuid.clone());
        needles.push(p.id.to_string() + "@");
    }
    needles.retain(|n| n.len() >= 4);
    assert!(needles.len() > 100);
    let low = json.to_lowercase();
    for n in &needles {
        assert!(
            !low.contains(&n.to_lowercase()),
            "the report leaks `{}`",
            &n[..n.len().min(6)]
        );
    }
    // ... and nothing that looks like an address, a number or a URL
    for bad in ["@", "http", "mailto", "+39", "example"] {
        assert!(!low.contains(bad), "the report contains `{bad}`");
    }
    // the review list in the report is codes and counts only
    assert!(plan.report.reviews.keys().all(|k| {
        k.chars()
            .all(|c| c.is_ascii_lowercase() || c == '_' || c == '.' || c.is_ascii_digit())
    }));
    // opaque ids change with the salt, the aggregate hashes do not
    let other = build_plan(
        &[b1, b2],
        &mapping(),
        &Snapshot::default(),
        &Options {
            salt: "run-2".into(),
            default_cc: "39".into(),
            ..Default::default()
        },
    );
    assert_ne!(
        plan.report.collections[0].id,
        other.report.collections[0].id
    );
    assert_eq!(
        plan.report.collections[0].content,
        other.report.collections[0].content
    );
    assert_eq!(plan.plan_hash, other.plan_hash);
}

#[test]
fn the_real_keys_go_to_the_database_review_list_not_the_report() {
    let (b1, b2, _, _) = pull_all();
    let plan = build_plan(
        &[b1, b2],
        &mapping(),
        &Snapshot::default(),
        &Options::default(),
    );
    assert!(!plan.reviews.is_empty());
    assert!(
        plan.reviews
            .iter()
            .any(|r| r.code == "crm_only_contact" && r.key == "crm:7"),
        "the operator can find it"
    );
}
