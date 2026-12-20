// SPDX-License-Identifier: MPL-2.0
//! The policy file (spec 992.6): approved roots, per-directory modes, limits. JSON, parsed strictly:
//! an unknown key, a duplicated root, a rule for a root that does not exist or a path with `..` stops the
//! helper at start instead of widening what it shows.

use serde_json::Value;
use std::collections::HashSet;
use std::path::PathBuf;

/// What a directory subtree allows. The order is the strictness: `Deny` > `Metadata` > `Content`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Mode {
    Content,
    Metadata,
    Deny,
}

impl Mode {
    pub fn parse(s: &str) -> Option<Mode> {
        match s {
            "content" => Some(Mode::Content),
            "metadata" => Some(Mode::Metadata),
            "deny" => Some(Mode::Deny),
            _ => None,
        }
    }
    pub fn as_str(self) -> &'static str {
        match self {
            Mode::Content => "content",
            Mode::Metadata => "metadata",
            Mode::Deny => "deny",
        }
    }
}

#[derive(Clone, Debug)]
pub struct RootDef {
    pub name: String,
    pub path: PathBuf,
    /// `array` or `cache`.
    pub kind: String,
    /// The section of `disks.ini` (`disk1`, `cache`), for the spin state.
    pub disk: Option<String>,
    pub label: String,
}

#[derive(Clone, Debug)]
pub struct Rule {
    /// `*` or a root name.
    pub root: String,
    pub comps: Vec<String>,
    pub mode: Mode,
}

#[derive(Clone, Debug)]
pub struct Limits {
    pub list_page_max: usize,
    pub dir_max_entries: usize,
    pub read_max_bytes: u64,
    pub size_max_entries: u64,
    pub size_max_seconds: u64,
    pub session_ttl_seconds: u64,
}

impl Default for Limits {
    fn default() -> Self {
        Limits {
            list_page_max: 1000,
            dir_max_entries: 200_000,
            read_max_bytes: 4 * 1024 * 1024,
            size_max_entries: 5_000_000,
            size_max_seconds: 600,
            session_ttl_seconds: 900,
        }
    }
}

#[derive(Clone, Debug)]
pub struct Policy {
    pub roots: Vec<RootDef>,
    pub rules: Vec<Rule>,
    pub default_mode: Mode,
    pub require_readonly: bool,
    pub allow_root: bool,
    pub unraid_state_dir: Option<PathBuf>,
    pub limits: Limits,
    /// BLAKE3 of the file as read: the genesis of the audit chain.
    pub hash: String,
}

const TOP_KEYS: &[&str] = &[
    "version",
    "require_readonly",
    "allow_root",
    "default_mode",
    "allow_default_content",
    "unraid_state_dir",
    "limits",
    "roots",
    "rules",
];
const ROOT_KEYS: &[&str] = &["name", "path", "kind", "disk", "label"];
const RULE_KEYS: &[&str] = &["root", "path", "mode"];
const LIMIT_KEYS: &[&str] = &[
    "list_page_max",
    "dir_max_entries",
    "read_max_bytes",
    "size_max_entries",
    "size_max_seconds",
    "session_ttl_seconds",
];

fn only_keys(v: &Value, allowed: &[&str], what: &str) -> Result<(), String> {
    let o = v
        .as_object()
        .ok_or_else(|| format!("{what} must be an object"))?;
    for k in o.keys() {
        if !allowed.contains(&k.as_str()) {
            return Err(format!("{what}: unknown key `{k}`"));
        }
    }
    Ok(())
}

fn str_of<'a>(v: &'a Value, k: &str, what: &str) -> Result<&'a str, String> {
    v.get(k)
        .and_then(Value::as_str)
        .ok_or_else(|| format!("{what}: `{k}` is required and must be a string"))
}

/// A relative policy path as components: no empty, `.` or `..` component, no NUL. `""` is the root itself.
pub fn rule_comps(p: &str) -> Result<Vec<String>, String> {
    if p.contains('\0') {
        return Err("a path with NUL".into());
    }
    let mut out = Vec::new();
    for c in p.split('/') {
        if c.is_empty() {
            continue;
        }
        if c == "." || c == ".." {
            return Err(format!("the path `{p}` has a `{c}` component"));
        }
        out.push(c.to_owned());
    }
    Ok(out)
}

impl Policy {
    pub fn parse(text: &str) -> Result<Policy, String> {
        let v: Value =
            serde_json::from_str(text).map_err(|e| format!("policy is not JSON: {e}"))?;
        only_keys(&v, TOP_KEYS, "policy")?;
        if v.get("version").and_then(Value::as_i64) != Some(1) {
            return Err("policy: `version` must be 1".into());
        }
        let flag = |k: &str, d: bool| v.get(k).and_then(Value::as_bool).unwrap_or(d);
        let default_mode = match v.get("default_mode").and_then(Value::as_str) {
            None => Mode::Metadata,
            Some(s) => {
                Mode::parse(s).ok_or("policy: `default_mode` is deny, metadata or content")?
            }
        };
        if default_mode == Mode::Content && !flag("allow_default_content", false) {
            return Err(
                "policy: `default_mode: content` needs `allow_default_content: true` (a footgun guard)"
                    .into(),
            );
        }
        let mut limits = Limits::default();
        if let Some(l) = v.get("limits") {
            only_keys(l, LIMIT_KEYS, "limits")?;
            let n = |k: &str, d: u64| -> Result<u64, String> {
                match l.get(k) {
                    None => Ok(d),
                    Some(x) => x
                        .as_u64()
                        .filter(|n| *n > 0)
                        .ok_or_else(|| format!("limits: `{k}` must be a positive integer")),
                }
            };
            limits.list_page_max =
                usize::try_from(n("list_page_max", 1000)?.min(10_000)).unwrap_or(1000);
            limits.dir_max_entries =
                usize::try_from(n("dir_max_entries", 200_000)?.min(5_000_000)).unwrap_or(200_000);
            limits.read_max_bytes =
                n("read_max_bytes", limits.read_max_bytes)?.min(64 * 1024 * 1024);
            limits.size_max_entries = n("size_max_entries", limits.size_max_entries)?;
            limits.size_max_seconds = n("size_max_seconds", limits.size_max_seconds)?.min(3600);
            limits.session_ttl_seconds = n("session_ttl_seconds", 900)?.min(3600);
        }
        let mut roots = Vec::new();
        let mut seen = HashSet::new();
        for r in v
            .get("roots")
            .and_then(Value::as_array)
            .ok_or("policy: `roots` is required")?
        {
            only_keys(r, ROOT_KEYS, "root")?;
            let name = str_of(r, "name", "root")?;
            if name.is_empty()
                || name == "*"
                || !name
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
            {
                return Err(format!(
                    "root name `{name}` must be [A-Za-z0-9._-] and not `*`"
                ));
            }
            if !seen.insert(name.to_owned()) {
                return Err(format!("root `{name}` is defined twice"));
            }
            let path = str_of(r, "path", "root")?;
            if !path.starts_with('/') || path.split('/').any(|c| c == "..") {
                return Err(format!(
                    "root `{name}`: the path must be absolute and without `..`"
                ));
            }
            let kind = r.get("kind").and_then(Value::as_str).unwrap_or("array");
            if kind != "array" && kind != "cache" {
                return Err(format!("root `{name}`: kind is array or cache"));
            }
            roots.push(RootDef {
                name: name.to_owned(),
                path: PathBuf::from(path),
                kind: kind.to_owned(),
                disk: r.get("disk").and_then(Value::as_str).map(str::to_owned),
                label: r
                    .get("label")
                    .and_then(Value::as_str)
                    .unwrap_or(name)
                    .to_owned(),
            });
        }
        if roots.is_empty() {
            return Err("policy: at least one root is required".into());
        }
        let mut rules = Vec::new();
        for r in v
            .get("rules")
            .and_then(Value::as_array)
            .unwrap_or(&Vec::new())
        {
            only_keys(r, RULE_KEYS, "rule")?;
            let root = str_of(r, "root", "rule")?;
            if root != "*" && !seen.contains(root) {
                return Err(format!("rule: unknown root `{root}`"));
            }
            let mode = Mode::parse(str_of(r, "mode", "rule")?)
                .ok_or("rule: mode is deny, metadata or content")?;
            rules.push(Rule {
                root: root.to_owned(),
                comps: rule_comps(str_of(r, "path", "rule")?)?,
                mode,
            });
        }
        Ok(Policy {
            roots,
            rules,
            default_mode,
            require_readonly: flag("require_readonly", true),
            allow_root: flag("allow_root", false),
            unraid_state_dir: v
                .get("unraid_state_dir")
                .and_then(Value::as_str)
                .map(PathBuf::from),
            limits,
            hash: blake3::hash(text.as_bytes()).to_hex().to_string(),
        })
    }

    /// The mode of `comps` below `root`: the matching rule with the longest path wins, the stricter on a tie.
    pub fn mode_of(&self, root: &str, comps: &[&str]) -> Mode {
        let mut best: Option<(usize, Mode)> = None;
        for r in &self.rules {
            if (r.root != "*" && r.root != root) || r.comps.len() > comps.len() {
                continue;
            }
            if r.comps.iter().zip(comps).all(|(a, b)| a == b) {
                let cand = (r.comps.len(), r.mode);
                best = Some(match best {
                    None => cand,
                    Some(b) if cand.0 > b.0 || (cand.0 == b.0 && cand.1 > b.1) => cand,
                    Some(b) => b,
                });
            }
        }
        best.map_or(self.default_mode, |b| b.1)
    }

    /// The mode that governs `comps`: `mode_of`, except that a `deny` on ANY ancestor denies everything below it
    /// (a more specific `content` rule cannot reopen a directory that is hidden above it).
    pub fn effective(&self, root: &str, comps: &[&str]) -> Mode {
        for k in 0..comps.len() {
            if self.mode_of(root, &comps[..k]) == Mode::Deny {
                return Mode::Deny;
            }
        }
        self.mode_of(root, comps)
    }

    pub fn root(&self, name: &str) -> Option<&RootDef> {
        self.roots.iter().find(|r| r.name == name)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn p(rules: &str) -> Result<Policy, String> {
        Policy::parse(&format!(
            r#"{{"version":1,"roots":[{{"name":"cache","path":"/x/cache"}},{{"name":"disk1","path":"/x/d1"}}],"rules":[{rules}]}}"#
        ))
    }

    #[test]
    fn default_is_metadata_and_the_longest_rule_wins() {
        let pol = p(r#"{"root":"*","path":"Docs","mode":"content"},
             {"root":"cache","path":"Docs/private","mode":"deny"},
             {"root":"cache","path":"appdata","mode":"metadata"}"#)
        .unwrap();
        assert_eq!(pol.mode_of("cache", &["anything"]), Mode::Metadata);
        assert_eq!(pol.mode_of("cache", &["Docs", "a.txt"]), Mode::Content);
        assert_eq!(pol.mode_of("cache", &["Docs", "private", "k"]), Mode::Deny);
        // the deny rule is for cache only
        assert_eq!(
            pol.mode_of("disk1", &["Docs", "private", "k"]),
            Mode::Content
        );
        assert_eq!(pol.mode_of("cache", &[]), Mode::Metadata);
    }

    #[test]
    fn a_deny_above_cannot_be_reopened_below() {
        let pol = p(r#"{"root":"cache","path":"secret","mode":"deny"},{"root":"cache","path":"secret/open","mode":"content"}"#).unwrap();
        assert_eq!(pol.mode_of("cache", &["secret", "open"]), Mode::Content);
        assert_eq!(pol.effective("cache", &["secret", "open"]), Mode::Deny);
        assert_eq!(pol.effective("cache", &["secret"]), Mode::Deny);
        assert_eq!(pol.effective("cache", &["other"]), Mode::Metadata);
    }

    #[test]
    fn a_tie_goes_to_the_stricter_mode() {
        let pol = p(
            r#"{"root":"*","path":"a","mode":"content"},{"root":"cache","path":"a","mode":"deny"}"#,
        )
        .unwrap();
        assert_eq!(pol.mode_of("cache", &["a", "b"]), Mode::Deny);
        let pol = p(r#"{"root":"cache","path":"a","mode":"content"},{"root":"*","path":"a","mode":"metadata"}"#).unwrap();
        assert_eq!(pol.mode_of("cache", &["a"]), Mode::Metadata);
    }

    #[test]
    fn a_prefix_is_by_component_not_by_text() {
        let pol = p(r#"{"root":"*","path":"app","mode":"content"}"#).unwrap();
        assert_eq!(pol.mode_of("cache", &["appdata"]), Mode::Metadata);
        assert_eq!(pol.mode_of("cache", &["app", "x"]), Mode::Content);
    }

    #[test]
    fn invalid_files_are_refused() {
        assert!(Policy::parse("{}").is_err());
        assert!(Policy::parse("not json").is_err());
        assert!(p(r#"{"root":"nope","path":"a","mode":"deny"}"#).is_err());
        assert!(p(r#"{"root":"*","path":"../etc","mode":"content"}"#).is_err());
        assert!(p(r#"{"root":"*","path":"a","mode":"allow"}"#).is_err());
        assert!(p(r#"{"root":"*","path":"a","mode":"deny","extra":1}"#).is_err());
        let dup = r#"{"version":1,"roots":[{"name":"a","path":"/a"},{"name":"a","path":"/b"}]}"#;
        assert!(Policy::parse(dup).is_err());
        let rel = r#"{"version":1,"roots":[{"name":"a","path":"a/b"}]}"#;
        assert!(Policy::parse(rel).is_err());
        let star = r#"{"version":1,"roots":[{"name":"*","path":"/a"}]}"#;
        assert!(Policy::parse(star).is_err());
        let unk = r#"{"version":1,"roots":[{"name":"a","path":"/a"}],"writable":true}"#;
        assert!(Policy::parse(unk).is_err());
    }

    #[test]
    fn default_content_needs_the_explicit_guard() {
        let base = |extra: &str| {
            format!(
                r#"{{"version":1,"default_mode":"content",{extra}"roots":[{{"name":"a","path":"/a"}}]}}"#
            )
        };
        assert!(Policy::parse(&base("")).is_err());
        assert!(Policy::parse(&base(r#""allow_default_content":true,"#)).is_ok());
    }
}
