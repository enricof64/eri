// SPDX-License-Identifier: MPL-2.0
//! The rule engine (SPEC 943.6): a grouped condition tree (`all` / `any` / `not` over leaves),
//! priorities, first-match or scored selection, category + tags + attribution override,
//! "why this category" traces, conflict reporting and dry runs ("apply to similar past
//! transactions"). Order of authority: the person's own category, then person rules, learned
//! rules, accepted model rules, default rules, the merchant profile, an accepted suggestion.
//! Regular expressions are anchored, short and without nested repetition, matched on truncated
//! text (and the `regex` crate is linear-time anyway).

use crate::model::Tx;
use crate::text::{Normaliser, fold, mkey};
use regex::{Regex, RegexBuilder};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::OnceLock;

pub const MAX_DEPTH: usize = 4;
pub const MAX_LEAVES: usize = 20;
const MAX_REGEX: usize = 80;
const MAX_TEXT: usize = 300;
pub const TRANSFER_CATEGORY: &str = "Transfer";
pub const UNCATEGORISED: &str = "Uncategorised";

#[derive(Debug)]
pub enum Node {
    All(Vec<Node>),
    Any(Vec<Node>),
    Not(Box<Node>),
    Merchant(String),
    Contains(String),
    Regex(String, Regex),
    Amount { min: Option<i64>, max: Option<i64> },
    Account(String),
    Direction(bool),
    DayOfMonth(i64, i64),
    Kind(String),
}

fn nested_quant() -> &'static Regex {
    static C: OnceLock<Regex> = OnceLock::new();
    C.get_or_init(|| {
        Regex::new(r"\([^()]*[+*][^()]*\)\s*[+*{]|\([^()]*\|[^()]*\)\s*[+*{]|\\[1-9]|\(\?[=!<]")
            .expect("static")
    })
}

fn safe_regex(p: &str) -> Result<Regex, String> {
    if p.is_empty() || p.chars().count() > MAX_REGEX {
        return Err("a regular expression is 1 to 80 characters".into());
    }
    if !(p.starts_with('^') || p.ends_with('$')) {
        return Err("a regular expression must be anchored with ^ or $".into());
    }
    if nested_quant().is_match(p) {
        return Err(
            "this regular expression could take too long: nested repetition is not allowed".into(),
        );
    }
    RegexBuilder::new(p)
        .case_insensitive(true)
        .size_limit(1 << 18)
        .build()
        .map_err(|_| "the regular expression is not valid".to_string())
}

fn cents_of(v: &Value) -> Result<i64, String> {
    let f = v.as_f64().ok_or("amount bounds are numbers")?;
    if f < 0.0 {
        return Err("amount bounds are absolute values, not negative".into());
    }
    Ok((f * 100.0).round_ties_even() as i64)
}

fn parse_leaf(k: &str, v: &Value) -> Result<Node, String> {
    let text = |lo: usize, hi: usize, what: &str| -> Result<String, String> {
        let s = v.as_str().ok_or_else(|| format!("{what} is a string"))?;
        let n = s.chars().count();
        if n < lo || n > hi {
            return Err(format!("{what} is {lo} to {hi} characters"));
        }
        Ok(s.to_string())
    };
    Ok(match k {
        "merchant" => Node::Merchant(fold(&text(1, 80, "merchant")?)),
        "text" => {
            let o = v
                .as_object()
                .filter(|o| o.len() == 1)
                .ok_or("text is contains or regex")?;
            let (t, s) = o.iter().next().ok_or("text is contains or regex")?;
            let s = s.as_str().ok_or("text is a string")?;
            match t.as_str() {
                "contains" => {
                    let n = s.chars().count();
                    if !(1..=80).contains(&n) {
                        return Err("text contains 1 to 80 characters".into());
                    }
                    Node::Contains(s.to_string())
                }
                "regex" => Node::Regex(s.to_string(), safe_regex(s)?),
                _ => return Err("text is contains or regex".into()),
            }
        }
        "amount" => {
            let o = v
                .as_object()
                .filter(|o| !o.is_empty() && o.keys().all(|k| k == "min" || k == "max"))
                .ok_or("amount has min and/or max")?;
            let min = o.get("min").map(cents_of).transpose()?;
            let max = o.get("max").map(cents_of).transpose()?;
            if let (Some(a), Some(b)) = (min, max)
                && a > b
            {
                return Err("amount min is above max".into());
            }
            Node::Amount { min, max }
        }
        "account" => {
            let s = v.as_str().unwrap_or("");
            if s.is_empty()
                || s.len() > 100
                || !s
                    .chars()
                    .all(|c| c.is_ascii_alphanumeric() || "_.:@-".contains(c))
            {
                return Err("account is an account id".into());
            }
            Node::Account(s.to_string())
        }
        "direction" => match v.as_str() {
            Some("in") => Node::Direction(true),
            Some("out") => Node::Direction(false),
            _ => return Err("direction is in or out".into()),
        },
        "day_of_month" => {
            let r: Vec<i64> = match v {
                Value::Array(a) => a.iter().filter_map(Value::as_i64).collect(),
                Value::Number(n) => n.as_i64().map(|x| vec![x, x]).unwrap_or_default(),
                _ => Vec::new(),
            };
            if r.len() != 2 || !r.iter().all(|x| (1..=31).contains(x)) || r[0] > r[1] {
                return Err("day_of_month is a day 1-31 or a range [from, to]".into());
            }
            Node::DayOfMonth(r[0], r[1])
        }
        "kind" => Node::Kind(text(1, 40, "kind")?),
        _ => return Err("unknown condition field".into()),
    })
}

/// Parse and validate a condition tree: depth <= 4, <= 20 leaves, no empty group.
pub fn parse_tree(v: &Value) -> Result<Node, String> {
    fn walk(v: &Value, depth: usize, leaves: &mut usize) -> Result<Node, String> {
        if depth > MAX_DEPTH {
            return Err("the rule is nested too deeply".into());
        }
        let o = v
            .as_object()
            .filter(|o| !o.is_empty())
            .ok_or("a condition is an object")?;
        if o.contains_key("all") || o.contains_key("any") || o.contains_key("not") {
            if o.len() != 1 {
                return Err("a group has only all, any or not".into());
            }
            let (g, kids) = o.iter().next().ok_or("empty")?;
            if g == "not" {
                return Ok(Node::Not(Box::new(walk(kids, depth + 1, leaves)?)));
            }
            let arr = kids
                .as_array()
                .filter(|a| !a.is_empty())
                .ok_or("a group needs at least one condition")?;
            let ch = arr
                .iter()
                .map(|c| walk(c, depth + 1, leaves))
                .collect::<Result<Vec<_>, _>>()?;
            return Ok(if g == "all" {
                Node::All(ch)
            } else {
                Node::Any(ch)
            });
        }
        if o.len() != 1 {
            return Err("a condition has exactly one field".into());
        }
        *leaves += 1;
        if *leaves > MAX_LEAVES {
            return Err("the rule has too many conditions".into());
        }
        let (k, val) = o.iter().next().ok_or("empty")?;
        parse_leaf(k, val)
    }
    walk(v, 1, &mut 0)
}

/// A legacy `category_rule` row (no conditions) reads as a contains-match.
pub fn from_pattern(p: &str) -> Value {
    json!({"text": {"contains": p}})
}

fn origin_rank(o: &str) -> u8 {
    match o {
        "person" => 0,
        "learned" => 1,
        "accepted_llm" => 2,
        "default" => 3,
        _ => 9,
    }
}

#[derive(Clone, Debug, Deserialize)]
pub struct RuleIn {
    pub id: i64,
    #[serde(default)]
    pub person: String,
    pub category: String,
    pub conditions: Value,
    #[serde(default = "hundred")]
    pub priority: i64,
    #[serde(default = "person")]
    pub origin: String,
    #[serde(default = "apply")]
    pub mode: String,
    #[serde(default = "yes")]
    pub enabled: bool,
    #[serde(default)]
    pub tags: Vec<String>,
    /// Per-person shares in basis points this rule imposes on a joint-account movement.
    #[serde(default)]
    pub attribution: Option<BTreeMap<String, u32>>,
}

fn hundred() -> i64 {
    100
}
fn person() -> String {
    "person".into()
}
fn apply() -> String {
    "apply".into()
}
fn yes() -> bool {
    true
}

#[derive(Debug)]
pub struct Rule {
    pub input: RuleIn,
    pub tree: Node,
}

impl Rule {
    fn sort_key(&self) -> (u8, i64, i64) {
        (
            origin_rank(&self.input.origin),
            self.input.priority,
            self.input.id,
        )
    }
}

/// A transaction prepared for matching.
pub struct View<'a> {
    pub tx: &'a Tx,
    folded: String,
    merchant: String,
}

impl<'a> View<'a> {
    pub fn new(tx: &'a Tx, norm: &Normaliser) -> View<'a> {
        let merchant = if tx.merchant.is_empty() {
            norm.normalise(&tx.desc).display
        } else {
            tx.merchant.clone()
        };
        View {
            tx,
            folded: fold(&tx.desc).chars().take(MAX_TEXT).collect(),
            merchant,
        }
    }
}

#[derive(Clone, Debug, Serialize)]
pub struct Leaf {
    pub condition: String,
    pub ok: bool,
}

fn eval(n: &Node, v: &View, tr: &mut Option<Vec<Leaf>>) -> (bool, u32) {
    let leaf = |desc: String, ok: bool, w: u32, tr: &mut Option<Vec<Leaf>>| {
        if let Some(t) = tr {
            t.push(Leaf {
                condition: desc,
                ok,
            });
        }
        (ok, if ok { w } else { 0 })
    };
    match n {
        Node::All(ch) => {
            let mut spec = 0;
            let mut ok = true;
            for c in ch {
                let (r, s) = eval(c, v, tr);
                if !r {
                    ok = false;
                    if tr.is_none() {
                        return (false, 0);
                    }
                }
                spec += s;
            }
            (ok, if ok { spec } else { 0 })
        }
        Node::Any(ch) => {
            let mut best: Option<u32> = None;
            for c in ch {
                let (r, s) = eval(c, v, tr);
                if r {
                    best = Some(best.map_or(s, |b| b.max(s)));
                    if tr.is_none() {
                        break;
                    }
                }
            }
            (best.is_some(), best.unwrap_or(0))
        }
        Node::Not(c) => {
            let (r, _) = eval(c, v, tr);
            (!r, u32::from(!r))
        }
        Node::Merchant(m) => {
            let ok = mkey(&v.merchant) == mkey(m) || fold(&v.merchant) == *m;
            leaf(format!("merchant is {m}"), ok, 4, tr)
        }
        Node::Contains(s) => {
            let ok = v.folded.contains(&fold(s));
            leaf(
                format!("text contains {s}"),
                ok,
                if s.chars().count() >= 8 { 3 } else { 2 },
                tr,
            )
        }
        Node::Regex(p, r) => {
            let ok = r.is_match(&v.folded);
            leaf(format!("text matches {p}"), ok, 2, tr)
        }
        Node::Amount { min, max } => {
            let a = v.tx.cents.abs();
            let ok = min.is_none_or(|m| a >= m) && max.is_none_or(|m| a <= m);
            leaf(
                format!(
                    "amount between {} and {} cents",
                    min.unwrap_or(0),
                    max.map_or("any".into(), |m| m.to_string())
                ),
                ok,
                1,
                tr,
            )
        }
        Node::Account(a) => leaf(format!("account is {a}"), v.tx.account == *a, 3, tr),
        Node::Direction(inn) => leaf(
            format!("direction is {}", if *inn { "in" } else { "out" }),
            (v.tx.cents > 0) == *inn,
            1,
            tr,
        ),
        Node::DayOfMonth(a, b) => {
            let d = v.tx.date.day();
            leaf(format!("day of month {a}-{b}"), *a <= d && d <= *b, 1, tr)
        }
        Node::Kind(k) => leaf(format!("kind is {k}"), v.tx.kind == *k, 1, tr),
    }
}

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct Resolved {
    pub category: String,
    /// `own | transfer | person_rule | learned_rule | accepted_llm | default_rule | profile | suggestion | none`
    pub source: String,
    pub rule_id: i64,
    pub tags: Vec<String>,
    pub attribution: Option<BTreeMap<String, u32>>,
    /// An `ask` rule that matches first: proposes, never applies.
    pub proposal: Option<i64>,
}

#[derive(Clone, Copy, Debug, Deserialize, Default, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Select {
    #[default]
    First,
    Scored,
}

pub struct Engine {
    rules: Vec<Rule>,
    pub norm: Normaliser,
    pub select: Select,
}

impl Engine {
    /// Compile the rules; the first invalid one stops the load with its id.
    pub fn new(rules: Vec<RuleIn>, select: Select, shapes: &[String]) -> Result<Engine, String> {
        let mut ids = HashSet::new();
        let mut out = Vec::with_capacity(rules.len());
        for r in rules {
            if !ids.insert(r.id) {
                return Err(format!("rule {}: duplicate id", r.id));
            }
            if !matches!(r.mode.as_str(), "apply" | "ask") {
                return Err(format!("rule {}: mode is apply or ask", r.id));
            }
            if origin_rank(&r.origin) == 9 {
                return Err(format!(
                    "rule {}: origin is person, learned, accepted_llm or default",
                    r.id
                ));
            }
            let tree = parse_tree(&r.conditions).map_err(|e| format!("rule {}: {e}", r.id))?;
            out.push(Rule { input: r, tree });
        }
        out.sort_by_key(Rule::sort_key);
        Ok(Engine {
            rules: out,
            norm: Normaliser::new(shapes)?,
            select,
        })
    }

    pub fn rules(&self) -> &[Rule] {
        &self.rules
    }

    pub fn view<'a>(&self, t: &'a Tx) -> View<'a> {
        View::new(t, &self.norm)
    }

    /// Winning apply rule and the ask rule that would have matched first.
    fn pick(&self, v: &View, skip: Option<i64>) -> (Option<&Rule>, Option<&Rule>) {
        let mut winner: Option<(&Rule, u32)> = None;
        let mut ask: Option<&Rule> = None;
        for r in self
            .rules
            .iter()
            .filter(|r| r.input.enabled && Some(r.input.id) != skip)
        {
            let (m, spec) = eval(&r.tree, v, &mut None);
            if !m {
                continue;
            }
            if r.input.mode == "ask" {
                ask = ask.or(Some(r));
                continue;
            }
            match self.select {
                Select::First => return (Some(r), ask),
                Select::Scored => {
                    let better = winner.is_none_or(|(w, ws)| {
                        (
                            origin_rank(&r.input.origin),
                            std::cmp::Reverse(spec),
                            r.input.priority,
                            r.input.id,
                        ) < (
                            origin_rank(&w.input.origin),
                            std::cmp::Reverse(ws),
                            w.input.priority,
                            w.input.id,
                        )
                    });
                    if better {
                        winner = Some((r, spec));
                    }
                }
            }
        }
        (winner.map(|w| w.0), ask)
    }

    /// SPEC 943.6.2 in order.
    pub fn categorise(&self, v: &View, ctx: &Context) -> Resolved {
        let id = &v.tx.id;
        let plain = |c: &str, s: &str| Resolved {
            category: c.into(),
            source: s.into(),
            rule_id: 0,
            tags: Vec::new(),
            attribution: None,
            proposal: None,
        };
        if ctx.linked.contains(id) {
            return plain(TRANSFER_CATEGORY, "transfer");
        }
        if let Some(c) = ctx.own.get(id) {
            return plain(c, "own");
        }
        let (w, ask) = self.pick(v, None);
        if let Some(r) = w {
            return Resolved {
                category: r.input.category.clone(),
                source: match r.input.origin.as_str() {
                    "person" => "person_rule",
                    "learned" => "learned_rule",
                    "default" => "default_rule",
                    o => o,
                }
                .into(),
                rule_id: r.input.id,
                tags: r.input.tags.clone(),
                attribution: r.input.attribution.clone(),
                proposal: ask.map(|a| a.input.id),
            };
        }
        let key = mkey(&v.merchant);
        let mut res = if let Some(c) = ctx.profiles.get(&key).filter(|c| !c.is_empty()) {
            plain(c, "profile")
        } else if let Some(c) = ctx.suggestions.get(id).filter(|c| !c.is_empty()) {
            plain(c, "suggestion")
        } else {
            plain(UNCATEGORISED, "none")
        };
        res.proposal = ask.map(|a| a.input.id);
        res
    }

    pub fn explain(&self, v: &View, ctx: &Context) -> Value {
        let resolved = self.categorise(v, ctx);
        let mut considered = Vec::new();
        for r in &self.rules {
            let mut tr = Some(Vec::new());
            let (m, spec) = if r.input.enabled {
                eval(&r.tree, v, &mut tr)
            } else {
                (false, 0)
            };
            considered.push(json!({
                "rule_id": r.input.id, "origin": r.input.origin, "priority": r.input.priority, "mode": r.input.mode,
                "enabled": r.input.enabled, "matched": m, "specificity": spec,
                "winner": resolved.rule_id == r.input.id && resolved.rule_id != 0,
                "shadowed_by": if m && resolved.rule_id != r.input.id && resolved.rule_id != 0 { json!(resolved.rule_id) } else { Value::Null },
                "trace": tr.unwrap_or_default(),
            }));
        }
        let why = match resolved.source.as_str() {
            "transfer" => {
                "the movement is linked as a transfer between your own accounts".to_string()
            }
            "own" => "you categorised this movement yourself".to_string(),
            "none" => "no rule, merchant profile or accepted suggestion applies".to_string(),
            "profile" => "the merchant profile of this merchant sets the category".to_string(),
            "suggestion" => "an accepted suggestion sets the category".to_string(),
            s => format!(
                "rule {} ({s}) matched first in the order person, learned, accepted, default",
                resolved.rule_id
            ),
        };
        json!({"resolved": resolved, "why": why, "merchant_key": mkey(&v.merchant), "considered": considered})
    }

    /// Rules that match the same movement with different categories, rules that never win and rules that match nothing.
    pub fn conflicts(&self, txs: &[Tx], ctx: &Context) -> Value {
        let mut pair: BTreeMap<(i64, i64), (u64, Vec<String>)> = BTreeMap::new();
        let mut hits: HashMap<i64, u64> = HashMap::new();
        let mut wins: HashMap<i64, u64> = HashMap::new();
        for t in txs {
            if ctx.own.contains_key(&t.id) || ctx.linked.contains(&t.id) {
                continue;
            }
            let v = self.view(t);
            let ms: Vec<&Rule> = self
                .rules
                .iter()
                .filter(|r| {
                    r.input.enabled && r.input.mode == "apply" && eval(&r.tree, &v, &mut None).0
                })
                .collect();
            for r in &ms {
                *hits.entry(r.input.id).or_default() += 1;
            }
            let (w, _) = self.pick(&v, None);
            let Some(w) = w else { continue };
            *wins.entry(w.input.id).or_default() += 1;
            for r in ms
                .iter()
                .filter(|r| r.input.id != w.input.id && r.input.category != w.input.category)
            {
                let e = pair.entry((w.input.id, r.input.id)).or_default();
                e.0 += 1;
                if e.1.len() < 3 {
                    e.1.push(t.id.clone());
                }
            }
        }
        let conflicts: Vec<Value> = pair
            .iter()
            .map(|((w, l), (n, ex))| json!({"winner": w, "loser": l, "count": n, "examples": ex}))
            .collect();
        let never_wins: Vec<i64> = self
            .rules
            .iter()
            .filter(|r| {
                hits.get(&r.input.id).copied().unwrap_or(0) > 0
                    && wins.get(&r.input.id).copied().unwrap_or(0) == 0
            })
            .map(|r| r.input.id)
            .collect();
        let no_match: Vec<i64> = self
            .rules
            .iter()
            .filter(|r| r.input.enabled && hits.get(&r.input.id).copied().unwrap_or(0) == 0)
            .map(|r| r.input.id)
            .collect();
        json!({"conflicts": conflicts, "never_wins": never_wins, "matches_nothing": no_match})
    }

    pub fn matches_rule(&self, rule: &Rule, v: &View) -> bool {
        eval(&rule.tree, v, &mut None).0
    }
}

#[derive(Default)]
pub struct Context {
    pub own: HashMap<String, String>,
    pub linked: HashSet<String>,
    /// Merchant key -> the profile's category.
    pub profiles: HashMap<String, String>,
    /// Transaction id -> accepted suggestion.
    pub suggestions: HashMap<String, String>,
}

/// "Apply to similar past transactions": how many movements the candidate rule matches and how
/// many would CHANGE category when it is saved. The person's own categories are never changed
/// (counted as `kept`).
pub fn dry_run(
    candidate: RuleIn,
    existing: Vec<RuleIn>,
    txs: &[Tx],
    ctx: &Context,
    select: Select,
    shapes: &[String],
) -> Result<Value, String> {
    let others: Vec<RuleIn> = existing
        .into_iter()
        .filter(|r| r.id != candidate.id)
        .collect();
    let before = Engine::new(others.clone(), select, shapes)?;
    let mut all = others;
    all.push(candidate.clone());
    let after = Engine::new(all, select, shapes)?;
    let cand = after
        .rules
        .iter()
        .find(|r| r.input.id == candidate.id)
        .ok_or("candidate")?;
    let ctx0 = Context {
        own: ctx.own.clone(),
        ..Context::default()
    };
    let (mut matched, mut changed, mut kept) = (0u64, 0u64, 0u64);
    let mut ids = Vec::new();
    for t in txs {
        let v = after.view(t);
        if !after.matches_rule(cand, &v) {
            continue;
        }
        matched += 1;
        if ctx.own.contains_key(&t.id) {
            kept += 1;
            continue;
        }
        let b = before.categorise(&before.view(t), &ctx0);
        let a = after.categorise(&v, &ctx0);
        let base = if b.source != "none" {
            b.category
        } else if t.category.is_empty() {
            UNCATEGORISED.into()
        } else {
            t.category.clone()
        };
        if a.category != base {
            changed += 1;
            if ids.len() < 1000 {
                ids.push(t.id.clone());
            }
        }
    }
    Ok(
        json!({"matched": matched, "changed": changed, "kept": kept, "changed_ids": ids, "plan": plan_similar(&cand.tree)}),
    )
}

/// A conservative pre-filter a database can run: every movement the rule matches passes it.
/// `exact` is true when passing the pre-filter IS matching (a flat AND of simple leaves), so no
/// residual evaluation is needed.
pub fn plan_similar(n: &Node) -> Value {
    #[derive(Default)]
    struct P {
        merchants: Vec<String>,
        accounts: Vec<String>,
        contains: Vec<String>,
        direction: Option<&'static str>,
        min: Option<i64>,
        max: Option<i64>,
        days: Option<(i64, i64)>,
        kinds: Vec<String>,
        exact: bool,
    }
    fn walk(n: &Node, p: &mut P) {
        match n {
            Node::All(ch) => ch.iter().for_each(|c| walk(c, p)),
            Node::Merchant(m) => p.merchants.push(m.clone()),
            Node::Contains(s) => p.contains.push(fold(s)),
            Node::Account(a) => p.accounts.push(a.clone()),
            Node::Direction(i) => p.direction = Some(if *i { "in" } else { "out" }),
            Node::Amount { min, max } => {
                p.min = p.min.max(*min);
                p.max = match (p.max, *max) {
                    (Some(a), Some(b)) => Some(a.min(b)),
                    (a, b) => a.or(b),
                };
            }
            Node::DayOfMonth(a, b) => p.days = Some((*a, *b)),
            Node::Kind(k) => p.kinds.push(k.clone()),
            Node::Any(_) | Node::Not(_) | Node::Regex(..) => p.exact = false,
        }
    }
    let mut p = P {
        exact: true,
        ..P::default()
    };
    walk(n, &mut p);
    // A merchant leaf is matched by key OR by folded name: the database pre-filters on the key only.
    if !p.merchants.is_empty() {
        p.exact = false;
    }
    json!({"merchant_keys": p.merchants.iter().map(|m| mkey(m)).collect::<Vec<_>>(), "accounts": p.accounts, "text_contains": p.contains,
           "direction": p.direction, "min_cents": p.min, "max_cents": p.max,
           "day_of_month": p.days.map(|d| vec![d.0, d.1]), "kinds": p.kinds, "exact": p.exact})
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::date::Date;

    fn tx(id: &str, desc: &str, cents: i64) -> Tx {
        Tx {
            id: id.into(),
            date: Date::parse("2026-12-05").unwrap(),
            cents,
            account: "cur".into(),
            desc: desc.into(),
            merchant: String::new(),
            category: String::new(),
            currency: "EUR".into(),
            pending: false,
            manual_spend: false,
            kind: String::new(),
            tipo: String::new(),
        }
    }

    fn rule(id: i64, origin: &str, cat: &str, cond: Value) -> RuleIn {
        RuleIn {
            id,
            person: "p".into(),
            category: cat.into(),
            conditions: cond,
            priority: 100,
            origin: origin.into(),
            mode: "apply".into(),
            enabled: true,
            tags: vec![],
            attribution: None,
        }
    }

    #[test]
    fn person_beats_learned_and_not_works() {
        let e = Engine::new(
            vec![
                rule(1, "learned", "Groceries", json!({"text": {"contains": "EXAMPLEMART"}})),
                rule(2, "person", "Home", json!({"all": [{"text": {"contains": "EXAMPLEMART"}}, {"not": {"amount": {"max": 10}}}]})),
            ],
            Select::First,
            &[],
        )
        .unwrap();
        let ctx = Context::default();
        let big = tx("a", "CARTE EXAMPLEMART 99", -5000);
        assert_eq!(e.categorise(&e.view(&big), &ctx).category, "Home");
        let small = tx("b", "CARTE EXAMPLEMART 99", -500);
        assert_eq!(e.categorise(&e.view(&small), &ctx).category, "Groceries");
        let own = Context {
            own: [("a".to_string(), "Gifts".to_string())].into(),
            ..Context::default()
        };
        assert_eq!(e.categorise(&e.view(&big), &own).source, "own");
    }

    #[test]
    fn scored_prefers_the_more_specific_rule_in_the_same_origin() {
        let rs = vec![
            rule(
                1,
                "person",
                "Shopping",
                json!({"text": {"contains": "EXAMPLE"}}),
            ),
            rule(
                2,
                "person",
                "Groceries",
                json!({"all": [{"text": {"contains": "EXAMPLEMART"}}, {"direction": "out"}]}),
            ),
        ];
        let t = tx("a", "CARTE EXAMPLEMART", -100);
        let first = Engine::new(rs.clone(), Select::First, &[]).unwrap();
        assert_eq!(
            first
                .categorise(&first.view(&t), &Context::default())
                .category,
            "Shopping"
        );
        let sc = Engine::new(rs, Select::Scored, &[]).unwrap();
        assert_eq!(
            sc.categorise(&sc.view(&t), &Context::default()).category,
            "Groceries"
        );
    }

    #[test]
    fn unsafe_regex_and_deep_trees_are_refused() {
        for bad in ["(a+)+$", "^(a|b)*", "abc", "^(?=x)"] {
            assert!(
                parse_tree(&json!({"text": {"regex": bad}})).is_err(),
                "{bad}"
            );
        }
        let mut deep = json!({"direction": "in"});
        for _ in 0..5 {
            deep = json!({"all": [deep]});
        }
        assert!(parse_tree(&deep).is_err());
        assert!(parse_tree(&json!({"all": []})).is_err());
    }

    #[test]
    fn conflicts_dry_run_and_explain() {
        let rs = vec![
            rule(
                1,
                "person",
                "Home",
                json!({"text": {"contains": "HARDWARE"}}),
            ),
            rule(
                2,
                "learned",
                "Car",
                json!({"text": {"contains": "HARDWARE"}}),
            ),
            rule(3, "learned", "Never", json!({"text": {"contains": "NOPE"}})),
        ];
        let txs = vec![tx("a", "HARDWARE STORE", -4000), tx("b", "OTHER", -100)];
        let e = Engine::new(rs.clone(), Select::First, &[]).unwrap();
        let c = e.conflicts(&txs, &Context::default());
        assert_eq!(c["conflicts"][0]["winner"], 1);
        assert_eq!(c["never_wins"][0], 2);
        assert_eq!(c["matches_nothing"][0], 3);
        let mut cand = rule(
            9,
            "person",
            "Tools",
            json!({"text": {"contains": "HARDWARE"}}),
        );
        cand.priority = 10;
        let d = dry_run(cand, rs, &txs, &Context::default(), Select::First, &[]).unwrap();
        assert_eq!(d["matched"], 1);
        assert_eq!(d["changed"], 1);
        let x = e.explain(&e.view(&txs[0]), &Context::default());
        assert_eq!(x["considered"][1]["shadowed_by"], 1);
    }

    #[test]
    fn ask_rules_only_propose() {
        let mut r = rule(1, "learned", "Fun", json!({"text": {"contains": "CINEMA"}}));
        r.mode = "ask".into();
        let e = Engine::new(vec![r], Select::First, &[]).unwrap();
        let res = e.categorise(&e.view(&tx("a", "CINEMA", -900)), &Context::default());
        assert_eq!((res.source.as_str(), res.proposal), ("none", Some(1)));
    }
}
