// SPDX-License-Identifier: MPL-2.0
//! What a narrowed MCP token may call (port of `brain_core.auth.capabilities`, SPEC §65).
//!
//! `$` of the Python patterns is `\n?\z` here: Python's `$` also matches before a final newline.

use std::collections::BTreeSet;
use std::sync::OnceLock;

use regex::Regex;

use crate::util::strip;

pub const CAPABILITIES: [&str; 8] = [
    "memory.read",
    "memory.write",
    "tickets.read",
    "tickets.write",
    "docs.read",
    "docs.write",
    "code.read",
    "code.capture",
];

/// The only capability an unbound token (no space) may carry.
pub fn unbound_ok(c: &str) -> bool {
    c == "code.capture"
}

struct Rule {
    rx: Regex,
    read: &'static str,
    write: Option<&'static str>,
}

struct Tables {
    always: Vec<Regex>,
    rules: Vec<Rule>,
    read_posts: Vec<Regex>,
}

fn rx(p: &str) -> Regex {
    // The patterns are literals of this file: a failure is a programming error, caught by the tests.
    Regex::new(&p.replace('$', r"\n?\z")).expect("static capability pattern")
}

fn tables() -> &'static Tables {
    static T: OnceLock<Tables> = OnceLock::new();
    T.get_or_init(|| {
        let space = "/v1/spaces/[^/]+";
        let rule = |p: String, read, write| Rule {
            rx: rx(&p),
            read,
            write,
        };
        Tables {
            always: vec![
                rx("^/v1/me/?$"),
                rx("^/v1/spaces/?$"),
                rx("^/health"),
                rx("^/v1/mcp-tokens/verify/?$"),
            ],
            rules: vec![
                rule(
                    "^/v1/capture(/.*)?$".into(),
                    "code.capture",
                    Some("code.capture"),
                ),
                rule(
                    format!("^{space}/projects/[^/]+/docs(/.*)?$"),
                    "docs.read",
                    Some("docs.write"),
                ),
                rule(
                    format!("^{space}/projects/[^/]+/memories/?$"),
                    "memory.read",
                    Some("memory.write"),
                ),
                rule(
                    format!("^{space}/(tickets|attachments)(/.*)?$"),
                    "tickets.read",
                    Some("tickets.write"),
                ),
                rule(
                    format!("^{space}/projects/[^/]+/(tickets|workflow|labels)(/.*)?$"),
                    "tickets.read",
                    Some("tickets.write"),
                ),
                rule(
                    format!("^{space}/projects(/[^/]+)?/?$"),
                    "tickets.read",
                    None,
                ),
                rule("^/v1/me/work/?$".into(), "tickets.read", None),
                rule(
                    "^/v1/(memories|journal|sessions|ask|search)(/.*)?$".into(),
                    "memory.read",
                    Some("memory.write"),
                ),
            ],
            read_posts: vec![
                rx("^/v1/memories/search/?$"),
                rx("^/v1/ask/?$"),
                rx("^/v1/search/?$"),
            ],
        }
    })
}

/// A request's capability need: `Always` (who am I, spaces, health), `Cap(c)`, or `Unmapped`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Need {
    Always,
    Cap(&'static str),
    Unmapped,
}

/// The capability a request needs. Python returns `""` / the name / `None`.
pub fn needed(method: &str, path: &str) -> Need {
    let t = tables();
    let path = path.split('?').next().unwrap_or("");
    let p = format!("/{}", path.trim_start_matches('/'));
    if t.always.iter().any(|r| r.is_match(&p)) {
        return Need::Always;
    }
    let m = if method.is_empty() {
        "GET".to_string()
    } else {
        method.to_uppercase()
    };
    let write = !["GET", "HEAD", "OPTIONS"].contains(&m.as_str())
        && !t.read_posts.iter().any(|r| r.is_match(&p));
    for r in &t.rules {
        if r.rx.is_match(&p) {
            let cap = if write { r.write } else { Some(r.read) };
            return cap.map_or(Need::Unmapped, Need::Cap);
        }
    }
    Need::Unmapped
}

/// May a token with `caps` (None: no narrowing) make this request?
pub fn allows(caps: Option<&BTreeSet<String>>, method: &str, path: &str) -> bool {
    let Some(caps) = caps else { return true };
    match needed(method, path) {
        Need::Always => true,
        Need::Cap(c) => caps.contains(c),
        Need::Unmapped => false,
    }
}

/// Normalised capability set: `Ok(None)` for no narrowing, an error for an unknown capability or
/// an empty list (`capabilities.clean`).
pub fn clean(values: Option<&[&str]>) -> Result<Option<BTreeSet<String>>, String> {
    let Some(values) = values else {
        return Ok(None);
    };
    let out: BTreeSet<String> = values
        .iter()
        .map(|v| strip(v).to_lowercase())
        .filter(|v| !v.is_empty())
        .collect();
    if out.is_empty() {
        return Err("capabilities: at least one, or none at all".to_string());
    }
    let bad: Vec<&str> = out
        .iter()
        .map(String::as_str)
        .filter(|c| !CAPABILITIES.contains(c))
        .collect();
    if !bad.is_empty() {
        return Err(format!("unknown capabilities: {}", bad.join(", ")));
    }
    Ok(Some(out))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn who_am_i_is_always_allowed_and_unmapped_is_refused() {
        let caps: BTreeSet<String> = ["memory.read".to_string()].into();
        assert!(allows(Some(&caps), "GET", "/v1/me"));
        assert!(allows(Some(&caps), "POST", "/v1/search"));
        assert!(!allows(Some(&caps), "POST", "/v1/memories"));
        assert!(!allows(Some(&caps), "GET", "/v1/unknown"));
        assert!(allows(None, "DELETE", "/anything"));
    }
}
