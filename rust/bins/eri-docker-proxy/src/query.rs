// SPDX-License-Identifier: MPL-2.0
//! Query strings as `urllib.parse` reads and writes them (CPython 3.14).
//!
//! The request target is decoded as latin-1, so a query is a string of
//! characters below U+0100. `parse_qsl(q, keep_blank_values=True,
//! strict_parsing=True)` splits on `&`, needs `=` in every field, turns `+`
//! into a space and percent-decodes runs of ASCII as UTF-8 with replacement,
//! keeping non-ASCII characters as they are. `urlencode` writes it back with
//! `quote_plus` (UTF-8, unreserved characters kept, space as `+`).

/// `parse_qsl(query, keep_blank_values=True, strict_parsing=bool(query))`;
/// A field without `=` (Python raises ValueError "bad query field").
#[derive(Debug, PartialEq, Eq)]
pub struct BadQuery;

/// `Err(BadQuery)` where Python raises ValueError ("bad query field").
pub fn parse_qsl_strict(query: &str) -> Result<Vec<(String, String)>, BadQuery> {
    if query.is_empty() {
        return Ok(Vec::new());
    }
    let mut out = Vec::new();
    for field in query.split('&') {
        let (name, value) = field.split_once('=').ok_or(BadQuery)?;
        out.push((unquote_plus(name), unquote_plus(value)));
    }
    Ok(out)
}

/// `unquote_plus(s)`: `+` is a space, then [`unquote`].
pub fn unquote_plus(s: &str) -> String {
    unquote(&s.replace('+', " "))
}

/// `unquote(s, encoding="utf-8", errors="replace")` on a `str`: every run of
/// ASCII characters is percent-decoded to bytes and read as UTF-8 (invalid
/// sequences become U+FFFD); non-ASCII characters are kept as they are.
pub fn unquote(s: &str) -> String {
    if !s.contains('%') {
        return s.to_string();
    }
    let mut out = String::with_capacity(s.len());
    let mut rest = s;
    while !rest.is_empty() {
        let split = rest
            .find(|c: char| c.is_ascii() != rest.starts_with(|f: char| f.is_ascii()))
            .unwrap_or(rest.len());
        let (run, tail) = rest.split_at(split);
        if run.is_ascii() {
            out.push_str(&String::from_utf8_lossy(&unquote_to_bytes(run.as_bytes())));
        } else {
            out.push_str(run);
        }
        rest = tail;
    }
    out
}

fn hex(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

/// `unquote_to_bytes`: `%XX` with two hex digits becomes that byte; anything
/// else is copied, including a `%` that does not start a valid escape.
pub fn unquote_to_bytes(s: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(s.len());
    let mut i = 0;
    while i < s.len() {
        if s[i] == b'%'
            && let (Some(h), Some(l)) = (
                s.get(i + 1).and_then(|&b| hex(b)),
                s.get(i + 2).and_then(|&b| hex(b)),
            )
        {
            out.push(h << 4 | l);
            i += 3;
            continue;
        }
        out.push(s[i]);
        i += 1;
    }
    out
}

/// `quote_plus(s, safe="")`: UTF-8, `A-Za-z0-9_.-~` kept, space as `+`,
/// everything else `%XX` (upper case).
pub fn quote_plus(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for b in s.bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                out.push(b as char)
            }
            b' ' => out.push('+'),
            _ => out.push_str(&format!("%{b:02X}")),
        }
    }
    out
}

/// `urlencode(pairs)` (no `doseq`).
pub fn urlencode(pairs: &[(String, String)]) -> String {
    pairs
        .iter()
        .map(|(k, v)| format!("{}={}", quote_plus(k), quote_plus(v)))
        .collect::<Vec<_>>()
        .join("&")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(q: &str) -> Result<Vec<(String, String)>, BadQuery> {
        parse_qsl_strict(q)
    }

    #[test]
    fn strict_fields() {
        assert_eq!(p(""), Ok(vec![]));
        assert_eq!(
            p("a=1&b="),
            Ok(vec![("a".into(), "1".into()), ("b".into(), String::new())])
        );
        assert_eq!(p("a"), Err(BadQuery));
        assert_eq!(p("a=1&&b=2"), Err(BadQuery));
        assert_eq!(p("&"), Err(BadQuery));
        assert_eq!(p("a=1;b=2"), Ok(vec![("a".into(), "1;b=2".into())]));
        assert_eq!(p("a=b=c"), Ok(vec![("a".into(), "b=c".into())]));
    }

    #[test]
    fn decoding() {
        assert_eq!(unquote_plus("a+b%2Bc"), "a b+c");
        assert_eq!(unquote("%ZZ%4"), "%ZZ%4");
        assert_eq!(unquote("%C3%28"), "\u{fffd}(");
        assert_eq!(unquote("%C3%A9"), "\u{e9}");
        assert_eq!(unquote("\u{e9}%41"), "\u{e9}A");
        // a UTF-8 sequence split by a raw non-ASCII character is decoded in two runs
        assert_eq!(unquote("%C3\u{e9}%A9"), "\u{fffd}\u{e9}\u{fffd}");
    }

    #[test]
    fn encoding() {
        assert_eq!(quote_plus("a b/c~é"), "a+b%2Fc~%C3%A9");
        let pairs = vec![
            ("filters".to_string(), "{\"label\":[\"x\"]}".to_string()),
            ("all".into(), "1".into()),
        ];
        assert_eq!(
            urlencode(&pairs),
            "filters=%7B%22label%22%3A%5B%22x%22%5D%7D&all=1"
        );
    }
}
