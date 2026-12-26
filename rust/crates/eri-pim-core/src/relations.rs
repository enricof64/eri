// SPDX-License-Identifier: MPL-2.0
//! Relationships between people: the types and their inverses, the canonical orientation of an edge, kinship words as locale data,
//! "who do you mean?", and the `RELATED` lines of a vCard. Pure; the tables are migration 0036 (docs/dev/eri-pim-roadmap.md).
//!
//! Direction: an [`Edge`] `{from: A, to: B, code: T}` reads "A is T of B" (`parent`: A is a parent of B). The inverse reading (B is the
//! `child` of A) is derived and never stored; kinship that can be computed (a parent's parent) is never stored either.
//!
//! Kinship is relative to the CALLER: "grandma" means the people who are grandparents of the person asking (their own `self` person), not
//! of anybody in the shared scope. [`resolve`] therefore follows only edges that end at `ego`.

use crate::content::Line;
use std::collections::BTreeSet;

/// One row of `pim.relation_type`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RelType {
    pub code: &'static str,
    pub inverse: &'static str,
    pub symmetric: bool,
    /// the half of a pair that is written as a row (`parent`, not `child`)
    pub canonical: bool,
    pub sided: bool,
}

const fn t(
    code: &'static str,
    inverse: &'static str,
    symmetric: bool,
    canonical: bool,
    sided: bool,
) -> RelType {
    RelType {
        code,
        inverse,
        symmetric,
        canonical,
        sided,
    }
}

/// The seed of `pim.relation_type` (a test keeps it equal to the migration).
pub const TYPES: &[RelType] = &[
    t("partner", "partner", true, true, false),
    t("spouse", "spouse", true, true, false),
    t("parent", "child", false, true, false),
    t("child", "parent", false, false, false),
    t("sibling", "sibling", true, true, false),
    t("grandparent", "grandchild", false, true, true),
    t("grandchild", "grandparent", false, false, true),
    t("uncle_aunt", "nibling", false, true, true),
    t("nibling", "uncle_aunt", false, false, true),
    t("cousin", "cousin", true, true, true),
    t("parent_in_law", "child_in_law", false, true, false),
    t("child_in_law", "parent_in_law", false, false, false),
    t("sibling_in_law", "sibling_in_law", true, true, false),
    t("friend", "friend", true, true, false),
    t("colleague", "colleague", true, true, false),
    t("neighbour", "neighbour", true, true, false),
    t("acquaintance", "acquaintance", true, true, false),
    t("other", "other", true, true, false),
];

pub fn rel(code: &str) -> Option<&'static RelType> {
    TYPES.iter().find(|t| t.code == code)
}

pub fn inverse(code: &str) -> Option<&'static str> {
    rel(code).map(|t| t.inverse)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Edge {
    pub from: i64,
    pub to: i64,
    pub code: String,
    /// `maternal` or `paternal`, only for a sided type (grandparent, uncle_aunt, cousin)
    pub side: Option<String>,
    /// the grammatical gender (`f` / `m`) of the word for `from`, for the elder party of an asymmetric type; `None` is "either"
    pub term_gender: Option<char>,
}

#[derive(Debug, PartialEq, Eq)]
pub enum EdgeError {
    UnknownType,
    /// a side on a type that has none
    SideNotAllowed,
    /// a gendered term on a type where it means nothing (symmetric, or the younger half of a pair)
    TermNotAllowed,
    SelfEdge,
}

/// The one orientation an edge is written in: the canonical half of its pair, and for a symmetric type the smaller id first.
/// Refuses what has no meaning (a side on a friend, a gendered word on a sibling, an edge from somebody to themselves).
pub fn canonical(e: &Edge) -> Result<Edge, EdgeError> {
    let ty = rel(&e.code).ok_or(EdgeError::UnknownType)?;
    if e.from == e.to {
        return Err(EdgeError::SelfEdge);
    }
    if e.side.is_some() && !ty.sided {
        return Err(EdgeError::SideNotAllowed);
    }
    if e.term_gender.is_some() && (ty.symmetric || !ty.canonical) {
        return Err(EdgeError::TermNotAllowed);
    }
    Ok(if ty.canonical {
        if ty.symmetric && e.from > e.to {
            Edge {
                from: e.to,
                to: e.from,
                term_gender: None,
                ..e.clone()
            }
        } else {
            e.clone()
        }
    } else {
        // `A child of B` is `B parent of A`; the word for the younger party carries nothing
        Edge {
            from: e.to,
            to: e.from,
            code: ty.inverse.to_string(),
            side: e.side.clone(),
            term_gender: None,
        }
    })
}

/// Every edge once, canonical, whichever way a source wrote it (the SQL view `pim.relation_edge` does the same).
pub fn dedupe(edges: &[Edge]) -> Vec<Edge> {
    let mut seen = BTreeSet::new();
    let mut out: Vec<Edge> = Vec::new();
    for e in edges {
        let Ok(c) = canonical(e) else { continue };
        if seen.insert((c.from, c.to, c.code.clone(), c.side.clone())) {
            out.push(c);
        } else if let Some(have) = out
            .iter_mut()
            .find(|o| (o.from, o.to, &o.code, &o.side) == (c.from, c.to, &c.code, &c.side))
        {
            // the same fact written twice: keep the word if only one of them had it
            have.term_gender = have.term_gender.or(c.term_gender);
        }
    }
    out
}

/// Both readings of every edge (`pim.relation_edge_both`).
pub fn both(edges: &[Edge]) -> Vec<Edge> {
    let mut out = Vec::new();
    for e in dedupe(edges) {
        let ty = rel(&e.code).expect("canonical edges have a known type");
        // the other reading: `child` for a `parent`, and for a symmetric type the same code with the two people swapped
        out.push(Edge {
            from: e.to,
            to: e.from,
            code: ty.inverse.to_string(),
            side: e.side.clone(),
            term_gender: None,
        });
        out.push(e);
    }
    out
}

// ── words ────────────────────────────────────────────────────────────────────

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Term {
    pub term: String,
    pub relation: String,
    pub gender: Option<char>,
    pub side: Option<String>,
}

#[derive(Debug, Clone)]
pub struct Kinship {
    pub locale: String,
    pub stop_words: Vec<String>,
    /// words that ask for an action before the name ("chiama", "call"): they are not part of who is meant
    pub verbs: Vec<String>,
    pub terms: Vec<Term>,
}

fn load(src: &str) -> Kinship {
    let v: serde_json::Value = serde_json::from_str(src).expect("kinship data is valid JSON");
    let s = |x: &serde_json::Value| x.as_str().unwrap_or_default().to_string();
    Kinship {
        locale: s(&v["locale"]),
        stop_words: v["stop_words"]
            .as_array()
            .into_iter()
            .flatten()
            .map(&s)
            .collect(),
        verbs: v["verbs"]
            .as_array()
            .into_iter()
            .flatten()
            .map(&s)
            .collect(),
        terms: v["terms"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|t| Term {
                term: norm(&s(&t["term"])),
                relation: s(&t["relation"]),
                gender: t["gender"].as_str().and_then(|g| g.chars().next()),
                side: t["side"].as_str().map(String::from),
            })
            .collect(),
    }
}

/// The kinship words of a locale (`it` and `en` are shipped), `None` for another one.
pub fn kinship(locale: &str) -> Option<Kinship> {
    match locale {
        "it" => Some(load(include_str!("../data/kinship/it.json"))),
        "en" => Some(load(include_str!("../data/kinship/en.json"))),
        _ => None,
    }
}

fn fold(c: char) -> char {
    match c {
        'à' | 'á' | 'â' | 'ä' | 'ã' | 'å' => 'a',
        'è' | 'é' | 'ê' | 'ë' => 'e',
        'ì' | 'í' | 'î' | 'ï' => 'i',
        'ò' | 'ó' | 'ô' | 'ö' | 'õ' => 'o',
        'ù' | 'ú' | 'û' | 'ü' => 'u',
        'ç' => 'c',
        'ñ' => 'n',
        c => c,
    }
}

/// Lower case, accents folded, punctuation gone, one space between words: how a name or an alias is compared.
pub fn norm(s: &str) -> String {
    s.to_lowercase()
        .chars()
        .map(fold)
        .map(|c| if c.is_alphanumeric() { c } else { ' ' })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

// ── who do you mean? ─────────────────────────────────────────────────────────

#[derive(Debug, Clone)]
pub struct PersonRef {
    pub id: i64,
    /// display name and any other plain names (given name, family name...)
    pub names: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct Alias {
    pub person_id: i64,
    pub alias_norm: String,
    /// who calls them that; `None`: anybody would
    pub seen_by: Option<i64>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Resolved {
    Unique(i64),
    /// several people fit: ask which, with these as the choices (ids, ascending)
    Ask(Vec<i64>),
    NotFound,
}

fn pick(mut v: Vec<i64>) -> Resolved {
    v.sort_unstable();
    v.dedup();
    match v.len() {
        0 => Resolved::NotFound,
        1 => Resolved::Unique(v[0]),
        _ => Resolved::Ask(v),
    }
}

fn tokens_match(p: &PersonRef, aliases: &[Alias], ego: i64, want: &[&str]) -> bool {
    let mut words: Vec<String> = p
        .names
        .iter()
        .flat_map(|n| norm(n).split(' ').map(String::from).collect::<Vec<_>>())
        .collect();
    for a in aliases
        .iter()
        .filter(|a| a.person_id == p.id && a.seen_by.is_none_or(|s| s == ego))
    {
        words.extend(a.alias_norm.split(' ').map(String::from));
    }
    want.iter().all(|w| words.iter().any(|x| x == w))
}

/// The person a request names, from the point of view of `ego` (the caller's own `self` person).
///
/// In this order: an alias that is exactly the request (and that the caller may use); a kinship word, then the rest of the words as a
/// name; plain names. A kinship word with no gender on the edge fits both "nonna" and "nonno", so a request that could be either
/// grandparent asks, it never guesses. A side narrows only when the edge has one.
pub fn resolve(
    q: &str,
    ego: i64,
    people: &[PersonRef],
    aliases: &[Alias],
    edges: &[Edge],
    langs: &[Kinship],
) -> Resolved {
    let nq = norm(q);
    let mut words: Vec<&str> = nq.split(' ').filter(|w| !w.is_empty()).collect();
    // "la mia nonna Dora": leading articles and possessives of the locales in use are not part of the request
    while words.len() > 1
        && langs
            .iter()
            .any(|k| k.stop_words.iter().chain(&k.verbs).any(|s| s == words[0]))
    {
        words.remove(0);
    }
    if words.is_empty() {
        return Resolved::NotFound;
    }
    let nq = words.join(" ");
    let exact: Vec<i64> = aliases
        .iter()
        .filter(|a| a.alias_norm == nq && a.seen_by.is_none_or(|s| s == ego))
        .map(|a| a.person_id)
        .collect();
    if !exact.is_empty() {
        return pick(exact);
    }
    // the longest kinship word at the start of the request, in any of the locales
    let mut best: Option<(&Term, usize, &Kinship)> = None;
    for k in langs {
        for term in &k.terms {
            let n = term.term.split(' ').count();
            if words.len() >= n
                && words[..n].join(" ") == term.term
                && best.is_none_or(|(_, bn, _)| n > bn)
            {
                best = Some((term, n, k));
            }
        }
    }
    if let Some((term, n, k)) = best {
        let rest: Vec<&str> = words[n..]
            .iter()
            .copied()
            .filter(|w| !k.stop_words.iter().any(|s| s == w))
            .collect();
        let theirs = both(edges);
        let mut ids: Vec<i64> = Vec::new();
        for e in theirs
            .iter()
            .filter(|e| e.to == ego && e.code == term.relation)
        {
            if term.side.is_some() && e.side != term.side {
                continue;
            }
            // a gendered word excludes an edge of the other gender; an edge with no gender fits either
            if let (Some(g), Some(eg)) = (term.gender, e.term_gender)
                && g != eg
            {
                continue;
            }
            let Some(p) = people.iter().find(|p| p.id == e.from) else {
                continue;
            };
            if tokens_match(p, aliases, ego, &rest) {
                ids.push(p.id);
            }
        }
        return pick(ids);
    }
    pick(
        people
            .iter()
            .filter(|p| p.id != ego && tokens_match(p, aliases, ego, &words))
            .map(|p| p.id)
            .collect(),
    )
}

/// The answer to "which one?": narrow the choices with what the person said ("grandma Dora", "Dora", "the maternal one").
pub fn follow_up(
    answer: &str,
    ego: i64,
    choices: &[i64],
    people: &[PersonRef],
    aliases: &[Alias],
    edges: &[Edge],
    langs: &[Kinship],
) -> Resolved {
    let pool: Vec<PersonRef> = people
        .iter()
        .filter(|p| choices.contains(&p.id))
        .cloned()
        .collect();
    // the same request, but only among the choices
    let r = resolve(answer, ego, &pool, aliases, edges, langs);
    if r != Resolved::NotFound {
        return r;
    }
    // a bare name or an alias among the choices ("Dora")
    resolve(answer, ego, &pool, aliases, &[], &[])
}

// ── vCard RELATED ────────────────────────────────────────────────────────────

pub const RELATED_PERSON_PREFIX: &str = "urn:eri:person:";

/// The RFC 6350 6.6.6 `TYPE` that says the most for a relation, or `kin` when the standard has no word for it (the exact relation then
/// travels in `X-ERI-RELATION`).
fn standard_type(code: &str) -> &'static str {
    match code {
        "spouse" => "spouse",
        "parent" => "parent",
        "child" => "child",
        "sibling" => "sibling",
        "friend" => "friend",
        "colleague" => "colleague",
        "neighbour" => "neighbor",
        "acquaintance" => "acquaintance",
        "other" => "contact",
        _ => "kin",
    }
}

/// The `RELATED` lines of the card of `owner`: one for everybody who is something of them, reading the edges both ways. `uid_of` gives a
/// card uid for a person id. For the combined export and for a client that wants them; the stored bytes of a card are never rewritten, and
/// `rebuild` never reads these lines back as relations (the family tree lives in `brain-data/<scope>.json`).
pub fn related_lines(
    owner: i64,
    edges: &[Edge],
    uid_of: &dyn Fn(i64) -> Option<String>,
) -> Vec<Line> {
    let mut out = Vec::new();
    let mut rows: Vec<Edge> = both(edges).into_iter().filter(|e| e.to == owner).collect();
    rows.sort_by(|a, b| (a.from, &a.code).cmp(&(b.from, &b.code)));
    for e in rows {
        let Some(uid) = uid_of(e.from) else { continue };
        let mut l = Line::new("RELATED", &format!("{RELATED_PERSON_PREFIX}{uid}"));
        l.params
            .push(("TYPE".into(), vec![standard_type(&e.code).into()]));
        l.params
            .push(("X-ERI-RELATION".into(), vec![e.code.clone()]));
        if let Some(s) = &e.side {
            l.params.push(("X-ERI-SIDE".into(), vec![s.clone()]));
        }
        if let Some(g) = e.term_gender {
            l.params.push(("X-ERI-TERM".into(), vec![g.to_string()]));
        }
        out.push(l);
    }
    out
}

/// What a card's `RELATED` lines say, as PROPOSALS (never applied by themselves): (relation code, side, term gender, other person's uid)
/// where the other person is the `code` of the card's owner. A line from a client that knows only the standard types gets the nearest
/// code; one that carries `X-ERI-RELATION` gets exactly that.
pub fn from_related(lines: &[Line]) -> Vec<(String, Option<String>, Option<char>, String)> {
    let mut out = Vec::new();
    for l in lines.iter().filter(|l| l.name == "RELATED") {
        let Some(uid) = l
            .value
            .trim()
            .strip_prefix(RELATED_PERSON_PREFIX)
            .filter(|u| !u.is_empty())
        else {
            continue;
        };
        let code = l
            .param("X-ERI-RELATION")
            .filter(|c| rel(c).is_some())
            .or_else(|| {
                l.param("TYPE").and_then(|t| {
                    Some(
                        match t.to_ascii_lowercase().as_str() {
                            "spouse" => "spouse",
                            "parent" => "parent",
                            "child" => "child",
                            "sibling" => "sibling",
                            "friend" => "friend",
                            "colleague" | "co-worker" => "colleague",
                            "neighbor" => "neighbour",
                            "acquaintance" => "acquaintance",
                            "kin" | "contact" => "other",
                            _ => return None,
                        }
                        .to_string(),
                    )
                })
            });
        let Some(code) = code else { continue };
        let side = l
            .param("X-ERI-SIDE")
            .filter(|s| s == "maternal" || s == "paternal");
        let g = l
            .param("X-ERI-TERM")
            .and_then(|g| g.chars().next())
            .filter(|g| *g == 'f' || *g == 'm');
        out.push((code, side, g, uid.to_string()));
    }
    out
}
