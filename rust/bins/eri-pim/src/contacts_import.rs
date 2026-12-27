// SPDX-License-Identifier: MPL-2.0
//! `POST /v1/crm/contacts-import`: put the contacts of a vCard file (3.0 or 4.0, one or many cards) into a person's address book,
//! with a preview first.
//!
//! * **Dry run by default.** Without `"apply": true` nothing is written: the answer counts what would happen and lists it.
//! * **Duplicates are shown, never merged.** A card is a duplicate when a phone number (E.164 key) or an email address matches a
//!   contact already there or an earlier card of the same file; a card with neither is matched by its exact name. A duplicate is
//!   left out; the person decides what to do with it (the contact page can merge).
//! * **What a card brings in**: everything on it except images (`PHOTO`, `LOGO`, `SOUND`, `KEY`: the file stays small and no picture
//!   enters by the back door; photos are chosen from the photo picker). The card gets a fresh `UID`, so a file cannot overwrite or
//!   collide with anything. Group cards (`KIND:group`) are skipped and counted.
//! * Applying runs the same matching again on the server: it never trusts an earlier preview, and running it twice adds nothing.
//!
//! Nothing here sends anything, and nothing outside the person's own address book is read or written.

use eri_pim_core::content::{self, Line, unescape_text};
use eri_pim_core::vcard::{self, VCard, Version};
use serde_json::{Value, json};
use std::collections::HashMap;

/// Most cards one request accepts: a bigger book goes in several files.
pub const MAX_CARDS: usize = 5000;
/// Most rows the preview lists (the counts always cover every card).
pub const PREVIEW_ROWS: usize = 300;

/// A contact that is already in the book.
pub struct Existing {
    pub id: i64,
    pub name: String,
    pub phones: Vec<String>,
    pub emails: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Verdict {
    New,
    /// matches contact `id` ("phone", "email" or "name")
    Duplicate {
        id: i64,
        name: String,
        by: &'static str,
    },
    /// matches an earlier card of the same file
    RepeatInFile {
        index: usize,
        by: &'static str,
    },
    /// not a card this service reads (`reason`: `not_a_card`, `unsupported_version`, `too_large`, `no_name`)
    Invalid(&'static str),
    Group,
}

pub struct Item {
    pub index: usize,
    pub name: String,
    pub verdict: Verdict,
    /// the canonical vCard 4.0 to store (only for `New`)
    pub card: Option<Vec<u8>>,
    pub uid: String,
}

/// Split a file's text into the text of each card (`BEGIN:VCARD` .. `END:VCARD`). Text outside a card is ignored.
pub fn split_cards(text: &str) -> Vec<String> {
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    let mut out = Vec::new();
    let mut cur: Option<String> = None;
    for line in text.split_inclusive('\n') {
        let t = line.trim_end_matches(['\r', '\n']);
        if cur.is_none() {
            if t.trim().eq_ignore_ascii_case("BEGIN:VCARD") {
                cur = Some(String::from(line));
            }
            continue;
        }
        if let Some(c) = cur.as_mut() {
            c.push_str(line);
        }
        if t.trim().eq_ignore_ascii_case("END:VCARD") {
            out.extend(cur.take());
        }
    }
    out
}

const IMAGES: &[&str] = &["PHOTO", "LOGO", "SOUND", "KEY"];

/// The card as it is stored: 4.0, no images, a fresh UID.
fn canonical(card: &VCard, uid: &str) -> Vec<u8> {
    let v4 = card.to_v4();
    let mut lines: Vec<Line> = v4
        .lines
        .into_iter()
        .filter(|l| !IMAGES.contains(&l.name.as_str()) && l.name != "UID")
        .collect();
    lines.insert(0, Line::new("UID", uid));
    VCard {
        version: Version::V4,
        lines,
    }
    .to_string_canonical()
    .into_bytes()
}

fn name_of(card: &VCard) -> String {
    let fn_ = card
        .lines
        .iter()
        .find(|l| l.name == "FN")
        .map(|l| unescape_text(&l.value).trim().to_string())
        .unwrap_or_default();
    if !fn_.is_empty() {
        return fn_;
    }
    card.lines
        .iter()
        .find(|l| l.name == "N")
        .map(|n| {
            let p = content::split_unescaped(&n.value, ';');
            let g = |i: usize| p.get(i).map(|s| unescape_text(s)).unwrap_or_default();
            format!("{} {}", g(1), g(0)).trim().to_string()
        })
        .unwrap_or_default()
}

fn norm_name(n: &str) -> String {
    n.split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .to_lowercase()
}

/// Judge every card of `text` against the book (`existing`) and against each other. `uid` makes a fresh UID for a card.
pub fn plan(
    text: &str,
    existing: &[Existing],
    default_cc: &str,
    mut uid: impl FnMut() -> String,
) -> Vec<Item> {
    let mut by_phone: HashMap<String, (i64, String)> = HashMap::new();
    let mut by_email: HashMap<String, (i64, String)> = HashMap::new();
    let mut by_name: HashMap<String, (i64, String)> = HashMap::new();
    for e in existing {
        for p in &e.phones {
            by_phone.entry(p.clone()).or_insert((e.id, e.name.clone()));
        }
        for m in &e.emails {
            by_email.entry(m.clone()).or_insert((e.id, e.name.clone()));
        }
        if !e.name.is_empty() {
            by_name
                .entry(norm_name(&e.name))
                .or_insert((e.id, e.name.clone()));
        }
    }
    // the cards of this file that were accepted so far: key -> index
    let mut seen_phone: HashMap<String, usize> = HashMap::new();
    let mut seen_email: HashMap<String, usize> = HashMap::new();
    let mut seen_name: HashMap<String, usize> = HashMap::new();
    let mut out = Vec::new();
    for (index, raw) in split_cards(text).into_iter().enumerate() {
        let mk = |name: String, verdict: Verdict| Item {
            index,
            name,
            verdict,
            card: None,
            uid: String::new(),
        };
        let card = match vcard::parse(raw.as_bytes()) {
            Ok(c) => c,
            Err(eri_pim_core::Error::UnsupportedVersion) => {
                out.push(mk(String::new(), Verdict::Invalid("unsupported_version")));
                continue;
            }
            Err(eri_pim_core::Error::TooLarge) => {
                out.push(mk(String::new(), Verdict::Invalid("too_large")));
                continue;
            }
            Err(_) => {
                out.push(mk(String::new(), Verdict::Invalid("not_a_card")));
                continue;
            }
        };
        let name = name_of(&card);
        let ix = card.index(default_cc);
        if ix.is_group {
            out.push(mk(name, Verdict::Group));
            continue;
        }
        let has_keys = !ix.phones_e164.is_empty() || !ix.emails.is_empty();
        if name.is_empty() && !has_keys {
            out.push(mk(String::new(), Verdict::Invalid("no_name")));
            continue;
        }
        let nn = norm_name(&name);
        // 1. the book already has it
        let mut verdict = None;
        for p in &ix.phones_e164 {
            if let Some((id, n)) = by_phone.get(p) {
                verdict = Some(Verdict::Duplicate {
                    id: *id,
                    name: n.clone(),
                    by: "phone",
                });
                break;
            }
        }
        if verdict.is_none() {
            for m in &ix.emails {
                if let Some((id, n)) = by_email.get(m) {
                    verdict = Some(Verdict::Duplicate {
                        id: *id,
                        name: n.clone(),
                        by: "email",
                    });
                    break;
                }
            }
        }
        if verdict.is_none()
            && !has_keys
            && !nn.is_empty()
            && let Some((id, n)) = by_name.get(&nn)
        {
            verdict = Some(Verdict::Duplicate {
                id: *id,
                name: n.clone(),
                by: "name",
            });
        }
        // 2. an earlier card of this file has it
        if verdict.is_none() {
            let hit = ix
                .phones_e164
                .iter()
                .find_map(|p| seen_phone.get(p).map(|i| (*i, "phone")))
                .or_else(|| {
                    ix.emails
                        .iter()
                        .find_map(|m| seen_email.get(m).map(|i| (*i, "email")))
                })
                .or_else(|| {
                    if !has_keys && !nn.is_empty() {
                        seen_name.get(&nn).map(|i| (*i, "name"))
                    } else {
                        None
                    }
                });
            if let Some((i, by)) = hit {
                verdict = Some(Verdict::RepeatInFile { index: i, by });
            }
        }
        if let Some(v) = verdict {
            out.push(mk(name, v));
            continue;
        }
        for p in &ix.phones_e164 {
            seen_phone.entry(p.clone()).or_insert(index);
        }
        for m in &ix.emails {
            seen_email.entry(m.clone()).or_insert(index);
        }
        if !has_keys && !nn.is_empty() {
            seen_name.entry(nn).or_insert(index);
        }
        let u = uid();
        out.push(Item {
            index,
            name,
            verdict: Verdict::New,
            card: Some(canonical(&card, &u)),
            uid: u,
        });
    }
    out
}

/// The counts of a plan (always cover every card) and the first rows of the preview.
pub fn summary(items: &[Item]) -> Value {
    let (mut new, mut dup, mut rep, mut inv, mut grp) = (0, 0, 0, 0, 0);
    for i in items {
        match i.verdict {
            Verdict::New => new += 1,
            Verdict::Duplicate { .. } => dup += 1,
            Verdict::RepeatInFile { .. } => rep += 1,
            Verdict::Invalid(_) => inv += 1,
            Verdict::Group => grp += 1,
        }
    }
    let rows: Vec<Value> = items
        .iter()
        .take(PREVIEW_ROWS)
        .map(|i| match &i.verdict {
            Verdict::New => json!({"index": i.index, "name": i.name, "status": "new"}),
            Verdict::Duplicate { id, name, by } => json!({"index": i.index, "name": i.name, "status": "duplicate", "matches": {"id": id, "name": name}, "by": by}),
            Verdict::RepeatInFile { index, by } => json!({"index": i.index, "name": i.name, "status": "repeat_in_file", "same_as": index, "by": by}),
            Verdict::Invalid(r) => json!({"index": i.index, "name": i.name, "status": "invalid", "reason": r}),
            Verdict::Group => json!({"index": i.index, "name": i.name, "status": "group"}),
        })
        .collect();
    json!({"total": items.len(), "new": new, "duplicates": dup, "repeats_in_file": rep, "invalid": inv, "groups": grp,
           "preview": rows, "preview_truncated": items.len() > PREVIEW_ROWS})
}

#[cfg(test)]
mod tests {
    use super::*;

    fn counter() -> impl FnMut() -> String {
        let mut n = 0;
        move || {
            n += 1;
            format!("urn:uuid:test-{n}")
        }
    }

    const FILE: &str = "\u{feff}BEGIN:VCARD\r\nVERSION:3.0\r\nN:Lindqvist;Nova;;;\r\nFN:Nova Lindqvist\r\nTEL;TYPE=CELL:+33 6 00 00 00 01\r\nPHOTO;ENCODING=b;TYPE=JPEG:AAAA\r\nUID:old-uid-1\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Luna Okoye\r\nEMAIL:Luna@Example.org\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Nova L.\r\nTEL:0033600000001\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Kai Ito\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Kai  Ito\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:2.1\r\nFN:Old Format\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Team\r\nKIND:group\r\nEND:VCARD\r\n\
BEGIN:VCARD\r\nVERSION:4.0\r\nNOTE:no name\r\nEND:VCARD\r\n";

    fn book() -> Vec<Existing> {
        vec![Existing {
            id: 7,
            name: "Luna Okoye".into(),
            phones: vec![],
            emails: vec!["luna@example.org".into()],
        }]
    }

    #[test]
    fn the_cards_are_split_whatever_surrounds_them() {
        assert_eq!(split_cards(FILE).len(), 8);
        assert_eq!(
            split_cards("junk\nBEGIN:VCARD\nFN:A\nEND:VCARD\ntrailing").len(),
            1
        );
        assert!(split_cards("no cards here").is_empty());
        assert!(
            split_cards("BEGIN:VCARD\nFN:A\n").is_empty(),
            "an unfinished card is not a card"
        );
    }

    #[test]
    fn every_card_gets_one_verdict() {
        let items = plan(FILE, &book(), "33", counter());
        let v: Vec<&Verdict> = items.iter().map(|i| &i.verdict).collect();
        assert_eq!(v[0], &Verdict::New);
        assert_eq!(
            v[1],
            &Verdict::Duplicate {
                id: 7,
                name: "Luna Okoye".into(),
                by: "email"
            }
        );
        assert_eq!(
            v[2],
            &Verdict::RepeatInFile {
                index: 0,
                by: "phone"
            },
            "the same number written another way"
        );
        assert_eq!(v[3], &Verdict::New);
        assert_eq!(
            v[4],
            &Verdict::RepeatInFile {
                index: 3,
                by: "name"
            }
        );
        assert_eq!(v[5], &Verdict::Invalid("unsupported_version"));
        assert_eq!(v[6], &Verdict::Group);
        assert_eq!(v[7], &Verdict::Invalid("no_name"));
        let s = summary(&items);
        assert_eq!(
            (
                s["total"].as_u64(),
                s["new"].as_u64(),
                s["duplicates"].as_u64(),
                s["repeats_in_file"].as_u64(),
                s["invalid"].as_u64(),
                s["groups"].as_u64()
            ),
            (Some(8), Some(2), Some(1), Some(2), Some(2), Some(1))
        );
    }

    #[test]
    fn what_is_stored_is_4_0_without_images_and_with_a_fresh_uid() {
        let items = plan(FILE, &book(), "33", counter());
        let card = String::from_utf8(items[0].card.clone().unwrap()).unwrap();
        assert!(
            card.contains("VERSION:4.0") && card.contains("UID:urn:uuid:test-1"),
            "{card}"
        );
        assert!(
            !card.contains("PHOTO") && !card.contains("AAAA") && !card.contains("old-uid-1"),
            "{card}"
        );
        assert!(
            card.contains("FN:Nova Lindqvist") && card.contains("+33 6 00 00 00 01"),
            "{card}"
        );
        assert!(items[1].card.is_none() && items[2].card.is_none());
    }

    #[test]
    fn a_second_run_against_the_grown_book_adds_nothing() {
        let first = plan(FILE, &book(), "33", counter());
        let mut grown = book();
        for (n, i) in first
            .iter()
            .filter(|i| i.verdict == Verdict::New)
            .enumerate()
        {
            let card = vcard::parse(i.card.as_ref().unwrap()).unwrap();
            let ix = card.index("33");
            grown.push(Existing {
                id: 100 + n as i64,
                name: i.name.clone(),
                phones: ix.phones_e164,
                emails: ix.emails,
            });
        }
        let again = plan(FILE, &grown, "33", counter());
        assert!(
            again.iter().all(|i| i.verdict != Verdict::New),
            "{:?}",
            again.iter().map(|i| &i.verdict).collect::<Vec<_>>()
        );
    }
}
