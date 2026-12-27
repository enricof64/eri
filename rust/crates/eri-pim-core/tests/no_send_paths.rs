// SPDX-License-Identifier: MPL-2.0
//! The structural guarantee of ERI PIM (docs/dev/eri-pim.md, "Invitations are real, and never a side effect of data movement"): no PIM
//! code speaks a mail protocol or opens a connection of its own, and the NAMES of scheduling and of the way out exist only in the
//! scheduling crate and the service's `sched` module. This test makes that a build failure:
//!
//! 1. no source line of an `eri-pim*` crate or binary mentions a mail transport or a scheduling mechanism;
//! 2. no `eri-pim*` manifest names such a crate;
//! 3. no such crate is REACHABLE from an `eri-pim*` package in `Cargo.lock` (so a transitive dependency counts).
//!
//! It is a test, not a `deny.toml` ban, on purpose: the workspace-wide ban list would also forbid the mail client that
//! ERI Mail legitimately has.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

/// Tokens that mean "this code sends": a mail transport, a connection of its own, a started program. Banned in EVERY eri-pim
/// source, the scheduling crate included: sending is a trait the service wires in, never code of the PIM.
const NETWORK_TOKENS: &[&str] = &[
    "smtp",
    "sendmail",
    "lettre",
    "mail_send",
    "mail-send",
    "reqwest",
    "ureq",
    "hyper_util::client",
    "tcpstream::connect",
    "udpsocket",
    "command::new",
    "process::command",
];

/// Names of scheduling and of the way out. Allowed only in the scheduling crate and the service's `sched` module (see
/// `allowed_for_scheduling`): the data path (`eri-pim-core`, `eri-pim-store`, the importers, the mirror, `rebuild`, the other
/// handlers) must not even name them.
const SCHEDULING_TOKENS: &[&str] = &[
    "imip",
    "itip",
    "schedule-outbox",
    "schedule-inbox",
    "calendar-auto-schedule",
    "auto_schedule",
    "schedule_outbox",
    "schedule-tag",
    "schedule-",
    "partstat",
    "rsvp",
    "outbound",
    "eri_pim_sched",
];

fn allowed_for_scheduling(path: &Path) -> bool {
    let p = path.to_string_lossy().replace('\\', "/");
    p.contains("/crates/eri-pim-sched/")
        || p.contains("/bins/eri-pim/src/sched/")
        || p.ends_with("/bins/eri-pim/src/dav/sched.rs")
}

/// `dav/sched.rs` serves the scheduling collections (RFC 6638 inbox and outbox) and may NAME scheduling, but it is a reader: it must
/// reach neither the gate's execution, nor the sender, nor the ledger, nor a write of an event.
#[test]
fn the_dav_scheduling_module_is_a_reader() {
    let f = rust_root().join("bins/eri-pim/src/dav/sched.rs");
    let text = std::fs::read_to_string(&f).unwrap().to_ascii_lowercase();
    for t in [
        "outbound",
        "after_write",
        ".execute(",
        "ledger_insert",
        "put_object",
        "delete_object",
        "set_sched_mode",
        "proposal_insert",
        "inbox_insert",
    ] {
        let hit = text
            .lines()
            .filter(|l| !l.trim_start().starts_with("//"))
            .any(|l| l.contains(t));
        assert!(
            !hit,
            "dav/sched.rs names `{t}`: it may only read and dismiss"
        );
    }
}

/// Crates that send mail or speak SMTP.
const BANNED_CRATES: &[&str] = &[
    "lettre",
    "mail-send",
    "mail_send",
    "async-smtp",
    "samotop",
    "mailin",
    "mailin-embedded",
    "smtp-proto",
    "sendmail",
    "mail-smtp",
    "yasmtp",
];

fn scan_text(text: &str) -> Vec<String> {
    scan(text, true)
}

/// The Google and Graph adapters map a guest's answer (`responseStatus`, `status.response`) to the iCalendar property and back, as
/// DATA; they have no scheduling code and no transport of their own. Those two files, and only them, may name the property.
fn data_only_names(path: &Path) -> &'static [&'static str] {
    let p = path.to_string_lossy().replace('\\', "/");
    if p.ends_with("/eri-pim-sync/src/google/convert.rs")
        || p.ends_with("/eri-pim-sync/src/graph/convert.rs")
    {
        &["partstat"]
    } else if p.ends_with("/bins/eri-pim/src/health.rs") {
        // the container health check: a loopback connection to the service's own listener, nothing else
        &["tcpstream::connect"]
    } else {
        &[]
    }
}

fn scan(text: &str, scheduling_too: bool) -> Vec<String> {
    scan_skipping(text, scheduling_too, &[])
}

fn scan_skipping(text: &str, scheduling_too: bool, skip: &[&str]) -> Vec<String> {
    let mut hits = Vec::new();
    for (n, line) in text.lines().enumerate() {
        let t = line.trim_start();
        if t.starts_with("//") || t.starts_with('*') || t.starts_with("/*") {
            continue;
        }
        let low = t.to_ascii_lowercase();
        let toks = NETWORK_TOKENS
            .iter()
            .chain(SCHEDULING_TOKENS.iter().filter(|_| scheduling_too))
            .filter(|t| !skip.contains(t));
        for tok in toks {
            if low.contains(tok) {
                hits.push(format!("line {}: `{tok}`", n + 1));
            }
        }
    }
    hits
}

fn rust_root() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../..")
        .canonicalize()
        .unwrap()
}

fn pim_dirs() -> Vec<PathBuf> {
    let root = rust_root();
    let mut out = Vec::new();
    for sub in ["crates", "bins"] {
        for e in std::fs::read_dir(root.join(sub)).unwrap().flatten() {
            if e.file_name().to_string_lossy().starts_with("eri-pim") {
                out.push(e.path());
            }
        }
    }
    out
}

fn rs_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in std::fs::read_dir(dir).into_iter().flatten().flatten() {
        let p = e.path();
        if p.is_dir() {
            rs_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "rs") {
            out.push(p);
        }
    }
}

#[test]
fn the_lint_bites() {
    assert!(!scan_text("let c = SmtpTransport::relay(\"x\");").is_empty());
    assert!(
        !scan_text("headers.insert(\"Schedule-Outbox-URL\", v); // schedule-outbox").is_empty()
    );
    assert!(!scan_text("use lettre::Message;").is_empty());
    assert!(!scan_text("fn send_imip() {}").is_empty());
    // comments and data are fine
    assert!(!scan_text("let s = TcpStream::connect(addr).await?;").is_empty());
    assert!(!scan_text("std::process::Command::new(\"sendmail\")").is_empty());
    assert!(!scan_text("if att.partstat == \"NEEDS-ACTION\" { notify(att) }").is_empty());
    // the scheduling crate may name scheduling, never a transport
    assert!(scan("fn send_imip() { outbound.send() }", false).is_empty());
    assert!(!scan("let c = SmtpTransport::relay(\"x\");", false).is_empty());
    assert!(!scan_text("let o: &dyn Outbound = x;").is_empty());
    assert!(scan_text("// we never speak SMTP here").is_empty());
    assert!(scan_text("let a = \"ATTENDEE:mailto:x@example.invalid\";").is_empty());
}

#[test]
fn no_pim_source_can_send() {
    let dirs = pim_dirs();
    assert!(
        dirs.iter().any(|d| d.ends_with("eri-pim-core")),
        "the crate under test must be found"
    );
    let mut files = Vec::new();
    for d in &dirs {
        rs_files(&d.join("src"), &mut files);
    }
    assert!(!files.is_empty());
    let mut bad = Vec::new();
    for f in files {
        for h in scan_skipping(
            &std::fs::read_to_string(&f).unwrap(),
            !allowed_for_scheduling(&f),
            data_only_names(&f),
        ) {
            bad.push(format!("{}: {h}", f.display()));
        }
    }
    assert!(
        bad.is_empty(),
        "send/schedule paths in PIM code:\n{}",
        bad.join("\n")
    );
}

#[test]
fn no_pim_manifest_names_a_sending_crate() {
    for d in pim_dirs() {
        let m = std::fs::read_to_string(d.join("Cargo.toml"))
            .unwrap()
            .to_ascii_lowercase();
        for c in BANNED_CRATES {
            assert!(
                !m.lines()
                    .any(|l| l.trim_start().starts_with(&format!("{c} "))
                        || l.trim_start().starts_with(&format!("{c}."))
                        || l.trim_start().starts_with(&format!("{c}="))),
                "{} depends on {c}",
                d.display()
            );
        }
    }
}

#[test]
fn no_sending_crate_is_reachable_from_a_pim_package() {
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
            let d = d.split(' ').next().unwrap_or(d);
            deps.get_mut(&name).unwrap().push(d.to_string());
        }
    }
    let roots: Vec<String> = deps
        .keys()
        .filter(|k| k.starts_with("eri-pim"))
        .cloned()
        .collect();
    assert!(
        roots.iter().any(|r| r == "eri-pim-core"),
        "eri-pim-core must be in Cargo.lock"
    );
    let mut seen = BTreeSet::new();
    let mut stack = roots;
    while let Some(c) = stack.pop() {
        if !seen.insert(c.clone()) {
            continue;
        }
        stack.extend(deps.get(&c).cloned().unwrap_or_default());
    }
    for b in BANNED_CRATES {
        assert!(
            !seen.contains(*b),
            "{b} is reachable from an eri-pim package"
        );
    }
    assert!(seen.contains("eri-pim-core"));
}

#[test]
fn the_data_path_cannot_reach_the_scheduling_crate() {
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
            let d = d.split(' ').next().unwrap_or(d);
            deps.get_mut(&name).unwrap().push(d.to_string());
        }
    }
    // the data path: codecs, the store, the importers. (The service binary holds the scheduling module AND `rebuild`; that
    // separation is the token test below and the behavioural test `sched_safety.rs`.)
    let roots: Vec<String> = deps
        .keys()
        .filter(|k| {
            k.as_str() == "eri-pim-core"
                || k.as_str() == "eri-pim-store"
                || k.starts_with("eri-pim-import")
        })
        .cloned()
        .collect();
    assert!(roots.iter().any(|r| r == "eri-pim-store"));
    let mut seen = BTreeSet::new();
    let mut stack = roots;
    while let Some(c) = stack.pop() {
        if seen.insert(c.clone()) {
            stack.extend(deps.get(&c).cloned().unwrap_or_default());
        }
    }
    assert!(
        !seen.contains("eri-pim-sched"),
        "the data path reaches the scheduling crate"
    );
    assert!(
        deps.contains_key("eri-pim-sched"),
        "the scheduling crate must be in Cargo.lock"
    );
}

#[test]
fn the_binarys_data_path_files_do_not_name_scheduling() {
    // `rebuild` and the mirror writer live in the same binary as the scheduling module: they must not mention it
    let src = rust_root().join("bins/eri-pim/src");
    for f in ["admin.rs", "mirror_writer.rs", "contact.rs", "crm.rs"] {
        let t = std::fs::read_to_string(src.join(f))
            .unwrap()
            .to_ascii_lowercase();
        for line in t.lines().filter(|l| !l.trim_start().starts_with("//")) {
            assert!(!line.contains("sched"), "{f} names scheduling: {line}");
        }
    }
}
