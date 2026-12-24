// SPDX-License-Identifier: MPL-2.0
//! The packs shipped in `tax-packs/` (docs/dev/eri-finance-cashflow.md, section 28): every file must load through the loader (the
//! authority), sit where its identity says it sits, cite its sources and say honestly how sure it is. A new country or year needs
//! no change here: the test walks the directory.

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use eri_finance_engine::tax::{Confidence, Origin, PackSet, load_pack};

fn root() -> PathBuf {
    // rust/crates/eri-finance-engine -> repository root
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../tax-packs")
}

/// (country directory, file name, text) of every shipped pack, sorted.
fn shipped() -> Vec<(String, String, String)> {
    let mut out = Vec::new();
    for c in std::fs::read_dir(root()).expect("tax-packs/ exists") {
        let c = c.unwrap();
        if !c.file_type().unwrap().is_dir() {
            continue;
        }
        let country = c.file_name().into_string().unwrap();
        if country == "agents" {
            continue; // the tax agents' catalogues (`tax-packs/agents/<CC>/`): not parameter packs, checked by tests/test_tax_agent_packs.py
        }
        for f in std::fs::read_dir(c.path()).unwrap() {
            let f = f.unwrap();
            let name = f.file_name().into_string().unwrap();
            if name.ends_with(".json") {
                let text = std::fs::read_to_string(f.path()).unwrap();
                out.push((country.clone(), name, text));
            } else {
                assert!(
                    name == "README.md",
                    "tax-packs/{country}/{name}: only pack files and README.md live here"
                );
            }
        }
    }
    out.sort();
    out
}

#[test]
fn every_shipped_pack_loads_and_sits_where_its_identity_says() {
    let all = shipped();
    assert!(!all.is_empty(), "no pack is shipped");
    for (country, name, text) in &all {
        let p = load_pack(text).unwrap_or_else(|e| panic!("tax-packs/{country}/{name}: {e}"));
        assert_eq!(&p.country, country, "{name}: the directory is the country");
        assert_eq!(
            name,
            &format!("{}-v{}.json", p.tax_year, p.version),
            "{country}/{name}: the file is named <tax_year>-v<version>.json"
        );
        assert_eq!(
            p.origin,
            Origin::Pack,
            "{name}: a shipped pack is never custom"
        );
        assert_eq!(p.label(), None);
        assert!(
            text.ends_with("}\n"),
            "{country}/{name}: one JSON document and a final newline"
        );
    }
}

#[test]
fn the_shipped_packs_form_one_set_without_duplicates() {
    let all = shipped();
    let set = PackSet::load_all(all.iter().map(|(_, _, t)| t.as_str())).unwrap();
    assert_eq!(set.len(), all.len());
}

#[test]
fn every_rule_cites_its_source_and_says_how_sure_it_is() {
    for (country, name, text) in shipped() {
        let p = load_pack(&text).unwrap();
        let at = format!("{country}/{name}");
        assert!(!p.sources.is_empty(), "{at}: no source");
        for s in &p.sources {
            assert!(s.title.is_some(), "{at}: source `{}` has no title", s.id);
        }
        let used: BTreeSet<&str> = p
            .rules
            .iter()
            .filter_map(|r| r.source.as_deref())
            .chain(p.gaps.iter().filter_map(|g| g.source.as_deref()))
            .collect();
        for s in &p.sources {
            assert!(
                used.contains(s.id.as_str()),
                "{at}: source `{}` is listed and never cited",
                s.id
            );
        }
        for r in &p.rules {
            let c = r
                .confidence
                .expect("a shipped rule always has a confidence");
            // a value claimed as verified or secondary must point at where it was read
            if matches!(c, Confidence::Verified | Confidence::Secondary) {
                assert!(
                    r.source.is_some(),
                    "{at}: `{}` claims {c:?} and cites nothing",
                    r.id
                );
            }
        }
        // the unverified or unknown values are listed for the human review, never hidden
        assert!(
            p.rules
                .iter()
                .any(|r| r.confidence() == Confidence::Verified),
            "{at}: a pack with no verified rule is not ready to ship"
        );
        assert!(
            !p.gaps.is_empty(),
            "{at}: every pack states what it does not model"
        );
    }
}

#[test]
fn no_pack_names_a_person_or_a_private_situation() {
    // packs are generic law: nothing that looks like a person, an address or a mailbox.
    // No real identifier is listed in the repository: the generic patterns below are
    // always checked, and the deployment can add its own private words through
    // `ERI_PRIVATE_MARKERS` (comma separated, lower-cased), a CI secret never committed.
    let mut markers: Vec<String> = ["@", "resident of", "my ", "citizen of"]
        .iter()
        .map(|s| s.to_string())
        .collect();
    if let Ok(extra) = std::env::var("ERI_PRIVATE_MARKERS") {
        markers.extend(
            extra
                .split(',')
                .map(|m| m.trim().to_lowercase())
                .filter(|m| !m.is_empty()),
        );
    }
    for (country, name, text) in shipped() {
        let low = text.to_lowercase();
        for bad in markers.iter().map(String::as_str) {
            assert!(
                !low.contains(bad),
                "{country}/{name}: `{bad}` has no place in a pack"
            );
        }
    }
}
