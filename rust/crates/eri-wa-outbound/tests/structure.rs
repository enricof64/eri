// SPDX-License-Identifier: MPL-2.0
//! The crate stays what the docs say: no network of its own, and unreachable from any binary until a reviewed PR wires it.
use std::fs;
use std::path::{Path, PathBuf};

fn rs_files(dir: &Path, out: &mut Vec<PathBuf>) {
    for e in fs::read_dir(dir).unwrap().flatten() {
        let p = e.path();
        if p.is_dir() {
            rs_files(&p, out);
        } else if p.extension().is_some_and(|x| x == "rs") {
            out.push(p);
        }
    }
}

#[test]
fn no_network_no_process_no_clock_no_environment_in_the_sources() {
    let mut files = Vec::new();
    rs_files(
        &Path::new(env!("CARGO_MANIFEST_DIR")).join("src"),
        &mut files,
    );
    assert!(files.len() >= 6);
    for f in files {
        let s = fs::read_to_string(&f).unwrap().to_ascii_lowercase();
        for t in [
            "reqwest",
            "hyper",
            "std::net",
            "tcpstream",
            "command::new",
            "std::env",
            "systemtime",
            "instant::now",
            "chrono",
            "tokio",
        ] {
            assert!(!s.contains(t), "{} names `{t}`", f.display());
        }
    }
}

#[test]
fn no_binary_or_other_crate_depends_on_it_yet() {
    let rust = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for dir in ["crates", "bins"] {
        for e in fs::read_dir(rust.join(dir)).unwrap().flatten() {
            if e.file_name() == "eri-wa-outbound" {
                continue;
            }
            let m = e.path().join("Cargo.toml");
            let Ok(s) = fs::read_to_string(&m) else {
                continue;
            };
            assert!(
                !s.contains("eri-wa-outbound"),
                "{} depends on eri-wa-outbound: wiring it is a reviewed step, update this test in that PR",
                m.display()
            );
        }
    }
}
