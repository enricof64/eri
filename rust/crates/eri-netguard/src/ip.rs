// SPDX-License-Identifier: MPL-2.0
//! Addresses and the special-purpose tables. The tables are Python 3.14's `ipaddress` (the runtime
//! of every Python copy), written as data so a Python upgrade shows up as a failing golden case
//! instead of silently moving the Rust verdicts.

use std::net::{Ipv4Addr, Ipv6Addr};
use std::str::FromStr;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ip {
    V4(u32),
    V6(u128),
}

/// A network (`addr/prefix`); a v4 network never contains a v6 address, as in Python.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Net {
    ip: Ip,
    prefix: u8,
}

const fn v4(a: u8, b: u8, c: u8, d: u8, prefix: u8) -> Net {
    Net {
        ip: Ip::V4(u32::from_be_bytes([a, b, c, d])),
        prefix,
    }
}

const fn v6(addr: u128, prefix: u8) -> Net {
    Net {
        ip: Ip::V6(addr),
        prefix,
    }
}

impl Ip {
    /// Python's `ipaddress.ip_address` for the text of an address: canonical IPv4 (no leading
    /// zeros), IPv6 in any std-accepted spelling. No zone id: callers strip it first.
    pub fn parse(s: &str) -> Option<Ip> {
        if s.contains(':') {
            Ipv6Addr::from_str(s).ok().map(|a| Ip::V6(u128::from(a)))
        } else {
            Ipv4Addr::from_str(s).ok().map(|a| Ip::V4(u32::from(a)))
        }
    }

    /// Like [`Ip::parse`] but accepts an IPv6 zone id (`fe80::1%eth0`): what `ip_address` does.
    pub fn parse_literal(s: &str) -> Option<Ip> {
        match s.split_once('%') {
            Some((a, scope)) if !scope.is_empty() && !scope.contains('%') && a.contains(':') => {
                Ip::parse(a)
            }
            Some(_) => None,
            None => Ip::parse(s),
        }
    }
}

impl Net {
    /// `addr/prefix` or a bare address (a host network). `strict=False` as in Python: host bits are
    /// ignored. A netmask spelling (`/255.255.255.0`) is not supported and is skipped.
    pub fn parse(s: &str) -> Option<Net> {
        let (a, p) = match s.split_once('/') {
            Some((a, p)) => (a, Some(p)),
            None => (s, None),
        };
        let ip = Ip::parse(a)?;
        let max = if matches!(ip, Ip::V4(_)) { 32 } else { 128 };
        let prefix = match p {
            None => max,
            Some(p) if !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()) => {
                p.parse::<u8>().ok().filter(|p| *p <= max)?
            }
            Some(_) => return None,
        };
        Some(Net { ip, prefix })
    }

    pub fn contains(&self, ip: Ip) -> bool {
        in_net(ip, *self)
    }
}

pub fn in_net(ip: Ip, n: Net) -> bool {
    match (ip, n.ip) {
        (Ip::V4(a), Ip::V4(b)) => n.prefix == 0 || (a ^ b) >> (32 - u32::from(n.prefix)) == 0,
        (Ip::V6(a), Ip::V6(b)) => n.prefix == 0 || (a ^ b) >> (128 - u32::from(n.prefix)) == 0,
        _ => false,
    }
}

fn in_any(ip: Ip, list: &[Net]) -> bool {
    list.iter().any(|n| in_net(ip, *n))
}

/// `::ffff:0:0/96`
pub const MAPPED: Net = v6(0xffff_0000_0000, 96);
/// `64:ff9b::/96` and `64:ff9b:1::/48`
pub const NAT64: [Net; 2] = [
    v6(0x0064_ff9b_0000_0000_0000_0000_0000_0000, 96),
    v6(0x0064_ff9b_0001_0000_0000_0000_0000_0000, 48),
];
/// `::/96` (IPv4-compatible) and `::ffff:0:0:0/96` (IPv4-translated, SIIT)
const V4_IN_V6: [Net; 2] = [v6(0, 96), v6(0xffff_0000_0000_0000, 96)];

/// An IPv6 address that carries an IPv4 one in a deprecated or transitional form, `::1` aside:
/// `ipaddress.is_global` says yes, no normal host routes it, never reachable.
pub fn v4_in_v6(ip: Ip) -> bool {
    !matches!(ip, Ip::V6(1)) && in_any(ip, &V4_IN_V6)
}

/// 169.254.169.254, fd00:ec2::254, 100.100.100.200: instance-metadata endpoints, never.
pub const ALWAYS_BLOCKED: [Ip; 3] = [
    Ip::V4(0xa9fe_a9fe),
    Ip::V6(0xfd00_0ec2_0000_0000_0000_0000_0000_0254),
    Ip::V4(0x6464_64c8),
];

const V4_PRIVATE: [Net; 14] = [
    v4(0, 0, 0, 0, 8),
    v4(10, 0, 0, 0, 8),
    v4(127, 0, 0, 0, 8),
    v4(169, 254, 0, 0, 16),
    v4(172, 16, 0, 0, 12),
    v4(192, 0, 0, 0, 24),
    v4(192, 0, 0, 170, 31),
    v4(192, 0, 2, 0, 24),
    v4(192, 168, 0, 0, 16),
    v4(198, 18, 0, 0, 15),
    v4(198, 51, 100, 0, 24),
    v4(203, 0, 113, 0, 24),
    v4(240, 0, 0, 0, 4),
    v4(255, 255, 255, 255, 32),
];
const V4_PRIVATE_EXCEPT: [Net; 2] = [v4(192, 0, 0, 9, 32), v4(192, 0, 0, 10, 32)];
const V4_CGNAT: Net = v4(100, 64, 0, 0, 10);

const V6_PRIVATE: [Net; 11] = [
    v6(1, 128),
    v6(0, 128),
    v6(0xffff_0000_0000, 96),
    v6(0x0064_ff9b_0001_0000_0000_0000_0000_0000, 48),
    v6(0x0100_0000_0000_0000_0000_0000_0000_0000, 64),
    v6(0x2001_0000_0000_0000_0000_0000_0000_0000, 23),
    v6(0x2001_0db8_0000_0000_0000_0000_0000_0000, 32),
    v6(0x2002_0000_0000_0000_0000_0000_0000_0000, 16),
    v6(0x3fff_0000_0000_0000_0000_0000_0000_0000, 20),
    v6(0xfc00_0000_0000_0000_0000_0000_0000_0000, 7),
    v6(0xfe80_0000_0000_0000_0000_0000_0000_0000, 10),
];
const V6_PRIVATE_EXCEPT: [Net; 6] = [
    v6(0x2001_0001_0000_0000_0000_0000_0000_0001, 128),
    v6(0x2001_0001_0000_0000_0000_0000_0000_0002, 128),
    v6(0x2001_0003_0000_0000_0000_0000_0000_0000, 32),
    v6(0x2001_0004_0112_0000_0000_0000_0000_0000, 48),
    v6(0x2001_0020_0000_0000_0000_0000_0000_0000, 28),
    v6(0x2001_0030_0000_0000_0000_0000_0000_0000, 28),
];
/// IETF-reserved IPv6 space (`IPv6Address.is_reserved`): the complement of the allocated blocks.
const V6_RESERVED: [Net; 15] = [
    v6(0, 8),
    v6(0x0100_0000_0000_0000_0000_0000_0000_0000, 8),
    v6(0x0200_0000_0000_0000_0000_0000_0000_0000, 7),
    v6(0x0400_0000_0000_0000_0000_0000_0000_0000, 6),
    v6(0x0800_0000_0000_0000_0000_0000_0000_0000, 5),
    v6(0x1000_0000_0000_0000_0000_0000_0000_0000, 4),
    v6(0x4000_0000_0000_0000_0000_0000_0000_0000, 3),
    v6(0x6000_0000_0000_0000_0000_0000_0000_0000, 3),
    v6(0x8000_0000_0000_0000_0000_0000_0000_0000, 3),
    v6(0xa000_0000_0000_0000_0000_0000_0000_0000, 3),
    v6(0xc000_0000_0000_0000_0000_0000_0000_0000, 3),
    v6(0xe000_0000_0000_0000_0000_0000_0000_0000, 4),
    v6(0xf000_0000_0000_0000_0000_0000_0000_0000, 5),
    v6(0xf800_0000_0000_0000_0000_0000_0000_0000, 6),
    v6(0xfe00_0000_0000_0000_0000_0000_0000_0000, 9),
];

/// `ipaddress.is_global`.
pub fn is_global(ip: Ip) -> bool {
    match ip {
        Ip::V4(_) => {
            !in_net(ip, V4_CGNAT) && !(in_any(ip, &V4_PRIVATE) && !in_any(ip, &V4_PRIVATE_EXCEPT))
        }
        Ip::V6(v) => {
            if in_net(ip, MAPPED) {
                return is_global(Ip::V4(v as u32));
            }
            !(in_any(ip, &V6_PRIVATE) && !in_any(ip, &V6_PRIVATE_EXCEPT))
        }
    }
}

pub fn unspecified(ip: Ip) -> bool {
    matches!(ip, Ip::V4(0) | Ip::V6(0))
}

pub fn multicast(ip: Ip) -> bool {
    match ip {
        Ip::V4(_) => in_net(ip, v4(224, 0, 0, 0, 4)),
        Ip::V6(_) => in_net(ip, v6(0xff00_0000_0000_0000_0000_0000_0000_0000, 8)),
    }
}

pub fn loopback(ip: Ip) -> bool {
    match ip {
        Ip::V4(_) => in_net(ip, v4(127, 0, 0, 0, 8)),
        Ip::V6(v) => v == 1,
    }
}

pub fn link_local(ip: Ip) -> bool {
    match ip {
        Ip::V4(_) => in_net(ip, v4(169, 254, 0, 0, 16)),
        Ip::V6(_) => in_net(ip, v6(0xfe80_0000_0000_0000_0000_0000_0000_0000, 10)),
    }
}

/// `fec0::/10`, deprecated site-local (IPv6 only).
pub fn site_local(ip: Ip) -> bool {
    matches!(ip, Ip::V6(_)) && in_net(ip, v6(0xfec0_0000_0000_0000_0000_0000_0000_0000, 10))
}

pub fn reserved(ip: Ip) -> bool {
    match ip {
        Ip::V4(_) => in_net(ip, v4(240, 0, 0, 0, 4)),
        Ip::V6(_) => in_any(ip, &V6_RESERVED),
    }
}
