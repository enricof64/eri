// SPDX-License-Identifier: MPL-2.0
//! `eri-files-hostro`: the read-only server view of ERI Files (spec 992).
//!
//!     eri-files-hostro serve              run the helper (ERI_FILES_HOSTRO_* variables, docs/dev/eri-files.md)
//!     eri-files-hostro hash-token         read the owner token on stdin, print its SHA-256 (what the config holds)
//!     eri-files-hostro totp-uri           print the otpauth:// URI of the configured second factor
//!     eri-files-hostro audit-verify FILE  re-compute the hash chain of an audit log
//!
//! It never writes to the trees it shows: the only file it writes is its audit log.

use eri_config::{Env, get, get_or, secret};
use eri_files_hostro::api::{Hostro, router};
use eri_files_hostro::authn::{self, Gate};
use eri_files_hostro::policy::Policy;
use std::io::Read;
use std::net::SocketAddr;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

fn main() -> ExitCode {
    let a: Vec<String> = std::env::args().skip(1).collect();
    match run(&a) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("eri-files-hostro: {e}");
            ExitCode::from(1)
        }
    }
}

fn secret_of(name: &str) -> Result<String, String> {
    secret(&Env, name)
        .map_err(|e| e.to_string())?
        .ok_or_else(|| format!("{name} (or {name}_FILE) is required"))
}

fn totp_secret() -> Result<Vec<u8>, String> {
    let s = secret_of("ERI_FILES_HOSTRO_TOTP_SECRET")?;
    let b = authn::unhex(&s).ok_or("ERI_FILES_HOSTRO_TOTP_SECRET must be hex")?;
    if b.len() < 16 {
        return Err(
            "ERI_FILES_HOSTRO_TOTP_SECRET must be at least 16 bytes (32 hex characters)".into(),
        );
    }
    Ok(b)
}

/// The real uid of this process (no unsafe: /proc).
fn uid() -> Option<u32> {
    std::fs::read_to_string("/proc/self/status")
        .ok()?
        .lines()
        .find_map(|l| l.strip_prefix("Uid:"))
        .and_then(|r| r.split_whitespace().next()?.parse().ok())
}

fn run(a: &[String]) -> Result<(), String> {
    match a.first().map(String::as_str).unwrap_or_default() {
        "hash-token" => {
            let mut t = String::new();
            std::io::stdin()
                .read_to_string(&mut t)
                .map_err(|e| e.to_string())?;
            println!("{}", authn::hex(&authn::sha256(t.trim().as_bytes())));
            Ok(())
        }
        "totp-uri" => {
            println!("{}", authn::otpauth_uri(&totp_secret()?));
            Ok(())
        }
        "audit-verify" => {
            let f = a.get(1).ok_or("audit-verify needs a file")?;
            let n = eri_files_hostro::audit::verify_file(&PathBuf::from(f))?;
            println!("audit chain ok: {n} lines");
            Ok(())
        }
        "serve" => serve(),
        _ => {
            Err("usage: eri-files-hostro serve | hash-token | totp-uri | audit-verify FILE".into())
        }
    }
}

fn serve() -> Result<(), String> {
    let pol_path =
        get(&Env, "ERI_FILES_HOSTRO_POLICY").ok_or("ERI_FILES_HOSTRO_POLICY is required")?;
    let text = std::fs::read_to_string(&pol_path).map_err(|e| format!("policy: {e}"))?;
    let policy = Policy::parse(&text)?;
    if uid() == Some(0) && !policy.allow_root {
        return Err("refusing to run as root (spec 992.5): run as an unprivileged user, or set allow_root in the policy".into());
    }
    let owner = secret_of("ERI_FILES_HOSTRO_OWNER_SHA256")?;
    let owner: [u8; 32] = authn::unhex(&owner)
        .and_then(|v| <[u8; 32]>::try_from(v).ok())
        .ok_or("ERI_FILES_HOSTRO_OWNER_SHA256 must be 64 hex characters (use `hash-token`)")?;
    let gate = Gate::new(
        owner,
        totp_secret()?,
        Duration::from_secs(policy.limits.session_ttl_seconds),
    );
    let audit_path = PathBuf::from(
        get(&Env, "ERI_FILES_HOSTRO_AUDIT_FILE")
            .ok_or("ERI_FILES_HOSTRO_AUDIT_FILE is required")?,
    );
    let listen: SocketAddr = get_or(&Env, "ERI_FILES_HOSTRO_LISTEN", "127.0.0.1:8797")
        .parse()
        .map_err(|_| "ERI_FILES_HOSTRO_LISTEN must be host:port")?;
    let app = Arc::new(Hostro::new(policy, gate, audit_path)?);
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .map_err(|e| e.to_string())?;
    rt.block_on(async move {
        let l = tokio::net::TcpListener::bind(listen)
            .await
            .map_err(|e| format!("listen: {e}"))?;
        let addr = l.local_addr().map_err(|e| e.to_string())?;
        println!("listening {addr}");
        axum::serve(
            l,
            router(app).into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
        .map_err(|e| e.to_string())
    })
}
