// SPDX-License-Identifier: MPL-2.0
//! Brute-force limits and the download counter. Every check runs BEFORE the expensive step (the argon2 verification). The maps are
//! bounded: when one is full, entries that have gone quiet are dropped, and as a last resort it is emptied (a flood of random ids
//! cannot make the process grow).

use std::collections::{HashMap, HashSet};
use std::net::IpAddr;
use std::sync::Mutex;
use std::time::{Duration, Instant};

const CAP: usize = 50_000;
const MAX_DELAY: u64 = 900;
const CLIENT_FAILS: u32 = 20;
const CLIENT_WINDOW: Duration = Duration::from_secs(900);
const SHARE_FAILS_PER_MIN: u32 = 30;
const GOOD_TTL: Duration = Duration::from_secs(86_400);

struct Pair {
    count: u32,
    next_ok: Instant,
    last: Instant,
}
struct Client {
    count: u32,
    since: Instant,
    blocked_until: Option<Instant>,
}
#[derive(Default)]
struct Inner {
    pairs: HashMap<(IpAddr, String), Pair>,
    clients: HashMap<IpAddr, Client>,
    shares: HashMap<String, (Instant, u32)>,
    /// Addresses that opened this share with the password lately: they are not held back by a share-wide flood of failures.
    good: HashMap<(IpAddr, String), Instant>,
}

pub struct Throttle {
    m: Mutex<Inner>,
}

impl Default for Throttle {
    fn default() -> Self {
        Throttle {
            m: Mutex::new(Inner::default()),
        }
    }
}

/// Seconds to wait before the n-th failure may be followed by another attempt: 0, 0, 1, 2, 4, ... capped.
pub fn delay_after(failures: u32) -> u64 {
    if failures < 3 {
        0
    } else {
        (1_u64 << (failures - 3).min(20)).min(MAX_DELAY)
    }
}

/// What a client is counted as: an IPv4 address as it is, an IPv6 address as its /64. A person (or an attacker) holding one IPv6
/// network has billions of addresses in it; keyed on the full address, the per-client limits would never trigger.
pub fn bucket(ip: IpAddr) -> IpAddr {
    match ip {
        IpAddr::V6(a) => {
            let mut o = a.octets();
            o[8..].fill(0);
            IpAddr::V6(o.into())
        }
        v4 => v4,
    }
}

impl Throttle {
    /// How many entries the tables hold (for tests: it must not grow with attacker-chosen input).
    pub fn tracked(&self) -> usize {
        self.m.lock().map_or(0, |g| {
            g.pairs.len() + g.clients.len() + g.shares.len() + g.good.len()
        })
    }

    /// `Err(retry_after_secs)` when this attempt must not even be tried.
    pub fn check(&self, ip: IpAddr, id: &str, now: Instant) -> Result<(), u64> {
        let ip = bucket(ip);
        let Ok(g) = self.m.lock() else { return Err(30) };
        let secs = |t: Instant| t.saturating_duration_since(now).as_secs().max(1);
        if let Some(c) = g.clients.get(&ip)
            && let Some(b) = c.blocked_until
            && b > now
        {
            return Err(secs(b));
        }
        if let Some(p) = g.pairs.get(&(ip, id.to_owned()))
            && p.next_ok > now
        {
            return Err(secs(p.next_ok));
        }
        // A flood of FAILURES on one share (many addresses guessing) slows everybody down for a minute, except the addresses that
        // already opened it with the password: a stranger holding the link cannot lock the real recipient out. Only failures count,
        // so a refused or busy attempt costs nothing.
        let good = g
            .good
            .get(&(ip, id.to_owned()))
            .is_some_and(|t| now.saturating_duration_since(*t) < GOOD_TTL);
        if !good
            && let Some(e) = g.shares.get(id)
            && now.saturating_duration_since(e.0) <= Duration::from_secs(60)
            && e.1 >= SHARE_FAILS_PER_MIN
        {
            return Err(secs(e.0 + Duration::from_secs(60)));
        }
        Ok(())
    }

    pub fn fail(&self, ip: IpAddr, id: &str, now: Instant) {
        let ip = bucket(ip);
        let Ok(mut g) = self.m.lock() else { return };
        if g.pairs.len() >= CAP || g.clients.len() >= CAP || g.shares.len() >= CAP {
            let old = now - Duration::from_secs(3600);
            g.pairs.retain(|_, p| p.last > old);
            g.clients.retain(|_, c| c.since > old);
            g.shares.retain(|_, s| s.0 > old);
            g.good.retain(|_, t| *t > old);
            if g.pairs.len() >= CAP {
                g.pairs.clear();
            }
            if g.clients.len() >= CAP {
                g.clients.clear();
            }
            if g.shares.len() >= CAP {
                g.shares.clear();
            }
            if g.good.len() >= CAP {
                g.good.clear();
            }
        }
        let sh = g.shares.entry(id.to_owned()).or_insert((now, 0));
        if now.saturating_duration_since(sh.0) > Duration::from_secs(60) {
            *sh = (now, 0);
        }
        sh.1 += 1;
        let p = g.pairs.entry((ip, id.to_owned())).or_insert(Pair {
            count: 0,
            next_ok: now,
            last: now,
        });
        p.count += 1;
        p.last = now;
        p.next_ok = now + Duration::from_secs(delay_after(p.count));
        let c = g.clients.entry(ip).or_insert(Client {
            count: 0,
            since: now,
            blocked_until: None,
        });
        if now.saturating_duration_since(c.since) > CLIENT_WINDOW {
            *c = Client {
                count: 0,
                since: now,
                blocked_until: None,
            };
        }
        c.count += 1;
        if c.count >= CLIENT_FAILS {
            c.blocked_until = Some(now + CLIENT_WINDOW);
        }
    }

    pub fn ok(&self, ip: IpAddr, id: &str) {
        let ip = bucket(ip);
        if let Ok(mut g) = self.m.lock() {
            g.pairs.remove(&(ip, id.to_owned()));
            g.good.insert((ip, id.to_owned()), Instant::now());
        }
    }
}

/// What a request for a unit (an entry, or the ZIP) did to the counter.
#[derive(Debug, PartialEq, Eq)]
pub enum Reserve {
    /// First time this session takes this unit: counted (the new total is to be persisted), and worth an event.
    New(u32),
    /// Already counted for this session (a resume, a retry, a range): free.
    Again,
    Denied,
}

#[derive(Default)]
struct Count {
    used: u32,
    seen: HashSet<(String, u32)>,
}

/// The counted unit is (session, entry); the ZIP is one unit. Reserved under a mutex BEFORE streaming. Rebuilt from the events at
/// start-up from the persisted total, where the sessions are not known, so those uses count as used: after a restart it errs on the
/// side of fewer downloads, never more.
#[derive(Default)]
pub struct Counters {
    m: Mutex<HashMap<String, Count>>,
}

pub const ZIP_UNIT: u32 = u32::MAX;

impl Counters {
    /// `loaded`: how many downloads the events of this share already hold (only used the first time the share is seen).
    pub fn reserve(
        &self,
        id: &str,
        nonce: &str,
        unit: u32,
        max: u32,
        loaded: impl FnOnce() -> u32,
    ) -> Reserve {
        let Ok(mut g) = self.m.lock() else {
            return Reserve::Denied;
        };
        if g.len() >= CAP {
            g.clear();
        }
        let c = g.entry(id.to_owned()).or_insert_with(|| Count {
            used: loaded(),
            seen: HashSet::new(),
        });
        let key = (nonce.to_owned(), unit);
        if c.seen.contains(&key) {
            return Reserve::Again;
        }
        if c.used >= max {
            return Reserve::Denied;
        }
        c.used += 1;
        c.seen.insert(key);
        Reserve::New(c.used)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn delays_grow_and_cap() {
        let d: Vec<u64> = (0..8).map(delay_after).collect();
        assert_eq!(d, [0, 0, 0, 1, 2, 4, 8, 16]);
        assert_eq!(delay_after(40), MAX_DELAY);
    }

    #[test]
    fn pair_delay_and_client_block() {
        let t = Throttle::default();
        let ip: IpAddr = "203.0.113.5".parse().unwrap();
        let other: IpAddr = "203.0.113.6".parse().unwrap();
        let now = Instant::now();
        for _ in 0..4 {
            t.fail(ip, "A", now);
        }
        assert!(t.check(ip, "A", now).is_err(), "the 4th failure waits");
        assert!(
            t.check(other, "A", now).is_ok(),
            "somebody else is not held back by it"
        );
        assert!(t.check(ip, "B", now).is_ok(), "nor is another share");
        assert!(
            t.check(ip, "A", now + Duration::from_secs(5)).is_ok(),
            "the wait ends"
        );
        t.ok(ip, "A");
        assert!(t.check(ip, "A", now).is_ok());
        for i in 0..CLIENT_FAILS {
            t.fail(ip, &format!("S{i}"), now);
        }
        let r = t.check(ip, "Z", now).unwrap_err();
        assert!(r > 800 && r <= 900);
        assert!(
            t.check(ip, "Z", now + CLIENT_WINDOW + Duration::from_secs(1))
                .is_ok()
        );
    }

    #[test]
    fn a_flood_of_failures_does_not_lock_the_real_recipient_out() {
        let t = Throttle::default();
        let now = Instant::now();
        let recipient: IpAddr = "198.51.100.1".parse().unwrap();
        assert!(t.check(recipient, "S", now).is_ok());
        t.ok(recipient, "S");
        for i in 0..SHARE_FAILS_PER_MIN {
            t.fail(
                format!("10.{}.{}.1", i / 200, i % 200).parse().unwrap(),
                "S",
                now,
            );
        }
        assert!(
            t.check("192.0.2.99".parse().unwrap(), "S", now).is_err(),
            "a stranger waits"
        );
        assert!(
            t.check(recipient, "S", now).is_ok(),
            "the address that opened it before does not"
        );
        assert!(
            t.check(
                "192.0.2.99".parse().unwrap(),
                "S",
                now + Duration::from_secs(61)
            )
            .is_ok()
        );
        assert!(t.check("192.0.2.99".parse().unwrap(), "OTHER", now).is_ok());
    }

    #[test]
    fn counter_counts_units_per_session() {
        let c = Counters::default();
        let r = |nonce: &str, unit| c.reserve("S", nonce, unit, 2, || 0);
        assert_eq!(r("a", 0), Reserve::New(1));
        assert_eq!(r("a", 0), Reserve::Again, "a resume is free");
        assert_eq!(r("a", 1), Reserve::New(2));
        assert_eq!(r("a", 2), Reserve::Denied);
        assert_eq!(r("b", 0), Reserve::Denied, "a second session needs room");
        assert_eq!(r("a", 1), Reserve::Again, "what was counted stays served");
        let c2 = Counters::default();
        assert_eq!(
            c2.reserve("S", "a", 0, 2, || 2),
            Reserve::Denied,
            "a restart counts the events"
        );
    }
}

/// Reports per client network: a hold is cheap for the reporter and a nuisance for the owner, so one network gets a few an hour.
#[derive(Default)]
pub struct ReportLimit {
    m: Mutex<HashMap<IpAddr, (u32, Instant)>>,
}

const REPORTS_PER_HOUR: u32 = 10;

impl ReportLimit {
    /// Count one report from this client; `false` when it is over its hourly allowance.
    pub fn allow(&self, ip: IpAddr, now: Instant) -> bool {
        let mut m = self
            .m
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        if m.len() >= CAP {
            m.retain(|_, (_, t)| now.duration_since(*t) < Duration::from_secs(3600));
            if m.len() >= CAP {
                m.clear();
            }
        }
        let e = m.entry(bucket(ip)).or_insert((0, now));
        if now.duration_since(e.1) >= Duration::from_secs(3600) {
            *e = (0, now);
        }
        e.0 += 1;
        e.0 <= REPORTS_PER_HOUR
    }
}

#[cfg(test)]
mod report_tests {
    use super::*;

    #[test]
    fn a_network_gets_a_few_reports_an_hour() {
        let r = ReportLimit::default();
        let ip: IpAddr = "203.0.113.5".parse().unwrap();
        let t = Instant::now();
        assert!((0..10).all(|_| r.allow(ip, t)));
        assert!(!r.allow(ip, t));
        assert!(r.allow("198.51.100.1".parse().unwrap(), t));
        assert!(r.allow(ip, t + Duration::from_secs(3601)));
    }
}
