// SPDX-License-Identifier: MPL-2.0
//! The verdict on an MCP bearer token (`sbmcp_...`): ONE implementation for every service (port of
//! `brain_core.auth.tokens`). Pure: the token row and the registry snapshot are arguments; fetching
//! the row is `eri-pg`.

use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};

use crate::ownership;
use crate::registry::Registry;
use crate::spaces::{self, SpaceRequest};
use crate::util::{norm, strip};

pub const SCOPE_ALL: &str = "all";

/// How a token is stored: SHA-256 hex of its UTF-8 bytes (a non-ASCII token hashes, it never fails).
pub fn hash_token(token: &str) -> String {
    let d = Sha256::digest(token.as_bytes());
    let mut s = String::with_capacity(64);
    for b in d {
        s.push_str(&format!("{b:02x}"));
    }
    s
}

/// A row of `mcp_tokens`: `(name, user_scope[, space_id, created_by[, project_id, capabilities]])`.
/// A shorter row (an old schema) leaves the missing columns `None`.
#[derive(Debug, Clone, Default)]
pub struct TokenRow {
    pub cols: Vec<Value>,
}

impl TokenRow {
    pub fn from_json(v: &Value) -> Option<TokenRow> {
        match v {
            Value::Array(a) if !a.is_empty() => Some(TokenRow { cols: a.clone() }),
            _ => None,
        }
    }

    fn text(&self, i: usize) -> Option<&str> {
        self.cols.get(i).and_then(Value::as_str)
    }

    fn caps(&self) -> Option<Vec<String>> {
        match self.cols.get(5)? {
            Value::Array(a) => Some(
                a.iter()
                    .map(|c| c.as_str().map_or_else(|| c.to_string(), str::to_string))
                    .collect(),
            ),
            _ => None,
        }
    }
}

/// The answer of [`verdict`]. `valid == false` is the shared INVALID answer.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct TokenVerdict {
    pub valid: bool,
    pub name: Option<String>,
    pub user_scope: Option<String>,
    pub allowed_scopes: Vec<String>,
    /// `None` when the verdict says nothing about writing.
    pub writable_scopes: Option<Vec<String>>,
    pub primary: String,
    pub person: Option<String>,
    pub space_id: Option<String>,
    pub created_by: Option<String>,
    pub project_id: Option<String>,
    /// `None`: no narrowing.
    pub capabilities: Option<Vec<String>>,
}

impl TokenVerdict {
    /// The answer for anything that is not a live token.
    pub fn invalid() -> TokenVerdict {
        TokenVerdict::default()
    }

    /// The JSON the services exchange (`/v1/mcp-tokens/verify`): the shape the golden files hold.
    pub fn to_json(&self) -> Value {
        if !self.valid {
            return json!({"valid": false, "name": null, "user_scope": null});
        }
        let mut m = Map::new();
        m.insert("valid".into(), json!(true));
        m.insert("name".into(), json!(self.name));
        m.insert("user_scope".into(), json!(self.user_scope));
        if let Some(p) = &self.project_id {
            m.insert("project_id".into(), json!(p));
        }
        if let Some(c) = &self.capabilities {
            m.insert("capabilities".into(), json!(c));
        }
        if let Some(s) = &self.space_id {
            m.insert("space_id".into(), json!(s));
        }
        if let Some(c) = &self.created_by {
            m.insert("created_by".into(), json!(c));
        }
        m.insert("allowed_scopes".into(), json!(self.allowed_scopes));
        if let Some(w) = &self.writable_scopes {
            m.insert("writable_scopes".into(), json!(w));
        }
        m.insert("primary".into(), json!(self.primary));
        if let Some(p) = &self.person {
            m.insert("person".into(), json!(p));
        }
        Value::Object(m)
    }
}

fn parts(scope: &str) -> Vec<String> {
    scope
        .split('+')
        .map(norm)
        .filter(|p| !p.is_empty())
        .collect()
}

fn known_person(reg: &Registry, uid: &str) -> bool {
    ownership::is_active(reg, uid) && !ownership::is_space_scope(reg, uid)
}

fn sorted(v: &[String]) -> Vec<String> {
    let mut o = v.to_vec();
    o.sort();
    o
}

/// The verdict for a token row against a registry snapshot. `default_primary` is who an `all` token
/// speaks for when the snapshot names no primary person; `now` is microseconds since the epoch
/// (`None`: the system clock).
pub fn verdict(
    row: Option<&TokenRow>,
    reg: &Registry,
    spaces_enabled: bool,
    default_primary: &str,
    now: Option<i128>,
) -> TokenVerdict {
    let Some(row) = row else {
        return TokenVerdict::invalid();
    };
    let scope = norm(row.text(1).unwrap_or(""));
    if scope.is_empty() {
        return TokenVerdict::invalid(); // empty scope = malformed data, not a grant
    }
    let name = row.text(0).map(str::to_string);
    let caps_raw = row.caps();
    let space_id = strip(row.text(2).unwrap_or("")).to_string();
    if !space_id.is_empty() {
        // Bound to a work space: membership NOW decides; the person who issued it acts.
        let owner = norm(row.text(3).unwrap_or(""));
        let project_id = strip(row.text(4).unwrap_or("")).to_string();
        let rq = SpaceRequest {
            person: &owner,
            requested: "",
            bound: &space_id,
            service: false,
            enabled: spaces_enabled,
            bound_project: &project_id,
            now,
        };
        let active = spaces::resolve_active_space(reg, &rq).unwrap_or(None);
        let Some(active) =
            active.filter(|a| !a.readable.is_empty() && ownership::is_active(reg, &owner))
        else {
            return TokenVerdict::invalid();
        };
        let writable = active
            .writable
            .iter()
            .filter(|w| active.readable.contains(w))
            .cloned()
            .collect();
        return TokenVerdict {
            valid: true,
            name,
            user_scope: Some(scope),
            project_id: (!project_id.is_empty()).then_some(project_id),
            capabilities: caps_raw.as_deref().map(sorted),
            space_id: Some(space_id),
            created_by: Some(owner.clone()),
            allowed_scopes: active.readable.clone(),
            writable_scopes: Some(writable),
            primary: owner.clone(),
            person: Some(owner),
        };
    }
    let ub_caps = caps_raw.as_deref().map(sorted);
    if ub_caps
        .as_ref()
        .is_some_and(|c| c.iter().any(|x| x == "code.capture"))
    {
        // SPEC §810: a capture token is its own person and nothing else.
        let one: Vec<String> = parts(&scope).into_iter().take(1).collect();
        if scope == SCOPE_ALL || one.is_empty() || !known_person(reg, &one[0]) {
            return TokenVerdict::invalid();
        }
        return TokenVerdict {
            valid: true,
            name,
            user_scope: Some(one[0].clone()),
            allowed_scopes: one.clone(),
            writable_scopes: Some(one.clone()),
            primary: one[0].clone(),
            person: Some(one[0].clone()),
            capabilities: ub_caps,
            ..TokenVerdict::default()
        };
    }
    if scope == SCOPE_ALL {
        let primary = reg
            .primary
            .as_deref()
            .filter(|p| !p.is_empty())
            .map_or_else(|| default_primary.to_string(), str::to_string);
        return TokenVerdict {
            valid: true,
            name,
            user_scope: Some(scope),
            allowed_scopes: vec![SCOPE_ALL.to_string()],
            primary,
            capabilities: ub_caps,
            ..TokenVerdict::default()
        };
    }
    // A token speaks for the person in the first part of its scope; that person deactivated after
    // the token was issued: the token is dead, even if another part would still hand out a group.
    let person =
        ownership::token_person(reg, &parts(&scope).into_iter().next().unwrap_or_default());
    if person.is_empty() {
        return TokenVerdict::invalid();
    }
    let (mut allowed, mut writable): (Vec<String>, Vec<String>) = (Vec::new(), Vec::new());
    for part in scope.split('+') {
        let p = norm(part);
        for s in ownership::readable_scopes(reg, &p) {
            if !s.is_empty() && !allowed.contains(&s) {
                allowed.push(s);
            }
        }
        for s in ownership::writable_scopes(reg, &p) {
            if !s.is_empty() && !writable.contains(&s) {
                writable.push(s);
            }
        }
    }
    if allowed.is_empty() {
        return TokenVerdict::invalid();
    }
    let writable = writable
        .into_iter()
        .filter(|w| allowed.contains(w))
        .collect();
    TokenVerdict {
        valid: true,
        name,
        user_scope: Some(scope),
        allowed_scopes: allowed,
        primary: person.clone(),
        person: Some(person),
        writable_scopes: Some(writable),
        capabilities: ub_caps,
        ..TokenVerdict::default()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_token_hashes_like_sha256_of_its_utf8() {
        assert_eq!(
            hash_token(""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(hash_token("sbmcp_èé").len(), 64);
    }

    #[test]
    fn no_row_and_no_scope_are_invalid() {
        let reg = Registry::default();
        assert!(!verdict(None, &reg, false, "owner", None).valid);
        let r = TokenRow {
            cols: vec![json!("t"), json!("  ")],
        };
        assert!(!verdict(Some(&r), &reg, false, "owner", None).valid);
    }
}
