// SPDX-License-Identifier: MPL-2.0
//! Who is calling. A caller is either a client with a bearer token (`ers_` plus 64 hex characters, only its SHA-256 is stored; created
//! and revoked with the `token` command or the admin API) or a peer inside the allow-list of networks (the internal docker network),
//! which needs no token and counts as one client with a fixed name. Every client has a rate limit and optionally a monthly budget of
//! quota-provider calls, so an external chat cannot burn the whole free tier.

use crate::limits::Bucket;
use crate::store::Store;
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::net::IpAddr;
use std::sync::Mutex;

pub const PREFIX: &str = "ers_";

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Caller {
    pub name: String,
    /// calls per minute, 0 = unlimited
    pub rate_per_min: u64,
    /// quota-provider calls per UTC month, 0 = none
    pub budget: u64,
}

/// `ers_` + 32 random bytes in hex, from the operating system.
pub fn generate() -> Result<String, String> {
    use std::io::Read;
    let mut b = [0u8; 32];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut b))
        .map_err(|_| "no source of randomness".to_string())?;
    Ok(format!("{PREFIX}{}", hex(&b)))
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn hash(token: &str) -> String {
    hex(&Sha256::digest(token.as_bytes()))
}

/// A client name: lowercase letters, digits, `-` and `_`, 2 to 40 characters.
pub fn valid_name(n: &str) -> bool {
    (2..=40).contains(&n.len())
        && n.chars()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '-' || c == '_')
        && !n.starts_with(['-', '_'])
}

/// A network, `192.0.2.0/24` or `2001:db8::/32`; a bare address is a /32 or /128.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cidr {
    addr: IpAddr,
    bits: u8,
}

impl Cidr {
    pub fn parse(s: &str) -> Result<Cidr, String> {
        let (a, b) = match s.trim().split_once('/') {
            Some((a, b)) => (a, Some(b)),
            None => (s.trim(), None),
        };
        let addr: IpAddr = a
            .parse()
            .map_err(|_| format!("'{s}' is not an address or network"))?;
        let max = if addr.is_ipv4() { 32 } else { 128 };
        let bits = match b {
            None => max,
            Some(b) => b
                .parse::<u8>()
                .ok()
                .filter(|n| *n <= max)
                .ok_or_else(|| format!("'{s}': bad prefix length"))?,
        };
        Ok(Cidr { addr, bits })
    }

    pub fn contains(&self, ip: IpAddr) -> bool {
        // an IPv4 peer that arrives as an IPv4-mapped IPv6 address is the IPv4 address
        let ip = match ip {
            IpAddr::V6(v) => v.to_ipv4_mapped().map(IpAddr::V4).unwrap_or(IpAddr::V6(v)),
            v4 => v4,
        };
        match (self.addr, ip) {
            (IpAddr::V4(n), IpAddr::V4(i)) => mask(
                u32::from(n) as u128,
                u32::from(i) as u128,
                self.bits as u32,
                32,
            ),
            (IpAddr::V6(n), IpAddr::V6(i)) => {
                mask(u128::from(n), u128::from(i), self.bits as u32, 128)
            }
            _ => false,
        }
    }
}

fn mask(net: u128, ip: u128, bits: u32, width: u32) -> bool {
    if bits == 0 {
        return true;
    }
    let shift = width - bits;
    (net >> shift) == (ip >> shift)
}

pub enum Denied {
    /// no token, a wrong one, a revoked one, or a peer outside the allow-list: the same answer, so a probe learns nothing
    Unauthorized,
    /// over the per-minute rate; the seconds to wait
    RateLimited(u64),
}

pub struct Clients {
    pub allow: Vec<Cidr>,
    pub internal_name: String,
    defaults: std::sync::RwLock<(u64, u64)>,
    buckets: Mutex<HashMap<String, (u64, Bucket)>>,
}

impl Clients {
    pub fn new(
        allow: Vec<Cidr>,
        internal_name: String,
        default_rate_per_min: u64,
        default_budget: u64,
    ) -> Clients {
        Clients {
            allow,
            internal_name,
            defaults: std::sync::RwLock::new((default_rate_per_min, default_budget)),
            buckets: Mutex::new(HashMap::new()),
        }
    }

    pub fn update(&self, rate_per_min: u64, budget: u64) {
        *self.defaults.write().unwrap_or_else(|p| p.into_inner()) = (rate_per_min, budget);
    }

    fn defaults(&self) -> (u64, u64) {
        *self.defaults.read().unwrap_or_else(|p| p.into_inner())
    }

    /// The caller for a bearer token (if any) and the peer address.
    pub fn identify(
        &self,
        store: &Store,
        bearer: Option<&str>,
        peer: Option<IpAddr>,
    ) -> Result<Caller, Denied> {
        if let Some(t) = bearer {
            let row = t
                .starts_with(PREFIX)
                .then(|| store.token_by_hash(&hash(t)))
                .flatten()
                .filter(|r| r.revoked.is_none())
                .ok_or(Denied::Unauthorized)?;
            return Ok(Caller {
                name: row.name,
                rate_per_min: row.rate_per_min.unwrap_or(self.defaults().0),
                budget: row.monthly_budget.unwrap_or(self.defaults().1),
            });
        }
        if peer.is_some_and(|p| self.allow.iter().any(|c| c.contains(p))) {
            return Ok(Caller {
                name: self.internal_name.clone(),
                rate_per_min: self.defaults().0,
                budget: 0,
            });
        }
        Err(Denied::Unauthorized)
    }

    /// Take one request from the caller's bucket.
    pub fn admit(&self, c: &Caller) -> Result<(), Denied> {
        if c.rate_per_min == 0 {
            return Ok(());
        }
        let mut g = self.buckets.lock().unwrap_or_else(|p| p.into_inner());
        let e = g
            .entry(c.name.clone())
            .or_insert_with(|| (c.rate_per_min, new_bucket(c.rate_per_min)));
        if e.0 != c.rate_per_min {
            *e = (c.rate_per_min, new_bucket(c.rate_per_min));
        }
        e.1.take()
            .map_err(|wait| Denied::RateLimited(wait.ceil().max(1.0) as u64))
    }
}

fn new_bucket(per_min: u64) -> Bucket {
    Bucket::new(per_min as f64 / 60.0, per_min.clamp(1, 20) as u32)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn networks() {
        let c = Cidr::parse("192.0.2.0/24").unwrap();
        assert!(c.contains("192.0.2.17".parse().unwrap()));
        assert!(!c.contains("192.0.3.17".parse().unwrap()));
        assert!(c.contains("::ffff:192.0.2.9".parse().unwrap()));
        assert!(
            Cidr::parse("2001:db8::/32")
                .unwrap()
                .contains("2001:db8:1::1".parse().unwrap())
        );
        assert!(
            !Cidr::parse("198.51.100.1")
                .unwrap()
                .contains("198.51.100.2".parse().unwrap())
        );
        assert!(Cidr::parse("10.0.0.0/33").is_err());
        assert!(Cidr::parse("nope").is_err());
        assert!(
            Cidr::parse("0.0.0.0/0")
                .unwrap()
                .contains("8.8.8.8".parse().unwrap())
        );
    }

    #[test]
    fn names_and_tokens() {
        assert!(valid_name("brain-assist") && valid_name("ext_chat1"));
        assert!(
            !valid_name("A")
                && !valid_name("-x")
                && !valid_name("has space")
                && !valid_name("UPPER")
        );
        let t = generate().unwrap();
        assert!(t.starts_with("ers_") && t.len() == 4 + 64);
        assert_ne!(hash(&t), t);
        assert_eq!(hash("x").len(), 64);
    }
}
