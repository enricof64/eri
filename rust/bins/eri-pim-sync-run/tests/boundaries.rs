// SPDX-License-Identifier: MPL-2.0
//! Option A of docs/dev/eri-pim-twoway-sync.md: the runner reaches the native calendar only through the eri-pim HTTP API. No database
//! driver and no store crate is reachable from it, and its manifest names none.
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

fn rust_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

fn lock_graph() -> BTreeMap<String, Vec<String>> {
    let lock = std::fs::read_to_string(rust_root().join("Cargo.lock")).unwrap();
    let mut deps: BTreeMap<String, Vec<String>> = BTreeMap::new();
    let (mut name, mut in_deps) = (String::new(), false);
    for line in lock.lines() {
        if line == "[[package]]" {
            name.clear();
            in_deps = false;
        } else if let Some(n) = line.strip_prefix("name = \"") {
            name = n.trim_end_matches('"').to_string();
            deps.entry(name.clone()).or_default();
        } else if line.starts_with("dependencies = [") {
            in_deps = true;
        } else if in_deps && line.trim() == "]" {
            in_deps = false;
        } else if in_deps {
            let d = line.trim().trim_end_matches(',').trim_matches('"');
            deps.get_mut(&name)
                .unwrap()
                .push(d.split(' ').next().unwrap_or(d).to_string());
        }
    }
    deps
}

#[test]
fn the_runner_has_no_database_and_no_store() {
    let deps = lock_graph();
    let (mut seen, mut stack) = (BTreeSet::new(), vec!["eri-pim-sync-run".to_string()]);
    while let Some(c) = stack.pop() {
        if seen.insert(c.clone()) {
            stack.extend(deps.get(&c).cloned().unwrap_or_default());
        }
    }
    assert!(seen.contains("eri-pim-sync-run"));
    for b in [
        "tokio-postgres",
        "deadpool-postgres",
        "postgres",
        "rusqlite",
        "eri-pim-store",
        "eri-pim-server",
        "eri-pim-sched",
        "lettre",
    ] {
        assert!(!seen.contains(b), "{b} is reachable from the runner");
    }
    let m =
        std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml")).unwrap();
    assert!(
        !m.contains("postgres") && !m.contains("eri-pim-store"),
        "the manifest names a database or a store"
    );
}
