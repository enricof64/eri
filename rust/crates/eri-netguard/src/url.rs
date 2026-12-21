// SPDX-License-Identifier: MPL-2.0
//! The outbound profile for URLs: the syntactic rules of `brain_core.netguard.parse`, then resolve
//! and vet every answer. By hand and strict: a URL this parser does not understand is refused.
//!
//! One thing is stricter than the Python copy on purpose: a host written as a number in a legacy
//! IPv4 form (`2130706433`, `0x7f.1`, `0177.0.0.1`, `127.1`) is turned into its IPv4 address as
//! the WHATWG URL parser and the system resolver do, and judged, instead of being left to the
//! resolver. The verdicts the golden cases record are the same.

use crate::ip::Ip;
use crate::{Blocked, Config, Profile, Resolver, check_ip};

const MAX_URL_CHARS: usize = 2048;

/// A vetted destination: connect to `ip`, present `host` (SNI, `Host`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Target {
    pub url: String,
    pub scheme: String,
    pub host: String,
    pub port: u16,
    pub ip: String,
}

impl Target {
    pub fn origin(&self) -> (&str, &str, u16) {
        (&self.scheme, &self.host, self.port)
    }
}

/// The syntactic checks only: (scheme, host, port).
fn parse(url: &str) -> Result<(String, String, u16), Blocked> {
    // `str.strip()` then what `urlsplit` does: drop leading C0/space, remove tab/CR/LF everywhere
    let t = url.trim();
    if t.is_empty() || t.chars().count() > MAX_URL_CHARS {
        return Err(Blocked::Url("empty or too long"));
    }
    let t: String = t
        .trim_start_matches(|c: char| c <= ' ')
        .chars()
        .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
        .collect();
    // scheme: letters, digits, + - . before the first colon, starting with a letter
    let (scheme, rest) = match t.split_once(':') {
        Some((s, r))
            if s.chars().next().is_some_and(|c| c.is_ascii_alphabetic())
                && s.chars()
                    .all(|c| c.is_ascii_alphanumeric() || "+-.".contains(c)) =>
        {
            (s.to_ascii_lowercase(), r)
        }
        _ => return Err(Blocked::Url("only http and https")),
    };
    if scheme != "http" && scheme != "https" {
        return Err(Blocked::Url("only http and https"));
    }
    let after = rest
        .strip_prefix("//")
        .ok_or(Blocked::Url("missing host"))?;
    let end = after.find(['/', '?', '#']).unwrap_or(after.len());
    let (netloc, tail) = after.split_at(end);
    if netloc.contains('@') {
        return Err(Blocked::Url("credentials in the URL"));
    }
    // a fragment is the text after the first `#` that follows the authority and the path/query
    if let Some((_, frag)) = tail.split_once('#')
        && !frag.is_empty()
    {
        return Err(Blocked::Url("fragments are not allowed"));
    }
    let (host, port_text) = split_host_port(netloc)?;
    let host = host.to_lowercase();
    if host.is_empty() {
        return Err(Blocked::Url("missing host"));
    }
    let default = if scheme == "https" { 443 } else { 80 };
    // Python: `parts.port or default`: an empty port is the default, and so is port 0
    let port = match port_text {
        None | Some("") => default,
        Some(p) if p.bytes().all(|b| b.is_ascii_digit()) => match p.parse::<u32>() {
            Ok(0) => default,
            Ok(n) if n <= 65535 => n as u16,
            _ => return Err(Blocked::Url("invalid port")),
        },
        Some(_) => return Err(Blocked::Url("invalid port")),
    };
    Ok((scheme, host, port))
}

fn split_host_port(netloc: &str) -> Result<(String, Option<&str>), Blocked> {
    if let Some(inner) = netloc.strip_prefix('[') {
        let (h, after) = inner.split_once(']').ok_or(Blocked::Url("invalid host"))?;
        return match after {
            "" => Ok((h.to_string(), None)),
            a => a
                .strip_prefix(':')
                .map(|p| (h.to_string(), Some(p)))
                .ok_or(Blocked::Url("invalid host")),
        };
    }
    if netloc.contains(['[', ']']) {
        return Err(Blocked::Url("invalid host"));
    }
    Ok(match netloc.split_once(':') {
        Some((h, p)) => (h.to_string(), Some(p)),
        None => (netloc.to_string(), None),
    })
}

/// WHATWG "ends in a number" host to IPv4: `Some(Ok(addr))`, `Some(Err)` for a number-looking host
/// that is not a valid IPv4 (refused), `None` for a name.
fn legacy_v4(host: &str) -> Option<Result<u32, ()>> {
    if host.ends_with('.') {
        return None; // a trailing dot is left to the resolver, like the Python copy
    }
    let labels: Vec<&str> = host.split('.').collect();
    let last = labels.last()?;
    let looks = |l: &str| {
        !l.is_empty() && l.bytes().all(|b| b.is_ascii_digit())
            || l.strip_prefix("0x")
                .or_else(|| l.strip_prefix("0X"))
                .is_some_and(|h| h.bytes().all(|b| b.is_ascii_hexdigit()))
    };
    if !looks(last) {
        return None;
    }
    if labels.len() > 4 {
        return None; // five or more labels: the resolver decides (it refuses them)
    }
    let num = |l: &str| -> Result<u64, ()> {
        if l.is_empty() {
            return Err(());
        }
        let (digits, radix) = if let Some(h) = l.strip_prefix("0x").or_else(|| l.strip_prefix("0X"))
        {
            (h, 16)
        } else if l.len() > 1 && l.starts_with('0') {
            (&l[1..], 8)
        } else {
            (l, 10)
        };
        if digits.is_empty() {
            return Ok(0);
        }
        u64::from_str_radix(digits, radix).map_err(|_| ())
    };
    let mut vals = Vec::new();
    for l in &labels {
        match num(l) {
            Ok(v) => vals.push(v),
            Err(()) => return Some(Err(())),
        }
    }
    let n = vals.len();
    let (head, tail) = vals.split_at(n - 1);
    if head.iter().any(|v| *v > 255) || tail[0] >= 256u64.pow((5 - n) as u32) {
        return Some(Err(()));
    }
    let mut out = tail[0];
    for (i, v) in head.iter().enumerate() {
        out += v * 256u64.pow((3 - i) as u32);
    }
    Some(Ok(out as u32))
}

/// Resolve `url` and check every address; the returned [`Target`] pins the first one.
pub fn vet_url(
    url: &str,
    cfg: &Config,
    allowlist: bool,
    resolver: Resolver<'_>,
) -> Result<Target, Blocked> {
    let (scheme, host, port) = parse(url)?;
    let ips: Vec<String> = if Ip::parse_literal(&host).is_some() {
        vec![host.clone()]
    } else {
        match legacy_v4(&host) {
            Some(Ok(v)) => vec![std::net::Ipv4Addr::from(v).to_string()],
            Some(Err(())) => return Err(Blocked::Unparseable),
            None => resolver(&host, port).map_err(|_| Blocked::Unresolved)?,
        }
    };
    if ips.is_empty() {
        return Err(Blocked::Unresolved);
    }
    // EVERY address must pass: a name with one public and one private answer is refused
    for ip in &ips {
        check_ip(Profile::Outbound, ip, &host, port, cfg, allowlist)?;
    }
    Ok(Target {
        url: url.trim().to_string(),
        scheme,
        host,
        port,
        ip: ips[0].clone(),
    })
}

/// Is `url` (a redirect target, already absolute) the same origin as `base`? A redirect is never
/// followed by the guard: the caller vets each hop again; this only says when a hop stays put.
pub fn same_origin(base: &Target, url: &str) -> bool {
    parse(url).is_ok_and(|(s, h, p)| (s.as_str(), h.as_str(), p) == base.origin())
}
