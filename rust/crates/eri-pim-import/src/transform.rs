// SPDX-License-Identifier: MPL-2.0
//! The deterministic transforms applied to a source resource before it is stored. Each one is the same rule a device `PUT`
//! meets at the DAV listener (`bins/eri-pim/src/dav`), applied here so an import never stores what a phone could not.
//!
//! * Bytes are left EXACTLY as the source served them unless a rule below fires; a rule rewrites only the lines it names.
//! * Everything is a pure function of its input: the same bytes always give the same output (and so the same ETag).

use crate::bundle::{Mapping, SrcPerson};
use eri_pim_core::{ical, vcard};

/// Largest inline photo a device may `PUT` (`DavConfig::max_photo`).
pub const MAX_PHOTO: usize = 256 << 10;

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Flags {
    /// URI photos that are generated placeholders: dropped
    pub photo_placeholder_dropped: u32,
    /// URI photos of another kind: kept (a phone does not follow them), counted
    pub photo_uri_kept: u32,
    pub photo_inline_kept: u32,
    /// an inline photo above the DAV cap: dropped, and the card goes to review
    pub photo_too_large_dropped: u32,
    pub method_stripped: bool,
    pub attach_stripped: bool,
}

#[derive(Debug, Clone)]
pub struct Card {
    pub raw: String,
    pub uid: String,
    pub flags: Flags,
    pub changed: bool,
    pub keys: Vec<String>,
    pub name_key: String,
    pub bday: Option<(Option<i32>, u8, u8)>,
    pub version4: bool,
}

#[derive(Debug, Clone)]
pub struct Object {
    pub raw: String,
    pub uid: String,
    pub task: bool,
    pub flags: Flags,
    pub changed: bool,
    pub rrule: bool,
    pub attendees: bool,
    pub organizer: bool,
    pub alarms: usize,
    pub tzid: bool,
    pub all_day: bool,
    /// first start and last end (UTC); `latest` is `None` when the series has no known end (unbounded, COUNT, RDATE)
    pub started: Option<chrono::DateTime<chrono::Utc>>,
    pub latest: Option<chrono::DateTime<chrono::Utc>>,
}

/// Physical lines grouped into properties (a folded property is one group).
fn groups(text: &str) -> Vec<Vec<&str>> {
    let mut out: Vec<Vec<&str>> = vec![];
    for l in text.split_inclusive('\n') {
        if (l.starts_with(' ') || l.starts_with('\t'))
            && let Some(last) = out.last_mut()
        {
            last.push(l);
        } else {
            out.push(vec![l]);
        }
    }
    out
}

fn unfolded(g: &[&str]) -> String {
    let mut s = String::new();
    for (i, l) in g.iter().enumerate() {
        let l = l.trim_end_matches(['\r', '\n']);
        s.push_str(if i == 0 { l } else { &l[1..] });
    }
    s
}

/// Property name (upper case, group prefix removed) and the text after it, of an unfolded line.
fn name_and_rest(u: &str) -> (String, &str) {
    let end = u.find([':', ';']).unwrap_or(u.len());
    let head = &u[..end];
    let name = head.rsplit('.').next().unwrap_or(head).to_ascii_uppercase();
    (name, &u[end..])
}

fn rewrite(text: &str, mut keep: impl FnMut(&str, &str) -> bool) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut dropped = 0;
    for g in groups(text) {
        let u = unfolded(&g);
        let (name, rest) = name_and_rest(&u);
        if keep(&name, rest) {
            for l in g {
                out.push_str(l);
            }
        } else {
            dropped += 1;
        }
    }
    (out, dropped)
}

fn is_inline_photo(rest: &str) -> bool {
    let head = rest.split(':').next().unwrap_or("").to_ascii_uppercase();
    let v = rest.split_once(':').map_or("", |x| x.1);
    head.contains("ENCODING=B")
        || head.contains("ENCODING=BASE64")
        || v.to_ascii_lowercase().starts_with("data:")
}

/// A card as it will be stored. `Err` is a stable reason code.
pub fn card(src: &str, map: &Mapping, default_cc: &str) -> Result<Card, &'static str> {
    let mut flags = Flags::default();
    let first = vcard::parse(src.as_bytes()).map_err(|e| e.code())?;
    let ix = first.index(default_cc);
    if ix.uid.as_deref().is_none_or(str::is_empty) {
        return Err("pim.missing_uid");
    }
    let markers: Vec<String> = map
        .avatar_markers
        .iter()
        .map(|m| m.to_ascii_lowercase())
        .collect();
    let too_big =
        matches!(ix.photo, Some(vcard::Photo::Inline { approx_bytes }) if approx_bytes > MAX_PHOTO);
    let (text, _) = rewrite(src, |name, rest| {
        if name != "PHOTO" {
            return true;
        }
        if is_inline_photo(rest) {
            if too_big {
                flags.photo_too_large_dropped += 1;
                return false;
            }
            flags.photo_inline_kept += 1;
            return true;
        }
        let low = rest.to_ascii_lowercase();
        if markers.iter().any(|m| !m.is_empty() && low.contains(m)) {
            flags.photo_placeholder_dropped += 1;
            false
        } else {
            flags.photo_uri_kept += 1;
            true
        }
    });
    let card = vcard::parse(text.as_bytes()).map_err(|e| e.code())?;
    let ix = card.index(default_cc);
    let mut keys: Vec<String> = ix.phones_e164.iter().map(|p| format!("p:{p}")).collect();
    keys.extend(ix.emails.iter().map(|e| format!("e:{}", e.to_lowercase())));
    keys.sort();
    keys.dedup();
    Ok(Card {
        changed: text != src,
        raw: text,
        uid: ix.uid.unwrap_or_default(),
        flags,
        keys,
        name_key: norm_name(&ix.fn_),
        bday: ix.bday,
        version4: card.version == vcard::Version::V4,
    })
}

pub fn norm_name(s: &str) -> String {
    s.split_whitespace()
        .map(str::to_lowercase)
        .collect::<Vec<_>>()
        .join(" ")
}

/// Add a `BDAY` line before `END:VCARD`, in the file's own line ending.
pub fn inject_bday(raw: &str, bday: (Option<i32>, u8, u8), v4: bool) -> String {
    let nl = if raw.contains("\r\n") { "\r\n" } else { "\n" };
    let line = match (bday.0, v4) {
        (Some(y), _) => format!("BDAY:{y:04}-{:02}-{:02}", bday.1, bday.2),
        (None, true) => format!("BDAY:--{:02}{:02}", bday.1, bday.2),
        (None, false) => format!(
            "BDAY;X-APPLE-OMIT-YEAR=1604:1604-{:02}-{:02}",
            bday.1, bday.2
        ),
    };
    match raw.rfind("END:VCARD") {
        Some(i) => format!("{}{line}{nl}{}", &raw[..i], &raw[i..]),
        None => raw.to_string(),
    }
}

/// The card of a CRM contact that has no address-book card: a vCard 3.0 made from the fields the CRM has.
pub fn crm_card(p: &SrcPerson, uid: &str) -> String {
    fn esc(s: &str) -> String {
        s.replace('\\', "\\\\")
            .replace(',', "\\,")
            .replace(';', "\\;")
            .replace('\n', "\\n")
    }
    let fnm = format!("{} {}", p.first_name, p.last_name)
        .trim()
        .to_string();
    let fnm = if fnm.is_empty() {
        p.nickname.clone()
    } else {
        fnm
    };
    let mut s = String::from("BEGIN:VCARD\r\nVERSION:3.0\r\n");
    s.push_str(&format!(
        "UID:{}\r\nFN:{}\r\nN:{};{};;;\r\n",
        esc(uid),
        esc(&fnm),
        esc(&p.last_name),
        esc(&p.first_name)
    ));
    if !p.nickname.is_empty() {
        s.push_str(&format!("NICKNAME:{}\r\n", esc(&p.nickname)));
    }
    if !p.company.is_empty() {
        s.push_str(&format!("ORG:{}\r\n", esc(&p.company)));
    }
    if !p.job.is_empty() {
        s.push_str(&format!("TITLE:{}\r\n", esc(&p.job)));
    }
    for t in &p.phones {
        s.push_str(&format!("TEL:{}\r\n", esc(t)));
    }
    for e in &p.emails {
        s.push_str(&format!("EMAIL:{}\r\n", esc(e)));
    }
    s.push_str("END:VCARD\r\n");
    s
}

/// `YYYY-MM-DD` / `0000-MM-DD` -> (year, month, day).
pub fn parse_bday(s: &str) -> Option<(Option<i32>, u8, u8)> {
    let (y, rest) = s.split_once('-')?;
    let (m, d) = rest.split_once('-')?;
    let (y, m, d): (i32, u8, u8) = (y.parse().ok()?, m.parse().ok()?, d.get(..2)?.parse().ok()?);
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return None;
    }
    Some((if y == 0 { None } else { Some(y) }, m, d))
}

/// A calendar object as it will be stored. `Err` is a stable reason code (`journal` = a `VJOURNAL`, skipped).
pub fn object(src: &str) -> Result<Object, &'static str> {
    let mut flags = Flags::default();
    let mut text = src.to_string();
    let mut parsed = ical::parse(text.as_bytes());
    if matches!(parsed, Err(eri_pim_core::Error::MethodPresent)) {
        // a stored object is never a scheduling message: the METHOD line goes, the event stays
        let mut depth = 0;
        let (t, n) = rewrite(&text, |name, rest| {
            if name == "BEGIN" {
                depth += 1;
            } else if name == "END" {
                depth -= 1;
            }
            !(name == "METHOD" && depth == 1 && rest.starts_with(':'))
        });
        flags.method_stripped = n > 0;
        text = t;
        parsed = ical::parse(text.as_bytes());
    }
    let cal = parsed.map_err(|e| e.code())?;
    if cal.items().iter().any(|c| c.name == "VJOURNAL") {
        return Err("journal");
    }
    let inline_attach = |l: &eri_pim_core::content::Line| {
        l.name == "ATTACH"
            && (l.has_param_value("ENCODING", "BASE64")
                || l.has_param_value("ENCODING", "b")
                || l.has_param_value("VALUE", "BINARY")
                || !l.value.contains(':'))
    };
    fn any_attach(c: &ical::Component, f: &dyn Fn(&eri_pim_core::content::Line) -> bool) -> bool {
        c.props.iter().any(f) || c.children.iter().any(|x| any_attach(x, f))
    }
    if any_attach(&cal.root, &inline_attach) {
        // the same acceptance rule as a device PUT: an attachment is a reference, never inline bytes
        let (t, n) = rewrite(&text, |name, rest| {
            if name != "ATTACH" {
                return true;
            }
            let h = rest.split(':').next().unwrap_or("").to_ascii_uppercase();
            let v = rest.split_once(':').map_or("", |x| x.1);
            !(h.contains("ENCODING=BASE64")
                || h.contains("ENCODING=B")
                || h.contains("VALUE=BINARY")
                || !v.contains(':'))
        });
        flags.attach_stripped = n > 0;
        text = t;
    }
    let cal = ical::parse(text.as_bytes()).map_err(|e| e.code())?;
    let ix = cal.index().map_err(|e| e.code())?;
    Ok(Object {
        changed: text != src,
        task: ix.kind == ical::Kind::Todo,
        uid: ix.uid,
        raw: text,
        flags,
        rrule: ix.has_rrule,
        attendees: ix.attendees > 0,
        organizer: ix.has_organizer,
        alarms: ix.alarms,
        tzid: ix.tzid.is_some(),
        all_day: ix.all_day,
        started: ix.dtstart_utc,
        latest: if ix.unbounded || ix.needs_expansion {
            None
        } else {
            ix.last_occurrence_utc.or(ix.dtend_utc).or(ix.dtstart_utc)
        },
    })
}
