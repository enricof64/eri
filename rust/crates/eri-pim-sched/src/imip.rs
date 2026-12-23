// SPDX-License-Identifier: MPL-2.0
//! The e-mail that carries an iTIP message (RFC 6047): a plain-text part for people, and the calendar part with its `method`.

use eri_pim_core::ical::Calendar;
use sha2::{Digest, Sha256};

const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

fn base64_lines(b: &[u8]) -> String {
    let mut s = String::new();
    for chunk in b.chunks(57) {
        for t in chunk.chunks(3) {
            let n = (u32::from(t[0]) << 16)
                | (u32::from(*t.get(1).unwrap_or(&0)) << 8)
                | u32::from(*t.get(2).unwrap_or(&0));
            for k in 0..4 {
                if k <= t.len() {
                    s.push(B64[((n >> (18 - 6 * k)) & 63) as usize] as char);
                } else {
                    s.push('=');
                }
            }
        }
        s.push_str("\r\n");
    }
    s
}

pub struct Mail<'a> {
    pub from: &'a str,
    pub to: &'a str,
    pub subject: &'a str,
    /// the human sentence
    pub text: &'a str,
    pub method: &'a str,
    pub message_id: &'a str,
    /// RFC 2822 date
    pub date: &'a str,
}

fn clean(s: &str) -> String {
    s.chars().filter(|c| !matches!(c, '\r' | '\n')).collect()
}

/// The whole message. A header value never holds a line break, whatever an event's title says.
pub fn render(m: &Mail, cal: &Calendar) -> Vec<u8> {
    let ics = cal.to_string_canonical();
    let component =
        cal.items().first().map_or(
            "VEVENT",
            |c| if c.name == "VTODO" { "VTODO" } else { "VEVENT" },
        );
    let boundary = {
        let mut h = Sha256::new();
        h.update(m.message_id.as_bytes());
        h.update(ics.as_bytes());
        let d: String = h
            .finalize()
            .iter()
            .take(8)
            .map(|b| format!("{b:02x}"))
            .collect();
        format!("=_eri_{d}")
    };
    let mut out = String::new();
    out.push_str(&format!(
        "From: {}\r\nTo: {}\r\nSubject: {}\r\nDate: {}\r\nMessage-ID: <{}>\r\n",
        clean(m.from),
        clean(m.to),
        clean(m.subject),
        clean(m.date),
        clean(m.message_id)
    ));
    out.push_str("MIME-Version: 1.0\r\nAuto-Submitted: auto-generated\r\n");
    out.push_str(&format!(
        "Content-Type: multipart/alternative; boundary=\"{boundary}\"\r\n\r\n"
    ));
    out.push_str(&format!("--{boundary}\r\nContent-Type: text/plain; charset=UTF-8\r\nContent-Transfer-Encoding: base64\r\n\r\n{}", base64_lines(m.text.as_bytes())));
    out.push_str(&format!(
        "--{boundary}\r\nContent-Type: text/calendar; charset=UTF-8; method={}; component={}\r\nContent-Transfer-Encoding: base64\r\n\r\n{}",
        clean(m.method),
        component,
        base64_lines(ics.as_bytes())
    ));
    out.push_str(&format!("--{boundary}--\r\n"));
    out.into_bytes()
}

// ---------------------------------------------------------------------------------------------------------------------------
// Reading what arrived (RFC 6047): the calendar part of a mail, found without trusting anything it says about itself.
// ---------------------------------------------------------------------------------------------------------------------------

/// The calendar part of a mail.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Found {
    /// the `method` the part's `Content-Type` announced (upper case, may be empty); the calendar's own `METHOD` is the one that counts
    pub announced_method: String,
    /// the decoded `text/calendar` bytes
    pub ics: Vec<u8>,
}

const MAX_MAIL: usize = 4 * 1024 * 1024;
const MAX_DEPTH: usize = 6;
const MAX_PARTS: usize = 64;

fn b64_value(c: u8) -> Option<u8> {
    match c {
        b'A'..=b'Z' => Some(c - b'A'),
        b'a'..=b'z' => Some(c - b'a' + 26),
        b'0'..=b'9' => Some(c - b'0' + 52),
        b'+' => Some(62),
        b'/' => Some(63),
        _ => None,
    }
}

fn decode_base64(s: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(s.len() / 4 * 3);
    let (mut acc, mut n) = (0u32, 0);
    for &c in s {
        if c == b'=' {
            break;
        }
        let Some(v) = b64_value(c) else { continue }; // whitespace and anything else is skipped
        acc = (acc << 6) | u32::from(v);
        n += 1;
        if n == 4 {
            out.extend_from_slice(&[(acc >> 16) as u8, (acc >> 8) as u8, acc as u8]);
            acc = 0;
            n = 0;
        }
    }
    match n {
        2 => out.push((acc >> 4) as u8),
        3 => out.extend_from_slice(&[(acc >> 10) as u8, (acc >> 2) as u8]),
        _ => {}
    }
    out
}

fn decode_qp(s: &[u8]) -> Vec<u8> {
    let hex = |c: u8| (c as char).to_digit(16).map(|d| d as u8);
    let mut out = Vec::with_capacity(s.len());
    let mut i = 0;
    while i < s.len() {
        if s[i] == b'=' {
            if i + 1 < s.len() && (s[i + 1] == b'\n' || s[i + 1] == b'\r') {
                // a soft line break
                i += 2;
                if s[i - 1] == b'\r' && i < s.len() && s[i] == b'\n' {
                    i += 1;
                }
                continue;
            }
            if i + 2 < s.len()
                && let (Some(h), Some(l)) = (hex(s[i + 1]), hex(s[i + 2]))
            {
                out.push(h * 16 + l);
                i += 3;
                continue;
            }
        }
        out.push(s[i]);
        i += 1;
    }
    out
}

struct Part<'a> {
    headers: Vec<(String, String)>,
    body: &'a [u8],
}

fn split_part(raw: &[u8]) -> Part<'_> {
    let (head_end, body_start) = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .map(|p| (p, p + 4))
        .or_else(|| {
            raw.windows(2)
                .position(|w| w == b"\n\n")
                .map(|p| (p, p + 2))
        })
        .unwrap_or((raw.len(), raw.len()));
    let head = String::from_utf8_lossy(&raw[..head_end]).replace("\r\n", "\n");
    let mut headers: Vec<(String, String)> = Vec::new();
    for l in head.split('\n') {
        if (l.starts_with(' ') || l.starts_with('\t')) && !headers.is_empty() {
            if let Some(last) = headers.last_mut() {
                last.1.push(' ');
                last.1.push_str(l.trim());
            }
        } else if let Some((k, v)) = l.split_once(':') {
            headers.push((k.trim().to_ascii_lowercase(), v.trim().to_string()));
        }
    }
    Part {
        headers,
        body: &raw[body_start.min(raw.len())..],
    }
}

fn hdr<'a>(p: &'a Part, name: &str) -> Option<&'a str> {
    p.headers
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

/// `(type/subtype lower-case, parameters with lower-case names)`.
fn content_type(v: &str) -> (String, Vec<(String, String)>) {
    let mut it = v.split(';');
    let ty = it.next().unwrap_or("").trim().to_ascii_lowercase();
    let params = it
        .filter_map(|p| {
            let (k, val) = p.split_once('=')?;
            Some((
                k.trim().to_ascii_lowercase(),
                val.trim().trim_matches('"').to_string(),
            ))
        })
        .collect();
    (ty, params)
}

fn param<'a>(params: &'a [(String, String)], name: &str) -> Option<&'a str> {
    params
        .iter()
        .find(|(k, _)| k == name)
        .map(|(_, v)| v.as_str())
}

fn split_multipart<'a>(body: &'a [u8], boundary: &str) -> Vec<&'a [u8]> {
    let delim = format!("--{boundary}");
    let d = delim.as_bytes();
    let mut starts: Vec<(usize, usize)> = Vec::new(); // (delimiter start, content start)
    let mut i = 0;
    while i + d.len() <= body.len() {
        let at_line_start = i == 0 || body[i - 1] == b'\n';
        if at_line_start && &body[i..i + d.len()] == d {
            let mut j = i + d.len();
            let closing = body[j..].starts_with(b"--");
            while j < body.len() && body[j] != b'\n' {
                j += 1;
            }
            starts.push((i, (j + 1).min(body.len())));
            if closing {
                break;
            }
            i = j;
        }
        i += 1;
    }
    let mut parts = Vec::new();
    for w in starts.windows(2) {
        let (cs, next) = (w[0].1, w[1].0);
        if cs <= next {
            let mut end = next;
            // the line break before a delimiter belongs to the delimiter
            if end > cs && body[end - 1] == b'\n' {
                end -= 1;
                if end > cs && body[end - 1] == b'\r' {
                    end -= 1;
                }
            }
            parts.push(&body[cs..end]);
        }
    }
    parts
}

fn walk(raw: &[u8], depth: usize, seen: &mut usize) -> Option<Found> {
    if depth > MAX_DEPTH || *seen > MAX_PARTS {
        return None;
    }
    *seen += 1;
    let p = split_part(raw);
    let (ty, params) = content_type(hdr(&p, "content-type").unwrap_or("text/plain"));
    if ty.starts_with("multipart/") {
        let boundary = param(&params, "boundary")?;
        if boundary.is_empty() || boundary.len() > 200 {
            return None;
        }
        return split_multipart(p.body, boundary)
            .into_iter()
            .find_map(|sub| walk(sub, depth + 1, seen));
    }
    let name_is_ics =
        param(&params, "name").is_some_and(|n| n.to_ascii_lowercase().ends_with(".ics"));
    if ty != "text/calendar" && !(ty == "application/ics" || name_is_ics) {
        return None;
    }
    let enc = hdr(&p, "content-transfer-encoding")
        .unwrap_or("7bit")
        .trim()
        .to_ascii_lowercase();
    let ics = match enc.as_str() {
        "base64" => decode_base64(p.body),
        "quoted-printable" => decode_qp(p.body),
        _ => p.body.to_vec(),
    };
    Some(Found {
        announced_method: param(&params, "method")
            .unwrap_or_default()
            .to_ascii_uppercase(),
        ics,
    })
}

/// The first calendar part of a mail (a `text/calendar` part, or an `.ics` attachment), decoded. Bounded: a mail over 4 MiB, nesting
/// over 6 levels or more than 64 parts yield nothing. This reads; it never fetches, follows or runs anything.
pub fn extract(raw_mail: &[u8]) -> Option<Found> {
    if raw_mail.len() > MAX_MAIL {
        return None;
    }
    let mut seen = 0;
    walk(raw_mail, 0, &mut seen)
}
