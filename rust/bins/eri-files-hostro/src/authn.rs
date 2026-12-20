// SPDX-License-Identifier: MPL-2.0
//! Who may ask (spec 992.4): private network only, the owner token (a secret that exists only in the helper's own
//! configuration), and a TOTP second factor that mints a short session. Nothing here knows a Second Brain token, a
//! Files device token or the dashboard's identity header: none of them is the owner capability.

use sha2::{Digest, Sha256};
use std::collections::{HashMap, VecDeque};
use std::io::Read;
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};
use std::sync::Mutex;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

pub fn sha256(b: &[u8]) -> [u8; 32] {
    Sha256::digest(b).into()
}

pub fn hex(b: &[u8]) -> String {
    use std::fmt::Write as _;
    b.iter().fold(String::new(), |mut a, x| {
        let _ = write!(a, "{x:02x}");
        a
    })
}

pub fn unhex(s: &str) -> Option<Vec<u8>> {
    let s = s.trim();
    if !s.len().is_multiple_of(2) {
        return None;
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(s.get(i..i + 2)?, 16).ok())
        .collect()
}

pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    if a.len() != b.len() {
        return false;
    }
    a.iter().zip(b).fold(0_u8, |d, (x, y)| d | (x ^ y)) == 0
}

// ---- network ------------------------------------------------------------------------------------

pub fn is_private(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(v) => private_v4(v),
        IpAddr::V6(v) => {
            if let Some(m) = v.to_ipv4_mapped() {
                return private_v4(m);
            }
            v.is_loopback()
                || (v.segments()[0] & 0xfe00) == 0xfc00 // ULA fc00::/7
                || (v.segments()[0] & 0xffc0) == 0xfe80 // link-local
                || tailscale_v6(v)
        }
    }
}

fn private_v4(v: Ipv4Addr) -> bool {
    let o = v.octets();
    v.is_loopback()
        || v.is_private()
        || v.is_link_local()
        || (o[0] == 100 && (64..=127).contains(&o[1])) // Tailscale / CGNAT 100.64.0.0/10  // privacy-guard: allow
}

fn tailscale_v6(v: Ipv6Addr) -> bool {
    let s = v.segments();
    s[0] == 0xfd7a && s[1] == 0x115c && s[2] == 0xa1e0
}

fn parse_forwarded_ip(tok: &str) -> Option<IpAddr> {
    let t = tok.trim().trim_matches('"');
    let t = t.strip_prefix("for=").unwrap_or(t).trim_matches('"');
    if let Some(rest) = t.strip_prefix('[') {
        return rest.split(']').next()?.parse().ok();
    }
    if let Ok(ip) = t.parse::<IpAddr>() {
        return Some(ip);
    }
    // ip:port
    t.rsplit_once(':').and_then(|(h, _)| h.parse().ok())
}

/// The peer and every address a proxy says it forwarded must be private. Returns the client id to bind a session to.
pub fn check_network(
    peer: IpAddr,
    headers: &axum::http::HeaderMap,
) -> Result<String, &'static str> {
    if !is_private(peer) {
        return Err("peer is not on a private network");
    }
    let mut client = peer.to_string();
    for h in [
        "x-forwarded-for",
        "x-real-ip",
        "cf-connecting-ip",
        "true-client-ip",
        "forwarded",
    ] {
        for v in headers.get_all(h) {
            let Ok(s) = v.to_str() else {
                return Err("unreadable forwarding header");
            };
            let sep = if h == "forwarded" {
                [',', ';']
            } else {
                [',', ',']
            };
            for tok in s.split(&sep[..]).map(str::trim).filter(|t| !t.is_empty()) {
                if h == "forwarded" && !tok.to_ascii_lowercase().starts_with("for=") {
                    continue;
                }
                let Some(ip) = parse_forwarded_ip(tok) else {
                    return Err("unparsable forwarded address");
                };
                if !is_private(ip) {
                    return Err("a forwarded client address is not private");
                }
                if h == "x-forwarded-for" && client == peer.to_string() {
                    client = ip.to_string();
                }
            }
        }
    }
    Ok(client)
}

// ---- TOTP (RFC 6238, HMAC-SHA256) -----------------------------------------------------------------

pub fn hmac_sha256(key: &[u8], msg: &[u8]) -> [u8; 32] {
    let mut k = [0_u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&sha256(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let (mut ipad, mut opad) = ([0x36_u8; 64], [0x5c_u8; 64]);
    for i in 0..64 {
        ipad[i] ^= k[i];
        opad[i] ^= k[i];
    }
    let mut h = Sha256::new();
    h.update(ipad);
    h.update(msg);
    let inner: [u8; 32] = h.finalize().into();
    let mut h = Sha256::new();
    h.update(opad);
    h.update(inner);
    h.finalize().into()
}

pub fn totp_at(secret: &[u8], counter: u64) -> u32 {
    let mac = hmac_sha256(secret, &counter.to_be_bytes());
    let off = usize::from(mac[31] & 0x0f);
    let bin = (u32::from(mac[off] & 0x7f) << 24)
        | (u32::from(mac[off + 1]) << 16)
        | (u32::from(mac[off + 2]) << 8)
        | u32::from(mac[off + 3]);
    bin % 1_000_000
}

pub fn base32(b: &[u8]) -> String {
    const A: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    let (mut out, mut acc, mut bits) = (String::new(), 0_u32, 0);
    for x in b {
        acc = (acc << 8) | u32::from(*x);
        bits += 8;
        while bits >= 5 {
            bits -= 5;
            out.push(char::from(
                A[usize::try_from((acc >> bits) & 31).unwrap_or(0)],
            ));
        }
        acc &= (1 << bits) - 1;
    }
    if bits > 0 {
        out.push(char::from(
            A[usize::try_from((acc << (5 - bits)) & 31).unwrap_or(0)],
        ));
    }
    out
}

pub fn otpauth_uri(secret: &[u8]) -> String {
    format!(
        "otpauth://totp/ERI%20Files%20Server:owner?secret={}&issuer=ERI%20Files%20Server&algorithm=SHA256&digits=6&period=30",
        base32(secret)
    )
}

// ---- the gate -----------------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq)]
pub enum Deny {
    /// No or wrong owner token (or session).
    Unauthorized,
    /// Too many wrong codes: wait.
    Locked,
}

struct Session {
    client: String,
    expires: Instant,
}

pub struct Gate {
    owner_sha256: [u8; 32],
    totp_secret: Vec<u8>,
    session_ttl: Duration,
    sessions: Mutex<HashMap<String, Session>>,
    failures: Mutex<VecDeque<Instant>>,
    last_counter: AtomicU64,
}

const MAX_SESSIONS: usize = 8;
const FAIL_LIMIT: usize = 5;
const FAIL_WINDOW: Duration = Duration::from_secs(300);

/// 32 random bytes from the kernel.
pub fn random_hex() -> std::io::Result<String> {
    let mut b = [0_u8; 32];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut b)?;
    Ok(hex(&b))
}

fn now_counter() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() / 30)
}

impl Gate {
    pub fn new(owner_sha256: [u8; 32], totp_secret: Vec<u8>, session_ttl: Duration) -> Gate {
        Gate {
            owner_sha256,
            totp_secret,
            session_ttl,
            sessions: Mutex::new(HashMap::new()),
            failures: Mutex::new(VecDeque::new()),
            last_counter: AtomicU64::new(0),
        }
    }

    /// The `Authorization: Bearer` value must be the owner token.
    pub fn owner_ok(&self, bearer: &str) -> bool {
        ct_eq(&sha256(bearer.as_bytes()), &self.owner_sha256)
    }

    fn locked(&self) -> bool {
        let Ok(mut f) = self.failures.lock() else {
            return true;
        };
        while f.front().is_some_and(|t| t.elapsed() > FAIL_WINDOW) {
            f.pop_front();
        }
        f.len() >= FAIL_LIMIT
    }

    fn fail(&self) {
        if let Ok(mut f) = self.failures.lock() {
            f.push_back(Instant::now());
        }
    }

    /// Exchange the owner token and a TOTP code for a session bound to `client`.
    pub fn open_session(&self, bearer: &str, code: &str, client: &str) -> Result<String, Deny> {
        // the token first, and a wrong token does NOT count toward the lockout: otherwise anybody who can reach the
        // helper could keep the owner locked out by guessing tokens
        if !self.owner_ok(bearer) {
            return Err(Deny::Unauthorized);
        }
        if self.locked() {
            return Err(Deny::Locked);
        }
        let code = code.trim();
        let Some(given) = (code.len() == 6)
            .then(|| code.parse::<u32>().ok())
            .flatten()
        else {
            self.fail();
            return Err(Deny::Unauthorized);
        };
        let now = now_counter();
        let hit = [now.saturating_sub(1), now, now + 1]
            .into_iter()
            .find(|c| totp_at(&self.totp_secret, *c) == given);
        let Some(c) = hit else {
            self.fail();
            return Err(Deny::Unauthorized);
        };
        // each code works once: a counter at or below the last accepted one is a replay
        if self.last_counter.fetch_max(c, Ordering::SeqCst) >= c {
            self.fail();
            return Err(Deny::Unauthorized);
        }
        let id = random_hex().map_err(|_| Deny::Unauthorized)?;
        let mut s = self.sessions.lock().map_err(|_| Deny::Unauthorized)?;
        s.retain(|_, v| v.expires > Instant::now());
        while s.len() >= MAX_SESSIONS {
            let oldest = s
                .iter()
                .min_by_key(|(_, v)| v.expires)
                .map(|(k, _)| k.clone());
            match oldest {
                Some(k) => s.remove(&k),
                None => break,
            };
        }
        s.insert(
            id.clone(),
            Session {
                client: client.to_owned(),
                expires: Instant::now() + self.session_ttl,
            },
        );
        Ok(id)
    }

    /// A data call: the owner token AND a live session minted for this client.
    pub fn check(&self, bearer: &str, session: &str, client: &str) -> Result<(), Deny> {
        if !self.owner_ok(bearer) {
            return Err(Deny::Unauthorized);
        }
        let mut s = self.sessions.lock().map_err(|_| Deny::Unauthorized)?;
        match s.get(session) {
            Some(v) if v.expires > Instant::now() && v.client == client => Ok(()),
            Some(v) if v.expires <= Instant::now() => {
                s.remove(session);
                Err(Deny::Unauthorized)
            }
            _ => Err(Deny::Unauthorized),
        }
    }

    pub fn close_session(&self, session: &str) {
        if let Ok(mut s) = self.sessions.lock() {
            s.remove(session);
        }
    }

    #[cfg(test)]
    fn expire_all(&self) {
        if let Ok(mut s) = self.sessions.lock() {
            for v in s.values_mut() {
                v.expires = Instant::now() - Duration::from_secs(1);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rfc6238_style_vectors_are_stable_and_hmac_matches_rfc4231() {
        // RFC 4231 test case 2
        let mac = hmac_sha256(b"Jefe", b"what do ya want for nothing?");
        assert_eq!(
            hex(&mac),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
        // RFC 6238 appendix B, SHA-256 secret, T=59 (counter 1): 46119246 as 8 digits, so 119246 as 6
        let s = b"12345678901234567890123456789012";
        assert_eq!(totp_at(s, 1), 119_246);
        assert_eq!(totp_at(s, 37_037_036), 84_774, "T=1111111109: 68084774");
        assert_eq!(totp_at(s, 37_037_037), 62_674, "T=1111111111: 67062674");
        assert_ne!(totp_at(s, 1), totp_at(s, 2));
        assert_eq!(base32(b"foobar"), "MZXW6YTBOI");
    }

    #[test]
    fn private_ranges() {
        for ok in [
            "127.0.0.1",
            "10.1.2.3",
            "172.20.0.5",
            "192.168.50.7",
            "100.100.1.1",
            "::1",
            "fd00::1",
            "fe80::1",
        ] {
            // privacy-guard: allow
            assert!(is_private(ok.parse().unwrap()), "{ok}");
        }
        for bad in [
            "8.8.8.8",
            "100.128.0.1",
            "172.32.0.1",
            "2001:db8::1",
            "1.1.1.1",
        ] {
            // privacy-guard: allow
            assert!(!is_private(bad.parse().unwrap()), "{bad}");
        }
    }

    fn headers(pairs: &[(&str, &str)]) -> axum::http::HeaderMap {
        let mut h = axum::http::HeaderMap::new();
        for (k, v) in pairs {
            h.append(
                axum::http::HeaderName::from_bytes(k.as_bytes()).unwrap(),
                v.parse().unwrap(),
            );
        }
        h
    }

    #[test]
    fn a_public_forwarded_client_is_refused_even_from_a_private_proxy() {
        let peer: IpAddr = "172.30.0.2".parse().unwrap(); // privacy-guard: allow
        assert_eq!(check_network(peer, &headers(&[])).unwrap(), "172.30.0.2"); // privacy-guard: allow
        assert_eq!(
            check_network(peer, &headers(&[("x-forwarded-for", "192.168.1.50")])).unwrap(), // privacy-guard: allow
            "192.168.1.50" // privacy-guard: allow
        );
        assert!(check_network(peer, &headers(&[("x-forwarded-for", "203.0.113.9")])).is_err());
        assert!(
            check_network(
                peer,
                &headers(&[("x-forwarded-for", "192.168.50.5, 203.0.113.9")])
            )
            .is_err()
        ); // privacy-guard: allow
        assert!(check_network(peer, &headers(&[("cf-connecting-ip", "198.51.100.1")])).is_err());
        assert!(
            check_network(
                peer,
                &headers(&[("forwarded", "for=198.51.100.1;proto=https")])
            )
            .is_err()
        );
        assert!(check_network(peer, &headers(&[("x-forwarded-for", "garbage")])).is_err());
        assert!(check_network("8.8.8.8".parse().unwrap(), &headers(&[])).is_err());
    }

    fn gate() -> (Gate, Vec<u8>) {
        let secret = b"0123456789abcdef0123".to_vec();
        (
            Gate::new(
                sha256(b"owner-token"),
                secret.clone(),
                Duration::from_secs(900),
            ),
            secret,
        )
    }

    #[test]
    fn a_session_needs_the_owner_token_and_a_fresh_code() {
        let (g, s) = gate();
        let code = format!("{:06}", totp_at(&s, now_counter()));
        assert_eq!(g.open_session("wrong", &code, "c"), Err(Deny::Unauthorized));
        let id = g.open_session("owner-token", &code, "c").unwrap();
        assert!(g.check("owner-token", &id, "c").is_ok());
        // another client, another token, no session
        assert!(g.check("owner-token", &id, "other").is_err());
        assert!(g.check("wrong", &id, "c").is_err());
        assert!(g.check("owner-token", "nope", "c").is_err());
        // the same code twice is a replay
        assert_eq!(
            g.open_session("owner-token", &code, "c"),
            Err(Deny::Unauthorized)
        );
        g.close_session(&id);
        assert!(g.check("owner-token", &id, "c").is_err());
    }

    #[test]
    fn sessions_expire_and_wrong_codes_lock_the_door() {
        let (g, s) = gate();
        let code = format!("{:06}", totp_at(&s, now_counter()));
        let id = g.open_session("owner-token", &code, "c").unwrap();
        g.expire_all();
        assert!(g.check("owner-token", &id, "c").is_err());
        for _ in 0..FAIL_LIMIT {
            assert_eq!(
                g.open_session("owner-token", "000000", "c"),
                Err(Deny::Unauthorized)
            );
        }
        // locked: even the right code is refused now
        let ok = format!("{:06}", totp_at(&s, now_counter() + 1));
        assert_eq!(g.open_session("owner-token", &ok, "c"), Err(Deny::Locked));
    }
}
