// SPDX-License-Identifier: MPL-2.0
//! One fact = one note with a stable header: the Rust port of `packages/brain_core/crm_facts.py` (the parts the service
//! needs: parse, format, edit, sensitivity). The note text lives in `pim.person_note.body`, header included, exactly as
//! the Python tools write it, so the fact tools keep working on the same rows.
//!
//! ```text
//! [eri-fact:<12 hex>] #sensibile #salute fonte=whatsapp-1:1 data=2026-11-04 [manual]
//! the neutral text
//! ```
//!
//! Fail closed: a note that carries the marker but whose header cannot be read counts as sensitive.

pub const MARKER_PREFIX: &str = "[eri-fact:";
pub const SENSITIVE_TAG: &str = "sensibile";
pub const SUB_TAGS: [&str; 6] = [
    "salute",
    "legale",
    "famiglia",
    "denaro",
    "intimo",
    "indirizzo",
];
pub const MANUAL_FLAG: &str = "manual";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Fact {
    pub fid: Option<String>,
    pub tags: Vec<String>,
    pub source: String,
    pub date: String,
    pub manual: bool,
    pub text: String,
    pub broken: bool,
}

/// The body without HTML (`<br>`, `</p>` become newlines, other tags vanish), trimmed.
fn plain(body: &str) -> String {
    let s = body
        .replace("<br>", "\n")
        .replace("<br/>", "\n")
        .replace("</p>", "\n");
    let mut out = String::with_capacity(s.len());
    let b: Vec<char> = s.chars().collect();
    let mut i = 0;
    while i < b.len() {
        if b[i] == '<' {
            // `<[^>]+>`: at least one non-'>' character, then '>'
            let mut j = i + 1;
            while j < b.len() && b[j] != '>' {
                j += 1;
            }
            if j < b.len() && j > i + 1 {
                i = j + 1;
                continue;
            }
        }
        out.push(b[i]);
        i += 1;
    }
    out.trim().to_string()
}

fn head(s: &str, n: usize) -> &str {
    match s.char_indices().nth(n) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

pub fn has_marker(body: &str) -> bool {
    head(&plain(body), 400).contains(MARKER_PREFIX)
}

fn header_match(first: &str) -> Option<(String, &str)> {
    let t = first.trim_start();
    let rest = t.strip_prefix(MARKER_PREFIX)?;
    let (id, tail) = rest.split_once(']')?;
    if id.len() != 12 || !id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) {
        return None;
    }
    Some((id.to_string(), tail))
}

fn tags_of(tail: &str) -> Vec<String> {
    let chars: Vec<char> = tail.chars().collect();
    let mut out = Vec::new();
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == '#' && (i == 0 || chars[i - 1].is_whitespace()) {
            let mut j = i + 1;
            while j < chars.len()
                && j - i - 1 < 24
                && (chars[j].is_ascii_lowercase()
                    || chars[j].is_ascii_digit()
                    || chars[j] == '_'
                    || chars[j] == '-')
            {
                j += 1;
            }
            if j - i > 2 {
                out.push(chars[i + 1..j].iter().collect());
                i = j;
                continue;
            }
        }
        i += 1;
    }
    out
}

fn kv_of(tail: &str, key: &str) -> String {
    // the last `key=value` token wins (Python: `dict(findall(...))`)
    let mut val = String::new();
    for tok in tail.split_whitespace() {
        if let Some(v) = tok.strip_prefix(key).and_then(|r| r.strip_prefix('=')) {
            val = v.to_string();
        }
    }
    val
}

/// The parsed fact, or `None` for an ordinary note.
pub fn parse_note(body: &str) -> Option<Fact> {
    let p = plain(body);
    if !head(&p, 400).contains(MARKER_PREFIX) {
        return None;
    }
    let (first, rest) = match p.split_once('\n') {
        Some((a, b)) => (a, b),
        None => (p.as_str(), ""),
    };
    let Some((fid, tail)) = header_match(first) else {
        return Some(Fact {
            fid: None,
            tags: vec![SENSITIVE_TAG.into()],
            source: String::new(),
            date: String::new(),
            manual: false,
            text: p.clone(),
            broken: true,
        });
    };
    let manual = tail.split_whitespace().last() == Some(MANUAL_FLAG);
    Some(Fact {
        fid: Some(fid),
        tags: tags_of(tail),
        source: kv_of(tail, "fonte"),
        date: kv_of(tail, "data"),
        manual,
        text: rest.trim().to_string(),
        broken: false,
    })
}

pub fn is_sensitive(body: &str) -> bool {
    parse_note(body).is_some_and(|f| f.tags.iter().any(|t| t == SENSITIVE_TAG))
}

pub fn format_note(
    fid: &str,
    text: &str,
    tags: &[String],
    source: &str,
    date: &str,
    manual: bool,
) -> String {
    let mut tagl: Vec<String> = Vec::new();
    for t in tags {
        if !t.is_empty() && !tagl.contains(t) {
            tagl.push(t.clone());
        }
    }
    if tagl.iter().any(|t| SUB_TAGS.contains(&t.as_str()))
        && !tagl.iter().any(|t| t == SENSITIVE_TAG)
    {
        tagl.insert(0, SENSITIVE_TAG.into());
    }
    let mut h = format!("{MARKER_PREFIX}{fid}]");
    if !tagl.is_empty() {
        h.push(' ');
        h.push_str(
            &tagl
                .iter()
                .map(|t| format!("#{t}"))
                .collect::<Vec<_>>()
                .join(" "),
        );
    }
    h.push_str(&format!(" fonte={source} data={date}"));
    if manual {
        h.push(' ');
        h.push_str(MANUAL_FLAG);
    }
    format!("{h}\n{}", text.trim())
}

/// The body after an owner edit: the header survives, the edited parts change, the note becomes `manual`. An ordinary
/// note is simply replaced by `text`.
pub fn edit_note(old_body: &str, text: Option<&str>, tags: Option<&[String]>) -> String {
    let p = parse_note(old_body);
    match p {
        Some(f) if !f.broken && f.fid.is_some() => {
            let new_tags: Vec<String> = match tags {
                None => f.tags.clone(),
                Some(ts) => ts
                    .iter()
                    .map(|t| t.trim().to_lowercase())
                    .filter(|t| !t.is_empty())
                    .map(|t| t.trim_start_matches('#').to_string())
                    .collect(),
            };
            let source = if f.source.is_empty() {
                "manuale"
            } else {
                f.source.as_str()
            };
            format_note(
                f.fid.as_deref().unwrap_or(""),
                text.unwrap_or(&f.text),
                &new_tags,
                source,
                &f.date,
                true,
            )
        }
        _ => text.unwrap_or(old_body).trim().to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_python_examples() {
        let s = format_note(
            "aaaaaaaaaaaa",
            "Told me that x",
            &["salute".into()],
            "chat-1:1",
            "2026-11-04",
            false,
        );
        assert_eq!(
            s,
            "[eri-fact:aaaaaaaaaaaa] #sensibile #salute fonte=chat-1:1 data=2026-11-04\nTold me that x"
        );
        let f = parse_note(&s).unwrap();
        assert_eq!(
            (
                f.fid.as_deref(),
                f.tags.clone(),
                f.source.as_str(),
                f.date.as_str(),
                f.manual,
                f.text.as_str()
            ),
            (
                Some("aaaaaaaaaaaa"),
                vec!["sensibile".to_string(), "salute".to_string()],
                "chat-1:1",
                "2026-11-04",
                false,
                "Told me that x"
            )
        );
        assert!(is_sensitive(&s));
        assert!(parse_note("plain").is_none() && !is_sensitive("plain"));
        // edit: header survives, becomes manual; tags replace; ordinary note replaced
        let e = edit_note(&s, Some("new"), Some(&["famiglia".to_string()]));
        assert_eq!(
            e,
            "[eri-fact:aaaaaaaaaaaa] #sensibile #famiglia fonte=chat-1:1 data=2026-11-04 manual\nnew"
        );
        assert_eq!(edit_note("plain", Some(" new "), None), "new");
        // fail closed
        let b = parse_note("[eri-fact:zz] oops\nx").unwrap();
        assert!(b.broken && b.tags == vec!["sensibile"]);
        // html is ignored
        assert!(has_marker(
            "<p>[eri-fact:aaaaaaaaaaaa] #x1 fonte=a data=b</p>text"
        ));
    }
}
