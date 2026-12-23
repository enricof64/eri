// SPDX-License-Identifier: MPL-2.0
//! The rules the relations routes (roadmap phase C1) apply before they write: what an add means against the edges that exist, which
//! stored rows are one edge, what a usable alias is, and how a "who do you mean?" choice is described. Pure: the routes and the tests
//! use the same functions, and CI (which has no database) still runs them.

use crate::relations::{Alias, Edge, EdgeError, Kinship, both, canonical, dedupe, norm};
use std::collections::BTreeSet;

/// Longest alias, in characters of the normalised form.
pub const ALIAS_MAX: usize = 64;

#[derive(Debug, PartialEq, Eq)]
pub enum AddError {
    Edge(EdgeError),
    /// the same fact is already written, in whichever orientation
    Duplicate,
    /// the same pair and type exists with a different side: change it, do not add a second one
    SideConflict,
}

/// The edge to write for "`new`", or why not. `existing` is every typed edge of the scope as stored (any orientation): the unique index
/// of the table catches the same row twice, this catches the same FACT said the other way round (a stored `child` row against a new
/// `parent`, a symmetric pair written with the larger id first).
pub fn plan_add(existing: &[Edge], new: &Edge) -> Result<Edge, AddError> {
    let c = canonical(new).map_err(AddError::Edge)?;
    for e in existing {
        let Ok(e) = canonical(e) else { continue };
        if (e.from, e.to, &e.code) == (c.from, c.to, &c.code) {
            return Err(if e.side == c.side {
                AddError::Duplicate
            } else {
                AddError::SideConflict
            });
        }
    }
    Ok(c)
}

/// A stored row: its id and the edge it holds, as stored.
#[derive(Debug, Clone)]
pub struct Row {
    pub id: i64,
    pub edge: Edge,
}

/// Every row that says the same edge as row `id` (an import may have written both directions of a pair): deleting the edge deletes them
/// all, otherwise the inverse row would keep it alive. Empty when `id` is not among `rows`.
pub fn rows_of_same_edge(rows: &[Row], id: i64) -> Vec<i64> {
    let Some(target) = rows
        .iter()
        .find(|r| r.id == id)
        .and_then(|r| canonical(&r.edge).ok())
    else {
        return Vec::new();
    };
    rows.iter()
        .filter(|r| {
            canonical(&r.edge).is_ok_and(|c| {
                (c.from, c.to, &c.code, &c.side)
                    == (target.from, target.to, &target.code, &target.side)
            })
        })
        .map(|r| r.id)
        .collect()
}

#[derive(Debug, PartialEq, Eq)]
pub enum AliasError {
    Empty,
    TooLong,
    /// the alias is a kinship word or a filler word of a language in use: "nonna" as a nickname would answer "call grandma" without
    /// asking which one. "nonna Dora" is fine.
    ReservedWord,
}

/// The normalised form of an alias, or why it cannot be one.
pub fn alias_norm(alias: &str, langs: &[Kinship]) -> Result<String, AliasError> {
    let n = norm(alias);
    if n.is_empty() {
        return Err(AliasError::Empty);
    }
    if n.chars().count() > ALIAS_MAX {
        return Err(AliasError::TooLong);
    }
    for k in langs {
        if k.terms.iter().any(|t| t.term == n)
            || k.stop_words.iter().chain(&k.verbs).any(|w| *w == n)
        {
            return Err(AliasError::ReservedWord);
        }
    }
    Ok(n)
}

/// One person among the choices of a question: enough to ask "nonna Dora or nonna Rosa?".
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Candidate {
    pub id: i64,
    /// how this person is related to the caller, when an edge says so (`grandparent`...)
    pub relation: Option<String>,
    pub side: Option<String>,
    pub term_gender: Option<char>,
    /// the aliases the caller may use for them, sorted
    pub aliases: Vec<String>,
}

pub fn describe(ego: i64, ids: &[i64], edges: &[Edge], aliases: &[Alias]) -> Vec<Candidate> {
    let reading = both(edges);
    ids.iter()
        .map(|&id| {
            let mut rels: Vec<&Edge> = reading
                .iter()
                .filter(|e| e.from == id && e.to == ego)
                .collect();
            rels.sort_by(|a, b| (&a.code, &a.side).cmp(&(&b.code, &b.side)));
            let first = rels.first();
            let mut names: Vec<String> = aliases
                .iter()
                .filter(|a| a.person_id == id && a.seen_by.is_none_or(|s| s == ego))
                .map(|a| a.alias_norm.clone())
                .collect();
            names.sort();
            names.dedup();
            Candidate {
                id,
                relation: first.map(|e| e.code.clone()),
                side: first.and_then(|e| e.side.clone()),
                term_gender: first.and_then(|e| e.term_gender),
                aliases: names,
            }
        })
        .collect()
}

// ── relations between other people ───────────────────────────────────────────

/// Whose relation an edge is. The model links any two people of a scope; what differs is only whether the caller's own person is one
/// of the two ends.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Scope {
    /// one end is the caller's own person ("Dora is my grandmother")
    Mine,
    /// two other people ("Dora is Gino's partner"); also what an edge is when the caller has no own person to compare with
    Others,
}

impl Scope {
    pub fn as_str(self) -> &'static str {
        match self {
            Scope::Mine => "mine",
            Scope::Others => "others",
        }
    }

    pub fn parse(s: &str) -> Option<Scope> {
        match s {
            "mine" => Some(Scope::Mine),
            "others" => Some(Scope::Others),
            _ => None,
        }
    }
}

pub fn scope_of(e: &Edge, ego: Option<i64>) -> Scope {
    match ego {
        Some(me) if e.from == me || e.to == me => Scope::Mine,
        _ => Scope::Others,
    }
}

/// The edges that can answer "call grandma": the ones that have the caller's own person at an end. A relation between two other people
/// ("Dora is Gino's mother") is the caller's knowledge, not the caller's kin: it never answers a request.
pub fn mine_only(edges: &[Edge], ego: i64) -> Vec<Edge> {
    edges
        .iter()
        .filter(|e| scope_of(e, Some(ego)) == Scope::Mine)
        .cloned()
        .collect()
}

/// The relations among the people around `center`: canonical edges whose two ends are both somebody `center` is related to (neither
/// being `center`). It is what a card shows besides the person's own relations: "Dora is Gino's partner".
pub fn among_others(edges: &[Edge], center: i64) -> Vec<Edge> {
    let all = dedupe(edges);
    let around: BTreeSet<i64> = all
        .iter()
        .filter_map(|e| {
            if e.from == center {
                Some(e.to)
            } else if e.to == center {
                Some(e.from)
            } else {
                None
            }
        })
        .collect();
    let mut out: Vec<Edge> = all
        .into_iter()
        .filter(|e| {
            e.from != center && e.to != center && around.contains(&e.from) && around.contains(&e.to)
        })
        .collect();
    out.sort_by(|a, b| (a.from, a.to, &a.code, &a.side).cmp(&(b.from, b.to, &b.code, &b.side)));
    out
}

/// A relation nobody has written, derived from two that a person has accepted.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Suggestion {
    /// canonical, ready for `plan_add`
    pub edge: Edge,
    /// the person the two premises share: the partner who is the parent of the child
    pub via: i64,
}

/// "A is the partner of B and B is a parent of C": propose "A is a parent of C" (and the same with the roles of the partners swapped).
/// It is only ever a proposal: a step-parent, a new partner and an adoption look exactly the same in the data, and the model keeps no
/// opinion about which it is.
///
/// * `accepted` are the premises (edges a person has written or confirmed; never a proposal, so a proposal does not breed proposals);
/// * `existing` is every edge there is, proposals included: what is already said, in either orientation, is not suggested again.
pub fn suggest_parentage(accepted: &[Edge], existing: &[Edge]) -> Vec<Suggestion> {
    let accepted = dedupe(accepted);
    let known = dedupe(existing);
    let is_known = |parent: i64, child: i64| {
        known.iter().any(|e| {
            e.code == "parent"
                && ((e.from, e.to) == (parent, child) || (e.from, e.to) == (child, parent))
        })
    };
    let mut out: Vec<Suggestion> = Vec::new();
    let couples = accepted
        .iter()
        .filter(|e| e.code == "partner" || e.code == "spouse");
    for c in couples {
        for (a, b) in [(c.from, c.to), (c.to, c.from)] {
            // `b` is a parent of `child`, `a` is not yet
            for p in accepted
                .iter()
                .filter(|e| e.code == "parent" && e.from == b)
            {
                let child = p.to;
                if child == a || is_known(a, child) {
                    continue;
                }
                let s = Suggestion {
                    edge: Edge {
                        from: a,
                        to: child,
                        code: "parent".into(),
                        side: None,
                        term_gender: None,
                    },
                    via: b,
                };
                if !out.iter().any(|o| o.edge == s.edge) {
                    out.push(s);
                }
            }
        }
    }
    out.sort_by_key(|x| (x.edge.from, x.edge.to));
    out
}
