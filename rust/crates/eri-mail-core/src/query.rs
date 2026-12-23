// SPDX-License-Identifier: MPL-2.0
//! The search box as a small neutral AST, a port of `brain-assist/assist/mailclient/query.py` (the oracle):
//! `from:alice has:attachment after:2026-01-01 invoice`. An operator we do not know is plain text, never an error.
//! At most 500 characters and 30 tokens are read; an unbalanced quote falls back to splitting on spaces.

use crate::time::day_start;

const OPS: [&str; 10] = [
    "from", "to", "subject", "in", "label", "has", "before", "after", "is", "category",
];
const CATEGORIES: [&str; 7] = [
    "people",
    "transactional",
    "notification",
    "newsletter",
    "promo",
    "spam",
    "unknown",
];

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Query {
    pub text: Vec<String>,
    pub from: Vec<String>,
    pub to: Vec<String>,
    pub subject: Vec<String>,
    pub container: Option<String>,
    pub has_attachment: bool,
    pub before: Option<String>,
    pub after: Option<String>,
    pub unread: bool,
    pub starred: bool,
    pub important: bool,
    pub category: Option<String>,
}

/// POSIX `shlex.split`: whitespace separates, `'` is literal, `"` allows `\"` and `\\`, a backslash outside quotes escapes.
/// `None` for an unbalanced quote or a trailing backslash (Python raises, the caller splits on spaces).
fn shlex(s: &str) -> Option<Vec<String>> {
    let mut out = vec![];
    let mut cur = String::new();
    let mut in_word = false;
    let mut it = s.chars();
    while let Some(c) = it.next() {
        match c {
            c if c.is_whitespace() => {
                if in_word {
                    out.push(std::mem::take(&mut cur));
                    in_word = false;
                }
            }
            '\'' => {
                in_word = true;
                loop {
                    match it.next()? {
                        '\'' => break,
                        x => cur.push(x),
                    }
                }
            }
            '"' => {
                in_word = true;
                loop {
                    match it.next()? {
                        '"' => break,
                        '\\' => match it.next()? {
                            e @ ('"' | '\\') => cur.push(e),
                            e => {
                                cur.push('\\');
                                cur.push(e);
                            }
                        },
                        x => cur.push(x),
                    }
                }
            }
            '\\' => {
                in_word = true;
                cur.push(it.next()?);
            }
            x => {
                in_word = true;
                cur.push(x);
            }
        }
    }
    if in_word {
        out.push(cur);
    }
    Some(out)
}

/// `YYYY-MM-DD` (or with `/`) that is a real calendar day, in the `-` form.
fn iso(v: &str) -> Option<String> {
    let v = v.replace('/', "-");
    day_start(&v).map(|_| v)
}

pub fn parse(s: &str) -> Query {
    let mut q = Query::default();
    let clipped: String = s.chars().take(500).collect();
    let words =
        shlex(&clipped).unwrap_or_else(|| clipped.split_whitespace().map(String::from).collect());
    for w in words.into_iter().take(30) {
        let (op, val) = match w.split_once(':') {
            Some((o, v)) => (o.to_lowercase(), v.to_string()),
            None => {
                q.text.push(w);
                continue;
            }
        };
        if !OPS.contains(&op.as_str()) || val.is_empty() {
            q.text.push(w);
            continue;
        }
        let lv = val.to_lowercase();
        match op.as_str() {
            "from" => q.from.push(val),
            "to" => q.to.push(val),
            "subject" => q.subject.push(val),
            "in" | "label" => q.container = Some(val),
            "has" if lv == "attachment" => q.has_attachment = true,
            "is" if lv == "unread" => q.unread = true,
            "is" if lv == "starred" || lv == "flagged" => q.starred = true,
            "is" if lv == "important" => q.important = true,
            "category" if CATEGORIES.contains(&lv.as_str()) => q.category = Some(lv),
            "before" | "after" if iso(&val).is_some() => {
                let d = iso(&val);
                if op == "before" {
                    q.before = d;
                } else {
                    q.after = d;
                }
            }
            _ => q.text.push(w),
        }
    }
    q
}

fn is_tok(c: char) -> bool {
    c.is_alphanumeric() || matches!(c, '_' | '@' | '.' | '+' | '-')
}

/// Tokens of the values (`[\w@.+-]{2,}` of the lowercased text), at most 12.
pub fn tokens(vals: &[String]) -> Vec<String> {
    let mut out = vec![];
    for v in vals {
        let mut cur = String::new();
        for c in v.to_lowercase().chars().chain(std::iter::once(' ')) {
            if is_tok(c) {
                cur.push(c);
            } else {
                if cur.chars().count() >= 2 {
                    out.push(std::mem::take(&mut cur));
                }
                cur.clear();
            }
        }
    }
    out.truncate(12);
    out
}

/// (words anywhere, words of `from:`, words of `subject:`).
pub fn fts_parts(q: &Query) -> (Vec<String>, Vec<String>, Vec<String>) {
    (tokens(&q.text), tokens(&q.from), tokens(&q.subject))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn operators_and_plain_text() {
        let q = parse(
            "from:shop has:attachment invoice before:2026-12-01 foo:bar is:Unread category:Newsletter",
        );
        assert_eq!(q.from, ["shop"]);
        assert!(q.has_attachment && q.unread);
        assert_eq!(q.before.as_deref(), Some("2026-12-01"));
        assert_eq!(q.text, ["invoice", "foo:bar"]);
        assert_eq!(q.category.as_deref(), Some("newsletter"));
    }

    #[test]
    fn quotes_group_and_unbalanced_quotes_fall_back() {
        assert_eq!(parse("\"table for\"").text, ["table for"]);
        assert_eq!(parse("\"table for").text, ["\"table", "for"]);
        assert_eq!(tokens(&["table for".to_string()]), ["table", "for"]);
    }

    #[test]
    fn an_unknown_value_of_a_known_operator_is_text() {
        let q = parse("before:12/01/2026 has:video after:2026-02-30");
        assert_eq!(
            q.text,
            ["before:12/01/2026", "has:video", "after:2026-02-30"]
        );
        assert_eq!(
            parse("after:2026/12/01").after.as_deref(),
            Some("2026-12-01")
        );
    }

    #[test]
    fn at_most_thirty_tokens() {
        assert_eq!(parse(&"a ".repeat(60)).text.len(), 30);
    }
}
