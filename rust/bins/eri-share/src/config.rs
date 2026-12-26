// SPDX-License-Identifier: MPL-2.0
//! Settings, read once from the environment (`ERI_SHARE_*`). Nothing here names a host: the gateway never builds an absolute URL.

use eri_config::{Source, flag, get, get_or, list, parse_or};
use std::net::IpAddr;
use std::path::PathBuf;

#[derive(Clone, Debug)]
pub struct Config {
    pub listen: String,
    /// The published bundles (mounted read-only).
    pub bundles: PathBuf,
    /// The gateway's own writable directory: `events/`.
    pub state: PathBuf,
    /// The ONE header that carries the client address, read only when the TCP peer is a trusted proxy.
    pub client_ip_header: Option<String>,
    pub trusted_proxies: Vec<IpAddr>,
    /// Text of the abuse page (a contact line).
    pub contact: String,
    /// Event files: per share and for the whole directory.
    pub events_share_max: u64,
    pub events_total_max: u64,
    /// Wrong passwords from one client on one link before it is blocked for that link (`ERI_SHARE_LOCKOUT_ATTEMPTS`, default 10, 0 = off)
    /// and for how long (`ERI_SHARE_LOCKOUT_SECS`, default 3600).
    pub lockout_attempts: u32,
    pub lockout_secs: u64,
    pub max_zips: usize,
    pub max_streams: usize,
    pub session_secs: i64,
    pub verify_slots: usize,
    /// Seconds a client may take to send the request head (also the idle time of a kept-alive connection).
    pub header_timeout_secs: u64,
    /// Seconds a write may make no progress at all before the connection is dropped (a client that stopped reading).
    pub write_stall_secs: u64,
    /// Seconds to receive the (4 KiB at most) body of the one POST.
    pub body_timeout_secs: u64,
    /// Open connections, in all.
    pub max_conns: usize,
    /// What to do when the sandbox is not the one the publication profile asks for (`enforce`, `warn`, `off`).
    pub self_check: crate::selfcheck::Mode,
    /// Start even if the bundle directory is writable (tests only).
    pub allow_writable_bundles: bool,
}

impl Config {
    pub fn from_source(src: &(impl Source + ?Sized)) -> Result<Config, String> {
        let num = |k: &str, d: u64| parse_or(src, k, d).map_err(|e| e.to_string());
        let trusted_proxies = list(src, "ERI_SHARE_TRUSTED_PROXY")
            .iter()
            .map(|s| {
                s.parse::<IpAddr>()
                    .map_err(|_| format!("ERI_SHARE_TRUSTED_PROXY: bad address `{s}`"))
            })
            .collect::<Result<Vec<_>, _>>()?;
        let client_ip_header =
            get(src, "ERI_SHARE_CLIENT_IP_HEADER").map(|h| h.to_ascii_lowercase());
        if client_ip_header.is_some() && trusted_proxies.is_empty() {
            return Err("ERI_SHARE_CLIENT_IP_HEADER needs ERI_SHARE_TRUSTED_PROXY".into());
        }
        Ok(Config {
            listen: get_or(src, "ERI_SHARE_LISTEN", "0.0.0.0:8800"),
            bundles: PathBuf::from(get_or(src, "ERI_SHARE_BUNDLES", "/bundles")),
            state: PathBuf::from(get_or(src, "ERI_SHARE_STATE", "/state")),
            client_ip_header,
            trusted_proxies,
            contact: get_or(src, "ERI_SHARE_CONTACT", ""),
            events_share_max: num("ERI_SHARE_EVENTS_SHARE_MAX_KB", 4096)? * 1024,
            events_total_max: num("ERI_SHARE_EVENTS_TOTAL_MAX_MB", 256)? * 1024 * 1024,
            lockout_attempts: u32::try_from(num("ERI_SHARE_LOCKOUT_ATTEMPTS", 10)?).unwrap_or(10),
            lockout_secs: num("ERI_SHARE_LOCKOUT_SECS", 3600)?.clamp(60, 7 * 86_400),
            max_zips: usize::try_from(num("ERI_SHARE_MAX_ZIPS", 4)?).unwrap_or(4),
            max_streams: usize::try_from(num("ERI_SHARE_MAX_STREAMS", 32)?).unwrap_or(32),
            session_secs: i64::try_from(num("ERI_SHARE_SESSION_SECS", 7200)?)
                .unwrap_or(7200)
                .clamp(60, 86_400),
            verify_slots: usize::try_from(num("ERI_SHARE_VERIFY_SLOTS", 2)?)
                .unwrap_or(2)
                .clamp(1, 8),
            header_timeout_secs: num("ERI_SHARE_HEADER_TIMEOUT_SECS", 10)?.clamp(1, 120),
            write_stall_secs: num("ERI_SHARE_WRITE_STALL_SECS", 30)?.clamp(1, 600),
            body_timeout_secs: num("ERI_SHARE_BODY_TIMEOUT_SECS", 10)?.clamp(1, 120),
            max_conns: usize::try_from(num("ERI_SHARE_MAX_CONNS", 512)?)
                .unwrap_or(512)
                .clamp(8, 65_536),
            self_check: crate::selfcheck::Mode::parse(get(src, "ERI_SHARE_SELF_CHECK").as_deref())?,
            allow_writable_bundles: flag(src, "ERI_SHARE_ALLOW_WRITABLE_BUNDLES"),
        })
    }
}
