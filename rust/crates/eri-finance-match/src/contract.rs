// SPDX-License-Identifier: MPL-2.0
//! The JSON contract `eri.finance.match/v1` (docs/dev/eri-finance-match.md): one envelope
//! `{"v":1,"op":"...", ...fields}` in, `{"v":1,"op":"...","result":{...}}` or
//! `{"v":1,"error":{"code","message"}}` out. Money is integer cents, dates are ISO days.

use crate::rules::{Context, Engine, RuleIn, Select};
use crate::{attrib, expected, pairs, period, reserve, rules, subs, transfers};
use serde::Deserialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, HashMap, HashSet};

pub const VERSION: u64 = 1;
pub const OPS: [&str; 15] = [
    "describe",
    "reconcile",
    "subscriptions",
    "classify",
    "explain",
    "rule_test",
    "validate_rule",
    "normalise",
    "attribute",
    "family_view",
    "pay_period",
    "account_roles",
    "own_pairs",
    "expected_match",
    "cf_reserve_plan",
];

#[derive(Clone, Copy, Debug)]
pub struct Limits {
    pub max_txs: usize,
    pub max_rules: usize,
    pub max_people: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Limits {
            max_txs: 500_000,
            max_rules: 5_000,
            max_people: 50,
        }
    }
}

#[derive(Debug)]
pub struct Failure {
    pub code: &'static str,
    pub message: String,
}

fn fail<T>(code: &'static str, message: impl Into<String>) -> Result<T, Failure> {
    Err(Failure {
        code,
        message: message.into(),
    })
}

fn parse<T: for<'de> Deserialize<'de>>(v: &Value) -> Result<T, Failure> {
    // serde's message names a field and a type, never the value.
    serde_json::from_value(v.clone()).map_err(|e| Failure {
        code: "bad_request",
        message: crate::clip(&e.to_string()),
    })
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct ClassifyReq {
    rules: Vec<RuleIn>,
    txs: Vec<crate::model::Tx>,
    own: HashMap<String, String>,
    linked: HashSet<String>,
    profiles: HashMap<String, String>,
    suggestions: HashMap<String, String>,
    select: Select,
    processor_shapes: Vec<String>,
    report_conflicts: bool,
}

#[derive(Deserialize, Default)]
#[serde(default)]
struct ExplainReq {
    rules: Vec<RuleIn>,
    tx: Option<crate::model::Tx>,
    own: HashMap<String, String>,
    linked: HashSet<String>,
    profiles: HashMap<String, String>,
    suggestions: HashMap<String, String>,
    select: Select,
    processor_shapes: Vec<String>,
}

#[derive(Deserialize)]
struct RuleTestReq {
    rule: RuleIn,
    #[serde(default)]
    rules: Vec<RuleIn>,
    #[serde(default)]
    txs: Vec<crate::model::Tx>,
    #[serde(default)]
    own: HashMap<String, String>,
    #[serde(default)]
    select: Select,
    #[serde(default)]
    processor_shapes: Vec<String>,
}

#[derive(Deserialize)]
struct FamilyReq {
    people: Vec<attrib::Person>,
    person: String,
    include: bool,
    actor: String,
    at: String,
}

fn ctx(
    own: HashMap<String, String>,
    linked: HashSet<String>,
    profiles: HashMap<String, String>,
    suggestions: HashMap<String, String>,
) -> Context {
    Context {
        own,
        linked,
        profiles,
        suggestions,
    }
}

fn check(n: usize, max: usize, what: &str) -> Result<(), Failure> {
    if n > max {
        return fail(
            "limit_exceeded",
            format!("too many {what}: {n} (limit {max})"),
        );
    }
    Ok(())
}

fn run(op: &str, body: &Value, lim: &Limits) -> Result<Value, Failure> {
    let bad = |e: String| Failure {
        code: "bad_request",
        message: crate::clip(&e),
    };
    match op {
        "describe" => Ok(
            json!({"contract": "eri.finance.match/v1", "ops": OPS, "limits": {"max_txs": lim.max_txs, "max_rules": lim.max_rules, "max_people": lim.max_people}}),
        ),
        "reconcile" => {
            let r: transfers::Request = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            let out = transfers::reconcile(&r).map_err(bad)?;
            serde_json::to_value(out).map_err(|e| bad(e.to_string()))
        }
        "subscriptions" => {
            let r: subs::Request = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            let out = subs::detect(&r).map_err(bad)?;
            serde_json::to_value(out).map_err(|e| bad(e.to_string()))
        }
        "classify" => {
            let r: ClassifyReq = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            check(r.rules.len(), lim.max_rules, "rules")?;
            let e = Engine::new(r.rules, r.select, &r.processor_shapes).map_err(bad)?;
            let c = ctx(r.own, r.linked, r.profiles, r.suggestions);
            let results: Vec<Value> = r
                .txs
                .iter()
                .map(|t| {
                    let v = e.view(t);
                    let res = e.categorise(&v, &c);
                    let m = e.norm.normalise(&t.desc);
                    json!({"id": t.id, "category": res.category, "source": res.source, "rule_id": res.rule_id, "tags": res.tags,
                           "attribution": res.attribution, "proposal": res.proposal, "merchant_key": m.key, "merchant": m.display})
                })
                .collect();
            let mut out = json!({"results": results});
            if r.report_conflicts {
                out["report"] = e.conflicts(&r.txs, &c);
            }
            Ok(out)
        }
        "explain" => {
            let r: ExplainReq = parse(body)?;
            check(r.rules.len(), lim.max_rules, "rules")?;
            let t = r.tx.ok_or_else(|| bad("tx is required".into()))?;
            let e = Engine::new(r.rules, r.select, &r.processor_shapes).map_err(bad)?;
            Ok(e.explain(
                &e.view(&t),
                &ctx(r.own, r.linked, r.profiles, r.suggestions),
            ))
        }
        "rule_test" => {
            let r: RuleTestReq = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            check(r.rules.len(), lim.max_rules, "rules")?;
            let c = ctx(r.own, HashSet::new(), HashMap::new(), HashMap::new());
            rules::dry_run(r.rule, r.rules, &r.txs, &c, r.select, &r.processor_shapes).map_err(bad)
        }
        "validate_rule" => {
            let cond = body
                .get("conditions")
                .ok_or_else(|| bad("conditions is required".into()))?;
            match rules::parse_tree(cond) {
                Ok(n) => Ok(json!({"valid": true, "plan": rules::plan_similar(&n)})),
                Err(e) => Ok(json!({"valid": false, "error": e})),
            }
        }
        "normalise" => {
            let shapes: Vec<String> = body
                .get("processor_shapes")
                .map(parse)
                .transpose()?
                .unwrap_or_default();
            let n = crate::text::Normaliser::new(&shapes).map_err(bad)?;
            let d: Vec<String> = parse(
                body.get("descriptions")
                    .ok_or_else(|| bad("descriptions is required".into()))?,
            )?;
            check(d.len(), lim.max_txs, "descriptions")?;
            Ok(json!({"items": d.iter().map(|x| {
                let m = n.normalise(x);
                json!({"key": m.key, "display": m.display, "person_like": m.person_like})
            }).collect::<Vec<_>>()}))
        }
        "attribute" => {
            let r: attrib::Request = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            check(r.people.len(), lim.max_people, "people")?;
            attrib::attribute(&r).map_err(bad)
        }
        "pay_period" => {
            let r: period::PayRequest = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            period::pay_period(&r).map_err(bad)
        }
        "account_roles" => {
            let r: period::RolesRequest = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            Ok(period::account_roles(&r))
        }
        "own_pairs" => {
            let r: pairs::Request = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            pairs::own_pairs(&r).map_err(bad)
        }
        "expected_match" => {
            let r: expected::Request = parse(body)?;
            check(r.txs.len(), lim.max_txs, "transactions")?;
            expected::expected_match(&r, &crate::text::Normaliser::default()).map_err(bad)
        }
        "cf_reserve_plan" => {
            let r: reserve::Request = parse(body)?;
            reserve::reserve_plan(&r).map_err(bad)
        }
        "family_view" => {
            let mut r: FamilyReq = parse(body)?;
            let audit =
                attrib::family_view_change(&mut r.people, &r.person, r.include, &r.actor, &r.at)
                    .map_err(bad)?;
            let ppl: BTreeMap<String, bool> = r
                .people
                .iter()
                .map(|p| (p.id.clone(), p.family_view))
                .collect();
            Ok(json!({"family_view": ppl, "audit": audit}))
        }
        _ => fail(
            "unknown_op",
            format!("unknown op; known: {}", OPS.join(", ")),
        ),
    }
}

/// Handle one request body, always returning a JSON document.
pub fn handle(body: &[u8], lim: &Limits) -> (bool, Vec<u8>) {
    let out = (|| -> Result<(String, Value), Failure> {
        let v: Value = serde_json::from_slice(body).map_err(|e| Failure {
            code: "bad_json",
            message: crate::clip(&e.to_string()),
        })?;
        match v.get("v").and_then(Value::as_u64) {
            Some(VERSION) => {}
            _ => return fail("unsupported_version", format!("v must be {VERSION}")),
        }
        let op = v
            .get("op")
            .and_then(Value::as_str)
            .ok_or(Failure {
                code: "bad_request",
                message: "op is required".into(),
            })?
            .to_string();
        let r = run(&op, &v, lim)?;
        Ok((op, r))
    })();
    match out {
        Ok((op, r)) => (
            true,
            serde_json::to_vec(&json!({"v": VERSION, "op": op, "result": r})).unwrap_or_default(),
        ),
        Err(f) => (
            false,
            serde_json::to_vec(
                &json!({"v": VERSION, "error": {"code": f.code, "message": f.message}}),
            )
            .unwrap_or_default(),
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn call(v: Value) -> Value {
        serde_json::from_slice(&handle(v.to_string().as_bytes(), &Limits::default()).1).unwrap()
    }

    #[test]
    fn envelope_and_errors() {
        assert_eq!(
            call(json!({"v": 1, "op": "describe"}))["result"]["contract"],
            "eri.finance.match/v1"
        );
        assert_eq!(
            call(json!({"v": 2, "op": "describe"}))["error"]["code"],
            "unsupported_version"
        );
        assert_eq!(
            call(json!({"v": 1, "op": "nope"}))["error"]["code"],
            "unknown_op"
        );
        let r = call(json!({"v": 1, "op": "reconcile", "txs": [{"id": 1}]}));
        assert_eq!(r["error"]["code"], "bad_request");
        let small = Limits {
            max_txs: 1,
            ..Limits::default()
        };
        let body = json!({"v":1,"op":"normalise","descriptions":["a","b"]}).to_string();
        let r: Value = serde_json::from_slice(&handle(body.as_bytes(), &small).1).unwrap();
        assert_eq!(r["error"]["code"], "limit_exceeded");
    }

    #[test]
    fn classify_round_trip() {
        let r = call(json!({"v": 1, "op": "classify", "report_conflicts": true,
            "rules": [{"id": 1, "category": "Groceries", "conditions": {"text": {"contains": "EXAMPLEMART"}}, "tags": ["food"]}],
            "txs": [{"id": "a", "date": "2026-12-01", "cents": -1234, "account": "cur", "desc": "FACTURE CARTE DU 011226 EXAMPLEMART PARIS CARTE 4000XXXX"}]}));
        assert_eq!(r["result"]["results"][0]["category"], "Groceries");
        assert_eq!(r["result"]["results"][0]["merchant"], "EXAMPLEMART");
    }
}
