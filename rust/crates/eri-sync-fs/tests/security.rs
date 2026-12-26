// SPDX-License-Identifier: MPL-2.0
//! The device token out of the config file (Keychain) and the refusal of plain http:// to other hosts. Invented data; the
//! Keychain is a stand-in script (`ERI_SYNC_SECURITY_BIN`), so this runs everywhere.

use eri_sync_fs::http::{HttpTransport, plain_http_refused};
use std::path::{Path, PathBuf};
use std::process::Command;

const SYNC: &str = env!("CARGO_BIN_EXE_eri-sync");

fn scratch(name: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("eri-sync-sec-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d
}

/// A `security` that answers `find-generic-password ... -w` with a fixed token for one account only.
fn fake_security(dir: &Path, account: &str, token: &str) -> PathBuf {
    use std::os::unix::fs::PermissionsExt;
    let p = dir.join("security");
    std::fs::write(
        &p,
        format!(
            "#!/bin/sh\n[ \"$1\" = find-generic-password ] || exit 2\nwhile [ $# -gt 0 ]; do [ \"$1\" = -a ] && a=\"$2\"; shift; done\n[ \"$a\" = \"{account}\" ] && echo \"{token}\" && exit 0\nexit 44\n"
        ),
    )
    .unwrap();
    std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o755)).unwrap();
    p
}

fn init(dir: &Path, url: &str, extra: &[&str], sec: Option<&Path>) -> std::process::Output {
    let mut c = Command::new(SYNC);
    c.args(["init", "--dir"])
        .arg(dir)
        .args(["--url", url, "--space", "docs", "--device", "mac-a"])
        .args(extra);
    if let Some(s) = sec {
        c.env("ERI_SYNC_SECURITY_BIN", s);
    }
    c.output().unwrap()
}

#[test]
fn plain_http_is_for_this_machine_only() {
    for ok in [
        "https://files.example.org",
        "http://127.0.0.1:8795",
        "http://localhost:8795/",
        "http://[::1]:8795",
        "http://127.1.2.3",
        "http://LOCALHOST",
    ] {
        assert!(plain_http_refused(ok).is_none(), "{ok}");
    }
    for bad in [
        "http://files.example.org",
        "http://192.168.1.10:8795",
        "http://10.0.0.2",
        "http://[fe80::1]:80",
        "http://localhost.example.org",
        "http://user@files.example.org:80/x",
        "http://127.0.0.1.example.org",
    ] {
        assert!(plain_http_refused(bad).is_some(), "{bad}");
    }
    assert!(HttpTransport::new("http://files.example.org", "docs", "t").is_err());
    assert!(HttpTransport::new("http://127.0.0.1:1", "docs", "t").is_ok());
}

#[test]
fn init_refuses_plain_http_to_another_host() {
    let d = scratch("http");
    let tok = d.join("tok");
    std::fs::write(&tok, "erif_secret\n").unwrap();
    let out = init(
        &d.join("f"),
        "http://files.example.org:8795",
        &["--token-file", tok.to_str().unwrap()],
        None,
    );
    assert!(!out.status.success());
    assert!(String::from_utf8_lossy(&out.stderr).contains("http://"));
    assert!(!d.join("f/.eri-sync/config.json").exists());
}

#[test]
fn the_token_can_live_in_the_keychain_and_not_in_the_file() {
    let d = scratch("kc");
    let sec = fake_security(&d, "sync-1", "erif_from_keychain");
    let out = init(
        &d.join("f"),
        "https://files.example.org",
        &["--token-keychain-account", "sync-1"],
        Some(&sec),
    );
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let cfg = std::fs::read_to_string(d.join("f/.eri-sync/config.json")).unwrap();
    assert!(!cfg.contains("erif_from_keychain"), "{cfg}");
    assert!(
        cfg.contains("\"account\": \"sync-1\"") && cfg.contains("ERI Files"),
        "{cfg}"
    );
    // and a command that opens the folder reads it from the Keychain: with the stand-in gone it fails by naming the Keychain
    let st = Command::new(SYNC)
        .args(["once", "--dir"])
        .arg(d.join("f"))
        .env("ERI_SYNC_SECURITY_BIN", "/nonexistent/security")
        .output()
        .unwrap();
    assert!(!st.status.success());
    assert!(
        String::from_utf8_lossy(&st.stderr).contains("Keychain"),
        "{}",
        String::from_utf8_lossy(&st.stderr)
    );
}

#[test]
fn init_with_a_keychain_item_that_is_not_there_is_refused() {
    let d = scratch("kc-missing");
    let sec = fake_security(&d, "sync-1", "x");
    let out = init(
        &d.join("f"),
        "https://files.example.org",
        &["--token-keychain-account", "other"],
        Some(&sec),
    );
    assert!(!out.status.success());
    assert!(!d.join("f/.eri-sync/config.json").exists());
}

#[test]
fn a_file_with_the_token_in_it_still_works() {
    let d = scratch("file");
    let tok = d.join("tok");
    std::fs::write(&tok, "erif_in_file\n").unwrap();
    let out = init(
        &d.join("f"),
        "https://files.example.org",
        &["--token-file", tok.to_str().unwrap()],
        None,
    );
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    assert!(
        std::fs::read_to_string(d.join("f/.eri-sync/config.json"))
            .unwrap()
            .contains("erif_in_file")
    );
}
