// SPDX-License-Identifier: MPL-2.0
//! `eri-sync`: keep ONE local folder in step with a space of a running eri-files-server.
//!
//! Every command takes `--state-dir S`: the sync's own files (database, status, lock, trash, uploads) live there and the folder
//! holds nothing of ours; the folder is recognised by an identity record (volume, inode) instead of a `.eri-root` file.
//!
//!     eri-sync init   --dir D --url https://host:8795 --space NAME --token-file F | --token-keychain-account A [--token-keychain-service S] [--device NAME] [--adopt] [--case-insensitive] [--ca-file PEM]
//!                                                                        [--ignore a,b | --ignore-add a,b | --no-ignore] [--settle-secs N]
//!                                                                        [--direction two-way|upload-only|upload-keep|download-only]
//!                                                                        [--folder PATH]   sync only that folder of the space (e.g. "Inbox/Downloads")
//!     eri-sync once   --dir D [--rounds 40]                              sync until quiet, then exit
//!                     [--confirm-mass-delete=DIGEST | --restore-mass-delete=DIGEST]
//!                                                                        answer for the set of deletions held (`mass_delete` in
//!                                                                        status.json): apply exactly that set, or undo it (the files
//!                                                                        come back). A set that changed since is not answered (exit 8)
//!     eri-sync watch  --dir D [--interval 10] [--no-events]              sync forever: a scan every INTERVAL s, sooner when the
//!                                                                        system reports a change (FSEvents on macOS)
//!     eri-sync status --dir D [--json]                                   quarantined files and the journal position; `--json`
//!                                                                        prints `.eri-sync/status.json` (the shell's contract)
//!     eri-sync rebind  --dir D --state-dir S                             accept the folder as it is now as the one S belongs to
//!     eri-sync capabilities                                              what this build can do, as one JSON object (the shell reads it)
//!     eri-sync release --dir D PATH                                      let a quarantined file be uploaded
//!     eri-sync release-mount --dir D FOLDER [--confirm-delete]          let a folder held as a mount point (or as suspiciously
//!                                                                        empty) be an ordinary folder: what the server holds
//!                                                                        under it and the folder does not is then DELETED on the
//!                                                                        server; without --confirm-delete it only says how much
//!
//! Exit codes of `once`: 0 in sync, 2 not yet (network or work left), 3 the folder's sentinel is missing
//! (nothing was done), 4 the space is no longer visible (nothing was deleted), 5 a set of deletions is held for a person
//! (`--confirm-mass-delete=DIGEST` or `--restore-mass-delete=DIGEST`), 7 the volume of the folder or of the state vanished
//! (`status.json` says `volume_lost`; nothing was sent to the server; start again once the volume is back), 8 the answer given
//! names a set that is no longer the one held (it changed: nothing was deleted or restored, the new set is in status.json).
//! Exit codes of `watch`: 6 when another `watch` already runs on the folder (one per folder, held by a lock the system frees when
//! its owner dies), 7 as for `once` when the volume vanished. Every pass reloads the state if another process committed to the
//! database in the meantime.

use eri_sync_core::ignore::DEFAULT_IGNORE;
use eri_sync_core::plan::MassDecision;
use eri_sync_fs::app::{
    ALREADY_WATCHING, Config, EXIT_ALREADY_WATCHING, KeychainRef, MountRelease, Place, Session,
    VOLUME_LOST, init, keychain_token, load_config, mass_decision, read_status, rebind, resolve_folder,
    wait,
    watch_lock,
};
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

/// `--ignore a,b` replaces the default ignore list; `--ignore-add a,b` adds to it; `--no-ignore` ignores nothing.
fn ignore_arg(a: &[String]) -> Option<Vec<String>> {
    let list = |v: String| {
        v.split(',')
            .map(|p| p.trim().to_owned())
            .filter(|p| !p.is_empty())
            .collect::<Vec<_>>()
    };
    if flag(a, "no-ignore") {
        return Some(Vec::new());
    }
    let extra = arg(a, "ignore-add").map(list);
    match (arg(a, "ignore").map(list), extra) {
        (None, None) => None,
        (Some(l), None) => Some(l),
        (base, Some(x)) => {
            let mut l =
                base.unwrap_or_else(|| DEFAULT_IGNORE.iter().map(|s| (*s).to_owned()).collect());
            l.extend(x);
            Some(l)
        }
    }
}

/// `--k=v` or `--k v`: `None` when absent, `Some(None)` when given without a value.
fn arg_value(a: &[String], k: &str) -> Option<Option<String>> {
    let bare = format!("--{k}");
    let eq = format!("--{k}=");
    for (i, x) in a.iter().enumerate() {
        if let Some(v) = x.strip_prefix(&eq) {
            return Some(Some(v.to_owned()).filter(|v| !v.is_empty()));
        }
        if x == &bare {
            return Some(a.get(i + 1).filter(|v| !v.starts_with("--")).cloned());
        }
    }
    None
}

/// The person's answer for a held set of deletions. An answer without the set's digest is refused: a blind yes would
/// also cover whatever the set has grown into since the person looked at it.
fn mass_answer(a: &[String]) -> Result<Option<MassDecision>, String> {
    let confirm = arg_value(a, "confirm-mass-delete");
    let restore = arg_value(a, "restore-mass-delete");
    let (action, v) = match (confirm, restore) {
        (None, None) => return Ok(None),
        (Some(_), Some(_)) => {
            return Err(
                "--confirm-mass-delete and --restore-mass-delete exclude each other".into(),
            );
        }
        (Some(v), None) => ("confirm", v),
        (None, Some(v)) => ("restore", v),
    };
    let Some(d) = v else {
        return Err(format!(
            "--{action}-mass-delete needs the digest of the held set: --{action}-mass-delete=<digest> (`mass_delete.digest` in \
             status.json, or the word after \"set\" in the message)"
        ));
    };
    mass_decision(action, &d).map(Some)
}

/// Exit code of `once` and `watch` when the folder's or the state's volume vanished.
const EXIT_VOLUME_LOST: u8 = 7;

fn dir(a: &[String]) -> Result<PathBuf, String> {
    arg(a, "dir")
        .map(PathBuf::from)
        .ok_or_else(|| "--dir is required".into())
}

/// The folder and where its sync state lives: `--state-dir S` keeps everything outside the folder, otherwise it is
/// `<dir>/.eri-sync`.
/// The last argument that is neither a flag nor the value of one.
fn positional(a: &[String]) -> Option<String> {
    let mut out = None;
    let mut i = 0;
    while i < a.len() {
        let x = &a[i];
        if ["--dir", "--state-dir"].contains(&x.as_str()) {
            i += 2;
            continue;
        }
        if !x.starts_with("--") {
            out = Some(x.clone());
        }
        i += 1;
    }
    out
}

fn place(a: &[String]) -> Result<Place, String> {
    let d = dir(a)?;
    let s = arg(a, "state-dir").map(PathBuf::from);
    Ok(Place::new(&d, s.as_deref()))
}

fn run(a: &[String]) -> Result<ExitCode, String> {
    let cmd = a.first().map_or("", String::as_str);
    match cmd {
        // what the Mac shell asks before it gives the engine a Desktop or Downloads folder: a build that cannot do one of these is never
        // given the folder (an engine that ignored `--direction` would sync the Desktop both ways)
        "capabilities" => {
            println!(
                "{{\"folder_root\":true,\"state_dir\":true,\"ignore_rules\":true,\"direction\":true,\"upload_keep\":true}}"
            );
            Ok(ExitCode::SUCCESS)
        }
        "init" => {
            let p = place(a)?;
            let keychain = arg(a, "token-keychain-account").map(|account| KeychainRef {
                service: arg(a, "token-keychain-service").unwrap_or_else(|| "ERI Files".into()),
                account,
            });
            let token = match &keychain {
                // the secret stays in the Keychain: the file holds only where to find it (and it must be readable now)
                Some(r) => {
                    keychain_token(r)?;
                    String::new()
                }
                None => std::fs::read_to_string(arg(a, "token-file").ok_or(
                    "--token-file is required (the token is never taken from the command line)",
                )?)
                .map_err(|e| e.to_string())?
                .trim()
                .to_owned(),
            };
            let device = arg(a, "device")
                .unwrap_or_else(|| std::env::var("HOSTNAME").unwrap_or_else(|_| "device".into()));
            let url = arg(a, "url").ok_or("--url is required")?;
            if let Some(why) = eri_sync_fs::http::plain_http_refused(&url) {
                return Err(why);
            }
            let c = Config {
                url,
                space: arg(a, "space").ok_or("--space is required")?,
                token,
                token_keychain: keychain,
                token_external: false,
                device,
                first_sync: flag(a, "adopt"),
                case_insensitive: flag(a, "case-insensitive") || cfg!(target_os = "macos"),
                ca_file: arg(a, "ca-file"),
                ignore: ignore_arg(a),
                settle_secs: arg(a, "settle-secs").and_then(|v| v.parse().ok()),
                folder: arg(a, "folder"),
                folder_id: None,
                direction: arg(a, "direction"),
            };
            c.direction()?; // refuse an unknown word at setup
            let mut c = c;
            let ca = c
                .ca_file
                .as_ref()
                .map(std::fs::read)
                .transpose()
                .map_err(|e| e.to_string())?;
            resolve_folder(&mut c, ca.as_deref())?;
            init(&p, &c)?;
            let st = if p.external {
                format!(" --state-dir {}", p.area.display())
            } else {
                String::new()
            };
            println!(
                "{} is ready; run `eri-sync once --dir {}{st}`",
                p.dir.display(),
                p.dir.display()
            );
            Ok(ExitCode::SUCCESS)
        }
        "once" | "watch" => {
            let p = place(a)?;
            let d = p.dir.clone();
            // ONE watch per folder, for the life of the process: a second one says so and stops at once
            let _watching = if cmd == "watch" {
                match watch_lock(&p.area) {
                    Ok(l) => Some(l),
                    Err(e) if e.starts_with(ALREADY_WATCHING) => {
                        eprintln!("eri-sync: {e}");
                        return Ok(ExitCode::from(EXIT_ALREADY_WATCHING));
                    }
                    Err(e) => return Err(e),
                }
            } else {
                None
            };
            let answer = mass_answer(a)?;
            if cmd == "watch" && answer.is_some() {
                // an answer is for the set a person looked at, once: a watch would carry it into every later pass
                return Err("answers for a held set go to `once`, not to `watch`".into());
            }
            let answered = answer.is_some();
            let mut s = Session::open(&p, answer)?;
            let rounds = arg(a, "rounds").and_then(|v| v.parse().ok()).unwrap_or(40);
            if cmd == "watch" {
                let every = arg(a, "interval")
                    .and_then(|v| v.parse().ok())
                    .unwrap_or(10);
                let (tx, rx) = std::sync::mpsc::channel();
                // an accelerator only: without it (or after it fails) the interval is the whole story
                let _events = if flag(a, "no-events") {
                    None
                } else {
                    eri_sync_watch::watch(&d, eri_sync_fs::dirfs::AREA, tx)
                        .map_err(|e| eprintln!("eri-sync: {e}"))
                        .ok()
                };
                // rounds in a row that got nowhere (server unreachable, refused, unreadable, guard): the pause grows
                let mut failures = 0u32;
                loop {
                    if s.take_reopen() {
                        s = Session::open(&p, None)?;
                    }
                    let round = s.sync_once(rounds);
                    failures = if matches!(&round, Ok(o) if !o.last.net_error
                        && !o.last.root_missing
                        && !o.last.revoked
                        && o.last.guard.is_none())
                    {
                        0
                    } else {
                        failures.saturating_add(1)
                    };
                    match round {
                        Ok(o) if o.last.net_error => {
                            eprintln!("eri-sync: the server is not reachable, trying again")
                        }
                        Ok(o) if o.last.root_missing => eprintln!(
                            "eri-sync: {} has no .eri-root: nothing is synced",
                            d.display()
                        ),
                        Ok(o) if o.last.revoked => {
                            eprintln!("eri-sync: this space is no longer visible to this device")
                        }
                        Ok(o) if o.last.guard.is_some() => {
                            eprintln!("eri-sync: {}", o.last.guard.unwrap_or_default())
                        }
                        Ok(_) => {}
                        Err(e) if e.starts_with(VOLUME_LOST) => {
                            eprintln!("eri-sync: {e}");
                            return Ok(ExitCode::from(EXIT_VOLUME_LOST));
                        }
                        Err(e) => eprintln!("eri-sync: {e}"),
                    }
                    if failures > 0 {
                        // events do not shorten a backoff: whatever they would wake up is failing anyway
                        wait(backoff_secs(every, failures));
                        while rx.try_recv().is_ok() {}
                    } else if _events.is_some() {
                        // a burst of writes (a copy, a save) is let to settle, then the folder is looked at
                        if let Ok(()) = rx.recv_timeout(std::time::Duration::from_secs(every)) {
                            wait(1);
                            while rx.try_recv().is_ok() {}
                        }
                    } else {
                        wait(every);
                    }
                }
            }
            let o = match s.sync_once(rounds) {
                Err(e) if e.starts_with(VOLUME_LOST) => {
                    eprintln!("eri-sync: {e}");
                    return Ok(ExitCode::from(EXIT_VOLUME_LOST));
                }
                o => o?,
            };
            let r = &o.last;
            println!(
                "rounds={} converged={} quarantined={} blocked={}",
                o.rounds,
                o.converged,
                r.quarantined,
                r.blocked.len()
            );
            for (p, why) in &r.blocked {
                println!("blocked {p}: {why}");
            }
            if let Some(ans) = s.mass_answer(&o) {
                println!("answer {} {}: {}", ans.action, ans.digest, ans.result);
            }
            if let Some(g) = &r.guard {
                eprintln!("{g}");
                return Ok(ExitCode::from(
                    if answered && o.mass_applied.is_none() && r.mass.is_some() {
                        8
                    } else {
                        5
                    },
                ));
            }
            Ok(ExitCode::from(if r.root_missing {
                3
            } else if r.revoked {
                4
            } else if o.converged {
                0
            } else {
                2
            }))
        }
        "status" if flag(a, "json") => {
            let p = place(a)?;
            let st = read_status(&p.area).unwrap_or_default();
            let st = if st.version == 0 {
                eri_sync_fs::app::StatusFile {
                    version: 1,
                    state: "never".into(),
                    ..st
                }
            } else {
                st
            };
            println!("{}", serde_json::to_string(&st).map_err(|e| e.to_string())?);
            Ok(ExitCode::SUCCESS)
        }
        "status" => {
            let p = place(a)?;
            let s = Session::open(&p, None)?;
            let c = load_config(&p.area)?;
            println!(
                "space {} at {} (device {}), cursor {:?}, {} items known",
                c.space,
                c.url,
                c.device,
                s.engine.st.cursor,
                s.engine.st.base.len()
            );
            for (p, q) in &s.engine.st.quarantine {
                println!("quarantined {p}: {}", q.why);
            }
            Ok(ExitCode::SUCCESS)
        }
        "rebind" => {
            let p = place(a)?;
            rebind(&p)?;
            println!(
                "{} is now the folder this state belongs to",
                p.dir.display()
            );
            Ok(ExitCode::SUCCESS)
        }
        "release" => {
            let p = place(a)?;
            let path = a.last().cloned().ok_or("PATH is required")?;
            let mut s = Session::open(&p, None)?;
            if s.release(&path)? {
                println!("released {path}: the next sync uploads it");
                Ok(ExitCode::SUCCESS)
            } else {
                Err(format!("{path} is not quarantined"))
            }
        }
        "release-mount" => {
            let p = place(a)?;
            let path = positional(a).ok_or("FOLDER is required")?;
            let mut s = Session::open(&p, false)?;
            match s.release_mount(&path, flag(a, "confirm-delete"))? {
                MountRelease::NotHeld => Err(format!(
                    "{path} is not held as a mount point nor as suspiciously empty: nothing changed"
                )),
                MountRelease::StillMounted => {
                    println!("{path}: still mounted: nothing changed (a mounted volume is never synced)");
                    Ok(ExitCode::SUCCESS)
                }
                MountRelease::NeedsConfirm { missing } => {
                    println!(
                        "{path} is held as a mount point. Releasing it makes it an ordinary folder: the {missing} file(s) the \
                         server holds under it that are not in it now will be DELETED on the server (kept in its trash). \
                         Nothing changed. To do it: eri-sync release-mount --dir D {path} --confirm-delete"
                    );
                    Ok(ExitCode::from(2))
                }
                MountRelease::Released { missing } => {
                    println!(
                        "released {path}: an ordinary folder from the next sync on; {missing} file(s) missing in it will be \
                         deleted on the server"
                    );
                    Ok(ExitCode::SUCCESS)
                }
            }
        }
        _ => {
            Err("usage: eri-sync init|once|watch|status|release|release-mount (see the header of main.rs)".into())
        }
    }
}

fn main() -> ExitCode {
    let a: Vec<String> = std::env::args().skip(1).collect();
    match run(&a) {
        Ok(c) => c,
        Err(e) => {
            eprintln!("eri-sync: {e}");
            ExitCode::from(1)
        }
    }
}

/// The pause of `watch` after `failures` rounds in a row that got nowhere: `every`, doubled each time, at most 15 minutes
/// (and never below `every`, whatever the interval asked for).
fn backoff_secs(every: u64, failures: u32) -> u64 {
    const CAP: u64 = 900;
    let every = every.max(1);
    every
        .saturating_mul(1u64 << failures.saturating_sub(1).min(16))
        .min(CAP.max(every))
}

#[cfg(test)]
mod tests {
    use super::backoff_secs;

    #[test]
    fn the_pause_doubles_and_stops_at_the_cap() {
        let p: Vec<u64> = (1..=9).map(|f| backoff_secs(10, f)).collect();
        assert_eq!(p, [10, 20, 40, 80, 160, 320, 640, 900, 900]);
        assert_eq!(backoff_secs(10, u32::MAX), 900);
        assert_eq!(backoff_secs(0, 3), 4);
        assert_eq!(backoff_secs(2000, 5), 2000);
    }
}
