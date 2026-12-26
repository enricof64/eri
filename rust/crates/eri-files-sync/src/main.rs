// SPDX-License-Identifier: MPL-2.0
//! `eri-files-sync`: the provider-side core of the macOS client, as a command line (M0).
//!
//!     eri-files-sync pull --server http://host:port --space NAME --token-env VAR --dir D
//!                         [--case-insensitive] [--confirm-mass-delete]
//!     eri-files-sync changes --dir D --anchor N      the change feed a File Provider enumerator would answer
//!
//! The token is read from the environment variable named by `--token-env`, never from the command line.
//! Exit codes of `pull`: 0 all in step, 2 some paths blocked (listed), 5 a mass delete waits for confirmation.

use eri_files_sync::index::{ChangeKind, Index};
use eri_files_sync::mirror::refresh;
use eri_files_sync::pull::{Opts, STATE_DIR, pull};
use eri_sync_fs::http::HttpTransport;
use std::path::PathBuf;
use std::process::ExitCode;

fn arg(a: &[String], k: &str) -> Option<String> {
    a.iter()
        .position(|x| x == &format!("--{k}"))
        .and_then(|i| a.get(i + 1))
        .cloned()
}
fn flag(a: &[String], k: &str) -> bool {
    a.iter().any(|x| x == &format!("--{k}"))
}

fn run(a: &[String]) -> Result<ExitCode, String> {
    let dir = PathBuf::from(arg(a, "dir").ok_or("--dir is required")?);
    let index_path = dir.join(STATE_DIR).join("index.sqlite");
    match a.first().map_or("", String::as_str) {
        "pull" => {
            let server = arg(a, "server").ok_or("--server is required")?;
            let space = arg(a, "space").ok_or("--space is required")?;
            let var = arg(a, "token-env").ok_or(
                "--token-env is required (the token is never taken from the command line)",
            )?;
            let token = std::env::var(&var).map_err(|_| format!("{var} is not set"))?;
            let mut t = HttpTransport::new(&server, &space, token.trim())?;
            std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
            let ix = Index::open(&index_path)?;
            let r = refresh(&ix, &mut t)?;
            println!(
                "index: {} items ({} changed, {} removed{})",
                ix.count(),
                r.upserts,
                r.removed,
                if r.full { ", full listing" } else { "" }
            );
            let o = Opts {
                case_insensitive: flag(a, "case-insensitive") || cfg!(target_os = "macos"),
                confirm_mass_delete: flag(a, "confirm-mass-delete"),
            };
            let rep = pull(&ix, &mut t, &dir, &o)?;
            println!(
                "fetched={} unchanged={} moved={} removed={} blocked={}",
                rep.fetched,
                rep.unchanged,
                rep.moved,
                rep.removed,
                rep.blocked.len()
            );
            for (p, why) in &rep.blocked {
                println!("blocked {p}: {why}");
            }
            if let Some(g) = &rep.guard {
                eprintln!("{g}");
                return Ok(ExitCode::from(5));
            }
            Ok(ExitCode::from(if rep.blocked.is_empty() { 0 } else { 2 }))
        }
        "changes" => {
            let ix = Index::open(&index_path)?;
            let anchor: i64 = arg(a, "anchor")
                .and_then(|v| v.parse().ok())
                .ok_or("--anchor N is required")?;
            match ix.changes_since(anchor) {
                None => println!(
                    "expired: anchor {anchor} is unknown (floor {}, now {})",
                    ix.anchor_floor(),
                    ix.anchor()
                ),
                Some((list, head)) => {
                    for (id, k) in list {
                        println!(
                            "{} {}",
                            if k == ChangeKind::Delete {
                                "delete"
                            } else {
                                "upsert"
                            },
                            id.0
                        );
                    }
                    println!("anchor {head}");
                }
            }
            Ok(ExitCode::SUCCESS)
        }
        _ => Err("usage: eri-files-sync pull|changes (see the header of main.rs)".into()),
    }
}

fn main() -> ExitCode {
    let a: Vec<String> = std::env::args().skip(1).collect();
    match run(&a) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("eri-files-sync: {e}");
            ExitCode::from(1)
        }
    }
}
