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
        "--{boundary}\r\nContent-Type: text/calendar; charset=UTF-8; method={}\r\nContent-Transfer-Encoding: base64\r\n\r\n{}",
        clean(m.method),
        base64_lines(ics.as_bytes())
    ));
    out.push_str(&format!("--{boundary}--\r\n"));
    out.into_bytes()
}
