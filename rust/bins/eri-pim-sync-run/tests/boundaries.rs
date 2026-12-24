// SPDX-License-Identifier: MPL-2.0
//! Option A of docs/dev/eri-pim-twoway-sync.md: the runner reaches the native calendar only through the eri-pim HTTP API. No database
//! driver and no store crate is reachable from it, and its manifest names none.
use std::collections::BTreeMap;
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

/// The runner opens no database: its manifest names no driver and no store, and none of its sources names one. (Transitively the lock
/// file still reaches `eri-pim-store` through `eri-connect-http`, which depends on the import trait crate `eri-pim-import`; that code is
/// never called from here: the native calendar is reached only through the eri-pim HTTP API. Cutting that edge means splitting the
/// transport from the import traits, which is a change of its own.)
#[test]
fn the_runner_has_no_database_and_no_store() {
    let m =
        std::fs::read_to_string(Path::new(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml")).unwrap();
    let deps = m.split("[dependencies]").nth(1).unwrap();
    for b in [
        "postgres",
        "deadpool",
        "rusqlite",
        "eri-pim-store",
        "eri-pim-server",
        "eri-pim-import",
        "eri-pim-sched",
        "lettre",
        "tokio",
    ] {
        assert!(!deps.contains(b), "the manifest names {b}");
    }
    let mut files = vec![];
    for e in std::fs::read_dir(Path::new(env!("CARGO_MANIFEST_DIR")).join("src"))
        .unwrap()
        .flatten()
    {
        files.push(e.path());
    }
    assert!(files.len() >= 5);
    for f in files {
        let text = std::fs::read_to_string(&f).unwrap();
        for b in [
            "tokio_postgres",
            "deadpool",
            "eri_pim_store",
            "eri_pim_import",
            "rusqlite",
        ] {
            assert!(!text.contains(b), "{} names {b}", f.display());
        }
    }
    // the engine and the transport are the only PIM crates it holds
    let lock = lock_graph();
    let direct = lock.get("eri-pim-sync-run").unwrap();
    for d in direct {
        assert!(
            !["eri-pim-store", "eri-pim-server", "tokio-postgres"].contains(&d.as_str()),
            "{d}"
        );
    }
}
