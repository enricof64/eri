// SPDX-License-Identifier: MPL-2.0
//! The network lives in ONE place. These tests keep the crates that can write to the database free of anything that can
//! open a connection to a source, and keep the transport from naming any verb of its own (the import verbs are the three read
//! variants of `Method`; the sync verbs come from `eri-pim-sync`, whose write verbs need a grant: see its tests).
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

fn rust_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

/// HTTP clients, TLS stacks and mail crates: none may be reachable from a crate that writes schema pim.
const CLIENT_CRATES: &[&str] = &[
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
    "eri-import-fetch",
    "eri-connect-http",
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

fn reachable(deps: &BTreeMap<String, Vec<String>>, root: &str) -> BTreeSet<String> {
    let (mut seen, mut stack) = (BTreeSet::new(), vec![root.to_string()]);
    while let Some(c) = stack.pop() {
        if seen.insert(c.clone()) {
            stack.extend(deps.get(&c).cloned().unwrap_or_default());
        }
    }
    seen
}

#[test]
fn the_crates_that_write_the_database_cannot_reach_a_client_stack() {
    let deps = lock_graph();
    for root in [
        "eri-pim-import",
        "eri-pim-store",
        "eri-pim-core",
        "eri-pim-server",
    ] {
        let r = reachable(&deps, root);
        assert!(r.contains(root), "{root} must be in Cargo.lock");
        for b in CLIENT_CRATES {
            assert!(!r.contains(*b), "{b} is reachable from {root}");
        }
    }
}

#[test]
fn the_transport_is_the_only_socket_and_names_no_verb_of_its_own() {
    let dir = rust_root().join("crates/eri-connect-http/src");
    let mut text = String::new();
    for e in std::fs::read_dir(&dir).unwrap().flatten() {
        if e.path().extension().is_some_and(|x| x == "rs") {
            text.push_str(&std::fs::read_to_string(e.path()).unwrap());
        }
    }
    assert!(text.contains("TcpStream"), "the transport lives here");
    // no write verb is named here: the import method comes from the closed read-only enum, the sync verb from eri-pim-sync (a
    // write verb only with a grant), and no source line of the transport names one
    for verb in [
        "\"PUT\"",
        "\"POST\"",
        "\"DELETE\"",
        "\"PATCH\"",
        "\"PROPPATCH\"",
        "\"MKCOL\"",
        "\"MKCALENDAR\"",
        "\"MOVE\"",
        "\"COPY\"",
        "\"LOCK\"",
        "\"UNLOCK\"",
    ] {
        assert!(!text.contains(verb), "the transport names {verb}");
    }
    let manifest =
        std::fs::read_to_string(rust_root().join("crates/eri-connect-http/Cargo.toml")).unwrap();
    let deps: Vec<&str> = manifest
        .split("[dependencies]")
        .nth(1)
        .unwrap()
        .split("[lints]")
        .next()
        .unwrap()
        // the test-only certificate generator is not part of the transport
        .split("[dev-dependencies]")
        .next()
        .unwrap()
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .collect();
    assert_eq!(
        deps,
        vec![
            "eri-pim-import.workspace = true",
            "eri-pim-sync.workspace = true",
            "rustls.workspace = true",
            "webpki-roots.workspace = true",
        ],
        "the transport depends on the two trait crates, the standard library and the TLS stack (rustls, ring) only"
    );
}

#[test]
fn the_transport_and_the_fetch_binary_have_no_mail_or_scheduling_code() {
    for dir in ["crates/eri-connect-http/src", "bins/eri-import-fetch/src"] {
        for e in std::fs::read_dir(rust_root().join(dir)).unwrap().flatten() {
            let text = std::fs::read_to_string(e.path()).unwrap();
            for (n, line) in text.lines().enumerate() {
                let t = line.trim_start();
                if t.starts_with("//") {
                    continue;
                }
                let low = t.to_ascii_lowercase();
                for tok in [
                    "smtp",
                    "sendmail",
                    "lettre",
                    "imip",
                    "itip",
                    "schedule-",
                    "process::command",
                    "command::new",
                ] {
                    assert!(
                        !low.contains(tok),
                        "{}:{} names `{tok}`",
                        e.path().display(),
                        n + 1
                    );
                }
            }
        }
    }
}
