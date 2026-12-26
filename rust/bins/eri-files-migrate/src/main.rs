// SPDX-License-Identifier: MPL-2.0
//! The command line. Everything it prints is a count or a code: no names, no URLs, no secrets.

use eri_files_migrate::dest::Dest;
use eri_files_migrate::http::{Auth, Client};
use eri_files_migrate::mapping::{Mapping, Pattern};
use eri_files_migrate::names::NameRules;
use eri_files_migrate::pace::Quiet;
use eri_files_migrate::run::{Options, Report, run, verify};
use eri_files_migrate::source::Source;
use eri_files_migrate::state::State;
use std::path::PathBuf;
use std::process::ExitCode;

const USAGE: &str = "usage: eri-files-migrate <run|verify> --mapping FILE --state FILE [options]

  run       inventory and plan; with --apply also copy (without it nothing is written and the destination is not contacted)
  verify    counts against a fresh inventory, then a spot check read back from the destination

  --mapping FILE          the mapping of source folders to spaces (JSON, see docs/operate/files-migration.md)
  --state FILE            the state file (resume and idempotence; holds names, mode 0600)
  --source URL            the WebDAV folder to read              (or ERI_MIGRATE_SOURCE_URL)
  --dest URL              the ERI Files server                   (or ERI_MIGRATE_DEST_URL)
  --spool DIR             where a file waits between download and upload (default: the system temp dir)
  --apply                 really copy (the default is a dry run)
  --rate-mbit N           at most N megabit/s in each direction
  --quiet-hours HH:MM-HH:MM   do not copy in this window (local time); waits until it ends
  --max-files N           stop after N files (a pilot)
  --exclude PATTERN       one more exclusion (repeatable)
  --update                a source file that changed since its copy becomes a new version of it
  --keep-reserved         keep characters that Windows and macOS refuse in names
  --no-nfc                do not put names in Unicode NFC
  --retries N             attempts after a network failure, per file (default 2)
  --sample N | --full     verify: how many copied files to read back (default 50) or all
  --report-file FILE      per-path detail (names!), mode 0600
  --ca-file FILE          an extra certificate authority (PEM) for https
  --allow-plain-http      send the source password over http:// to another machine (refused by default; https or localhost needed)

A document manager instead of a WebDAV tree: `eri-files-migrate paperless --help`.

Secrets only through the environment or a file: ERI_MIGRATE_SOURCE_USER, ERI_MIGRATE_SOURCE_PASSWORD[_FILE],
ERI_MIGRATE_DEST_TOKEN[_FILE] (a device token, erif_...), ERI_MIGRATE_CA_FILE.";

fn fail(code: &str) -> ExitCode {
    eprintln!("error={code}");
    ExitCode::from(64)
}

fn main() -> ExitCode {
    let mut args = std::env::args().skip(1);
    if std::env::args().nth(1).as_deref() == Some("paperless") {
        return eri_files_migrate::paperless::cli(args.skip(1));
    }
    let Some(cmd) = args.next() else {
        eprintln!("{USAGE}");
        return ExitCode::from(64);
    };
    if cmd == "--help" || cmd == "-h" {
        println!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    let (mut mapping, mut state, mut source, mut dest, mut spool, mut report_file, mut ca) =
        (None, None, None, None, None, None, None);
    let mut opts = Options::default();
    let mut excludes: Vec<String> = Vec::new();
    let mut quiet = None;
    let mut allow_plain = false;
    while let Some(a) = args.next() {
        let mut val = |name: &str| args.next().ok_or_else(|| format!("missing_value_{name}"));
        let r: Result<(), String> = (|| {
            match a.as_str() {
                "--mapping" => mapping = Some(PathBuf::from(val("mapping")?)),
                "--state" => state = Some(PathBuf::from(val("state")?)),
                "--source" => source = Some(val("source")?),
                "--dest" => dest = Some(val("dest")?),
                "--spool" => spool = Some(PathBuf::from(val("spool")?)),
                "--report-file" => report_file = Some(PathBuf::from(val("report")?)),
                "--ca-file" => ca = Some(PathBuf::from(val("ca")?)),
                "--apply" => opts.apply = true,
                "--allow-plain-http" => allow_plain = true,
                "--update" => opts.update = true,
                "--full" => opts.full = true,
                "--keep-reserved" => opts.rules.portable = false,
                "--no-nfc" => opts.rules.nfc = false,
                "--exclude" => excludes.push(val("exclude")?),
                "--rate-mbit" => {
                    let n: f64 = val("rate")?.parse().map_err(|_| "bad_rate".to_owned())?;
                    opts.rate = (n * 125_000.0) as u64;
                }
                "--quiet-hours" => {
                    quiet = Some(Quiet::parse(&val("quiet")?).ok_or("bad_quiet_hours")?);
                }
                "--max-files" => {
                    opts.max_files = Some(val("max")?.parse().map_err(|_| "bad_max_files")?);
                }
                "--retries" => opts.retries = val("retries")?.parse().map_err(|_| "bad_retries")?,
                "--sample" => opts.sample = val("sample")?.parse().map_err(|_| "bad_sample")?,
                _ => return Err("unknown_option".into()),
            }
            Ok(())
        })();
        if let Err(c) = r {
            return fail(&c);
        }
    }
    opts.quiet = quiet;
    if let Some(s) = spool {
        opts.spool = s;
    }
    opts.report_file.clone_from(&report_file);
    let (Some(mapping), Some(state)) = (mapping, state) else {
        return fail("mapping_and_state_required");
    };
    let mut map = match Mapping::load(&mapping) {
        Ok(m) => m,
        Err(c) => return fail(&c),
    };
    for e in &excludes {
        map.exclude.push(Pattern::new(e));
    }
    let _ = NameRules::default();

    let env = eri_config::Env;
    let get = |k: &str| eri_config::get(&env, k);
    let ca_pem = match ca.or_else(|| get("ERI_MIGRATE_CA_FILE").map(PathBuf::from)) {
        Some(p) => match std::fs::read(&p) {
            Ok(b) => b,
            Err(_) => return fail("ca_unreadable"),
        },
        None => Vec::new(),
    };
    let Some(source) = source.or_else(|| get("ERI_MIGRATE_SOURCE_URL")) else {
        return fail("source_url_required");
    };
    let auth = match (
        get("ERI_MIGRATE_SOURCE_USER"),
        eri_config::secret(&env, "ERI_MIGRATE_SOURCE_PASSWORD"),
    ) {
        (_, Err(e)) => return fail(&format!("{}_unreadable", e.key.to_lowercase())),
        (Some(u), Ok(Some(p))) => Auth::basic(&u, &p),
        (None, Ok(None)) => Auth::None,
        _ => return fail("source_user_and_password_go_together"),
    };
    let src = match Client::new_allowing_plain(&source, auth, &ca_pem, allow_plain) {
        Ok(c) => Source::new(c),
        Err(e) => return fail(&format!("source_{}", e.0)),
    };
    let dest_url = dest.or_else(|| get("ERI_MIGRATE_DEST_URL"));
    let dst = match (
        &dest_url,
        eri_config::secret(&env, "ERI_MIGRATE_DEST_TOKEN"),
    ) {
        (_, Err(e)) => return fail(&format!("{}_unreadable", e.key.to_lowercase())),
        (Some(u), Ok(Some(t))) => {
            match Client::new_allowing_plain(u, Auth::bearer(&t), &ca_pem, allow_plain) {
                Ok(c) => Some(Dest::new(c)),
                Err(e) => return fail(&format!("dest_{}", e.0)),
            }
        }
        (None, _) | (_, Ok(None)) => None,
    };
    let write_state = cmd == "run" && opts.apply;
    let mut st = match State::open(&state, write_state) {
        Ok(s) => s,
        Err(c) => return fail(&c),
    };
    let mut rep = match Report::new(report_file.as_deref()) {
        Ok(r) => r,
        Err(c) => return fail(&c),
    };
    let result = match cmd.as_str() {
        "run" | "plan" => {
            if opts.apply && dst.is_none() {
                return fail("dest_url_and_token_required_with_apply");
            }
            run(&src, dst.as_ref(), &map, &mut st, &opts, &mut rep)
        }
        "verify" => match &dst {
            Some(d) => {
                verify(&src, d, &map, &st, &opts, &mut rep);
                Ok(())
            }
            None => Err("dest_url_and_token_required".to_owned()),
        },
        _ => Err("unknown_command".to_owned()),
    };
    println!(
        "mode={}",
        if cmd == "verify" {
            "verify"
        } else if opts.apply {
            "apply"
        } else {
            "dry-run"
        }
    );
    rep.print(&mut std::io::stdout());
    match result {
        Err(c) => fail(&c),
        Ok(()) if rep.problems() > 0 => ExitCode::from(2),
        Ok(()) => ExitCode::SUCCESS,
    }
}
