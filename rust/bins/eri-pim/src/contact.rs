// SPDX-License-Identifier: MPL-2.0
//! A person as `/v1/crm` shows them: derived from the stored vCard and the Brain's own columns, and the card edits that
//! `POST`/`PATCH /contacts` make. The card holds names, numbers, addresses, organisation and birthday; the Brain's
//! description, tags and notes never go into it.

use chrono::{Datelike, NaiveDate};
use eri_pim_core::content::{self, Line, escape_text, unescape_text};
use eri_pim_core::vcard::{self, VCard, Version};
use eri_pim_store::people::PersonView;
use serde_json::{Value, json};

#[derive(Debug, Clone, Default)]
pub struct Contact {
    pub first: String,
    pub last: String,
    pub nickname: String,
    pub company: String,
    pub job: String,
    /// (year when known, month, day)
    pub birthday: Option<(Option<i32>, u32, u32)>,
    pub phones: Vec<String>,
    pub emails: Vec<String>,
    /// street, city, postal code, country
    pub addresses: Vec<[String; 4]>,
}

fn first_of(card: &VCard, name: &str) -> Option<String> {
    card.lines
        .iter()
        .find(|l| l.name == name)
        .map(|l| unescape_text(&l.value))
}

pub fn read_card(raw: &[u8]) -> Contact {
    let Ok(card) = vcard::parse(raw) else {
        return Contact::default();
    };
    let mut c = Contact::default();
    if let Some(n) = card.lines.iter().find(|l| l.name == "N") {
        let parts = content::split_unescaped(&n.value, ';');
        c.last = parts
            .first()
            .map(|s| unescape_text(s))
            .unwrap_or_default()
            .trim()
            .to_string();
        c.first = parts
            .get(1)
            .map(|s| unescape_text(s))
            .unwrap_or_default()
            .trim()
            .to_string();
    }
    if c.first.is_empty() && c.last.is_empty() {
        c.first = first_of(&card, "FN").unwrap_or_default().trim().to_string();
    }
    c.nickname = first_of(&card, "NICKNAME")
        .unwrap_or_default()
        .trim()
        .to_string();
    c.company = card
        .lines
        .iter()
        .find(|l| l.name == "ORG")
        .and_then(|l| {
            content::split_unescaped(&l.value, ';')
                .first()
                .map(|s| unescape_text(s))
        })
        .unwrap_or_default()
        .trim()
        .to_string();
    c.job = first_of(&card, "TITLE")
        .unwrap_or_default()
        .trim()
        .to_string();
    let ix = card.index("");
    c.birthday = ix.bday.map(|(y, m, d)| (y, u32::from(m), u32::from(d)));
    for l in card.lines.iter().filter(|l| l.name == "TEL") {
        let v = unescape_text(&l.value);
        let v = v.trim().trim_start_matches("tel:").trim().to_string();
        if !v.is_empty() {
            c.phones.push(v);
        }
    }
    for l in card.lines.iter().filter(|l| l.name == "EMAIL") {
        let v = unescape_text(&l.value);
        let v = v.trim().trim_start_matches("mailto:").trim().to_string();
        if !v.is_empty() {
            c.emails.push(v);
        }
    }
    for l in card.lines.iter().filter(|l| l.name == "ADR") {
        let p = content::split_unescaped(&l.value, ';');
        let g = |i: usize| {
            p.get(i)
                .map(|s| unescape_text(s))
                .unwrap_or_default()
                .trim()
                .to_string()
        };
        c.addresses.push([g(2), g(3), g(5), g(6)]);
    }
    c
}

impl Contact {
    /// `First Last (nickname)`, as the list and the detail print it.
    pub fn complete_name(&self) -> String {
        let base = format!("{} {}", self.first, self.last).trim().to_string();
        if self.nickname.is_empty() {
            base
        } else {
            format!("{base} ({})", self.nickname)
        }
    }

    /// `First Last`, no nickname (what a relationship line prints).
    pub fn plain_name(&self) -> String {
        format!("{} {}", self.first, self.last).trim().to_string()
    }

    pub fn birthdate_iso(&self) -> Option<String> {
        match self.birthday {
            Some((Some(y), m, d)) => Some(format!("{y:04}-{m:02}-{d:02}")),
            _ => None,
        }
    }

    /// Whole years on `today` (the birthday counts on its day).
    pub fn age(&self, today: NaiveDate) -> Option<i64> {
        let (Some(y), m, d) = self.birthday? else {
            return None;
        };
        let mut a = i64::from(today.year() - y);
        if (today.month(), today.day()) < (m, d) {
            a -= 1;
        }
        Some(a)
    }
}

fn nul(s: &str) -> Value {
    if s.is_empty() {
        Value::Null
    } else {
        Value::String(s.to_string())
    }
}

/// The contact object of `GET /v1/crm/contacts/{id}` (and of create and update).
pub fn native(p: &PersonView, c: &Contact, today: NaiveDate, relationships: Value) -> Value {
    let bd = match c.birthday {
        Some((Some(y), m, d)) => {
            json!({"date": format!("{y:04}-{m:02}-{d:02}T00:00:00Z"), "is_year_unknown": false, "age": c.age(today)})
        }
        Some((None, _, _)) => json!({"date": null, "is_year_unknown": true, "age": null}),
        None => json!({"date": null, "is_year_unknown": false, "age": null}),
    };
    json!({
        "id": p.id, "complete_name": c.complete_name(), "first_name": c.first, "last_name": nul(&c.last), "nickname": nul(&c.nickname),
        "is_self": p.kind == "self",
        "description": nul(&p.description), "is_dead": false, "updated_at": p.updated_at,
        "information": {"career": {"job": nul(&c.job), "company": nul(&c.company)}, "dates": {"birthdate": bd},
                        // kept for the clients that read it: ERI keeps no gender
                        "gender": "Unknown", "relationships": relationships},
    })
}

// ── building and editing cards ───────────────────────────────────────────────────

/// What a create or an update may set (`None` = leave as it is).
#[derive(Debug, Default, Clone)]
pub struct Edit {
    pub first: Option<String>,
    pub last: Option<String>,
    pub nickname: Option<String>,
    /// `Some("")` clears the birthday
    pub birthdate: Option<String>,
    pub email: Option<String>,
    pub phone: Option<String>,
    /// organisation; `Some("")` clears it
    pub org: Option<String>,
    /// job title; `Some("")` clears it
    pub title: Option<String>,
    /// the WHOLE list of numbers: those not in it are removed, new ones added (a line that stays keeps its parameters)
    pub phones: Option<Vec<String>>,
    /// the WHOLE list of e-mail addresses (same rule)
    pub emails: Option<Vec<String>>,
    /// the WHOLE list of addresses: street, city, postal code, country
    pub addresses: Option<Vec<[String; 4]>>,
}

/// Longest list and text an edit may carry (a card is not a database).
pub const MAX_LIST: usize = 20;
pub const MAX_TEXT: usize = 300;

/// Keep the lines of `name` whose (normalised) value is still wanted, drop the others, append the wanted ones that are new.
fn replace_list(
    lines: &mut Vec<Line>,
    name: &str,
    wanted: &[String],
    norm: impl Fn(&str) -> String,
) {
    let want: Vec<String> = wanted
        .iter()
        .map(|w| norm(w))
        .filter(|w| !w.is_empty())
        .collect();
    let mut seen: Vec<String> = vec![];
    lines.retain(|l| {
        if l.name != name {
            return true;
        }
        let v = norm(&unescape_text(&l.value));
        if want.contains(&v) && !seen.contains(&v) {
            seen.push(v);
            true
        } else {
            false
        }
    });
    for w in want {
        if !seen.contains(&w) {
            seen.push(w.clone());
            lines.push(Line::new(name, &escape_text(&w)));
        }
    }
}

fn plain(v: &str) -> String {
    v.trim()
        .trim_start_matches("tel:")
        .trim_start_matches("mailto:")
        .trim()
        .to_string()
}

fn adr_value(a: &[String; 4]) -> String {
    // ADR: pobox;ext;street;locality;region;postcode;country
    format!(
        ";;{};{};;{};{}",
        escape_text(a[0].trim()),
        escape_text(a[1].trim()),
        escape_text(a[2].trim()),
        escape_text(a[3].trim())
    )
}

fn adr_key(value: &str) -> [String; 4] {
    let p = content::split_unescaped(value, ';');
    let g = |i: usize| {
        p.get(i)
            .map(|s| unescape_text(s))
            .unwrap_or_default()
            .trim()
            .to_string()
    };
    [g(2), g(3), g(5), g(6)]
}

fn set_line(lines: &mut Vec<Line>, name: &str, value: Option<String>) {
    lines.retain(|l| l.name != name);
    if let Some(v) = value {
        lines.push(Line::new(name, &v));
    }
}

fn names_of(lines: &[Line]) -> (String, String) {
    let n = lines.iter().find(|l| l.name == "N");
    let parts = n
        .map(|n| content::split_unescaped(&n.value, ';'))
        .unwrap_or_default();
    (
        parts.get(1).map(|s| unescape_text(s)).unwrap_or_default(),
        parts.first().map(|s| unescape_text(s)).unwrap_or_default(),
    )
}

/// Apply an edit to a card. Every other line (X- properties, photos, groups, parameters) survives; the result is the
/// canonical text of the edited card.
pub fn edit_card(card: &mut VCard, e: &Edit) {
    let (mut first, mut last) = names_of(&card.lines);
    if let Some(f) = &e.first {
        first = f.trim().to_string();
    }
    if let Some(l) = &e.last {
        last = l.trim().to_string();
    }
    if e.first.is_some() || e.last.is_some() {
        card.lines.retain(|l| l.name != "N" && l.name != "FN");
        card.lines.insert(
            0,
            Line::new("FN", &escape_text(format!("{first} {last}").trim())),
        );
        card.lines.insert(
            0,
            Line::new(
                "N",
                &format!("{};{};;;", escape_text(&last), escape_text(&first)),
            ),
        );
    }
    if let Some(n) = &e.nickname {
        set_line(
            &mut card.lines,
            "NICKNAME",
            (!n.trim().is_empty()).then(|| escape_text(n.trim())),
        );
    }
    if let Some(b) = &e.birthdate {
        set_line(
            &mut card.lines,
            "BDAY",
            (b.len() >= 10).then(|| b[..10].to_string()),
        );
    }
    if let Some(o) = &e.org {
        // only the company part of ORG is edited; a unit after the first `;` is kept
        let rest: Vec<String> = card
            .lines
            .iter()
            .find(|l| l.name == "ORG")
            .map(|l| {
                content::split_unescaped(&l.value, ';')
                    .into_iter()
                    .skip(1)
                    .collect()
            })
            .unwrap_or_default();
        let v = o.trim();
        let value = if v.is_empty() && rest.iter().all(|r| r.is_empty()) {
            None
        } else {
            Some(
                std::iter::once(escape_text(v))
                    .chain(rest)
                    .collect::<Vec<_>>()
                    .join(";"),
            )
        };
        set_line(&mut card.lines, "ORG", value);
    }
    if let Some(t) = &e.title {
        set_line(
            &mut card.lines,
            "TITLE",
            (!t.trim().is_empty()).then(|| escape_text(t.trim())),
        );
    }
    if let Some(l) = &e.phones {
        replace_list(&mut card.lines, "TEL", l, plain);
    }
    if let Some(l) = &e.emails {
        replace_list(&mut card.lines, "EMAIL", l, plain);
    }
    if let Some(l) = &e.addresses {
        let want: Vec<[String; 4]> = l
            .iter()
            .filter(|a| a.iter().any(|x| !x.trim().is_empty()))
            .cloned()
            .collect();
        let mut seen: Vec<[String; 4]> = vec![];
        card.lines.retain(|x| {
            if x.name != "ADR" {
                return true;
            }
            let k = adr_key(&x.value);
            if want.contains(&k) && !seen.contains(&k) {
                seen.push(k);
                true
            } else {
                false
            }
        });
        for a in want {
            if !seen.contains(&a) {
                card.lines.push(Line::new("ADR", &adr_value(&a)));
                seen.push(a);
            }
        }
    }
    if let Some(m) = e.email.as_deref().map(str::trim).filter(|m| !m.is_empty())
        && !card
            .lines
            .iter()
            .any(|l| l.name == "EMAIL" && unescape_text(&l.value).trim() == m)
    {
        card.lines.push(Line::new("EMAIL", &escape_text(m)));
    }
    if let Some(t) = e.phone.as_deref().map(str::trim).filter(|t| !t.is_empty())
        && !card
            .lines
            .iter()
            .any(|l| l.name == "TEL" && unescape_text(&l.value).trim() == t)
    {
        card.lines.push(Line::new("TEL", &escape_text(t)));
    }
}

/// A new vCard 4.0 with a fresh UID. Returns (uid, bytes).
pub fn new_card(e: &Edit) -> (String, Vec<u8>) {
    let uid = format!("urn:uuid:{}", uuid::Uuid::now_v7());
    let mut card = VCard {
        version: Version::V4,
        lines: vec![Line::new("UID", &uid)],
    };
    edit_card(&mut card, e);
    (uid, card.to_string_canonical().into_bytes())
}

#[cfg(test)]
mod edit_tests {
    use super::*;

    const CARD: &[u8] = b"BEGIN:VCARD\r\nVERSION:4.0\r\nUID:urn:uuid:11111111-1111-4111-8111-111111111111\r\nFN:Nova Example\r\nN:Example;Nova;;;\r\nORG:Acme Care;Studio\r\nTEL;TYPE=cell:+1 555 010 0111\r\nTEL:+1 555 010 0122\r\nEMAIL;TYPE=work:nova@example.org\r\nADR;TYPE=home:;;1 Example Street;Exampleville;;00000;Exampleland\r\nEND:VCARD\r\n";

    fn edit(card: &[u8], e: &Edit) -> Contact {
        let mut c = vcard::parse(card).unwrap();
        edit_card(&mut c, e);
        read_card(&c.to_string_canonical().into_bytes())
    }

    #[test]
    fn organisation_and_title_are_set_or_cleared() {
        let c = edit(
            CARD,
            &Edit {
                org: Some("Acme Labs".into()),
                title: Some("Nurse".into()),
                ..Default::default()
            },
        );
        assert_eq!((c.company.as_str(), c.job.as_str()), ("Acme Labs", "Nurse"));
        let c = edit(
            CARD,
            &Edit {
                org: Some(String::new()),
                ..Default::default()
            },
        );
        assert_eq!(
            c.company, "",
            "the company part is cleared; the unit after it is kept on the card"
        );
        let mut card = vcard::parse(CARD).unwrap();
        edit_card(
            &mut card,
            &Edit {
                org: Some("Acme Labs".into()),
                ..Default::default()
            },
        );
        assert!(card.to_string_canonical().contains("ORG:Acme Labs;Studio"));
    }

    #[test]
    fn a_list_replaces_the_whole_list_and_a_line_that_stays_keeps_its_type() {
        let e = Edit {
            phones: Some(vec!["+1 555 010 0122".into(), "+1 555 010 0133".into()]),
            emails: Some(vec![]),
            ..Default::default()
        };
        let mut card = vcard::parse(CARD).unwrap();
        edit_card(&mut card, &e);
        let out = card.to_string_canonical();
        let c = read_card(out.as_bytes());
        assert_eq!(c.phones, vec!["+1 555 010 0122", "+1 555 010 0133"]);
        assert!(c.emails.is_empty());
        let kept = vcard::parse(CARD).unwrap();
        assert!(kept.to_string_canonical().contains("TEL;TYPE=cell"));
        assert!(!out.contains("TEL;TYPE=cell"), "the removed number is gone");
    }

    #[test]
    fn an_absent_list_changes_nothing_and_a_repeat_is_not_doubled() {
        let c = edit(
            CARD,
            &Edit {
                first: Some("Nova".into()),
                ..Default::default()
            },
        );
        assert_eq!(c.phones.len(), 2);
        let c = edit(
            CARD,
            &Edit {
                phones: Some(vec!["+1 555 010 0111".into(), "tel:+1 555 010 0111".into()]),
                ..Default::default()
            },
        );
        assert_eq!(c.phones, vec!["+1 555 010 0111"]);
    }

    #[test]
    fn addresses_are_replaced_as_a_list() {
        let new = [
            "2 Sample Road".to_string(),
            "Sampletown".to_string(),
            "11111".to_string(),
            "Exampleland".to_string(),
        ];
        let c = edit(
            CARD,
            &Edit {
                addresses: Some(vec![new.clone()]),
                ..Default::default()
            },
        );
        assert_eq!(c.addresses, vec![new]);
        let c = edit(
            CARD,
            &Edit {
                addresses: Some(vec![]),
                ..Default::default()
            },
        );
        assert!(c.addresses.is_empty());
    }

    #[test]
    fn text_with_separators_cannot_forge_another_line() {
        let c = edit(
            CARD,
            &Edit {
                phones: Some(vec!["1;TYPE=x:2".into()]),
                org: Some("A;B".into()),
                ..Default::default()
            },
        );
        assert_eq!(c.phones, vec!["1;TYPE=x:2"]);
        assert_eq!(c.company, "A;B");
    }
}
