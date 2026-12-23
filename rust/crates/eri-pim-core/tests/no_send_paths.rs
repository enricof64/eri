// SPDX-License-Identifier: MPL-2.0
//! The structural guarantee of ERI PIM: there is NO code that can send an invitation, a scheduling message or a mail.
//! (docs/dev/eri-pim.md, "No outbound invitations".) This test makes the guarantee a build failure:
//!
//! 1. no source line of an `eri-pim*` crate or binary mentions a mail transport or a scheduling mechanism;
//! 2. no `eri-pim*` manifest names such a crate;
//! 3. no such crate is REACHABLE from an `eri-pim*` package in `Cargo.lock` (so a transitive dependency counts).
//!
//! It is a test, not a `deny.toml` ban, on purpose: the workspace-wide ban list would also forbid the mail client that
//! ERI Mail legitimately has.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

/// Tokens that mean "this code sends or schedules". Matched case-insensitively on code lines (comments are skipped).
const CODE_TOKENS: &[&str] = &[
    "smtp",
    "sendmail",
    "lettre",
    "mail_send",
    "mail-send",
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
    // nothing here may open a connection of its own or start a program: the only network a PIM crate speaks is its database
    "reqwest",
    "ureq",
    "hyper_util::client",
    "tcpstream::connect",
    "udpsocket",
    "command::new",
    "process::command",
];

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
    let mut hits = Vec::new();
    for (n, line) in text.lines().enumerate() {
        let t = line.trim_start();
        if t.starts_with("//") || t.starts_with('*') || t.starts_with("/*") {
            continue;
        }
        let low = t.to_ascii_lowercase();
        for tok in CODE_TOKENS {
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
        for h in scan_text(&std::fs::read_to_string(&f).unwrap()) {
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
