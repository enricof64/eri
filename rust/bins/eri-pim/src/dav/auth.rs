// SPDX-License-Identifier: MPL-2.0
//! Who may use the DAV listener: the source allow-list, device tokens (`erip_...`, hashed, scoped, revocable), the rate
//! limits and the failure lock-out. Nothing here keeps or logs a name, an address book or a token: only ids and counts.

use axum::http::HeaderMap;
use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// An address range of the allow-list (`192.0.2.0/24`, `::/0`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Cidr {
    net: IpAddr,
    bits: u8,
}

impl Cidr {
    pub fn parse(s: &str) -> Option<Cidr> {
        let (a, b) = s.trim().split_once('/').unwrap_or((s.trim(), ""));
        let net: IpAddr = a.parse().ok()?;
        let max = if net.is_ipv4() { 32 } else { 128 };
        let bits = if b.is_empty() {
            max
        } else {
            b.parse().ok().filter(|n| *n <= max)?
        };
        Some(Cidr { net, bits })
    }

    pub fn contains(&self, ip: IpAddr) -> bool {
        match (self.net, ip) {
            (IpAddr::V4(n), IpAddr::V4(i)) => mask32(u32::from(n), u32::from(i), self.bits),
            (IpAddr::V6(n), IpAddr::V6(i)) => {
                let (n, i) = (u128::from(n), u128::from(i));
                self.bits == 0
                    || (n >> (128 - u32::from(self.bits))) == (i >> (128 - u32::from(self.bits)))
            }
            // an IPv4-mapped IPv6 peer is the IPv4 address
            (IpAddr::V4(_), IpAddr::V6(i)) => i
                .to_ipv4_mapped()
                .is_some_and(|v4| self.contains(IpAddr::V4(v4))),
            _ => false,
        }
    }
}

fn mask32(n: u32, i: u32, bits: u8) -> bool {
    bits == 0 || (n >> (32 - u32::from(bits))) == (i >> (32 - u32::from(bits)))
}

pub fn parse_cidrs(list: &[String]) -> Result<Vec<Cidr>, String> {
    list.iter()
        .map(|s| Cidr::parse(s).ok_or_else(|| format!("`{s}` is not an address range")))
        .collect()
}

/// The address the request really comes from: the peer, or, when the peer is a trusted proxy, the rightmost
/// `X-Forwarded-For` entry that is not itself a trusted proxy.
pub fn client_ip(peer: IpAddr, headers: &HeaderMap, trusted: &[Cidr]) -> IpAddr {
    if !trusted.iter().any(|c| c.contains(peer)) {
        return peer;
    }
    let xff = headers
        .get("x-forwarded-for")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    for part in xff.rsplit(',') {
        if let Ok(ip) = part.trim().parse::<IpAddr>()
            && !trusted.iter().any(|c| c.contains(ip))
        {
            return ip;
        }
    }
    peer
}

/// `erip_` + 64 hex characters from the operating system's random source.
pub fn new_token() -> Result<String, String> {
    use std::io::Read;
    let mut b = [0u8; 32];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut b))
        .map_err(|_| "no random source".to_string())?;
    Ok(format!(
        "erip_{}",
        b.iter().map(|x| format!("{x:02x}")).collect::<String>()
    ))
}

/// What the database stores of a token: its BLAKE3 hash.
pub fn hash_token(token: &str) -> String {
    blake3::hash(token.as_bytes()).to_hex().to_string()
}

/// `Authorization: Basic base64(user:password)` -> (user, password).
pub fn basic(headers: &HeaderMap) -> Option<(String, String)> {
    let v = headers.get("authorization")?.to_str().ok()?;
    let b64 = v
        .strip_prefix("Basic ")
        .or_else(|| v.strip_prefix("basic "))?;
    let raw = b64decode(b64.trim())?;
    let s = String::from_utf8(raw).ok()?;
    let (u, p) = s.split_once(':')?;
    Some((u.to_string(), p.to_string()))
}

fn b64decode(s: &str) -> Option<Vec<u8>> {
    let mut out = Vec::with_capacity(s.len() * 3 / 4);
    let (mut acc, mut bits) = (0u32, 0u32);
    for c in s.bytes() {
        let v = match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            b'=' => break,
            _ => return None,
        };
        acc = (acc << 6) | u32::from(v);
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
    }
    Some(out)
}

/// A sliding-window counter per key.
pub struct Window {
    max: u32,
    span: Duration,
    hits: Mutex<HashMap<String, Vec<Instant>>>,
}

impl Window {
    pub fn new(max: u32, span: Duration) -> Window {
        Window {
            max,
            span,
            hits: Mutex::new(HashMap::new()),
        }
    }

    /// Count one hit; false when the key is over its limit.
    pub fn hit(&self, key: &str) -> bool {
        let now = Instant::now();
        let Ok(mut m) = self.hits.lock() else {
            return true;
        };
        if m.len() > 10_000 {
            m.retain(|_, v| v.last().is_some_and(|t| now.duration_since(*t) < self.span));
        }
        let v = m.entry(key.to_string()).or_default();
        v.retain(|t| now.duration_since(*t) < self.span);
        if v.len() as u32 >= self.max {
            return false;
        }
        v.push(now);
        true
    }

    /// Is the key over its limit (without counting)?
    pub fn blocked(&self, key: &str) -> bool {
        let now = Instant::now();
        self.hits.lock().ok().is_some_and(|m| {
            m.get(key).is_some_and(|v| {
                v.iter()
                    .filter(|t| now.duration_since(**t) < self.span)
                    .count() as u32
                    >= self.max
            })
        })
    }

    pub fn clear(&self, key: &str) {
        if let Ok(mut m) = self.hits.lock() {
            m.remove(key);
        }
    }

    pub fn span_secs(&self) -> u64 {
        self.span.as_secs()
    }
}

pub struct Limits {
    /// failed logins per source address and per user name
    pub failures: Window,
    /// requests per token
    pub requests: Window,
}

impl Limits {
    pub fn new(failures: u32, per_minute: u32) -> Limits {
        Limits {
            failures: Window::new(failures, Duration::from_secs(300)),
            requests: Window::new(per_minute, Duration::from_secs(60)),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ranges() {
        let c = Cidr::parse("192.0.2.0/24").unwrap();
        assert!(
            c.contains("192.0.2.77".parse().unwrap()) && !c.contains("192.0.3.1".parse().unwrap())
        );
        assert!(
            Cidr::parse("0.0.0.0/0")
                .unwrap()
                .contains("203.0.113.9".parse().unwrap())
        );
        assert!(
            Cidr::parse("::/0")
                .unwrap()
                .contains("2001:db8::1".parse().unwrap())
        );
        assert!(
            Cidr::parse("2001:db8::/32")
                .unwrap()
                .contains("2001:db8:1::1".parse().unwrap())
        );
        assert!(
            Cidr::parse("192.0.2.0/24")
                .unwrap()
                .contains("::ffff:192.0.2.5".parse().unwrap())
        );
        assert!(Cidr::parse("192.0.2.0/33").is_none() && Cidr::parse("nope").is_none());
    }

    #[test]
    fn basic_auth_and_tokens() {
        let mut h = HeaderMap::new();
        h.insert(
            "authorization",
            "Basic YWxpY2U6ZXJpcF9hYmM=".parse().unwrap(),
        );
        assert_eq!(basic(&h), Some(("alice".into(), "erip_abc".into())));
        let t = new_token().unwrap();
        assert!(t.starts_with("erip_") && t.len() == 69);
        assert_ne!(t, new_token().unwrap());
        assert_eq!(hash_token("x").len(), 64);
    }

    #[test]
    fn forwarded_for_only_through_a_trusted_proxy() {
        let trusted = parse_cidrs(&["198.18.0.0/16".to_string()]).unwrap();
        let mut h = HeaderMap::new();
        h.insert(
            "x-forwarded-for",
            "198.51.100.7, 198.18.1.1".parse().unwrap(),
        );
        assert_eq!(
            client_ip("198.18.0.5".parse().unwrap(), &h, &trusted),
            "198.51.100.7".parse::<IpAddr>().unwrap()
        );
        // an untrusted peer cannot choose its own address
        assert_eq!(
            client_ip("203.0.113.9".parse().unwrap(), &h, &trusted),
            "203.0.113.9".parse::<IpAddr>().unwrap()
        );
    }

    #[test]
    fn the_window_blocks_and_forgets() {
        let w = Window::new(3, Duration::from_millis(80));
        assert!(w.hit("a") && w.hit("a") && w.hit("a") && !w.hit("a"));
        assert!(w.hit("b"));
        std::thread::sleep(Duration::from_millis(100));
        assert!(w.hit("a"));
    }
}
