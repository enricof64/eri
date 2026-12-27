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
