// SPDX-License-Identifier: MPL-2.0
//! The registry snapshot: users, groups, grants, spaces, memberships and projects, in the shape
//! of eri-brain-api `registry()` (and of the golden `registries.json`).
//!
//! Objects keep the order of the input (`IndexMap`): `by_email` takes the first match and the
//! legacy agent fan-out walks the users in order, like Python dicts do.

use indexmap::IndexMap;
use serde::Deserialize;
use serde::de::Deserializer;
use serde_json::Value;

use crate::util::{norm, norm_opt, truthy};

fn null_default<'de, D, T>(d: D) -> Result<T, D::Error>
where
    D: Deserializer<'de>,
    T: Deserialize<'de> + Default,
{
    Ok(Option::<T>::deserialize(d)?.unwrap_or_default())
}

fn lenient_bool<'de, D: Deserializer<'de>>(d: D) -> Result<bool, D::Error> {
    Ok(Option::<Value>::deserialize(d)?.is_some_and(|v| truthy(&v)))
}

/// One row of `users`.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct UserRow {
    #[serde(default, deserialize_with = "lenient_bool")]
    pub active: bool,
    #[serde(default, deserialize_with = "lenient_bool")]
    pub is_admin: bool,
    /// Raw, as stored: the impersonation rule compares it without normalising.
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub owner_id: Option<String>,
    #[serde(default, deserialize_with = "null_default")]
    pub emails: Vec<Option<String>>,
    /// Raw, as stored: only the visibility listing of `scopes` reads it (`display_name or uid`).
    #[serde(default)]
    pub display_name: Option<Value>,
    #[serde(default, deserialize_with = "lenient_bool")]
    pub is_primary: bool,
}

/// One row of `spaces`.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct SpaceRow {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub kind: Option<String>,
    #[serde(default)]
    pub scope_id: Option<String>,
}

/// One row of `space_members[space][user]`.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct MemberRow {
    #[serde(default)]
    pub role: Option<String>,
    #[serde(default)]
    pub project_scope: Option<String>,
    #[serde(default)]
    pub expires_at: Option<String>,
    #[serde(default, deserialize_with = "null_default")]
    pub projects: IndexMap<String, Option<String>>,
}

/// One row of `projects`.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct ProjectRow {
    #[serde(default)]
    pub space_id: Option<String>,
    #[serde(default)]
    pub slug: Option<String>,
}

/// `(subject, object, mode)`, normalised, from a tuple or an object row.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct GrantRow {
    pub subject: String,
    pub object: String,
    pub mode: String,
}

impl GrantRow {
    /// A grant from raw columns, normalised like a snapshot row; `None` when any part is empty
    /// (such a row is ignored, as in `ownership._grant_rows`).
    pub fn new(subject: &str, object: &str, mode: &str) -> Option<GrantRow> {
        let (subject, object, mode) = (norm(subject), norm(object), norm(mode));
        (!subject.is_empty() && !object.is_empty() && !mode.is_empty()).then_some(GrantRow {
            subject,
            object,
            mode,
        })
    }
}

fn grants<'de, D: Deserializer<'de>>(d: D) -> Result<Option<Vec<GrantRow>>, D::Error> {
    let Some(rows) = Option::<Vec<Value>>::deserialize(d)? else {
        return Ok(None);
    };
    let text = |v: Option<&Value>| match v {
        Some(Value::String(s)) => norm(s),
        Some(v) if truthy(v) => norm(&v.to_string()),
        _ => String::new(),
    };
    let mut out = Vec::new();
    for r in rows {
        let (s, o, m) = match &r {
            Value::Object(m) => (
                text(m.get("subject")),
                text(m.get("object")),
                text(m.get("mode")),
            ),
            Value::Array(a) => (text(a.first()), text(a.get(1)), text(a.get(2))),
            _ => continue,
        };
        if !s.is_empty() && !o.is_empty() && !m.is_empty() {
            out.push(GrantRow {
                subject: s,
                object: o,
                mode: m,
            });
        }
    }
    Ok(Some(out))
}

/// The snapshot. `grants` is `None` when the key is absent (a legacy registry: no read/write
/// distinction is known), `Some(vec![])` when it is present and empty.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct Registry {
    #[serde(default, deserialize_with = "null_default")]
    pub users: IndexMap<String, UserRow>,
    #[serde(default, deserialize_with = "null_default")]
    pub groups: IndexMap<String, Option<Vec<String>>>,
    #[serde(default)]
    pub primary: Option<String>,
    #[serde(default, deserialize_with = "grants")]
    pub grants: Option<Vec<GrantRow>>,
    #[serde(default, deserialize_with = "null_default")]
    pub spaces: IndexMap<String, Option<SpaceRow>>,
    #[serde(default, deserialize_with = "null_default")]
    pub space_members: IndexMap<String, Option<IndexMap<String, Option<MemberRow>>>>,
    #[serde(default, deserialize_with = "null_default")]
    pub projects: IndexMap<String, Option<ProjectRow>>,
}

impl Registry {
    /// Parse a snapshot from JSON text (object order kept).
    pub fn from_json(text: &str) -> Result<Registry, serde_json::Error> {
        serde_json::from_str(text)
    }

    pub fn user(&self, uid: &str) -> Option<&UserRow> {
        self.users.get(&norm(uid))
    }

    /// `Registry.active`: the row when the user exists and is active.
    pub fn active(&self, uid: &str) -> Option<&UserRow> {
        self.user(uid).filter(|d| d.active)
    }

    /// The registry's primary person, normalised ("" when none).
    pub fn primary_user(&self) -> String {
        norm_opt(self.primary.as_deref())
    }

    /// `Registry.by_email`: first ACTIVE user with that address, case-insensitive.
    pub fn by_email(&self, email: &str) -> Option<&str> {
        let e = norm(email);
        if e.is_empty() {
            return None;
        }
        self.users
            .iter()
            .find(|(_, d)| d.active && d.emails.iter().any(|x| norm_opt(x.as_deref()) == e))
            .map(|(uid, _)| uid.as_str())
    }

    /// `[uid] + active shared groups` (never a work scope).
    pub fn merge_scopes(&self, uid: &str) -> Vec<String> {
        let u = norm(uid);
        let mut out = Vec::new();
        if !u.is_empty() {
            out.push(u.clone());
        }
        if let Some(Some(gs)) = self.groups.get(&u) {
            for sid in gs {
                if self.active(sid).is_some()
                    && !out.contains(sid)
                    && self.users.get(sid).and_then(|d| d.kind.as_deref()) != Some("work")
                {
                    out.push(sid.clone());
                }
            }
        }
        out
    }

    /// Where `uid` may write; `None` when the snapshot carries no grants.
    pub fn writable_scopes(&self, uid: &str) -> Option<Vec<String>> {
        self.grants
            .as_ref()
            .map(|_| crate::ownership::writable_scopes(self, uid))
    }

    /// `expand_scopes`: with grants the ownership rule, without them the co-membership rule.
    pub fn expand_scopes(&self, uid: &str) -> Vec<String> {
        if self.grants.is_some() {
            return crate::ownership::readable_scopes(self, uid);
        }
        let mut scopes = self.merge_scopes(uid);
        let mine: Vec<&String> = match self.groups.get(&norm(uid)) {
            Some(Some(g)) => g.iter().collect(),
            _ => Vec::new(),
        };
        for (aid, d) in &self.users {
            if d.kind.as_deref() == Some("agent") && d.active && !scopes.contains(aid) {
                let theirs = self.groups.get(aid).and_then(|g| g.as_ref());
                if theirs.is_some_and(|g| g.iter().any(|x| mine.contains(&x))) {
                    scopes.push(aid.clone());
                }
            }
        }
        scopes
    }
}
