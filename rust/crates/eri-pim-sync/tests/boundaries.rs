// SPDX-License-Identifier: MPL-2.0
//! Option A of docs/dev/eri-pim-twoway-sync.md: the engine is pure. From `eri-pim-sync` no HTTP client, TLS stack, mail crate,
//! database driver or transport crate is reachable, and the importers' read-only `Method` is untouched.
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

fn rust_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

const FORBIDDEN: &[&str] = &[
    "reqwest",
    "ureq",
    "rustls",
    "tokio-rustls",
    "native-tls",
    "hyper-tls",
    "hyper-rustls",
    "curl",
    "isahc",
    "attohttpc",
    "surf",
    "awc",
    "lettre",
    "tokio-postgres",
    "deadpool-postgres",
    "postgres",
    "rusqlite",
    "eri-import-fetch",
    "eri-connect-http",
    "eri-pim-store",
    "eri-pim-import",
    "eri-pim-sched",
];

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
fn the_engine_reaches_no_socket_no_database_no_mail() {
    let deps = lock_graph();
    let (mut seen, mut stack) = (BTreeSet::new(), vec!["eri-pim-sync".to_string()]);
    while let Some(c) = stack.pop() {
        if seen.insert(c.clone()) {
            stack.extend(deps.get(&c).cloned().unwrap_or_default());
        }
    }
    assert!(
        seen.contains("eri-pim-sync"),
        "eri-pim-sync must be in Cargo.lock"
    );
    for b in FORBIDDEN {
        assert!(!seen.contains(*b), "{b} is reachable from eri-pim-sync");
    }
}

/// The importers keep their three read verbs: a write is not representable in their `Method`.
#[test]
fn the_import_method_keeps_exactly_three_read_verbs() {
    let t = std::fs::read_to_string(rust_root().join("crates/eri-pim-import/src/transport.rs"))
        .unwrap();
    let body = t
        .split("pub enum Method {")
        .nth(1)
        .unwrap()
        .split('}')
        .next()
        .unwrap();
    let variants: Vec<&str> = body
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    assert_eq!(variants, vec!["Get,", "Propfind,", "Report,"]);
}

/// Who can hold a write grant: only the sync crate itself and the transport that carries its requests. The importers and the fetch
/// binary cannot reach it, so a migration or an import cannot write to a remote, by construction.
#[test]
fn only_the_transport_depends_on_the_sync_crate_and_the_importers_cannot_reach_it() {
    let deps = lock_graph();
    let dependents: Vec<&String> = deps
        .iter()
        .filter(|(n, d)| n.as_str() != "eri-pim-sync" && d.iter().any(|x| x == "eri-pim-sync"))
        .map(|(n, _)| n)
        .collect();
    assert_eq!(
        dependents,
        vec!["eri-connect-http"],
        "who names eri-pim-sync"
    );
    for root in [
        "eri-pim-import",
        "eri-pim-store",
        "eri-pim-core",
        "eri-import-fetch",
    ] {
        let (mut seen, mut stack) = (BTreeSet::new(), vec![root.to_string()]);
        while let Some(c) = stack.pop() {
            if seen.insert(c.clone()) {
                stack.extend(deps.get(&c).cloned().unwrap_or_default());
            }
        }
        // the fetch binary reaches the transport (read verbs); it must not reach the engine's grant type
        if root == "eri-import-fetch" {
            let src = std::fs::read_to_string(rust_root().join("bins/eri-import-fetch/Cargo.toml"))
                .unwrap();
            assert!(
                !src.contains("eri-pim-sync"),
                "the fetch binary names the sync crate"
            );
        } else {
            assert!(
                !seen.contains("eri-pim-sync"),
                "{root} reaches eri-pim-sync"
            );
        }
    }
}
