// SPDX-License-Identifier: MPL-2.0
//! RFC 5322 building (server side), the deterministic Message-ID and the recipient extraction used by allow-lists.
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use hmac::{Hmac, Mac};
use sha2::Sha256;

pub const MAX_RECIPIENTS: usize = 20;
pub const MAX_SUBJECT: usize = 200;
pub const MAX_BODY: usize = 8000;
pub const MAX_RAW: usize = 25 * 1024 * 1024;

#[derive(Debug, Clone, Default)]
pub struct Attachment {
    pub name: String,
    pub mime: String,
    pub data: Vec<u8>,
}

#[derive(Debug, Clone, Default)]
pub struct Draft {
    pub from: String,
    pub to: Vec<String>,
    pub cc: Vec<String>,
    pub subject: String,
    pub body: String,
    pub in_reply_to: String,
    pub references: String,
    pub attachments: Vec<Attachment>,
}

/// `local@domain`, ASCII, no space, control, angle bracket, comma, quote or second `@`.
pub fn valid_address(a: &str) -> bool {
    let a = a.trim();
    if a.len() > 254 || a.is_empty() {
        return false;
    }
    let mut it = a.split('@');
    let (Some(l), Some(d), None) = (it.next(), it.next(), it.next()) else {
        return false;
    };
    let bad = |c: char| {
        c.is_control() || c.is_whitespace() || "<>,;:\"()[]\\".contains(c) || !c.is_ascii()
    };
    !l.is_empty()
        && l.len() <= 64
        && !d.is_empty()
        && d.contains('.')
        && !d.starts_with('.')
        && !d.ends_with('.')
        && !d.contains("..")
        && !l.chars().any(bad)
        && !d.chars().any(bad)
}

/// A Message-ID that is the same for the same card and attempt and new for the next one; opaque (no address, no subject).
pub fn message_id_for(key: &[u8], domain: &str, card_id: &str, attempt: i64) -> String {
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(key).expect("hmac takes any key length");
    m.update(format!("msgid|{card_id}|{attempt}").as_bytes());
    let h: String = m
        .finalize()
        .into_bytes()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let dom: String = domain
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || *c == '.' || *c == '-')
        .collect();
    format!(
        "<eri.{}@{}>",
        &h[..28],
        if dom.is_empty() { "localhost" } else { &dom }
    )
}

fn crlf(s: &str) -> String {
    s.replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\u{0}', "")
        .replace('\n', "\r\n")
}

fn encode_word(s: &str) -> String {
    if s.is_ascii() {
        return s.to_string();
    }
    let mut out: Vec<String> = Vec::new();
    let mut cur = String::new();
    for c in s.chars() {
        if cur.len() + c.len_utf8() > 42 {
            out.push(std::mem::take(&mut cur));
        }
        cur.push(c);
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out.iter()
        .map(|w| format!("=?UTF-8?B?{}?=", B64.encode(w.as_bytes())))
        .collect::<Vec<_>>()
        .join("\r\n ")
}

fn wrap76(b: &[u8]) -> String {
    let e = B64.encode(b);
    e.as_bytes()
        .chunks(76)
        .map(|c| String::from_utf8_lossy(c).into_owned())
        .collect::<Vec<_>>()
        .join("\r\n")
}

fn safe_name(n: &str) -> String {
    let s: String = n
        .chars()
        .filter(|c| !c.is_control() && !"\"\\/".contains(*c))
        .take(120)
        .collect();
    if s.trim().is_empty() {
        "attachment".into()
    } else {
        s
    }
}

fn safe_mime(m: &str) -> String {
    let ok = m.len() <= 80
        && m.split_once('/').is_some_and(|(a, b)| {
            !a.is_empty()
                && !b.is_empty()
                && m.chars()
                    .all(|c| c.is_ascii_alphanumeric() || "/.+-".contains(c))
        });
    if ok {
        m.to_string()
    } else {
        "application/octet-stream".into()
    }
}

fn date_header(ts: i64) -> String {
    chrono::DateTime::from_timestamp(ts, 0)
        .unwrap_or_default()
        .format("%a, %d %b %Y %H:%M:%S +0000")
        .to_string()
}

/// Build the message. Errors are stable codes.
pub fn build(d: &Draft, message_id: &str, ts: i64) -> Result<Vec<u8>, &'static str> {
    if !valid_address(&d.from) || d.to.is_empty() {
        return Err("mail.address");
    }
    if d.to.iter().chain(&d.cc).any(|a| !valid_address(a)) {
        return Err("mail.address");
    }
    if d.to.len() + d.cc.len() > MAX_RECIPIENTS {
        return Err("mail.recipients");
    }
    if d.subject.contains(['\r', '\n']) || d.subject.chars().count() > MAX_SUBJECT {
        return Err("mail.subject");
    }
    if d.body.trim().is_empty() || d.body.chars().count() > MAX_BODY {
        return Err("mail.body");
    }
    if d.in_reply_to.contains(['\r', '\n']) || d.references.contains(['\r', '\n']) {
        return Err("mail.header");
    }
    let mut h = String::new();
    h += &format!("From: {}\r\nTo: {}\r\n", d.from, d.to.join(", "));
    if !d.cc.is_empty() {
        h += &format!("Cc: {}\r\n", d.cc.join(", "));
    }
    h += &format!(
        "Subject: {}\r\nDate: {}\r\nMessage-ID: {message_id}\r\nMIME-Version: 1.0\r\n",
        encode_word(&d.subject),
        date_header(ts)
    );
    if !d.in_reply_to.is_empty() {
        let refs: String = format!("{} {}", d.references, d.in_reply_to)
            .trim()
            .chars()
            .rev()
            .take(900)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect();
        h += &format!("In-Reply-To: {}\r\nReferences: {refs}\r\n", d.in_reply_to);
    }
    let body = crlf(&d.body);
    let plain = body.is_ascii() && body.split("\r\n").all(|l| l.len() <= 900);
    let (cte, text) = if plain {
        ("7bit", body)
    } else {
        ("base64", wrap76(body.as_bytes()))
    };
    let part_head = format!(
        "Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: {cte}\r\n\r\n"
    );
    let mut out = Vec::new();
    if d.attachments.is_empty() {
        out.extend_from_slice(format!("{h}{part_head}{text}\r\n").as_bytes());
    } else {
        let boundary = format!(
            "eri-{}",
            message_id
                .trim_matches(|c| c == '<' || c == '>')
                .replace(['.', '@'], "-")
        );
        out.extend_from_slice(format!("{h}Content-Type: multipart/mixed; boundary=\"{boundary}\"\r\n\r\n--{boundary}\r\n{part_head}{text}\r\n").as_bytes());
        for a in &d.attachments {
            let n = safe_name(&a.name);
            out.extend_from_slice(format!(
                "--{boundary}\r\nContent-Type: {}; name=\"{n}\"\r\nContent-Transfer-Encoding: base64\r\nContent-Disposition: attachment; filename=\"{n}\"\r\n\r\n{}\r\n",
                safe_mime(&a.mime), wrap76(&a.data)).as_bytes());
        }
        out.extend_from_slice(format!("--{boundary}--\r\n").as_bytes());
    }
    if out.len() > MAX_RAW {
        return Err("mail.too_large");
    }
    Ok(out)
}

/// Every address in the To, Cc, Bcc and Resent-* headers of a message (unfolded, lower-cased). Used to hold a message to an allow-list.
pub fn header_recipients(raw: &[u8]) -> Vec<String> {
    let head_end = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .or_else(|| raw.windows(2).position(|w| w == b"\n\n"))
        .unwrap_or(raw.len());
    let head = String::from_utf8_lossy(&raw[..head_end]).replace("\r\n", "\n");
    let mut lines: Vec<String> = Vec::new();
    for l in head.split('\n') {
        if (l.starts_with(' ') || l.starts_with('\t')) && !lines.is_empty() {
            let last = lines.last_mut().expect("non-empty");
            last.push(' ');
            last.push_str(l.trim());
        } else {
            lines.push(l.to_string());
        }
    }
    let mut out = Vec::new();
    for l in lines {
        let Some((k, v)) = l.split_once(':') else {
            continue;
        };
        let k = k.trim().to_ascii_lowercase();
        if !matches!(
            k.as_str(),
            "to" | "cc" | "bcc" | "resent-to" | "resent-cc" | "resent-bcc"
        ) {
            continue;
        }
        for part in v.split(',') {
            let p = part.trim();
            let addr = match (p.rfind('<'), p.rfind('>')) {
                (Some(a), Some(b)) if a < b => &p[a + 1..b],
                _ => p,
            };
            let addr = addr.trim().to_ascii_lowercase();
            if addr.contains('@') {
                out.push(addr);
            }
        }
    }
    out.sort();
    out.dedup();
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn d() -> Draft {
        Draft {
            from: "alice@example.com".into(),
            to: vec!["bob@example.com".into()],
            subject: "Hello".into(),
            body: "Hi Bob".into(),
            ..Default::default()
        }
    }

    #[test]
    fn message_id_is_stable_per_attempt_and_opaque() {
        let a = message_id_for(b"k", "example.com", "c1", 1);
        assert_eq!(a, message_id_for(b"k", "example.com", "c1", 1));
        assert_ne!(a, message_id_for(b"k", "example.com", "c1", 2));
        assert!(a.starts_with("<eri.") && a.ends_with("@example.com>") && !a.contains("alice"));
    }

    #[test]
    fn builds_threading_headers_and_refuses_header_injection() {
        let mut x = d();
        x.in_reply_to = "<orig@example.net>".into();
        x.references = "<root@example.net>".into();
        let raw = String::from_utf8(build(&x, "<m1@example.com>", 1_700_000_000).unwrap()).unwrap();
        assert!(raw.contains("In-Reply-To: <orig@example.net>\r\n"));
        assert!(raw.contains("References: <root@example.net> <orig@example.net>\r\n"));
        assert!(raw.contains("Message-ID: <m1@example.com>\r\n"));
        x.subject = "a\r\nBcc: evil@example.org".into();
        assert_eq!(build(&x, "<m1@example.com>", 0), Err("mail.subject"));
        let mut y = d();
        y.to = vec!["bob@example.com\r\nBcc: e@example.org".into()];
        assert_eq!(build(&y, "<m1@example.com>", 0), Err("mail.address"));
    }

    #[test]
    fn non_ascii_subject_and_body_are_encoded() {
        let mut x = d();
        x.subject = "Caf\u{e9} ce soir".into();
        x.body = "\u{e0} bient\u{f4}t".into();
        let raw = String::from_utf8(build(&x, "<m@example.com>", 0).unwrap()).unwrap();
        assert!(raw.contains("=?UTF-8?B?") && raw.contains("Content-Transfer-Encoding: base64"));
    }

    #[test]
    fn attachments_become_multipart_and_names_are_cleaned() {
        let mut x = d();
        x.attachments = vec![Attachment {
            name: "a\"/b.pdf".into(),
            mime: "application/pdf".into(),
            data: vec![1, 2, 3],
        }];
        let raw = String::from_utf8(build(&x, "<m@example.com>", 0).unwrap()).unwrap();
        assert!(raw.contains("multipart/mixed") && raw.contains("filename=\"ab.pdf\""));
    }

    #[test]
    fn header_recipients_see_every_recipient_header() {
        let raw = b"From: a@example.com\r\nTo: Bob <bob@example.com>,\r\n carol@example.com\r\nBcc: dan@example.com\r\n\r\nbody to: x@example.com";
        assert_eq!(
            header_recipients(raw),
            vec!["bob@example.com", "carol@example.com", "dan@example.com"]
        );
    }
}
