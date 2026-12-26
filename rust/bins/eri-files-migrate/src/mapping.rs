// SPDX-License-Identifier: MPL-2.0
//! The mapping file: which folder of the source goes to which space and folder, and what is left behind.
//!
//! ```json
//! {
//!   "version": 1,
//!   "rules": [
//!     {"from": "Documents/Tax", "space": "family", "to": "Money/Tax"},
//!     {"from": "Pictures",      "space": "personal-owner", "to": ""}
//!   ],
//!   "exclude": [".DS_Store", "*.tmp", "cache/", "Archive/**/*.bak"]
//! }
//! ```
//!
//! * A rule maps a source folder (components, case-sensitive) to a folder of a space (`""`: its root). The **longest** matching
//!   `from` wins, so a sub-folder can go elsewhere than its parent. `from: ""` maps everything the other rules leave.
//! * What no rule matches is **not copied** and is counted as `skipped_unmapped` (it never goes to a default space).
//! * `exclude`: a pattern without `/` matches a name at any depth; with `/` it matches the whole path from the source root; a
//!   trailing `/` matches folders only. `*` and `?` stay inside one name, `**` crosses folders.
//!
//! This file is where the owner's new folder structure is applied: changing it and running again copies only what is new.

use serde::Deserialize;
use std::path::Path;

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rule {
    pub from: String,
    pub space: String,
    #[serde(default)]
    pub to: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct Raw {
    version: u32,
    rules: Vec<Rule>,
    #[serde(default)]
    exclude: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct Mapping {
    pub rules: Vec<(Vec<String>, String, Vec<String>)>,
    pub exclude: Vec<Pattern>,
}

pub fn comps(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}

fn safe(c: &[String]) -> bool {
    c.iter()
        .all(|x| x != "." && x != ".." && !x.contains(['\0', '\\']))
}

impl Mapping {
    pub fn load(path: &Path) -> Result<Mapping, String> {
        let b = std::fs::read(path).map_err(|_| "mapping_unreadable".to_owned())?;
        Mapping::parse(&b)
    }

    pub fn parse(b: &[u8]) -> Result<Mapping, String> {
        let raw: Raw = serde_json::from_slice(b).map_err(|_| "mapping_invalid".to_owned())?;
        if raw.version != 1 {
            return Err("mapping_version".into());
        }
        if raw.rules.is_empty() {
            return Err("mapping_no_rules".into());
        }
        let mut rules = Vec::new();
        for r in raw.rules {
            let (from, to) = (comps(&r.from), comps(&r.to));
            if !safe(&from) || !safe(&to) || r.space.is_empty() || r.space.contains('/') {
                return Err("mapping_bad_rule".into());
            }
            if rules
                .iter()
                .any(|(f, _, _): &(Vec<String>, String, Vec<String>)| *f == from)
            {
                return Err("mapping_duplicate_from".into());
            }
            rules.push((from, r.space, to));
        }
        let exclude = raw.exclude.iter().map(|p| Pattern::new(p)).collect();
        Ok(Mapping { rules, exclude })
    }

    /// The rule for a source path: the longest `from` that is a prefix of it. `(space, to, depth of from)`.
    pub fn rule_for(&self, rel: &[String]) -> Option<(&str, &[String], usize)> {
        self.rules
            .iter()
            .filter(|(f, _, _)| rel.len() >= f.len() && rel[..f.len()] == f[..])
            .max_by_key(|(f, _, _)| f.len())
            .map(|(f, s, t)| (s.as_str(), t.as_slice(), f.len()))
    }

    /// Does a rule exist at or below `rel` (so a folder that no rule covers must still be walked)?
    pub fn rule_below(&self, rel: &[String]) -> bool {
        self.rules
            .iter()
            .any(|(f, _, _)| f.len() > rel.len() && f[..rel.len()] == rel[..])
    }

    pub fn excluded(&self, rel: &[String], is_dir: bool) -> bool {
        self.exclude.iter().any(|p| p.matches(rel, is_dir))
    }
}

#[derive(Debug, Clone)]
pub struct Pattern {
    segs: Vec<String>,
    anchored: bool,
    dir_only: bool,
}

impl Pattern {
    pub fn new(p: &str) -> Pattern {
        let dir_only = p.ends_with('/');
        let t = p.trim_matches('/');
        Pattern {
            anchored: t.contains('/') || p.starts_with('/'),
            segs: comps(t),
            dir_only,
        }
    }

    pub fn matches(&self, rel: &[String], is_dir: bool) -> bool {
        if self.segs.is_empty() || (self.dir_only && !is_dir) {
            return false;
        }
        if self.anchored {
            seg_match(&self.segs, rel)
        } else {
            rel.last().is_some_and(|n| glob(&self.segs[0], n))
        }
    }
}

fn seg_match(p: &[String], s: &[String]) -> bool {
    match p.first() {
        None => s.is_empty(),
        Some(h) if h == "**" => (0..=s.len()).any(|i| seg_match(&p[1..], &s[i..])),
        Some(h) => !s.is_empty() && glob(h, &s[0]) && seg_match(&p[1..], &s[1..]),
    }
}

/// `*` (any run), `?` (one character) inside one name.
pub fn glob(p: &str, s: &str) -> bool {
    fn go(p: &[char], s: &[char]) -> bool {
        match p.first() {
            None => s.is_empty(),
            Some('*') => (0..=s.len()).any(|i| go(&p[1..], &s[i..])),
            Some('?') => !s.is_empty() && go(&p[1..], &s[1..]),
            Some(c) => s.first() == Some(c) && go(&p[1..], &s[1..]),
        }
    }
    go(
        &p.chars().collect::<Vec<_>>(),
        &s.chars().collect::<Vec<_>>(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c(p: &str) -> Vec<String> {
        comps(p)
    }

    #[test]
    fn longest_rule_wins_and_unmapped_is_none() {
        let m = Mapping::parse(
            br#"{"version":1,"rules":[{"from":"Docs","space":"a","to":"D"},{"from":"Docs/Tax","space":"b","to":""}]}"#,
        )
        .unwrap();
        assert_eq!(m.rule_for(&c("Docs/x.txt")).unwrap().0, "a");
        assert_eq!(m.rule_for(&c("Docs/Tax/y")).unwrap().0, "b");
        assert!(m.rule_for(&c("Other/z")).is_none());
        assert!(m.rule_below(&c("")));
        assert!(m.rule_below(&c("Docs")));
        assert!(!m.rule_below(&c("Docs/Tax")));
    }

    #[test]
    fn bad_mappings_are_refused() {
        assert!(Mapping::parse(br#"{"version":2,"rules":[]}"#).is_err());
        assert!(
            Mapping::parse(br#"{"version":1,"rules":[{"from":"a/../b","space":"s"}]}"#).is_err()
        );
        assert!(
            Mapping::parse(
                br#"{"version":1,"rules":[{"from":"a","space":"s"},{"from":"a","space":"t"}]}"#
            )
            .is_err()
        );
        assert!(
            Mapping::parse(br#"{"version":1,"rules":[{"from":"a","space":"s","x":1}]}"#).is_err()
        );
    }

    #[test]
    fn exclusions() {
        let m = Mapping::parse(
            br#"{"version":1,"rules":[{"from":"","space":"s"}],"exclude":[".DS_Store","*.tmp","cache/","Archive/**/*.bak"]}"#,
        )
        .unwrap();
        assert!(m.excluded(&c("a/b/.DS_Store"), false));
        assert!(m.excluded(&c("x.tmp"), false));
        assert!(m.excluded(&c("a/cache"), true));
        assert!(!m.excluded(&c("a/cache"), false));
        assert!(m.excluded(&c("Archive/2020/old.bak"), false));
        assert!(m.excluded(&c("Archive/old.bak"), false));
        assert!(!m.excluded(&c("Other/old.bak"), false));
    }
}
