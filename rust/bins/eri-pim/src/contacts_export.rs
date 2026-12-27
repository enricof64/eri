// SPDX-License-Identifier: MPL-2.0
//! `GET /v1/crm/contacts-export`: ALL the contacts of one person as a standard vCard 4.0 file and as a CSV file, so that a person
//! always holds a copy they can import into any contacts app, whatever happens to the server.
//!
//! What is written (a whitelist: anything not named here is left out):
//!
//! * the card's own names (`N`, `FN`, `NICKNAME`), organisation and title, phones, emails, addresses, birthday, anniversary,
//!   web addresses, categories, note and `UID`;
//! * the Brain's notes about the person, **only the confirmed ones**: a note that is `sensitive` or still `to_review` never leaves
//!   (the same rule as the contact route without `include_sensitive`);
//! * the person's relations as `RELATED`, by name (`VALUE=text`).
//!
//! What is left out on purpose: every image (`PHOTO`, `LOGO`, `SOUND`, `KEY`: no bytes and no links), every `X-` property (the
//! vendor and ERI extensions), the groups of the old 3.0 form, and the cards that are lists of people (`KIND:group`).
//!
//! The text of the answer is the files' contents: the caller (the dashboard, the nightly job) decides where it goes. Nothing is
//! written, sent or changed here.

use eri_pim_core::content::{self, Line, escape_text, unescape_text};
use eri_pim_core::vcard::{self, VCard, Version};

/// The properties a backup keeps (upper case).
const KEEP: &[&str] = &[
    "N",
    "FN",
    "NICKNAME",
    "ORG",
    "TITLE",
    "TEL",
    "EMAIL",
    "ADR",
    "BDAY",
    "ANNIVERSARY",
    "URL",
    "CATEGORIES",
    "NOTE",
    "UID",
];

/// The relation types RFC 6350 names; any other kind is written without a `TYPE` (the name still travels).
const RELATED_TYPES: &[&str] = &[
    "contact",
    "acquaintance",
    "friend",
    "met",
    "co-worker",
    "colleague",
    "co-resident",
    "neighbor",
    "child",
    "parent",
    "sibling",
    "spouse",
    "kin",
    "muse",
    "crush",
    "date",
    "sweetheart",
    "me",
    "agent",
    "emergency",
];

/// One contact, ready for both files.
pub struct Entry {
    /// the card as stored
    pub card_raw: Vec<u8>,
    /// confirmed notes only (the caller has already dropped `sensitive` and `to_review`)
    pub notes: Vec<String>,
    /// (kind, other person's name)
    pub relations: Vec<(String, String)>,
}

/// The vCard 4.0 text of one contact, or None when the stored card does not parse or is a group.
pub fn vcard_of(e: &Entry) -> Option<String> {
    let card = vcard::parse(&e.card_raw).ok()?;
    let card = card.to_v4();
    if card
        .lines
        .iter()
        .any(|l| l.name == "KIND" && l.value.trim().eq_ignore_ascii_case("group"))
    {
        return None;
    }
    let mut lines: Vec<Line> = Vec::new();
    for l in card
        .lines
        .iter()
        .filter(|l| KEEP.contains(&l.name.as_str()))
    {
        let mut l = l.clone();
        l.group = None;
        // `PREF` and the kind of a number or address (`TYPE=home`) are worth keeping; a `VALUE=uri` photo parameter never gets here
        lines.push(l);
    }
    if !lines.iter().any(|l| l.name == "FN") {
        let name = display_name(&lines);
        if name.is_empty() {
            return None;
        }
        lines.insert(0, Line::new("FN", &escape_text(&name)));
    }
    for n in &e.notes {
        let n = n.trim();
        if !n.is_empty() {
            lines.push(Line::new("NOTE", &escape_text(n)));
        }
    }
    for (kind, name) in &e.relations {
        let name = name.trim();
        if name.is_empty() {
            continue;
        }
        let mut l = Line::new("RELATED", &escape_text(name));
        let k = kind.trim().to_ascii_lowercase();
        if RELATED_TYPES.contains(&k.as_str()) {
            l.params.push(("TYPE".into(), vec![k]));
        }
        l.params.push(("VALUE".into(), vec!["text".into()]));
        lines.push(l);
    }
    Some(
        VCard {
            version: Version::V4,
            lines,
        }
        .to_string_canonical(),
    )
}

fn display_name(lines: &[Line]) -> String {
    let Some(n) = lines.iter().find(|l| l.name == "N") else {
        return String::new();
    };
    let p = content::split_unescaped(&n.value, ';');
    let g = |i: usize| p.get(i).map(|s| unescape_text(s)).unwrap_or_default();
    format!("{} {}", g(1), g(0)).trim().to_string()
}

/// The header of the CSV file: one column per thing the vCard carries, multi-values joined with ` | `.
pub const CSV_HEADER: &[&str] = &[
    "name",
    "given_name",
    "family_name",
    "nickname",
    "organization",
    "title",
    "phones",
    "emails",
    "addresses",
    "birthday",
    "anniversary",
    "urls",
    "categories",
    "notes",
    "relations",
];

/// One CSV record of a contact (the same whitelist and the same confirmed notes as the vCard).
pub fn csv_record(e: &Entry) -> Option<Vec<String>> {
    let card = vcard::parse(&e.card_raw).ok()?.to_v4();
    if card
        .lines
        .iter()
        .any(|l| l.name == "KIND" && l.value.trim().eq_ignore_ascii_case("group"))
    {
        return None;
    }
    let all = |name: &str| -> Vec<String> {
        card.lines
            .iter()
            .filter(|l| l.name == name)
            .map(|l| unescape_text(&l.value).trim().to_string())
            .filter(|v| !v.is_empty())
            .collect()
    };
    let first = |name: &str| all(name).into_iter().next().unwrap_or_default();
    let (mut given, mut family) = (String::new(), String::new());
    if let Some(n) = card.lines.iter().find(|l| l.name == "N") {
        let p = content::split_unescaped(&n.value, ';');
        family = p
            .first()
            .map(|s| unescape_text(s))
            .unwrap_or_default()
            .trim()
            .to_string();
        given = p
            .get(1)
            .map(|s| unescape_text(s))
            .unwrap_or_default()
            .trim()
            .to_string();
    }
    let mut name = first("FN");
    if name.is_empty() {
        name = format!("{given} {family}").trim().to_string();
    }
    if name.is_empty() {
        return None;
    }
    let org = card
        .lines
        .iter()
        .find(|l| l.name == "ORG")
        .and_then(|l| {
            content::split_unescaped(&l.value, ';')
                .first()
                .map(|s| unescape_text(s))
        })
        .unwrap_or_default();
    let addresses: Vec<String> = card
        .lines
        .iter()
        .filter(|l| l.name == "ADR")
        .map(|l| {
            content::split_unescaped(&l.value, ';')
                .iter()
                .map(|s| unescape_text(s).trim().to_string())
                .filter(|s| !s.is_empty())
                .collect::<Vec<_>>()
                .join(", ")
        })
        .filter(|a| !a.is_empty())
        .collect();
    let mut notes = all("NOTE");
    notes.extend(
        e.notes
            .iter()
            .map(|n| n.trim().to_string())
            .filter(|n| !n.is_empty()),
    );
    let relations: Vec<String> = e
        .relations
        .iter()
        .filter(|(_, n)| !n.trim().is_empty())
        .map(|(k, n)| format!("{}: {}", k.trim(), n.trim()))
        .collect();
    let join = |v: Vec<String>| v.join(" | ");
    Some(vec![
        name,
        given,
        family,
        first("NICKNAME"),
        org.trim().to_string(),
        first("TITLE"),
        join(all("TEL")),
        join(all("EMAIL")),
        join(addresses),
        first("BDAY"),
        first("ANNIVERSARY"),
        join(all("URL")),
        join(all("CATEGORIES")),
        join(notes),
        join(relations),
    ])
}

/// RFC 4180 text, CRLF, with a leading UTF-8 byte-order mark so a spreadsheet reads the accents. A cell that would be read as a
/// formula (`=` or `@` first, or a `+`/`-` followed by letters) gets a leading apostrophe.
pub fn csv_text(records: &[Vec<String>]) -> String {
    let mut out = String::from("\u{feff}");
    let header: Vec<String> = CSV_HEADER.iter().map(|s| s.to_string()).collect();
    for rec in std::iter::once(&header).chain(records.iter()) {
        let cells: Vec<String> = rec.iter().map(|c| csv_cell(c)).collect();
        out.push_str(&cells.join(","));
        out.push_str("\r\n");
    }
    out
}

fn csv_cell(c: &str) -> String {
    let c = c.replace('\r', "");
    let risky = c.starts_with('=')
        || c.starts_with('@')
        || ((c.starts_with('+') || c.starts_with('-')) && c.chars().any(|ch| ch.is_alphabetic()));
    let c = if risky { format!("'{c}") } else { c };
    if c.contains([',', '"', '\n']) {
        format!("\"{}\"", c.replace('"', "\"\""))
    } else {
        c
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const CARD: &str = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:nova-1\r\nN:Lindqvist;Nova;;;\r\nFN:Nova Lindqvist\r\nNICKNAME:Nov\r\nORG:Example Org\r\nTITLE:Engineer\r\nitem1.TEL;TYPE=CELL:+33 6 00 00 00 01\r\nEMAIL;TYPE=INTERNET,HOME:nova@example.org\r\nADR;TYPE=HOME:;;1 Example Street;Exampleville;;00000;Exampleland\r\nBDAY:1991-08-21\r\nNOTE:met at the fair\r\nPHOTO;ENCODING=b;TYPE=JPEG:AAAA\r\nPHOTO;VALUE=uri:https://example.org/p.jpg\r\nX-ERI-SECRET:keep-out\r\nitem1.X-ABLabel:work\r\nEND:VCARD\r\n";

    fn entry() -> Entry {
        Entry {
            card_raw: CARD.as_bytes().to_vec(),
            notes: vec!["likes lemon tea".into()],
            relations: vec![
                ("friend".into(), "Luna Okoye".into()),
                ("boss of".into(), "Kai Ito".into()),
            ],
        }
    }

    #[test]
    fn a_vcard_4_has_the_whitelist_and_nothing_else() {
        let v = vcard_of(&entry()).unwrap();
        assert!(v.contains("VERSION:4.0"), "{v}");
        for keep in [
            "N:Lindqvist;Nova",
            "FN:Nova Lindqvist",
            "NICKNAME:Nov",
            "TEL",
            "+33 6 00 00 00 01",
            "EMAIL",
            "nova@example.org",
            "ADR",
            "BDAY:1991-08-21",
            "NOTE:met at the fair",
            "NOTE:likes lemon tea",
            "UID:nova-1",
        ] {
            assert!(v.contains(keep), "{keep} in {v}");
        }
        for out in [
            "PHOTO",
            "example.org/p.jpg",
            "AAAA",
            "X-ERI-SECRET",
            "X-ABLabel",
            "item1.",
        ] {
            assert!(!v.contains(out), "{out} must not be in {v}");
        }
        // it parses again, as 4.0, with the same indexes
        let again = vcard::parse(v.as_bytes()).unwrap();
        assert_eq!(again.version, Version::V4);
        let ix = again.index("");
        assert_eq!(
            (ix.family.as_str(), ix.given.as_str()),
            ("Lindqvist", "Nova")
        );
        assert_eq!(ix.bday, Some((Some(1991), 8, 21)));
    }

    #[test]
    fn relations_are_related_by_name() {
        let v = vcard_of(&entry()).unwrap();
        assert!(
            v.contains("RELATED;TYPE=friend;VALUE=text:Luna Okoye"),
            "{v}"
        );
        // a kind RFC 6350 does not name keeps the name and drops the type
        assert!(v.contains("RELATED;VALUE=text:Kai Ito"), "{v}");
    }

    #[test]
    fn a_group_card_and_a_card_without_a_name_are_not_exported() {
        let g = "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Team\r\nKIND:group\r\nEND:VCARD\r\n";
        assert!(
            vcard_of(&Entry {
                card_raw: g.as_bytes().to_vec(),
                notes: vec![],
                relations: vec![]
            })
            .is_none()
        );
        let n = "BEGIN:VCARD\r\nVERSION:4.0\r\nTEL:+33 6 00 00 00 02\r\nEND:VCARD\r\n";
        assert!(
            vcard_of(&Entry {
                card_raw: n.as_bytes().to_vec(),
                notes: vec![],
                relations: vec![]
            })
            .is_none()
        );
        assert!(
            vcard_of(&Entry {
                card_raw: b"not a card".to_vec(),
                notes: vec![],
                relations: vec![]
            })
            .is_none()
        );
    }

    #[test]
    fn the_name_is_made_from_n_when_fn_is_missing() {
        let c = "BEGIN:VCARD\r\nVERSION:3.0\r\nN:Okoye;Luna;;;\r\nEND:VCARD\r\n";
        let v = vcard_of(&Entry {
            card_raw: c.as_bytes().to_vec(),
            notes: vec![],
            relations: vec![],
        })
        .unwrap();
        assert!(v.contains("FN:Luna Okoye"), "{v}");
    }

    #[test]
    fn the_csv_carries_the_same_facts_and_guards_formulas() {
        let r = csv_record(&entry()).unwrap();
        let t = csv_text(&[r]);
        assert!(t.starts_with("\u{feff}name,given_name,"), "{t}");
        for must in [
            "Nova Lindqvist",
            "+33 6 00 00 00 01",
            "nova@example.org",
            "1 Example Street, Exampleville, 00000, Exampleland",
            "1991-08-21",
            "met at the fair | likes lemon tea",
            "friend: Luna Okoye",
        ] {
            assert!(t.contains(must), "{must} in {t}");
        }
        assert!(!t.contains("AAAA") && !t.contains("keep-out"));
        assert!(t.ends_with("\r\n"));
        assert_eq!(csv_cell("=1+1"), "'=1+1");
        assert_eq!(csv_cell("+33 6 12"), "+33 6 12");
        assert_eq!(csv_cell("-ab"), "'-ab");
        assert_eq!(csv_cell("a,\"b\""), "\"a,\"\"b\"\"\"");
    }
}
