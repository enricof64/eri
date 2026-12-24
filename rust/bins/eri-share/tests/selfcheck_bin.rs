// SPDX-License-Identifier: MPL-2.0
//! The real binary refuses to start in a sandbox that is not the profile's (docs/dev/public-exposure.md), and says why with names only.

use std::process::{Command, Output};

fn run(extra: &[(&str, &str)]) -> Output {
    // one directory per call: the tests run in parallel and the writability probe creates a file in it
    static N: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
    let dir = std::env::temp_dir().join(format!(
        "erish-sc-{}-{}",
        std::process::id(),
        N.fetch_add(1, std::sync::atomic::Ordering::SeqCst)
    ));
    std::fs::create_dir_all(dir.join("bundles")).unwrap();
    std::fs::create_dir_all(dir.join("state")).unwrap();
    let mut c = Command::new(env!("CARGO_BIN_EXE_eri-share"));
    c.arg("serve")
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("ERI_SHARE_BUNDLES", dir.join("bundles"))
        .env("ERI_SHARE_STATE", dir.join("state"))
        // an unprivileged port nobody else uses in the test (the process is killed before it matters)
        .env("ERI_SHARE_LISTEN", "127.0.0.1:0");
    for (k, v) in extra {
        c.env(k, v);
    }
    c.output().unwrap()
}

fn is_root() -> bool {
    use std::os::unix::fs::MetadataExt;
    std::fs::metadata("/proc/self").is_ok_and(|m| m.uid() == 0)
}

#[test]
fn the_environment_of_another_service_stops_the_start_and_is_never_echoed() {
    let o = run(&[
        ("LITELLM_API_KEY", "sk-this-value-must-not-appear"),
        ("ERI_SHARE_ALLOW_WRITABLE_BUNDLES", "1"),
    ]);
    let text = format!(
        "{}{}",
        String::from_utf8_lossy(&o.stdout),
        String::from_utf8_lossy(&o.stderr)
    );
    assert_eq!(o.status.code(), Some(1), "{text}");
    assert!(text.contains("LITELLM_API_KEY"), "{text}");
    assert!(!text.contains("this-value-must-not-appear"), "{text}");
}

#[test]
fn running_as_root_or_on_a_writable_area_is_refused_unless_told_otherwise() {
    // a writable directory stands in for the area: the refusal holds whoever runs the test
    let o = run(&[]);
    let text = String::from_utf8_lossy(&o.stderr).into_owned();
    assert_eq!(o.status.code(), Some(1), "{text}");
    assert!(text.contains("writable"), "{text}");
    if is_root() {
        assert!(text.contains("uid 0"), "{text}");
    }
}

#[test]
fn off_and_a_wrong_value() {
    let o = run(&[("ERI_SHARE_SELF_CHECK", "sure")]);
    assert_eq!(o.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&o.stderr).contains("ERI_SHARE_SELF_CHECK"));
}
