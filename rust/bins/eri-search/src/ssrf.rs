// SPDX-License-Identifier: MPL-2.0
//! The rules of the page fetcher: which URLs may be asked for at all, and which addresses may be connected to. A client names a URL,
//! so every part of it is hostile until checked: the scheme, the port, the credentials, the host, and every address the host
//! resolves to. The fetcher resolves the name itself, checks every address, and connects to the checked address only (it pins it),
//! so the name cannot change its answer between the check and the connection (DNS rebinding). The same checks run again at every
//! redirect hop.

use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

/// Why a URL or an address was refused. The text is the same kind of sentence for the caller; it never says what a name resolved to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    BadUrl,
    Scheme,
    Credentials,
    Port,
    Host,
    Address,
}

impl Refusal {
    pub fn code(self) -> &'static str {
        match self {
            Refusal::BadUrl | Refusal::Scheme | Refusal::Credentials | Refusal::Host => "bad_url",
            Refusal::Port => "blocked_port",
            Refusal::Address => "blocked_address",
        }
    }
    pub fn message(self) -> &'static str {
        match self {
            Refusal::BadUrl => "The URL is not valid.",
            Refusal::Scheme => "Only http and https URLs are fetched.",
            Refusal::Credentials => "URLs with credentials are not fetched.",
            Refusal::Port => "This port is not allowed.",
            Refusal::Host => "This host name is not allowed.",
            Refusal::Address => "This address is not allowed.",
        }
    }
}

/// True for an address that is reachable from the public internet and nothing else: not loopback, private, link-local, shared
/// (CGNAT, Tailscale), unique-local, multicast, unspecified, documentation, benchmarking, reserved, the metadata address, or any
/// IPv4 address hidden inside an IPv6 one (mapped, compatible, NAT64, 6to4).
pub fn is_public(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v) => public_v4(v),
        IpAddr::V6(v) => public_v6(v),
    }
}

fn public_v4(a: Ipv4Addr) -> bool {
    let o = a.octets();
    !(a.is_unspecified()
        || a.is_loopback()
        || a.is_private()
        || a.is_link_local() // 169.254/16, with the cloud metadata address
        || a.is_broadcast()
        || a.is_multicast()
        || a.is_documentation()
        || o[0] == 0 // "this network"
        || (o[0] == 100 && (64..=127).contains(&o[1])) // CGNAT, Tailscale
        || (o[0] == 192 && o[1] == 0 && o[2] == 0) // IETF protocol assignments
        || (o[0] == 198 && (18..=19).contains(&o[1])) // benchmarking
        || o[0] >= 240) // reserved
}

fn public_v6(a: Ipv6Addr) -> bool {
    let s = a.segments();
    // an IPv4 address inside an IPv6 one is judged as IPv4
    if let Some(v4) = a.to_ipv4_mapped() {
        return public_v4(v4);
    }
    let embedded =
        |hi: u16, lo: u16| Ipv4Addr::new((hi >> 8) as u8, hi as u8, (lo >> 8) as u8, lo as u8);
    if s[..6] == [0, 0, 0, 0, 0, 0] {
        // ::a.b.c.d (IPv4-compatible), ::, ::1
        return false;
    }
    if s[0] == 0x64 && s[1] == 0xff9b && s[2..6] == [0, 0, 0, 0] {
        // NAT64 64:ff9b::/96
        return public_v4(embedded(s[6], s[7]));
    }
    if s[0] == 0x2002 {
        // 6to4: the IPv4 address is in the next 32 bits
        return public_v4(embedded(s[1], s[2]));
    }
    !(
        a.is_unspecified()
        || a.is_loopback()
        || a.is_multicast()
        || (s[0] & 0xfe00) == 0xfc00 // fc00::/7 unique local
        || (s[0] & 0xffc0) == 0xfe80 // fe80::/10 link-local
        || (s[0] & 0xffc0) == 0xfec0 // fec0::/10 site-local (deprecated)
        || (s[0] == 0x2001 && s[1] == 0) // Teredo
        || (s[0] == 0x2001 && s[1] == 0x0db8) // documentation
        || (s[0] & 0xe000) != 0x2000
        // only 2000::/3 is global unicast
    )
}

/// A checked URL. `host` is lowercase, without a trailing dot; `path` starts with `/` and has no fragment.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Url {
    pub tls: bool,
    pub host: String,
    /// an IP literal host, already parsed
    pub ip: Option<IpAddr>,
    pub port: u16,
    pub path: String,
}

impl Url {
    pub fn origin(&self) -> String {
        format!(
            "{}://{}",
            if self.tls { "https" } else { "http" },
            self.authority()
        )
    }
    pub fn authority(&self) -> String {
        let host = if self.ip.is_some_and(|i| i.is_ipv6()) {
            format!("[{}]", self.host)
        } else {
            self.host.clone()
        };
        let default = if self.tls { 443 } else { 80 };
        if self.port == default {
            host
        } else {
            format!("{host}:{}", self.port)
        }
    }
    pub fn display(&self) -> String {
        format!("{}{}", self.origin(), self.path)
    }
}

const BLOCKED_SUFFIXES: &[&str] = &[
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".lan",
    ".intranet",
    ".corp",
    ".private",
];

/// Parse and check a URL given by a client. `ports` is the allow-list.
pub fn parse_url(s: &str, ports: &[u16]) -> Result<Url, Refusal> {
    let s = s.trim();
    if s.is_empty() || s.len() > 2048 || s.chars().any(|c| c.is_control() || c == ' ' || c == '\\')
    {
        return Err(Refusal::BadUrl);
    }
    let (tls, rest) = if let Some(r) = s
        .strip_prefix("https://")
        .or_else(|| s.strip_prefix("HTTPS://"))
    {
        (true, r)
    } else if let Some(r) = s
        .strip_prefix("http://")
        .or_else(|| s.strip_prefix("HTTP://"))
    {
        (false, r)
    } else if s.contains("://") || s.starts_with("//") {
        return Err(Refusal::Scheme);
    } else {
        return Err(Refusal::BadUrl);
    };
    let rest = rest.split('#').next().unwrap_or("");
    let end = rest.find(['/', '?']).unwrap_or(rest.len());
    let (auth, tail) = rest.split_at(end);
    if auth.contains('@') {
        return Err(Refusal::Credentials);
    }
    let (host, port) = split_host_port(auth, if tls { 443 } else { 80 })?;
    if !ports.contains(&port) {
        return Err(Refusal::Port);
    }
    let path = if tail.is_empty() {
        "/".to_string()
    } else if tail.starts_with('?') {
        format!("/{tail}")
    } else {
        tail.to_string()
    };
    let (host, ip) = check_host(host)?;
    Ok(Url {
        tls,
        host,
        ip,
        port,
        path,
    })
}

fn split_host_port(auth: &str, default: u16) -> Result<(&str, u16), Refusal> {
    if let Some(r) = auth.strip_prefix('[') {
        let (h, after) = r.split_once(']').ok_or(Refusal::BadUrl)?;
        return match after {
            "" => Ok((h, default)),
            a => a
                .strip_prefix(':')
                .and_then(|p| p.parse().ok())
                .map(|p| (h, p))
                .ok_or(Refusal::BadUrl),
        };
    }
    match auth.rsplit_once(':') {
        None => Ok((auth, default)),
        Some((h, p)) => p.parse().map(|p| (h, p)).map_err(|_| Refusal::BadUrl),
    }
}

/// The host: an IP literal (checked now), or a DNS name in plain ASCII (its addresses are checked after resolution).
fn check_host(h: &str) -> Result<(String, Option<IpAddr>), Refusal> {
    let h = h.trim_end_matches('.').to_ascii_lowercase();
    if h.is_empty() || h.len() > 253 {
        return Err(Refusal::BadUrl);
    }
    if let Ok(ip) = h.parse::<IpAddr>() {
        return if is_public(ip) {
            Ok((h, Some(ip)))
        } else {
            Err(Refusal::Address)
        };
    }
    if !h
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '.')
        || h.contains("..")
    {
        return Err(Refusal::Host);
    }
    // 2130706433, 0x7f.1, 017700000001, 127.1: numeric or hex last label means an address in an old spelling, never a name
    let last = h.rsplit('.').next().unwrap_or("");
    if last.chars().all(|c| c.is_ascii_digit()) || last.starts_with("0x") || !h.contains('.') {
        return Err(Refusal::Host);
    }
    if h == "localhost" || BLOCKED_SUFFIXES.iter().any(|s| h.ends_with(s)) {
        return Err(Refusal::Host);
    }
    Ok((h, None))
}

/// The address to pin for a host: the resolved addresses must ALL be public (a name that also points inside is refused whole), and
/// the first one is the one connected to.
pub fn pick_address(resolved: &[IpAddr]) -> Result<IpAddr, Refusal> {
    if resolved.is_empty() || !resolved.iter().all(|a| is_public(*a)) {
        return Err(Refusal::Address);
    }
    Ok(resolved[0])
}

/// A redirect target, resolved against the URL it came from, and checked like any other URL.
pub fn follow(from: &Url, location: &str, ports: &[u16]) -> Result<Url, Refusal> {
    let loc = location.trim();
    let abs =
        if loc.starts_with("http://") || loc.starts_with("https://") || loc.starts_with("HTTP") {
            loc.to_string()
        } else if let Some(r) = loc.strip_prefix("//") {
            format!("{}://{r}", if from.tls { "https" } else { "http" })
        } else if loc.starts_with('/') {
            format!("{}{loc}", from.origin())
        } else if loc.contains("://") {
            return Err(Refusal::Scheme);
        } else if loc.starts_with('?') {
            format!(
                "{}{}{loc}",
                from.origin(),
                from.path.split('?').next().unwrap_or("/")
            )
        } else {
            let dir = from.path.split('?').next().unwrap_or("/");
            let dir = &dir[..=dir.rfind('/').unwrap_or(0)];
            format!("{}{dir}{loc}", from.origin())
        };
    parse_url(&abs, ports)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ip(s: &str) -> IpAddr {
        s.parse().unwrap()
    }

    #[test]
    fn every_non_public_range_is_refused() {
        for a in [
            "127.0.0.1",
            "127.255.255.254",
            "10.0.0.1",
            "172.16.0.1",
            "172.31.255.255",
            "192.168.1.1",
            "169.254.0.1",
            "169.254.169.254",
            "100.64.0.1",
            "100.127.255.255",
            "0.0.0.0",
            "0.1.2.3",
            "224.0.0.1",
            "239.255.255.255",
            "255.255.255.255",
            "192.0.0.1",
            "192.0.2.1",
            "198.51.100.7",
            "203.0.113.9",
            "198.18.0.1",
            "240.0.0.1",
            "::1",
            "::",
            "fe80::1",
            "fc00::1",
            "fd12:3456::1",
            "ff02::1",
            "fec0::1",
            "::ffff:127.0.0.1",
            "::ffff:10.1.2.3",
            "::ffff:169.254.169.254",
            "::ffff:100.64.0.1",
            "::127.0.0.1",
            "::10.0.0.1",
            "64:ff9b::7f00:1",
            "64:ff9b::a9fe:a9fe",
            "2002:7f00:1::1",
            "2002:a9fe:a9fe::1",
            "2001:0:4136:e378:8000:63bf:3fff:fdd2",
            "2001:db8::1",
        ] {
            assert!(!is_public(ip(a)), "{a} must be refused");
        }
    }

    #[test]
    fn public_addresses_pass() {
        for a in [
            "8.8.8.8",
            "1.1.1.1",
            "93.184.216.34",
            "100.63.255.255",
            "100.128.0.1",
            "172.15.0.1",
            "172.32.0.1",
            "2606:4700::1111",
            "2a00:1450:4007:80f::200e",
            "::ffff:8.8.8.8",
            "64:ff9b::808:808",
        ] {
            assert!(is_public(ip(a)), "{a} must pass");
        }
    }

    #[test]
    fn urls() {
        let p = [80, 443];
        let ok = |s: &str| parse_url(s, &p);
        assert_eq!(ok("https://Example.org/a?b=1#frag").unwrap().path, "/a?b=1");
        assert_eq!(ok("http://example.org").unwrap().path, "/");
        assert_eq!(ok("http://example.org?x=1").unwrap().path, "/?x=1");
        assert_eq!(
            ok("https://example.org:443/x").unwrap().authority(),
            "example.org"
        );
        assert_eq!(ok("ftp://example.org/").unwrap_err(), Refusal::Scheme);
        assert_eq!(ok("file:///etc/passwd").unwrap_err(), Refusal::Scheme);
        assert_eq!(ok("gopher://example.org/").unwrap_err(), Refusal::Scheme);
        assert_eq!(ok("//example.org/").unwrap_err(), Refusal::Scheme);
        assert_eq!(ok("example.org").unwrap_err(), Refusal::BadUrl);
        assert_eq!(
            ok("https://user:pw@example.org/").unwrap_err(),
            Refusal::Credentials
        );
        assert_eq!(
            ok("https://example.org@127.0.0.1/").unwrap_err(),
            Refusal::Credentials
        );
        assert_eq!(ok("https://example.org:8080/").unwrap_err(), Refusal::Port);
        assert_eq!(ok("https://example.org:22/").unwrap_err(), Refusal::Port);
        assert_eq!(ok("http://127.0.0.1/").unwrap_err(), Refusal::Address);
        assert_eq!(ok("http://[::1]/").unwrap_err(), Refusal::Address);
        assert_eq!(
            ok("http://[::ffff:127.0.0.1]/").unwrap_err(),
            Refusal::Address
        );
        assert_eq!(
            ok("http://169.254.169.254/latest/meta-data").unwrap_err(),
            Refusal::Address
        );
        assert_eq!(ok("http://localhost/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://app.localhost/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://printer.local/").unwrap_err(), Refusal::Host);
        assert_eq!(
            ok("http://metadata.google.internal/").unwrap_err(),
            Refusal::Host
        );
        assert_eq!(ok("http://2130706433/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://0x7f.1/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://127.1/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://intranet/").unwrap_err(), Refusal::Host);
        assert_eq!(ok("http://exa mple.org/").unwrap_err(), Refusal::BadUrl);
        assert_eq!(ok("http://exämple.org/").unwrap_err(), Refusal::Host);
        assert_eq!(
            ok("http://example.org/\\evil").unwrap_err(),
            Refusal::BadUrl
        );
        assert!(parse_url("https://example.org:8443/", &[80, 443, 8443]).is_ok());
    }

    #[test]
    fn a_name_that_also_points_inside_is_refused_whole() {
        assert_eq!(
            pick_address(&[ip("8.8.8.8"), ip("10.0.0.5")]).unwrap_err(),
            Refusal::Address
        );
        assert_eq!(pick_address(&[]).unwrap_err(), Refusal::Address);
        assert_eq!(
            pick_address(&[ip("8.8.4.4"), ip("2606:4700::1111")]).unwrap(),
            ip("8.8.4.4")
        );
    }

    #[test]
    fn redirects_are_resolved_and_rechecked() {
        let p = [80, 443];
        let from = parse_url("https://example.org/a/b?x=1", &p).unwrap();
        assert_eq!(
            follow(&from, "/c", &p).unwrap().display(),
            "https://example.org/c"
        );
        assert_eq!(
            follow(&from, "d", &p).unwrap().display(),
            "https://example.org/a/d"
        );
        assert_eq!(
            follow(&from, "?y=2", &p).unwrap().display(),
            "https://example.org/a/b?y=2"
        );
        assert_eq!(
            follow(&from, "//other.example.org/z", &p)
                .unwrap()
                .display(),
            "https://other.example.org/z"
        );
        assert_eq!(
            follow(&from, "http://127.0.0.1/admin", &p).unwrap_err(),
            Refusal::Address
        );
        assert_eq!(
            follow(&from, "http://[fd00::1]/", &p).unwrap_err(),
            Refusal::Address
        );
        assert_eq!(
            follow(&from, "gopher://example.org/", &p).unwrap_err(),
            Refusal::Scheme
        );
        assert_eq!(
            follow(&from, "http://user@example.org/", &p).unwrap_err(),
            Refusal::Credentials
        );
        assert_eq!(
            follow(&from, "http://example.org:9999/", &p).unwrap_err(),
            Refusal::Port
        );
    }
}
