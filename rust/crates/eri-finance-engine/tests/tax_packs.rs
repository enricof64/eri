// SPDX-License-Identifier: MPL-2.0
//! The parameter-pack loader (docs/dev/eri-finance-cashflow.md 27.2, 27.8, 27.9). Every pack here is invented: country codes `XA` and
//! `XB`, example.org sources, toy numbers. No real law and nobody's data.

use eri_finance_engine::tax::pack::{PRIMITIVES, Primitive};
use eri_finance_engine::tax::{Confidence, Origin, PackSet, Selector, load_pack};
use serde_json::{Value, json};

const V1: &str = include_str!("data/tax/xa-2026-v1.json");
const V2: &str = include_str!("data/tax/xa-2026-v2.json");
const CUSTOM: &str = include_str!("data/tax/xb-custom-flat.json");
const SCHEMA: &str = include_str!("../schemas/tax-pack-1.schema.json");

fn v1() -> Value {
    serde_json::from_str(V1).unwrap()
}

fn load(v: &Value) -> Result<eri_finance_engine::tax::Pack, eri_finance_engine::EngineError> {
    load_pack(&v.to_string())
}

fn refused(v: &Value, code: &str, path_prefix: &str) {
    let e = load(v).expect_err("must be refused");
    assert_eq!(e.code, code, "{e}");
    assert!(
        e.path.as_deref().unwrap_or("").starts_with(path_prefix),
        "path {:?} does not start with {path_prefix}: {e}",
        e.path
    );
}

#[test]
fn the_toy_pack_loads_and_uses_every_primitive() {
    let p = load_pack(V1).unwrap();
    assert_eq!((p.country.as_str(), p.tax_year, p.version), ("XA", 2026, 1));
    assert_eq!(p.origin, Origin::Pack);
    assert_eq!(p.label(), None);
    let used: std::collections::BTreeSet<&str> = p.rules.iter().map(|r| r.rule.name()).collect();
    let all: std::collections::BTreeSet<&str> = PRIMITIVES.into_iter().collect();
    assert_eq!(used, all, "the toy pack must exercise the whole vocabulary");
    // the unknown-confidence surcharge and the pending-law calendar are flagged for review, nothing else
    let review: Vec<&str> = p.needs_review().iter().map(|r| r.id.as_str()).collect();
    assert_eq!(review, ["regional_surcharge", "tax_calendar"]);
}

#[test]
fn loading_is_deterministic_and_round_trips() {
    let a = load_pack(V1).unwrap();
    let b = load_pack(V1).unwrap();
    assert_eq!(a, b);
    assert_eq!(a.to_json(), b.to_json());
    let again = load_pack(&a.to_json()).unwrap();
    assert_eq!(again, a);
    assert_eq!(again.to_json(), a.to_json());
}

#[test]
fn an_unknown_primitive_blocks_the_whole_pack() {
    let mut v = v1();
    v["rules"][1]["rule"] = json!({"primitive": "wealth_levy", "base": "assets", "rate_bp": 100});
    refused(&v, "unknown_primitive", "rules[1].rule.primitive");
    // a pack with one such rule among valid ones is not loaded partially
    assert!(load(&v).is_err());
}

#[test]
fn unknown_fields_are_refused_not_ignored() {
    let mut v = v1();
    v["surprise"] = json!(1);
    refused(&v, "invalid_input", "");
    let mut v = v1();
    v["rules"][0]["rule"]["extra"] = json!(true);
    refused(&v, "invalid_input", "");
}

#[test]
fn the_schema_and_identity_are_required() {
    for field in [
        "country", "tax_year", "version", "as_of", "sources", "origin", "currency", "mode",
    ] {
        let mut v = v1();
        v.as_object_mut().unwrap().remove(field);
        assert!(load(&v).is_err(), "{field} is mandatory");
    }
    let mut v = v1();
    v["schema"] = json!("eri.fiscale.pack/2");
    refused(&v, "unsupported_schema", "schema");
    let mut v = v1();
    v["country"] = json!("xa");
    refused(&v, "invalid_input", "country");
    let mut v = v1();
    v["version"] = json!(0);
    refused(&v, "invalid_input", "version");
    let mut v = v1();
    v["as_of"] = json!("2026-02-30");
    refused(&v, "invalid_input", "as_of");
    let mut v = v1();
    v["sources"] = json!([]);
    refused(&v, "invalid_input", "sources");
}

#[test]
fn sources_must_be_https_unique_and_referenced_by_name() {
    let mut v = v1();
    v["sources"][0]["url"] = json!("http://example.org/x");
    refused(&v, "invalid_input", "sources[0].url");
    let mut v = v1();
    v["sources"][1]["id"] = json!("law");
    refused(&v, "invalid_input", "sources[1].id");
    let mut v = v1();
    v["rules"][0]["source"] = json!("nowhere");
    refused(&v, "invalid_input", "rules[0].source");
}

#[test]
fn a_shipped_value_says_how_sure_it_is() {
    let mut v = v1();
    v["rules"][0].as_object_mut().unwrap().remove("confidence");
    refused(&v, "invalid_input", "rules[0].confidence");
    let mut v = v1();
    v["rules"][0]["confidence"] = json!("certain");
    refused(&v, "invalid_input", "");
}

#[test]
fn brackets_ascend_and_rates_stay_in_range() {
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][1]["up_to_cents"] = json!(2000000);
    refused(&v, "invalid_input", "rules[0].rule.brackets[1].up_to_cents");
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][0]["up_to_cents"] = json!(7000000);
    refused(&v, "invalid_input", "rules[0].rule.brackets[1].up_to_cents");
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][2]["up_to_cents"] = json!(9000000);
    refused(&v, "invalid_input", "rules[0].rule.brackets[2].up_to_cents");
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][2]["rate_bp"] = json!(10001);
    refused(&v, "invalid_input", "rules[0].rule.brackets[2].rate_bp");
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][0]["rate_bp"] = json!(-1);
    refused(&v, "invalid_input", "");
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][0]["up_to_cents"] = json!(-5);
    refused(&v, "invalid_input", "rules[0].rule.brackets[0].up_to_cents");
    // money has no fractions: a float is not an amount
    let mut v = v1();
    v["rules"][0]["rule"]["brackets"][0]["up_to_cents"] = json!(20000.5);
    refused(&v, "invalid_input", "");
}

#[test]
fn a_value_that_changes_on_a_date_is_checked_period_by_period() {
    let mut v = v1();
    // overlapping periods
    v["rules"][4]["rule"]["ceiling_cents"][1]["from"] = json!("2026-06-30");
    refused(&v, "invalid_input", "rules[4].rule.ceiling_cents[1].from");
    let mut v = v1();
    // an open period that is not the last
    v["rules"][4]["rule"]["ceiling_cents"][0]
        .as_object_mut()
        .unwrap()
        .remove("to");
    refused(&v, "invalid_input", "rules[4].rule.ceiling_cents[0].to");
    let mut v = v1();
    v["rules"][4]["rule"]["ceiling_cents"][0]["to"] = json!("2025-12-31");
    refused(&v, "invalid_input", "rules[4].rule.ceiling_cents[0].to");
    let mut v = v1();
    v["rules"][4]["rule"]["ceiling_cents"] = json!([]);
    refused(&v, "invalid_input", "rules[4].rule.ceiling_cents");
}

#[test]
fn groups_overflow_and_regimes_must_point_at_something() {
    // a relief in a group nobody caps
    let mut v = v1();
    v["rules"][5]["rule"]["group"] = json!("ghost");
    refused(&v, "invalid_input", "rules[5].rule.group");
    // a ceiling no relief belongs to
    let mut v = v1();
    let extra = json!({"id": "lonely", "confidence": "verified", "source": "law",
        "rule": {"primitive": "group_ceiling", "group": "ghost", "ceiling_cents": 100}});
    v["rules"].as_array_mut().unwrap().push(extra);
    refused(&v, "invalid_input", "rules[17].rule.group");
    // overflow into itself, into a non-relief, and in a circle
    let mut v = v1();
    v["rules"][2]["rule"]["overflow_to"] = json!("donation");
    refused(&v, "invalid_input", "rules[2].rule.overflow_to");
    let mut v = v1();
    v["rules"][2]["rule"]["overflow_to"] = json!("income_brackets");
    refused(&v, "invalid_input", "rules[2].rule.overflow_to");
    let mut v = v1();
    v["rules"][3]["rule"]["overflow_to"] = json!("donation");
    refused(&v, "invalid_input", "rules[");
    // a regime selection naming a regime the pack never defines
    let mut v = v1();
    v["rules"][15]["rule"]["above"] = json!("missing");
    refused(&v, "invalid_input", "rules[15].rule.above");
    let mut v = v1();
    v["rules"][15]["rule"]["above"] = json!("simplified");
    refused(&v, "invalid_input", "rules[15].rule.above");
    let mut v = v1();
    v["rules"][15]["rule"]["option_deadline"] = json!("02-30");
    refused(&v, "invalid_input", "rules[15].rule.option_deadline");
}

#[test]
fn duplicate_ids_and_table_codes_are_refused() {
    let mut v = v1();
    v["rules"][1]["id"] = json!("income_brackets");
    refused(&v, "invalid_input", "rules[1].id");
    let mut v = v1();
    v["rules"][9]["rule"]["entries"][1]["code"] = json!("R1");
    refused(&v, "invalid_input", "rules[9].rule.entries[1].code");
    let mut v = v1();
    v["rules"][16]["rule"]["events"][3] = v["rules"][16]["rule"]["events"][3].clone();
    let dup = v["rules"][16]["rule"]["events"][3].clone();
    v["rules"][16]["rule"]["events"]
        .as_array_mut()
        .unwrap()
        .push(dup);
    refused(&v, "invalid_input", "rules[16].rule.events[4]");
}

#[test]
fn a_taper_and_a_household_table_make_sense() {
    let mut v = v1();
    v["rules"][8]["rule"]["zero_from_cents"] = json!(1500000);
    refused(&v, "invalid_input", "rules[8].rule.zero_from_cents");
    let mut v = v1();
    v["rules"][8]["rule"]["applies_to"] = json!("nothing");
    refused(&v, "invalid_input", "rules[8].rule.applies_to");
    let mut v = v1();
    v["rules"][7]["rule"]["parts"][2]["parts_x100"] = json!(150);
    refused(&v, "invalid_input", "rules[7].rule.parts[2]");
    let mut v = v1();
    v["rules"][7]["rule"]["parts"][1]["members"] = json!(1);
    refused(&v, "invalid_input", "rules[7].rule.parts[1]");
}

#[test]
fn a_calendar_window_is_a_real_day_range() {
    let mut v = v1();
    v["rules"][16]["rule"]["events"][0]["from"] = json!("13-01");
    refused(&v, "invalid_input", "rules[16].rule.events[0].from");
    let mut v = v1();
    v["rules"][16]["rule"]["events"][0]["to"] = json!("04-01");
    refused(&v, "invalid_input", "rules[16].rule.events[0].to");
    let mut v = v1();
    v["rules"][16]["rule"]["events"][0]["year_offset"] = json!(3);
    refused(&v, "invalid_input", "rules[16].rule.events[0].year_offset");
}

#[test]
fn a_custom_set_carries_its_label_and_never_claims_to_be_verified() {
    let c = load_pack(CUSTOM).unwrap();
    assert_eq!(c.label(), Some("custom, unverified"));
    assert_eq!(c.flat_tax.as_ref().unwrap().rate_bp, 2000);
    // needs an owner
    let mut v: Value = serde_json::from_str(CUSTOM).unwrap();
    v.as_object_mut().unwrap().remove("owner");
    refused(&v, "invalid_input", "owner");
    // a shipped pack has none
    let mut v = v1();
    v["owner"] = json!("person-a");
    refused(&v, "invalid_input", "owner");
    // a custom rules set cannot say verified; it defaults to unverified
    let mut v = v1();
    v["origin"] = json!("custom");
    v["owner"] = json!("person-a");
    refused(&v, "invalid_input", "rules[0].confidence");
    for r in v["rules"].as_array_mut().unwrap() {
        r.as_object_mut().unwrap().remove("confidence");
        r.as_object_mut().unwrap().remove("pending_law");
    }
    let c = load(&v).unwrap();
    assert!(
        c.rules
            .iter()
            .all(|r| r.confidence() == Confidence::Unverified)
    );
    assert_eq!(c.label(), Some("custom, unverified"));
}

#[test]
fn the_flat_tax_mode_is_exclusive_with_rules() {
    let mut v: Value = serde_json::from_str(CUSTOM).unwrap();
    v["rules"] = v1()["rules"].clone();
    refused(&v, "invalid_input", "rules");
    let mut v: Value = serde_json::from_str(CUSTOM).unwrap();
    v.as_object_mut().unwrap().remove("flat_tax");
    refused(&v, "invalid_input", "flat_tax");
    let mut v = v1();
    v["flat_tax"] = json!({"rate_bp": 100});
    refused(&v, "invalid_input", "flat_tax");
    let mut v: Value = serde_json::from_str(CUSTOM).unwrap();
    v["flat_tax"]["rate_bp"] = json!(12000);
    refused(&v, "invalid_input", "flat_tax.rate_bp");
}

#[test]
fn a_custom_set_equals_the_same_set_shipped_as_a_pack() {
    let shipped = load_pack(V1).unwrap();
    let mut v = v1();
    v["origin"] = json!("custom");
    v["owner"] = json!("person-a");
    // the same parameters, as a person would own them: same confidence is not allowed for verified, so compare a pack that is all unverified
    for r in v["rules"].as_array_mut().unwrap() {
        r["confidence"] = json!("unverified");
    }
    let mut w = v1();
    for r in w["rules"].as_array_mut().unwrap() {
        r["confidence"] = json!("unverified");
    }
    let custom = load(&v).unwrap();
    let pack = load(&w).unwrap();
    assert!(custom.same_parameters(&pack));
    assert!(pack.same_parameters(&custom));
    assert_ne!(custom, pack);
    assert!(
        !custom.same_parameters(&shipped),
        "a different confidence is a different parameter"
    );
}

#[test]
fn versions_are_kept_apart_and_the_latest_wins_unless_pinned() {
    let set = PackSet::load_all([V2, V1, CUSTOM]).unwrap();
    assert_eq!(set.len(), 3);
    assert_eq!(set.versions("XA", 2026, None), [1, 2]);
    let sel = |pin, owner| Selector {
        country: "XA",
        tax_year: 2026,
        pin,
        custom_owner: owner,
    };
    assert_eq!(set.resolve(&sel(None, None)).unwrap().version, 2);
    assert_eq!(set.resolve(&sel(Some(1), None)).unwrap().version, 1);
    let e = set.resolve(&sel(Some(7), None)).unwrap_err();
    assert_eq!(e.code, "pack_version_not_found");
    // the old version is untouched by the new one
    let r1 = set.resolve(&sel(Some(1), None)).unwrap();
    let r2 = set.resolve(&sel(Some(2), None)).unwrap();
    assert_ne!(r1.to_json(), r2.to_json());
    assert_eq!(r1.to_json(), load_pack(V1).unwrap().to_json());
}

#[test]
fn a_missing_pack_is_never_guessed() {
    let set = PackSet::load_all([V1, CUSTOM]).unwrap();
    // other year, other country
    let e = set
        .resolve(&Selector {
            country: "XA",
            tax_year: 2027,
            pin: None,
            custom_owner: None,
        })
        .unwrap_err();
    assert_eq!(e.code, "no_pack");
    assert!(e.message.contains("custom mode"));
    let e = set
        .resolve(&Selector {
            country: "XC",
            tax_year: 2026,
            pin: None,
            custom_owner: None,
        })
        .unwrap_err();
    assert_eq!(e.code, "no_pack");
    // a custom set is a person's: another person gets nothing, and the pack question never returns it
    let own = Selector {
        country: "XB",
        tax_year: 2026,
        pin: None,
        custom_owner: Some("person-a"),
    };
    assert_eq!(
        set.resolve(&own).unwrap().label(),
        Some("custom, unverified")
    );
    let other = Selector {
        custom_owner: Some("person-b"),
        ..own
    };
    assert_eq!(set.resolve(&other).unwrap_err().code, "no_pack");
    let as_pack = Selector {
        custom_owner: None,
        ..own
    };
    assert_eq!(set.resolve(&as_pack).unwrap_err().code, "no_pack");
}

#[test]
fn the_same_version_twice_is_refused_and_a_bad_pack_loads_nothing() {
    let e = PackSet::load_all([V1, V2, V1]).unwrap_err();
    assert_eq!(e.code, "duplicate_pack");
    assert_eq!(e.path.as_deref(), Some("packs[2]"));
    let mut bad = v1();
    bad["version"] = json!(3);
    bad["rules"][0]["rule"]["primitive"] = json!("mystery");
    let bad = bad.to_string();
    let e = PackSet::load_all([V1, bad.as_str()]).unwrap_err();
    assert_eq!(e.code, "unknown_primitive");
    assert_eq!(e.path.as_deref(), Some("packs[1].rules[0].rule.primitive"));
    // the same version as a custom set of one person is not a duplicate of the shipped one
    let mut c: Value = serde_json::from_str(V1).unwrap();
    c["origin"] = json!("custom");
    c["owner"] = json!("person-a");
    for r in c["rules"].as_array_mut().unwrap() {
        r.as_object_mut().unwrap().remove("confidence");
        r.as_object_mut().unwrap().remove("pending_law");
    }
    let c = c.to_string();
    assert_eq!(PackSet::load_all([V1, c.as_str()]).unwrap().len(), 2);
}

#[test]
fn malformed_input_is_a_clean_refusal() {
    for src in ["", "[]", "{", "null", "{\"schema\": 3}"] {
        assert!(load_pack(src).is_err(), "{src:?}");
    }
    let big = format!("{{\"schema\":\"{}\"}}", "x".repeat(5 * 1024 * 1024));
    assert_eq!(load_pack(&big).unwrap_err().code, "limit_exceeded");
}

#[test]
fn no_pack_names_a_real_country_or_person() {
    // the data directory holds only invented sets: codes `X*`, example.org sources
    for src in [V1, V2, CUSTOM] {
        let p = load_pack(src).unwrap();
        assert!(p.country.starts_with('X'));
        assert!(
            p.sources
                .iter()
                .all(|s| s.url.starts_with("https://example.org/"))
        );
    }
}

// ── the JSON Schema file is kept equal to the loader ─────────────────────────────

#[test]
fn the_schema_file_matches_the_loader() {
    let s: Value = serde_json::from_str(SCHEMA).unwrap();
    let listed: Vec<&str> =
        s["$defs"]["rule"]["properties"]["rule"]["properties"]["primitive"]["enum"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x.as_str().unwrap())
            .collect();
    assert_eq!(
        listed, PRIMITIVES,
        "schema vocabulary and loader vocabulary differ"
    );
    // every field the loader writes is a property of the schema, every required one is present in a valid pack
    let props = s["properties"].as_object().unwrap();
    let written: Value = serde_json::from_str(&load_pack(V1).unwrap().to_json()).unwrap();
    for k in written.as_object().unwrap().keys() {
        assert!(props.contains_key(k), "`{k}` is not in the schema");
    }
    for k in s["required"].as_array().unwrap() {
        assert!(
            written.get(k.as_str().unwrap()).is_some(),
            "required `{k}` missing from a valid pack"
        );
    }
    let rule_props = s["$defs"]["rule"]["properties"].as_object().unwrap();
    for r in written["rules"].as_array().unwrap() {
        for k in r.as_object().unwrap().keys() {
            assert!(
                rule_props.contains_key(k),
                "rule field `{k}` is not in the schema"
            );
        }
    }
    // the enum names of the primitives are exactly what the loader reports
    for r in load_pack(V1).unwrap().rules {
        assert!(listed.contains(&r.rule.name()));
        let _: &Primitive = &r.rule;
    }
}

// ── household situation and gaps (added with the first real packs) ───────────────

#[test]
fn a_household_table_and_a_taper_can_be_for_one_situation() {
    let mut v = v1();
    v["rules"][7]["rule"]["situation"] = json!("couple");
    let mut second = v["rules"][7].clone();
    second["id"] = json!("family_parts_single");
    second["rule"]["situation"] = json!("single");
    v["rules"].as_array_mut().unwrap().push(second);
    let p = load(&v).expect("one table per situation is allowed");
    assert_eq!(p.rules.len(), 18);
    // the same situation twice is a second table for the same people
    let mut dup = v.clone();
    let mut third = dup["rules"][7].clone();
    third["id"] = json!("family_parts_again");
    dup["rules"].as_array_mut().unwrap().push(third);
    refused(&dup, "invalid_input", "rules[18].rule.situation");
    // an untagged table and a tagged one do not clash, two untagged ones do
    let mut none2 = v1();
    let mut again = none2["rules"][7].clone();
    again["id"] = json!("family_parts_again");
    none2["rules"].as_array_mut().unwrap().push(again);
    refused(&none2, "invalid_input", "rules[17].rule.situation");
    // a taper for a situation
    let mut t = v1();
    t["rules"][8]["rule"]["situation"] = json!("single");
    assert!(load(&t).is_ok());
    t["rules"][8]["rule"]["situation"] = json!("Not Valid");
    refused(&t, "invalid_input", "rules[8].rule.situation");
}

#[test]
fn gaps_are_named_explained_and_cite_a_listed_source() {
    let mut v = v1();
    v["gaps"] = json!([{"id": "family_dependants", "note": "a rule the vocabulary cannot say", "source": "law"}]);
    let p = load(&v).unwrap();
    assert_eq!(p.gaps.len(), 1);
    assert_eq!(load_pack(&p.to_json()).unwrap(), p);
    let mut bad = v.clone();
    bad["gaps"][0]["source"] = json!("nowhere");
    refused(&bad, "invalid_input", "gaps[0].source");
    let mut empty = v.clone();
    empty["gaps"][0]["note"] = json!("  ");
    refused(&empty, "invalid_input", "gaps[0].note");
    let mut dup = v.clone();
    dup["gaps"] = json!([{"id": "a", "note": "x"}, {"id": "a", "note": "y"}]);
    refused(&dup, "invalid_input", "gaps[1].id");
}
