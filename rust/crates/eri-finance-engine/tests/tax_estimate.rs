// SPDX-License-Identifier: MPL-2.0
//! `tax_estimate` (docs/dev/eri-finance-cashflow.md 27.5, 27.6, 27.9). The golden cases are JSON files in `tests/data/tax_estimate/`:
//! `params` (a pack is named `@<path from the repository or the crate>` and replaced by the document) and `expect` (JSON pointers into
//! the result). Every taxpayer is invented. The numbers were worked out by hand and re-derived with an independent script: the
//! arithmetic of each case is in its name, or in the pack it uses.

use std::path::{Path, PathBuf};

use eri_finance_engine::tax::{EstimateParams, estimate};
use eri_finance_engine::{ExecCtx, api};
use serde_json::{Value, json};

fn crate_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn resolve(v: &mut Value) {
    if let Some(packs) = v["packs"].as_array_mut() {
        for p in packs.iter_mut() {
            if let Some(path) = p.as_str().and_then(|s| s.strip_prefix('@')) {
                let full = if path.starts_with("tax-packs/") {
                    crate_dir().join("../../../").join(path)
                } else {
                    crate_dir().join(path)
                };
                *p = serde_json::from_str(
                    &std::fs::read_to_string(&full)
                        .unwrap_or_else(|e| panic!("{}: {e}", full.display())),
                )
                .unwrap();
            }
        }
    }
}

fn params(case: &Value) -> Value {
    let mut p = case["params"].clone();
    resolve(&mut p);
    p
}

fn run(p: &Value) -> Result<Value, eri_finance_engine::EngineError> {
    let ep: EstimateParams = serde_json::from_value(p.clone()).expect("params parse");
    estimate(&ep).map(|r| serde_json::to_value(r).unwrap())
}

fn cases() -> Vec<(String, Value)> {
    let dir = crate_dir().join("tests/data/tax_estimate");
    let mut out: Vec<(String, Value)> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().path())
        .filter(|p| p.extension().is_some_and(|x| x == "json"))
        .map(|p| {
            let name = p.file_name().unwrap().to_string_lossy().into_owned();
            (
                name,
                serde_json::from_str(&std::fs::read_to_string(&p).unwrap()).unwrap(),
            )
        })
        .collect();
    out.sort_by(|a, b| a.0.cmp(&b.0));
    out
}

#[test]
fn the_golden_cases_hold() {
    let all = cases();
    assert!(all.len() >= 8, "the golden cases are there");
    for (file, case) in &all {
        let res = run(&params(case)).unwrap_or_else(|e| panic!("{file}: {e}"));
        for (ptr, want) in case["expect"].as_object().unwrap() {
            assert_eq!(
                res.pointer(ptr),
                Some(want),
                "{file}: {} at {ptr}\nfull result: {res:#}",
                case["name"]
            );
        }
    }
}

#[test]
fn every_golden_case_is_marked_an_estimate_and_never_files_anything() {
    for (file, case) in cases() {
        let res = run(&params(&case)).unwrap();
        assert_eq!(res["estimate"], json!(true), "{file}");
        assert_eq!(
            res["disclaimer"],
            json!("estimate, not tax advice"),
            "{file}"
        );
        assert_eq!(res["proposals_only"], json!(true), "{file}");
        assert_eq!(
            res["advance_vs_due"]["informational"],
            json!(true),
            "{file}"
        );
    }
}

#[test]
fn the_same_request_gives_the_same_bytes() {
    for (file, case) in cases() {
        let p = params(&case);
        let a = serde_json::to_string(&run(&p).unwrap()).unwrap();
        let b = serde_json::to_string(&run(&p).unwrap()).unwrap();
        assert_eq!(a, b, "{file}");
    }
}

#[test]
fn a_proposed_item_changes_nothing_a_confirmed_one_does() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("it-employee"))
        .unwrap();
    let base = params(&case);
    let liab = |p: &Value| {
        run(p).unwrap()["liability_cents"]["expected"]
            .as_i64()
            .unwrap()
    };
    let before = liab(&base);
    let mut proposed = base.clone();
    proposed["declared"]
        .as_array_mut()
        .unwrap()
        .push(json!({"kind": "donation_volunteer_org", "base_cents": 100000}));
    assert_eq!(liab(&proposed), before, "no `state` means a proposal");
    let mut confirmed = base.clone();
    confirmed["declared"].as_array_mut().unwrap().push(
        json!({"kind": "donation_volunteer_org", "base_cents": 100000, "state": "confirmed"}),
    );
    // 35% of 1000.00 off the tax
    assert_eq!(liab(&confirmed), before - 35_000);
}

#[test]
fn a_reduction_never_takes_the_tax_below_zero_and_says_what_was_lost() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("xa-toy"))
        .unwrap();
    let mut p = params(&case);
    p["declared"]
        .as_array_mut()
        .unwrap()
        .push(json!({"kind": "pension_contributions", "base_cents": 0, "state": "confirmed"}));
    // a tiny income and a big donation: the tax is 0 and the reduction is lost, not refunded
    p["incomes"] = json!([{"kind": "employment", "gross_cents": 1_000_000}]);
    p["declared"] = json!([{"kind": "donations", "base_cents": 500_000, "state": "confirmed", "date": "2026-05-01"}]);
    let r = run(&p).unwrap();
    assert_eq!(r["liability_cents"]["expected"], json!(0));
    let lost: i64 = r["credits"]
        .as_array()
        .unwrap()
        .iter()
        .map(|c| c["lost_cents"].as_i64().unwrap())
        .sum();
    // tax 10% of 10000.00 = 1000.00; the low-income taper (income under its start) takes 900.00 first; the donation gives 60% of
    // 5000.00 = 3000.00 but only the 100.00 left of the tax can be used: 2900.00 is lost
    assert_eq!(lost, 290_000);
}

#[test]
fn a_missing_pack_is_never_guessed() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("xb-custom"))
        .unwrap();
    let mut p = params(&case);
    // no custom owner: the country has no shipped pack and nobody's set to fall back to
    p.as_object_mut().unwrap().remove("custom_owner");
    let e = run(&p).unwrap_err();
    assert_eq!(e.code, "no_pack");
    // an owner with no set of theirs is the same answer
    p["custom_owner"] = json!("nobody");
    assert_eq!(run(&p).unwrap_err().code, "no_pack");
    // `use_custom` without an owner is a mistake of the caller
    let mut q = params(&case);
    q.as_object_mut().unwrap().remove("custom_owner");
    q["use_custom"] = json!(true);
    assert_eq!(run(&q).unwrap_err().code, "invalid_input");
}

#[test]
fn a_custom_set_can_replace_a_shipped_pack_for_one_person() {
    // the override layer: the same country and year, the person's flat-tax set instead of the shipped rules
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("xb-custom"))
        .unwrap();
    let mut p = params(&case);
    let mut shipped_like_xb: Value =
        serde_json::from_str(include_str!("data/tax/xa-2026-v1.json")).unwrap();
    shipped_like_xb["country"] = json!("XB");
    p["packs"] = json!([
        shipped_like_xb,
        serde_json::from_str::<Value>(include_str!("data/tax/xb-custom-flat.json")).unwrap()
    ]);
    p["incomes"] = json!([{"kind": "employment", "gross_cents": 4_000_000}]);
    let theirs = |use_custom: bool| {
        let mut q = p.clone();
        q["use_custom"] = json!(use_custom);
        run(&q).unwrap()
    };
    assert_eq!(theirs(false)["pack"]["used"], json!("pack"));
    let own = theirs(true);
    assert_eq!(own["pack"]["used"], json!("custom"));
    assert_eq!(own["liability_cents"]["expected"], json!(600_000));
}

#[test]
fn the_pack_and_the_versions_are_the_ones_asked_for() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("xa-toy"))
        .unwrap();
    let mut p = params(&case);
    let v1 = p["packs"][0].clone();
    let mut v2 = v1.clone();
    v2["version"] = json!(2);
    p["packs"] = json!([v1, v2]);
    assert_eq!(
        run(&p).unwrap()["pack"]["version"],
        json!(2),
        "the latest wins"
    );
    p["pin"] = json!(1);
    assert_eq!(
        run(&p).unwrap()["pack"]["version"],
        json!(1),
        "a past estimate keeps its version"
    );
    p["pin"] = json!(7);
    assert_eq!(run(&p).unwrap_err().code, "pack_version_not_found");
}

#[test]
fn bad_input_is_refused_with_the_path() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("it-ordinary"))
        .unwrap();
    let base = params(&case);
    let bad = |edit: &dyn Fn(&mut Value), path: &str| {
        let mut p = base.clone();
        edit(&mut p);
        let e = run(&p).unwrap_err();
        assert_eq!(e.code, "invalid_input", "{e}");
        assert!(e.path.as_deref().unwrap_or("").starts_with(path), "{e}");
    };
    bad(
        &|p| p["incomes"][0]["gross_cents"] = json!(-1),
        "incomes[0].gross_cents",
    );
    bad(
        &|p| p["incomes"][0]["kind"] = json!("Employment"),
        "incomes[0].kind",
    );
    bad(
        &|p| p["incomes"][0]["gross_low_cents"] = json!(2_000_000),
        "incomes[0]",
    );
    bad(
        &|p| p["incomes"][0]["regime"] = json!("no_such_regime"),
        "incomes[0].regime",
    );
    bad(&|p| p["today"] = json!("tomorrow"), "today");
    bad(
        &|p| p["payments"] = json!([{"date": "2026-01-01", "kind": "gift", "cents": 1}]),
        "payments[0].kind",
    );
    bad(
        &|p| p["declared"] = json!([{"kind": "x", "base_cents": 1, "date": "2026-13-01"}]),
        "declared[0].date",
    );
    bad(
        &|p| p["household"]["members"] = json!(0),
        "household.members",
    );
    // a broken pack among the documents refuses the whole request and names which one
    let mut p = base.clone();
    p["packs"][0]["rules"][0]["rule"]["primitive"] = json!("wealth_levy");
    let e = run(&p).unwrap_err();
    assert_eq!(e.code, "unknown_primitive");
    assert!(e.path.unwrap().starts_with("packs[0]"));
}

#[test]
fn the_op_is_in_the_envelope() {
    let (_, case) = cases()
        .into_iter()
        .find(|(f, _)| f.starts_with("it-ordinary"))
        .unwrap();
    let req =
        json!({"schema": api::SCHEMA, "op": "tax_estimate", "id": "t", "params": params(&case)});
    let (out, ok) = api::handle(req.to_string().as_bytes(), &ExecCtx::unlimited());
    assert!(ok, "{}", String::from_utf8_lossy(&out));
    let v: Value = serde_json::from_slice(&out).unwrap();
    assert_eq!(v["op"], json!("tax_estimate"));
    assert_eq!(v["result"]["liability_cents"]["expected"], json!(218_500));
    assert!(api::OPS.contains(&"tax_estimate"));
    let _ = Path::new("");
}
