// SPDX-License-Identifier: MPL-2.0
//! Agent scopes and who owns them: the read/write rules of memory scopes (port of
//! `brain_core.scopes.ownership`). Pure functions over a [`Registry`].

use crate::registry::Registry;
use crate::util::{norm, norm_opt, take_chars};

pub const KIND_HUMAN: &str = "human";
pub const KIND_SHARED: &str = "shared";
pub const KIND_AGENT: &str = "agent";
pub const KIND_WORK: &str = "work";
pub const DEFAULT_AGENT_SUFFIX: &str = "-agents";

pub fn is_active(reg: &Registry, uid: &str) -> bool {
    reg.user(uid).is_some_and(|d| d.active)
}

/// Who a registry-scoped MCP token speaks for, from the first part of its scope ("" when that
/// person is unknown or deactivated: the token is dead).
pub fn token_person(reg: &Registry, first: &str) -> String {
    let u = norm(first);
    let Some(d) = reg.users.get(&u).filter(|d| d.active && !u.is_empty()) else {
        return String::new();
    };
    if norm_opt(d.kind.as_deref()) == KIND_AGENT {
        let owner = norm_opt(d.owner_id.as_deref());
        if !owner.is_empty() && !is_work(reg, &owner) {
            return if is_active(reg, &owner) {
                owner
            } else {
                String::new()
            };
        }
    }
    u
}

/// The kind of a row, `human` when it has none (or does not exist).
pub fn kind_of(reg: &Registry, uid: &str) -> String {
    let k = reg
        .user(uid)
        .map(|d| norm_opt(d.kind.as_deref()))
        .unwrap_or_default();
    if k.is_empty() {
        KIND_HUMAN.to_string()
    } else {
        k
    }
}

pub fn is_agent(reg: &Registry, uid: &str) -> bool {
    kind_of(reg, uid) == KIND_AGENT && reg.users.contains_key(&norm(uid))
}

/// `uid` is the scope of a work space.
pub fn is_work(reg: &Registry, uid: &str) -> bool {
    kind_of(reg, uid) == KIND_WORK && reg.users.contains_key(&norm(uid))
}

/// A work scope, or the agent scope owned by one.
pub fn is_space_scope(reg: &Registry, uid: &str) -> bool {
    let u = norm(uid);
    if is_work(reg, &u) {
        return true;
    }
    reg.users.get(&u).is_some_and(|d| {
        norm_opt(d.kind.as_deref()) == KIND_AGENT && is_work(reg, &norm_opt(d.owner_id.as_deref()))
    })
}

/// `<owner>-agents`, cut to the registry's 31-character limit.
pub fn default_agent_scope(owner: &str) -> String {
    let o = norm(owner);
    take_chars(&o, 31 - DEFAULT_AGENT_SUFFIX.chars().count()) + DEFAULT_AGENT_SUFFIX
}

/// The agentmemory namespace of a work space.
pub fn work_agent_scope(scope_id: &str) -> String {
    default_agent_scope(scope_id)
}

/// The owner of an agent scope ("" for non-agents and orphans).
pub fn owner_of(reg: &Registry, agent_id: &str) -> String {
    match reg.user(agent_id) {
        Some(d) if norm_opt(d.kind.as_deref()) == KIND_AGENT => norm_opt(d.owner_id.as_deref()),
        _ => String::new(),
    }
}

/// Active agent scopes owned by `uid`, sorted.
pub fn owned_agents(reg: &Registry, uid: &str) -> Vec<String> {
    let u = norm(uid);
    if u.is_empty() || !is_active(reg, &u) {
        return Vec::new();
    }
    let mut v: Vec<String> = reg
        .users
        .iter()
        .filter(|(_, d)| {
            norm_opt(d.kind.as_deref()) == KIND_AGENT
                && d.active
                && norm_opt(d.owner_id.as_deref()) == u
        })
        .map(|(a, _)| a.clone())
        .collect();
    v.sort();
    v
}

fn grant_rows(reg: &Registry) -> &[crate::registry::GrantRow] {
    reg.grants.as_deref().unwrap_or(&[])
}

fn member_groups(reg: &Registry, uid: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for g in grant_rows(reg) {
        if g.subject == uid
            && g.mode == "member"
            && !out.contains(&g.object)
            && is_active(reg, &g.object)
            && kind_of(reg, &g.object) == KIND_SHARED
        {
            out.push(g.object.clone());
        }
    }
    out
}

/// Where `uid` may WRITE: itself, its shared groups, the agents it owns. Never through a reader
/// grant. Unknown or deactivated: nothing.
pub fn writable_scopes(reg: &Registry, uid: &str) -> Vec<String> {
    let u = norm(uid);
    if u.is_empty() || !is_active(reg, &u) {
        return Vec::new();
    }
    if is_agent(reg, &u) || is_work(reg, &u) {
        return vec![u];
    }
    let mut out = vec![u.clone()];
    for g in member_groups(reg, &u) {
        if !out.contains(&g) {
            out.push(g);
        }
    }
    for a in owned_agents(reg, &u) {
        if !out.contains(&a) {
            out.push(a);
        }
    }
    out
}

/// Where `uid` may READ: the writable scopes plus active `reader` grants.
pub fn readable_scopes(reg: &Registry, uid: &str) -> Vec<String> {
    let u = norm(uid);
    let mut out = writable_scopes(reg, &u);
    if out.is_empty() || is_agent(reg, &u) || is_work(reg, &u) {
        return out;
    }
    for g in grant_rows(reg) {
        if g.subject == u
            && g.mode == "reader"
            && !out.contains(&g.object)
            && is_active(reg, &g.object)
            && !is_space_scope(reg, &g.object)
        {
            out.push(g.object.clone());
        }
    }
    out
}
