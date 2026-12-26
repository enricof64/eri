// SPDX-License-Identifier: MPL-2.0
//! The start-up self-check: the gateway looks at the sandbox it was given and refuses to start (or says so loudly) when it is not the
//! one the publication profile asks for (docs/dev/public-exposure.md, section 3). The decision is a pure function of a set of facts, so
//! it is tested without being root, without a container and without touching the process.
//!
//! Only NAMES of environment variables are ever reported, never values.

use crate::config::Config;
use std::path::Path;

/// `ERI_SHARE_SELF_CHECK`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Mode {
    /// Refuse to start on a serious finding (the default).
    Enforce,
    /// Report everything, start anyway.
    Warn,
    Off,
}

impl Mode {
    pub fn parse(s: Option<&str>) -> Result<Mode, String> {
        match s.map(str::trim).filter(|s| !s.is_empty()) {
            None | Some("enforce") => Ok(Mode::Enforce),
            Some("warn") => Ok(Mode::Warn),
            Some("off") => Ok(Mode::Off),
            Some(o) => Err(format!(
                "ERI_SHARE_SELF_CHECK: `{o}` is not enforce, warn or off"
            )),
        }
    }
}

/// What was observed about the process and its surroundings.
#[derive(Clone, Debug, Default)]
pub struct Facts {
    pub uid: u32,
    /// The bundle area accepts a new file.
    pub bundles_writable: bool,
    /// Names of the environment variables (never the values).
    pub env_names: Vec<String>,
    /// A container-runtime socket is visible in the file system.
    pub runtime_socket: Option<String>,
    /// Effective capabilities, from `/proc/self/status`.
    pub cap_eff: Option<u64>,
    pub no_new_privs: Option<bool>,
    /// `Seccomp:` 0 = none, 1 = strict, 2 = filter.
    pub seccomp: Option<u8>,
    /// The root file system accepts a new file.
    pub rootfs_writable: bool,
}

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Report {
    /// Findings that stop the start in `enforce` mode.
    pub fatal: Vec<String>,
    pub warn: Vec<String>,
}

/// Names the gateway or its runtime legitimately has. Everything else in the environment is a finding.
const ENV_OK: &[&str] = &[
    "PATH",
    "HOME",
    "HOSTNAME",
    "TZ",
    "LANG",
    "LC_ALL",
    "USER",
    "PWD",
    "SHLVL",
    "TERM",
    "_",
    "ERI_LOG_LEVEL",
    "RUST_LOG",
    "RUST_BACKTRACE",
    "RUST_LIB_BACKTRACE",
    "NO_COLOR",
    "container",
];

fn secret_like(name: &str) -> bool {
    let n = name.to_ascii_uppercase();
    [
        "TOKEN",
        "SECRET",
        "PASSWORD",
        "PASSWD",
        "PASS_",
        "KEY",
        "CREDENTIAL",
        "DSN",
        "DATABASE",
        "AUTH",
        "COOKIE",
        "SIGNING",
        "PRIVATE",
        "DOCKER_HOST",
        "_URL",
        "_URI",
    ]
    .iter()
    .any(|w| n.contains(w))
}

pub fn evaluate(f: &Facts) -> Report {
    let mut r = Report::default();
    if f.uid == 0 {
        r.fatal.push(
            "running as root (uid 0): run it under its own non-root uid (the image sets one)"
                .into(),
        );
    }
    if f.bundles_writable {
        r.fatal.push(
            "the bundle area is writable: mount it read-only, a gateway that can write there can publish"
                .into(),
        );
    }
    if let Some(s) = &f.runtime_socket {
        r.fatal.push(format!(
            "a container-runtime socket is visible ({s}): the public gateway must never see one"
        ));
    }
    let mut foreign: Vec<&str> = f
        .env_names
        .iter()
        .map(String::as_str)
        .filter(|n| !n.starts_with("ERI_SHARE_") && !ENV_OK.contains(n))
        .collect();
    foreign.sort_unstable();
    let (secret, other): (Vec<&str>, Vec<&str>) = foreign.iter().partition(|n| secret_like(n));
    if !secret.is_empty() {
        r.fatal.push(format!(
            "environment variables of another service (names only): {}. The gateway holds no credential of anything else",
            secret.join(", ")
        ));
    }
    if !other.is_empty() {
        r.warn.push(format!(
            "unexpected environment variables (names only): {}",
            other.join(", ")
        ));
    }
    if f.rootfs_writable {
        r.warn
            .push("the root file system is writable: run with read_only: true".into());
    }
    match f.cap_eff {
        Some(0) | None => {}
        Some(c) => r.warn.push(format!(
            "the process has capabilities (CapEff={c:x}): run with cap_drop: [ALL]"
        )),
    }
    if f.no_new_privs == Some(false) {
        r.warn
            .push("no-new-privileges is not set: add security_opt no-new-privileges:true".into());
    }
    if f.seccomp == Some(0) {
        r.warn
            .push("no seccomp filter is active: do not run with seccomp unconfined".into());
    }
    r
}

fn status_field<'a>(status: &'a str, key: &str) -> Option<&'a str> {
    status
        .lines()
        .find_map(|l| l.strip_prefix(key))
        .map(str::trim)
}

/// Fill the facts that come from `/proc/self/status` text.
pub fn from_status(f: &mut Facts, status: &str) {
    f.cap_eff = status_field(status, "CapEff:").and_then(|v| u64::from_str_radix(v, 16).ok());
    f.no_new_privs = status_field(status, "NoNewPrivs:").map(|v| v == "1");
    f.seccomp = status_field(status, "Seccomp:").and_then(|v| v.parse().ok());
}

const SOCKETS: &[&str] = &[
    "/var/run/docker.sock",
    "/run/docker.sock",
    "/var/run/podman/podman.sock",
    "/run/podman/podman.sock",
    "/run/containerd/containerd.sock",
];

/// Look at the real process.
pub fn observe(cfg: &Config) -> Facts {
    use std::os::unix::fs::MetadataExt;
    let mut f = Facts {
        uid: std::fs::metadata("/proc/self").map_or(u32::MAX, |m| m.uid()),
        bundles_writable: crate::bundle::writable(&cfg.bundles),
        env_names: std::env::vars_os()
            .map(|(k, _)| k.to_string_lossy().into_owned())
            .collect(),
        runtime_socket: SOCKETS
            .iter()
            .find(|p| std::fs::symlink_metadata(p).is_ok())
            .map(|p| (*p).to_owned()),
        ..Facts::default()
    };
    if let Ok(s) = std::fs::read_to_string("/proc/self/status") {
        from_status(&mut f, &s);
    }
    // a file name that cannot clash with anything; removed at once
    let probe = Path::new("/").join(format!(".eri-share-selfcheck-{}", std::process::id()));
    f.rootfs_writable = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&probe)
        .map(|_| {
            let _ = std::fs::remove_file(&probe);
        })
        .is_ok();
    f
}

/// `Err` with the reasons when the start must be refused.
pub fn run(cfg: &Config) -> Result<(), String> {
    if cfg.self_check == Mode::Off {
        return Ok(());
    }
    // the test hook of the older switch: it lets a tmpfs stand in for the read-only area, and nothing else
    let mut f = observe(cfg);
    if cfg.allow_writable_bundles {
        f.bundles_writable = false;
    }
    let r = evaluate(&f);
    for w in &r.warn {
        eri_obs::tracing::warn!("self-check: {w}");
    }
    for x in &r.fatal {
        if cfg.self_check == Mode::Enforce {
            eri_obs::tracing::error!("self-check: {x}");
        } else {
            eri_obs::tracing::warn!("self-check (ignored in warn mode): {x}");
        }
    }
    if cfg.self_check == Mode::Enforce && !r.fatal.is_empty() {
        return Err(format!(
            "refusing to start, the sandbox is not the one the publication profile asks for: {} (ERI_SHARE_SELF_CHECK=warn to start anyway)",
            r.fatal.join("; ")
        ));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sane() -> Facts {
        Facts {
            uid: 10002,
            env_names: ["PATH", "HOSTNAME", "ERI_SHARE_BUNDLES", "ERI_SHARE_STATE"]
                .map(String::from)
                .to_vec(),
            cap_eff: Some(0),
            no_new_privs: Some(true),
            seccomp: Some(2),
            ..Facts::default()
        }
    }

    #[test]
    fn the_profile_passes() {
        assert_eq!(evaluate(&sane()), Report::default());
    }

    #[test]
    fn each_serious_finding_is_fatal_and_named() {
        let mut f = sane();
        f.uid = 0;
        assert_eq!(evaluate(&f).fatal.len(), 1);
        let mut f = sane();
        f.bundles_writable = true;
        assert!(evaluate(&f).fatal[0].contains("read-only"));
        let mut f = sane();
        f.runtime_socket = Some("/var/run/docker.sock".into());
        assert!(evaluate(&f).fatal[0].contains("docker.sock"));
        let mut f = sane();
        f.env_names.extend(
            [
                "LITELLM_API_KEY",
                "POSTGRES_PASSWORD",
                "ERI_FILES_TOKEN",
                "DOCKER_HOST",
            ]
            .map(String::from),
        );
        let r = evaluate(&f);
        assert_eq!(r.fatal.len(), 1);
        for n in [
            "LITELLM_API_KEY",
            "POSTGRES_PASSWORD",
            "ERI_FILES_TOKEN",
            "DOCKER_HOST",
        ] {
            assert!(r.fatal[0].contains(n), "{n}");
        }
    }

    #[test]
    fn the_report_never_holds_a_value() {
        // only names are in the facts: nothing to leak by construction; a name that looks like a value is just a name
        let mut f = sane();
        f.env_names.push("API_KEY".into());
        let r = evaluate(&f);
        assert!(r.fatal[0].contains("API_KEY") && !r.fatal[0].contains('='));
    }

    #[test]
    fn softer_findings_only_warn() {
        let mut f = sane();
        f.rootfs_writable = true;
        f.cap_eff = Some(0xa80425fb);
        f.no_new_privs = Some(false);
        f.seccomp = Some(0);
        f.env_names.push("SOMETHING_ODD".into());
        let r = evaluate(&f);
        assert!(r.fatal.is_empty());
        assert_eq!(r.warn.len(), 5);
        assert!(r.warn.iter().any(|w| w.contains("SOMETHING_ODD")));
    }

    #[test]
    fn the_status_file_is_read() {
        let mut f = Facts::default();
        from_status(
            &mut f,
            "Name:\teri-share\nCapEff:\t0000000000000000\nNoNewPrivs:\t1\nSeccomp:\t2\n",
        );
        assert_eq!(
            (f.cap_eff, f.no_new_privs, f.seccomp),
            (Some(0), Some(true), Some(2))
        );
        let mut f = Facts::default();
        from_status(
            &mut f,
            "CapEff:\t00000000a80425fb\nNoNewPrivs:\t0\nSeccomp:\t0\n",
        );
        assert_eq!(
            (f.cap_eff, f.no_new_privs, f.seccomp),
            (Some(0xa80425fb), Some(false), Some(0))
        );
        let mut f = Facts::default();
        from_status(&mut f, "garbage");
        assert!(f.cap_eff.is_none() && f.no_new_privs.is_none());
    }

    #[test]
    fn modes() {
        assert_eq!(Mode::parse(None), Ok(Mode::Enforce));
        assert_eq!(Mode::parse(Some("warn")), Ok(Mode::Warn));
        assert_eq!(Mode::parse(Some("off")), Ok(Mode::Off));
        assert!(Mode::parse(Some("sure")).is_err());
    }
}
