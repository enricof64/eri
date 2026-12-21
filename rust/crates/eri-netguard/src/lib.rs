// SPDX-License-Identifier: MPL-2.0
//! The network exit guard: "may this server connect to this address?".
//!
//! Three profiles reproduce, verdict for verdict, the Python copies that exist today
//! (`brain_core.netguard`, `browser_agent.netpolicy`, `brain_core.mail_check`); the cases they
//! all run are `shared/netguard-golden/cases.jsonl` and this crate's test reads the same file.
//! Where the copies differ the crate follows each of them (the differences are findings, listed in
//! `shared/netguard-golden/README.md`; none is unified here).
//!
//! - [`Profile::Outbound`]: connectors, MCP servers, `read_url`. Public unicast only, cloud
//!   metadata never, an allowlist of networks and host names for what a person configured.
//! - [`Profile::Browser`]: as outbound, plus the port: public addresses on `ports` (80, 443), a
//!   private destination only when allowed AND on a `private_ports` port.
//! - [`Profile::Mail`]: public only, loopback/link-local/reserved never, an operator list of
//!   private networks; the cloud-metadata addresses never, whatever the operator lists; no host-name
//!   allowlist, no port.
//!
//! The crate is pure: it reads no environment and opens no socket. A caller builds a [`Config`]
//! (`eri-config` reads the variables), resolves the name itself (or hands in a resolver) and connects
//! to the address that was vetted, never to the name again (DNS rebinding).
//!
//! The "public" test is the table of Python 3.14's `ipaddress` (special-purpose registry), copied
//! as data in `ip.rs`. `Ipv4Addr::is_global` of the standard library is not used: it is not the
//! same table and it is unstable.

mod ip;
mod url;

pub use ip::{Ip, Net};
pub use url::{Target, same_origin, vet_url};

use std::io;

/// Which copy of the decision to follow.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Profile {
    Outbound,
    Browser,
    Mail,
}

/// Why a destination was refused. The text never carries more than the address or the host.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Blocked {
    /// Malformed or empty URL, a scheme other than http(s), credentials, a fragment, a bad port, no host.
    Url(&'static str),
    /// Not an IP address (or a name that is not valid for this profile).
    Unparseable,
    /// The cloud instance-metadata address, even when an allowlist contains it.
    Metadata,
    /// Unspecified, multicast, or (mail) loopback/link-local/reserved.
    NotUnicast,
    /// Not a public address and not allowed.
    Private,
    /// The port is not allowed (browser).
    Port,
    /// The name did not resolve, or resolved to nothing.
    Unresolved,
}

impl std::fmt::Display for Blocked {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let s = match self {
            Blocked::Url(why) => return write!(f, "url refused: {why}"),
            Blocked::Unparseable => "unparseable address",
            Blocked::Metadata => "cloud metadata address",
            Blocked::NotUnicast => "not a unicast host",
            Blocked::Private => "private address",
            Blocked::Port => "port not allowed",
            Blocked::Unresolved => "cannot resolve",
        };
        f.write_str(s)
    }
}

impl std::error::Error for Blocked {}

/// `name` or `name:port` of an allowed host (browser: the port pins that one port).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct HostEntry {
    /// The item as written (lowercased): the outbound profile compares it whole.
    pub raw: String,
    pub name: String,
    pub port: Option<u16>,
}

/// What the operator allowed. Empty by default: nothing private is reachable.
#[derive(Clone, Debug, Default)]
pub struct Config {
    pub networks: Vec<Net>,
    pub hosts: Vec<HostEntry>,
    /// Public ports (browser). Empty means the default `80, 443`.
    pub ports: Vec<u16>,
    /// Ports allowed on an allowlisted private destination (browser). Empty means `80, 443`.
    pub private_ports: Vec<u16>,
}

impl Config {
    /// Builds a config from the raw list items of the environment variables. Like the Python
    /// copies, an item that does not parse is skipped, never an error. Host names are lowercased;
    /// an item `name:port` (digits after the last colon, no other colon) carries a port.
    pub fn from_lists(
        networks: &[&str],
        hosts: &[&str],
        ports: &[&str],
        private_ports: &[&str],
    ) -> Config {
        let nums = |l: &[&str]| {
            l.iter()
                .filter_map(|p| p.trim().parse::<u16>().ok())
                .collect::<Vec<_>>()
        };
        Config {
            networks: networks
                .iter()
                .filter_map(|n| Net::parse(n.trim()))
                .collect(),
            hosts: hosts
                .iter()
                .map(|h| h.trim().to_lowercase())
                .filter(|h| !h.is_empty())
                .map(|raw| match raw.rsplit_once(':') {
                    Some((name, p))
                        if !name.is_empty()
                            && !name.contains(':')
                            && !p.is_empty()
                            && p.bytes().all(|b| b.is_ascii_digit()) =>
                    {
                        match p.parse::<u16>() {
                            Ok(port) => HostEntry {
                                raw: raw.clone(),
                                name: name.to_string(),
                                port: Some(port),
                            },
                            Err(_) => HostEntry {
                                raw: raw.clone(),
                                name: raw.clone(),
                                port: None,
                            },
                        }
                    }
                    _ => HostEntry {
                        raw: raw.clone(),
                        name: raw,
                        port: None,
                    },
                })
                .collect(),
            ports: nums(ports),
            private_ports: nums(private_ports),
        }
    }

    fn public_ports(&self) -> &[u16] {
        if self.ports.is_empty() {
            &[80, 443]
        } else {
            &self.ports
        }
    }

    fn private_ports(&self) -> &[u16] {
        if self.private_ports.is_empty() {
            &[80, 443]
        } else {
            &self.private_ports
        }
    }
}

/// A resolver: `(host, port)` to the textual addresses, or an I/O error. Tests pass a fixed map.
pub type Resolver<'a> = &'a dyn Fn(&str, u16) -> io::Result<Vec<String>>;

/// May `profile` connect to the address `ip` (text, an optional `%zone` is ignored) for `host`:`port`?
///
/// `allowlist = false` (outbound only) ignores the allowlists: the allowlist is for servers a
/// person configured, never for a URL the model picked from a page.
pub fn check_ip(
    profile: Profile,
    ip: &str,
    host: &str,
    port: u16,
    cfg: &Config,
    allowlist: bool,
) -> Result<(), Blocked> {
    let parsed = Ip::parse(ip.split('%').next().unwrap_or("")).ok_or(Blocked::Unparseable)?;
    match profile {
        Profile::Outbound => check_outbound(parsed, host, cfg, allowlist),
        Profile::Browser => check_browser(parsed, host, port, cfg),
        Profile::Mail => check_mail(parsed, cfg),
    }
}

/// IPv4-mapped and NAT64 addresses are judged by the IPv4 address they carry.
fn unwrap_v4(ip: Ip, nat64: bool) -> Ip {
    match ip {
        Ip::V6(v) => {
            if ip::in_net(ip, ip::MAPPED) {
                return Ip::V4(v as u32);
            }
            if nat64 && ip::NAT64.iter().any(|n| ip::in_net(ip, *n)) {
                return Ip::V4(v as u32);
            }
            ip
        }
        Ip::V4(_) => ip,
    }
}

fn metadata(ip: Ip) -> bool {
    ip::ALWAYS_BLOCKED.contains(&ip)
}

fn check_outbound(ip: Ip, host: &str, cfg: &Config, allowlist: bool) -> Result<(), Blocked> {
    if ip::in_net(ip, ip::NAT64[1]) {
        return Err(Blocked::NotUnicast); // local-use NAT64 (RFC 8215): never
    }
    let a = unwrap_v4(ip, true);
    if metadata(a) {
        return Err(Blocked::Metadata);
    }
    if ip::unspecified(a) || ip::multicast(a) {
        return Err(Blocked::NotUnicast);
    }
    if ip::v4_in_v6(a) || ip::site_local(a) {
        return Err(Blocked::NotUnicast);
    }
    if ip::is_global(a) {
        return Ok(());
    }
    if !allowlist {
        return Err(Blocked::Private);
    }
    let host = host.to_lowercase();
    if cfg.hosts.iter().any(|h| h.raw == host) || cfg.networks.iter().any(|n| n.contains(a)) {
        return Ok(());
    }
    Err(Blocked::Private)
}

fn check_browser(ip: Ip, host: &str, port: u16, cfg: &Config) -> Result<(), Blocked> {
    if ip::in_net(ip, ip::NAT64[1]) {
        return Err(Blocked::NotUnicast); // local-use NAT64 (RFC 8215): never
    }
    let a = unwrap_v4(ip, true);
    if metadata(a) {
        return Err(Blocked::Metadata);
    }
    if ip::unspecified(a) || ip::multicast(a) {
        return Err(Blocked::NotUnicast);
    }
    if ip::v4_in_v6(a) || ip::site_local(a) {
        return Err(Blocked::NotUnicast);
    }
    if ip::is_global(a) {
        return if cfg.public_ports().contains(&port) {
            Ok(())
        } else {
            Err(Blocked::Port)
        };
    }
    let named: Vec<Option<u16>> = cfg
        .hosts
        .iter()
        .filter(|h| h.name == host)
        .map(|h| h.port)
        .collect();
    let in_net = cfg.networks.iter().any(|n| n.contains(a));
    if !named.is_empty() || in_net {
        // the allowance names a destination, not every service on it
        let pinned = named.contains(&Some(port));
        let open =
            (in_net || named.iter().any(|p| p.is_none())) && cfg.private_ports().contains(&port);
        if pinned || open {
            return Ok(());
        }
        return Err(Blocked::Port);
    }
    Err(Blocked::Private)
}

fn check_mail(ip: Ip, cfg: &Config) -> Result<(), Blocked> {
    // only the IPv4-mapped form is unwrapped: a NAT64 address is IETF-reserved space here and is refused
    let a = unwrap_v4(ip, false);
    if metadata(a) {
        return Err(Blocked::Metadata);
    }
    if ip::loopback(a)
        || ip::link_local(a)
        || ip::unspecified(a)
        || ip::multicast(a)
        || ip::reserved(a)
        || ip::site_local(a)
    {
        return Err(Blocked::NotUnicast);
    }
    if ip::is_global(a) || cfg.networks.iter().any(|n| n.contains(a)) {
        return Ok(());
    }
    Err(Blocked::Private)
}

/// Browser: the vetted address for `host`:`port` (the proxy connects to it, not to the name).
pub fn resolve_browser(
    host: &str,
    port: u16,
    cfg: &Config,
    resolver: Resolver<'_>,
) -> Result<String, Blocked> {
    let host = clean_host(host)?;
    if port == 0 {
        return Err(Blocked::Url("invalid port"));
    }
    let ips = if Ip::parse_literal(&host).is_some() {
        vec![host.clone()]
    } else {
        resolver(&host, port).map_err(|_| Blocked::Unresolved)?
    };
    if ips.is_empty() {
        return Err(Blocked::Unresolved);
    }
    for a in &ips {
        check_ip(Profile::Browser, a, &host, port, cfg, true)?;
    }
    Ok(ips[0].clone())
}

fn clean_host(host: &str) -> Result<String, Blocked> {
    let h = host.trim().to_lowercase();
    let h = h.trim_end_matches('.');
    let h = h
        .strip_prefix('[')
        .and_then(|x| x.strip_suffix(']'))
        .unwrap_or(h);
    if h.is_empty() || h.chars().count() > 253 || h.chars().any(|c| "/\\@ \t\r\n".contains(c)) {
        return Err(Blocked::Url("invalid host"));
    }
    Ok(h.to_string())
}

/// Mail: the one address to connect to for `host`:`port`. An answer that does not parse is skipped
/// (as the Python copy does); no usable answer is "unreachable"; one refused answer refuses the lot.
pub fn pin_mail(
    host: &str,
    port: u16,
    cfg: &Config,
    resolver: Resolver<'_>,
) -> Result<String, Blocked> {
    let raw = resolver(host, port).map_err(|_| Blocked::Unresolved)?;
    let ips: Vec<(&String, Ip)> = raw
        .iter()
        .filter_map(|a| Ip::parse(a.split('%').next().unwrap_or("")).map(|p| (a, p)))
        .collect();
    if ips.is_empty() {
        return Err(Blocked::Unresolved);
    }
    for (_, p) in &ips {
        check_mail(*p, cfg)?;
    }
    Ok(ips[0].0.split('%').next().unwrap_or("").to_string())
}
