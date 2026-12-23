// SPDX-License-Identifier: MPL-2.0
//! `eri-import-fetch`: read an external source and write a private bundle. READ-ONLY by construction: the verbs come from
//! `eri_pim_import::transport::Method` (GET, PROPFIND, REPORT). It never touches the database; `eri-pim import` (which has no
//! network) reads the bundle.
//!
//! ```text
//! eri-import-fetch dav --source-id ID --base http://host:port --start /dav/ --user NAME --out bundle-dav.json
//!     password: ERI_IMPORT_PASSWORD or ERI_IMPORT_PASSWORD_FILE (never an argument: arguments are visible to other users)
//! eri-import-fetch crm --source-id ID --base http://host:port --out bundle-crm.json
//!     token:    ERI_IMPORT_TOKEN or ERI_IMPORT_TOKEN_FILE
//! ```
//!
//! The bundle is personal data: it is written with mode 0600 and the runbook says to delete it after the run. The tool prints
//! counts and nothing else (no name, no address, no path of the source).

use eri_config::Env;
use eri_connect_http::HttpTransport;
use eri_pim_import::bundle::Bundle;
use eri_pim_import::crm::CrmConnector;
use eri_pim_import::dav::DavConnector;
use eri_pim_import::transport::Auth;
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::process::ExitCode;

fn arg(args: &[String], name: &str) -> Option<String> {
    args.iter()
        .position(|a| a == name)
        .and_then(|i| args.get(i + 1))
        .cloned()
}

fn now() -> String {
    let secs = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs());
    chrono::DateTime::from_timestamp(secs as i64, 0).map_or_else(
        || "1970-01-01T00:00:00Z".into(),
        |d| d.format("%Y-%m-%dT%H:%M:%SZ").to_string(),
    )
}

fn run(args: &[String]) -> Result<(), String> {
    let kind = args
        .first()
        .map(String::as_str)
        .ok_or("usage: eri-import-fetch dav|crm --source-id ID --base URL ... --out FILE")?;
    let source_id = arg(args, "--source-id").ok_or("--source-id is required")?;
    let base = arg(args, "--base").ok_or("--base is required")?;
    let out = arg(args, "--out").ok_or("--out is required")?;
    let t = HttpTransport::default();
    let bundle: Bundle = match kind {
        "dav" => {
            let secret =
                eri_config::secret(&Env, "ERI_IMPORT_PASSWORD").map_err(|e| e.to_string())?;
            let auth = match (arg(args, "--user"), secret) {
                (Some(user), Some(pass)) => Auth::Basic { user, pass },
                (None, None) => Auth::None,
                _ => return Err("give both --user and the password variable, or neither".into()),
            };
            DavConnector {
                source_id,
                base,
                start: arg(args, "--start").unwrap_or_else(|| "/".into()),
                auth,
            }
            .pull(&t, &now())
            .map_err(|e| e.to_string())?
        }
        "crm" => {
            let token = eri_config::secret(&Env, "ERI_IMPORT_TOKEN")
                .map_err(|e| e.to_string())?
                .ok_or("ERI_IMPORT_TOKEN (or _FILE) is not set")?;
            CrmConnector {
                source_id,
                base,
                auth: Auth::Bearer(token),
            }
            .pull(&t, &now())
            .map_err(|e| e.to_string())?
        }
        _ => return Err("the source kind is `dav` or `crm`".into()),
    };
    let json = serde_json::to_vec(&bundle).map_err(|_| "cannot encode the bundle".to_string())?;
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&out)
        .map_err(|_| "cannot create the output file (it must not exist)".to_string())?;
    f.write_all(&json)
        .map_err(|_| "cannot write the bundle".to_string())?;
    let items: usize = bundle.collections.iter().map(|c| c.items.len()).sum();
    println!(
        "bundle written: {} collections, {items} resources, {} people, skipped {:?}",
        bundle.collections.len(),
        bundle.people.len(),
        bundle.skipped
    );
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-import-fetch: {e}");
            ExitCode::FAILURE
        }
    }
}
