// SPDX-License-Identifier: MPL-2.0
//! The content-line layer shared by vCard and iCalendar (RFC 6350 §3, RFC 5545 §3.1): unfolding, groups, parameters,
//! folding. Values stay in their **escaped file form**: this layer never interprets them, so writing is lossless at
//! the line level and `parse(write(parse(x))) == parse(x)` holds exactly.

use crate::{Error, Limits};

/// One property line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Line {
    /// vCard group prefix (`item1` in `item1.TEL`), as written.
    pub group: Option<String>,
    /// Property name, upper case.
    pub name: String,
    /// Parameters in order: (NAME upper case, raw values with their quotes, a bare flag such as `HOME` has none).
    pub params: Vec<(String, Vec<String>)>,
    /// Raw value, still escaped.
    pub value: String,
}

impl Line {
    pub fn new(name: &str, value: &str) -> Line {
        Line {
            group: None,
            name: name.to_ascii_uppercase(),
            params: vec![],
            value: value.to_string(),
        }
    }

    /// First value of a parameter, quotes removed.
    pub fn param(&self, name: &str) -> Option<String> {
        self.params
            .iter()
            .find(|(n, _)| n.eq_ignore_ascii_case(name))
            .and_then(|(_, v)| v.first())
            .map(|v| v.trim_matches('"').to_string())
    }

    pub fn has_param_value(&self, name: &str, value: &str) -> bool {
        self.params
            .iter()
            .filter(|(n, _)| n.eq_ignore_ascii_case(name))
            .flat_map(|(_, v)| v.iter())
            .any(|v| v.trim_matches('"').eq_ignore_ascii_case(value))
    }
}

/// Decode bytes into text under the limits. Only valid UTF-8 is accepted (RFC 6350 §3.1, RFC 5545 §3.1.4): a legacy
/// charset is transcoded by the importer before it gets here, never guessed. A leading byte-order mark is dropped.
pub fn decode(bytes: &[u8], lim: &Limits) -> Result<String, Error> {
    if bytes.len() > lim.max_bytes {
        return Err(Error::TooLarge);
    }
    let bytes = bytes.strip_prefix(&[0xEF, 0xBB, 0xBF]).unwrap_or(bytes);
    let s = std::str::from_utf8(bytes).map_err(|_| Error::NotUtf8)?;
    if s.contains('\0') {
        return Err(Error::Nul);
    }
    Ok(s.to_string())
}

/// Unfold and split into property lines. Blank lines are skipped.
pub fn parse_lines(text: &str, lim: &Limits) -> Result<Vec<Line>, Error> {
    let mut logical: Vec<String> = Vec::new();
    for raw in text.split('\n') {
        let line = raw.trim_end_matches('\r');
        if line.contains('\r') {
            // a bare CR inside a line (old Mac line ends, or damage): refused, never guessed
            return Err(Error::BadLine);
        }
        if (line.starts_with(' ') || line.starts_with('\t')) && !logical.is_empty() {
            if let Some(last) = logical.last_mut() {
                last.push_str(&line[1..]);
            }
        } else if !line.is_empty() {
            if logical.len() >= lim.max_lines {
                return Err(Error::TooManyLines);
            }
            logical.push(line.to_string());
        }
    }
    logical.iter().map(|l| parse_line(l)).collect()
}

fn parse_line(l: &str) -> Result<Line, Error> {
    // name part: up to the first ';' or ':' that is not inside quotes (names have no quotes; parameters do)
    let bytes = l.as_bytes();
    let mut i = 0;
    while i < bytes.len() && bytes[i] != b';' && bytes[i] != b':' {
        i += 1;
    }
    if i >= bytes.len() || i == 0 {
        return Err(Error::BadLine);
    }
    let head = &l[..i];
    let (group, name) = match head.split_once('.') {
        Some((g, n)) if !g.is_empty() && !n.is_empty() => (Some(g.to_string()), n),
        _ => (None, head),
    };
    if !name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-') {
        return Err(Error::BadLine);
    }
    let mut params: Vec<(String, Vec<String>)> = Vec::new();
    while bytes[i] == b';' {
        i += 1;
        // parameter name
        let start = i;
        while i < bytes.len() && bytes[i] != b'=' && bytes[i] != b';' && bytes[i] != b':' {
            i += 1;
        }
        if i >= bytes.len() {
            return Err(Error::BadLine);
        }
        let pname = l[start..i].to_ascii_uppercase();
        let mut values: Vec<String> = Vec::new();
        if bytes[i] == b'=' {
            i += 1;
            loop {
                let vstart = i;
                let mut quoted = false;
                while i < bytes.len() {
                    match bytes[i] {
                        b'"' => quoted = !quoted,
                        b',' | b';' | b':' if !quoted => break,
                        _ => {}
                    }
                    i += 1;
                }
                if i >= bytes.len() {
                    return Err(Error::BadLine);
                }
                values.push(l[vstart..i].to_string());
                if bytes[i] == b',' {
                    i += 1;
                    continue;
                }
                break;
            }
        }
        params.push((pname, values));
        if i >= bytes.len() {
            return Err(Error::BadLine);
        }
    }
    // here bytes[i] == b':'
    Ok(Line {
        group,
        name: name.to_ascii_uppercase(),
        params,
        value: l[i + 1..].to_string(),
    })
}

/// Write one line, folded at 75 octets on a character boundary, CRLF terminated.
pub fn write_line(out: &mut String, l: &Line) {
    let mut s = String::new();
    if let Some(g) = &l.group {
        s.push_str(g);
        s.push('.');
    }
    s.push_str(&l.name);
    for (n, vs) in &l.params {
        s.push(';');
        s.push_str(n);
        if !vs.is_empty() {
            s.push('=');
            s.push_str(&vs.join(","));
        }
    }
    s.push(':');
    s.push_str(&l.value);
    fold_into(out, &s);
}

fn fold_into(out: &mut String, s: &str) {
    let mut n = 0usize;
    for c in s.chars() {
        let w = c.len_utf8();
        if n + w > 75 {
            out.push_str("\r\n ");
            n = 1;
        }
        out.push(c);
        n += w;
    }
    out.push_str("\r\n");
}

/// Undo TEXT escaping (`\n` `\N` `\,` `\;` `\\`).
pub fn unescape_text(v: &str) -> String {
    let mut out = String::with_capacity(v.len());
    let mut it = v.chars();
    while let Some(c) = it.next() {
        if c == '\\' {
            match it.next() {
                Some('n') | Some('N') => out.push('\n'),
                Some(o) => out.push(o),
                None => out.push('\\'),
            }
        } else {
            out.push(c);
        }
    }
    out
}

/// Split on a separator that is not escaped with a backslash.
pub fn split_unescaped(v: &str, sep: char) -> Vec<String> {
    let mut out = vec![String::new()];
    let mut esc = false;
    for c in v.chars() {
        if esc {
            if let Some(last) = out.last_mut() {
                last.push('\\');
                last.push(c);
            }
            esc = false;
        } else if c == '\\' {
            esc = true;
        } else if c == sep {
            out.push(String::new());
        } else if let Some(last) = out.last_mut() {
            last.push(c);
        }
    }
    if esc && let Some(last) = out.last_mut() {
        last.push('\\');
    }
    out
}

/// TEXT escaping for a value written into a card (backslash, semicolon, comma and line breaks).
pub fn escape_text(v: &str) -> String {
    let mut out = String::with_capacity(v.len());
    for c in v.chars() {
        match c {
            '\\' => out.push_str(r"\\"),
            ';' => out.push_str(r"\;"),
            ',' => out.push_str(r"\,"),
            '\n' => out.push_str(r"\n"),
            '\r' => {}
            _ => out.push(c),
        }
    }
    out
}
