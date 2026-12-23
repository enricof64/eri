// SPDX-License-Identifier: MPL-2.0
//! vCard 3.0 and 4.0 (RFC 2426, RFC 6350). One card per resource.

use crate::content::{self, Line};
use crate::{Error, Limits};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Version {
    V3,
    V4,
}

impl Version {
    pub fn as_str(self) -> &'static str {
        match self {
            Version::V3 => "3.0",
            Version::V4 => "4.0",
        }
    }
}

/// A parsed card: its version and every property line, in order, escaped form kept (X- properties, groups and
/// parameters survive).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct VCard {
    pub version: Version,
    pub lines: Vec<Line>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Photo {
    /// Bytes carried inside the card (`ENCODING=b` or a `data:` URI): the decoded size is an estimate from the base64 length.
    Inline { approx_bytes: usize },
    /// A link. The mirror and the migration drop or embed these; a phone does not follow them.
    Uri,
}

/// What the service indexes (all derived from the raw bytes; rebuildable).
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct CardIndex {
    pub uid: Option<String>,
    pub fn_: String,
    pub family: String,
    pub given: String,
    pub org: String,
    pub title: String,
    pub phones_e164: Vec<String>,
    pub emails: Vec<String>,
    /// (year if known, month, day)
    pub bday: Option<(Option<i32>, u8, u8)>,
    pub photo: Option<Photo>,
    /// `KIND:group` or the Apple form
    pub is_group: bool,
    pub member_count: usize,
    pub x_props: usize,
}

pub fn parse(bytes: &[u8]) -> Result<VCard, Error> {
    parse_with(bytes, &Limits::CARD)
}

pub fn parse_with(bytes: &[u8], lim: &Limits) -> Result<VCard, Error> {
    let text = content::decode(bytes, lim)?;
    let lines = content::parse_lines(&text, lim)?;
    let mut it = lines.into_iter();
    match it.next() {
        Some(l)
            if l.name == "BEGIN" && l.value.eq_ignore_ascii_case("VCARD") && l.group.is_none() => {}
        _ => return Err(Error::NotACard),
    }
    let mut body = Vec::new();
    let mut ended = false;
    let mut rest = Vec::new();
    for l in it {
        if ended {
            rest.push(l);
        } else if l.name == "END" && l.value.eq_ignore_ascii_case("VCARD") {
            ended = true;
        } else if l.name == "BEGIN" {
            return Err(Error::NotACard); // vCards do not nest
        } else {
            body.push(l);
        }
    }
    if !ended {
        return Err(Error::NotACard);
    }
    if let Some(l) = rest.first() {
        return Err(if l.name == "BEGIN" {
            Error::MultipleCards
        } else {
            Error::TrailingData
        });
    }
    let version = match body
        .iter()
        .find(|l| l.name == "VERSION")
        .map(|l| l.value.trim())
    {
        Some("3.0") => Version::V3,
        Some("4.0") => Version::V4,
        _ => return Err(Error::UnsupportedVersion),
    };
    Ok(VCard {
        version,
        lines: body,
    })
}

impl VCard {
    /// Canonical text: CRLF, folded at 75 octets, `BEGIN`/`VERSION` first. For tests and the combined export only: the
    /// service serves stored bytes, never this.
    pub fn to_string_canonical(&self) -> String {
        let mut out = String::new();
        content::write_line(&mut out, &Line::new("BEGIN", "VCARD"));
        content::write_line(&mut out, &Line::new("VERSION", self.version.as_str()));
        for l in self.lines.iter().filter(|l| l.name != "VERSION") {
            content::write_line(&mut out, l);
        }
        content::write_line(&mut out, &Line::new("END", "VCARD"));
        out
    }

    fn first(&self, name: &str) -> Option<&Line> {
        self.lines.iter().find(|l| l.name == name)
    }

    pub fn index(&self, default_cc: &str) -> CardIndex {
        let mut ix = CardIndex {
            uid: self
                .first("UID")
                .map(|l| content::unescape_text(l.value.trim()))
                .filter(|s| !s.is_empty()),
            ..CardIndex::default()
        };
        ix.fn_ = self
            .first("FN")
            .map(|l| content::unescape_text(&l.value))
            .unwrap_or_default();
        if let Some(n) = self.first("N") {
            let parts = content::split_unescaped(&n.value, ';');
            ix.family = parts
                .first()
                .map(|s| content::unescape_text(s))
                .unwrap_or_default();
            ix.given = parts
                .get(1)
                .map(|s| content::unescape_text(s))
                .unwrap_or_default();
        }
        if let Some(o) = self.first("ORG") {
            ix.org = content::split_unescaped(&o.value, ';')
                .first()
                .map(|s| content::unescape_text(s))
                .unwrap_or_default();
        }
        ix.title = self
            .first("TITLE")
            .map(|l| content::unescape_text(&l.value))
            .unwrap_or_default();
        for l in self.lines.iter().filter(|l| l.name == "TEL") {
            if let Some(p) =
                crate::phone::normalize_e164(&content::unescape_text(&l.value), default_cc)
                && !ix.phones_e164.contains(&p)
            {
                ix.phones_e164.push(p);
            }
        }
        for l in self.lines.iter().filter(|l| l.name == "EMAIL") {
            let e = content::unescape_text(l.value.trim())
                .trim_start_matches("mailto:")
                .to_ascii_lowercase();
            if !e.is_empty() && !ix.emails.contains(&e) {
                ix.emails.push(e);
            }
        }
        if let Some(b) = self.first("BDAY") {
            let omit = b.params.iter().any(|(n, _)| n == "X-APPLE-OMIT-YEAR");
            ix.bday = parse_bday(&b.value, omit);
        }
        if let Some(p) = self.first("PHOTO") {
            ix.photo = Some(photo_of(p));
        }
        ix.is_group = self.lines.iter().any(|l| {
            (l.name == "KIND" && l.value.trim().eq_ignore_ascii_case("group"))
                || (l.name == "X-ADDRESSBOOKSERVER-KIND"
                    && l.value.trim().eq_ignore_ascii_case("group"))
        });
        ix.member_count = self
            .lines
            .iter()
            .filter(|l| l.name == "MEMBER" || l.name == "X-ADDRESSBOOKSERVER-MEMBER")
            .count();
        ix.x_props = self
            .lines
            .iter()
            .filter(|l| l.name.starts_with("X-"))
            .count();
        ix
    }
}

fn photo_of(l: &Line) -> Photo {
    let enc_b = l.has_param_value("ENCODING", "b") || l.has_param_value("ENCODING", "base64");
    let v = l.value.trim();
    if let Some(rest) = v.strip_prefix("data:") {
        let b64 = rest.split_once(',').map(|(_, d)| d.trim()).unwrap_or("");
        let pad = b64.bytes().rev().take_while(|b| *b == b'=').count().min(2);
        return Photo::Inline {
            approx_bytes: (b64.len() / 4 * 3).saturating_sub(pad),
        };
    }
    if enc_b {
        let pad = v.bytes().rev().take_while(|b| *b == b'=').count().min(2);
        return Photo::Inline {
            approx_bytes: (v.len() / 4 * 3).saturating_sub(pad),
        };
    }
    Photo::Uri
}

/// `1985-03-14`, `19850314`, `--0314`, `--03-14`, `1985-03-14T10:00:00Z`; a year of 1604 with `X-APPLE-OMIT-YEAR` is "no year".
fn parse_bday(v: &str, omit_year_marker: bool) -> Option<(Option<i32>, u8, u8)> {
    let v = v.trim();
    let date = v.split('T').next().unwrap_or(v);
    let digits: String = date.chars().filter(|c| c.is_ascii_digit()).collect();
    let (y, m, d) = if date.starts_with("--") {
        if digits.len() != 4 {
            return None;
        }
        (
            None,
            digits[0..2].parse::<u8>().ok()?,
            digits[2..4].parse::<u8>().ok()?,
        )
    } else {
        if digits.len() != 8 {
            return None;
        }
        let y: i32 = digits[0..4].parse().ok()?;
        let y = if omit_year_marker && y == 1604 {
            None
        } else {
            Some(y)
        };
        (
            y,
            digits[4..6].parse::<u8>().ok()?,
            digits[6..8].parse::<u8>().ok()?,
        )
    };
    if !(1..=12).contains(&m) || !(1..=31).contains(&d) {
        return None;
    }
    Some((y, m, d))
}
