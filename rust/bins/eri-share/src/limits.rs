// SPDX-License-Identifier: MPL-2.0
//! Brute-force limits and the download counter. Every check runs BEFORE the expensive step (the argon2 verification). The maps are
//! bounded: when one is full, entries that have gone quiet are dropped, and as a last resort the OLDEST tenth is evicted (never the whole
//! table: a flood of random ids cannot make the process grow, and cannot wipe the state of a link under attack either). An entry that is
//! still blocking somebody counts as the newest, so it goes last.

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
    /// The client got `lock_attempts` wrong passwords on this link: blocked for `lock_secs`.
    locked_until: Option<Instant>,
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

/// When a table is at `CAP`, drop its oldest tenth (by `stamp`) so it never grows past it and never loses everything at once.
fn evict_oldest<K: Clone + Eq + std::hash::Hash, V>(
    m: &mut HashMap<K, V>,
    stamp: impl Fn(&V) -> Instant,
) {
    if m.len() < CAP {
        return;
    }
    let mut by_age: Vec<(Instant, K)> = m.iter().map(|(k, v)| (stamp(v), k.clone())).collect();
    by_age.sort_by_key(|e| e.0);
    for (_, k) in by_age.into_iter().take(m.len() - CAP / 10 * 9) {
        m.remove(&k);
    }
}

pub struct Throttle {
    m: Mutex<Inner>,
    /// Wrong passwords from one client on one link before that client is blocked for that link (0 = never).
    lock_attempts: u32,
    lock_secs: u64,
    /// Where a block is also written (a file per client and link holding the end as Unix seconds), so it survives a restart.
    lock_dir: Option<std::path::PathBuf>,
}

pub const DEFAULT_LOCK_ATTEMPTS: u32 = 10;
pub const DEFAULT_LOCK_SECS: u64 = 3600;

impl Default for Throttle {
    fn default() -> Self {
        Throttle::new(DEFAULT_LOCK_ATTEMPTS, DEFAULT_LOCK_SECS, None)
    }
}

fn unix_now() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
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
    pub fn new(
        lock_attempts: u32,
        lock_secs: u64,
        lock_dir: Option<std::path::PathBuf>,
    ) -> Throttle {
        if let Some(d) = &lock_dir {
            let _ = std::fs::create_dir_all(d);
        }
        Throttle {
            m: Mutex::new(Inner::default()),
            lock_attempts,
            lock_secs,
            lock_dir,
        }
    }

    fn lock_file(&self, ip: IpAddr, id: &str) -> Option<std::path::PathBuf> {
        self.lock_dir
            .as_ref()
            .map(|d| d.join(eri_share_core::ids::short(&format!("{ip}|{id}"))))
    }

    /// `Some(seconds left)` when this client is blocked for this link after too many wrong passwords. The same answer for a link that
    /// does not exist: the key is the id as typed (or a fixed one for a malformed id), never a lookup.
    pub fn locked(&self, ip: IpAddr, id: &str, now: Instant) -> Option<u64> {
        let ip = bucket(ip);
        if let Ok(g) = self.m.lock()
            && let Some(p) = g.pairs.get(&(ip, id.to_owned()))
            && let Some(b) = p.locked_until
            && b > now
        {
            return Some(b.saturating_duration_since(now).as_secs().max(1));
        }
        // after a restart the memory is empty: the file says
        let path = self.lock_file(ip, id)?;
        let until: u64 = std::fs::read_to_string(&path).ok()?.trim().parse().ok()?;
        let left = until.saturating_sub(unix_now());
        (left > 0).then_some(left.min(self.lock_secs.max(1)))
    }

    /// Housekeeping: the files of blocks that are over.
    pub fn sweep_locks(&self) {
        let Some(d) = &self.lock_dir else { return };
        let Ok(rd) = std::fs::read_dir(d) else { return };
        for e in rd.flatten() {
            let over = std::fs::read_to_string(e.path())
                .ok()
                .and_then(|t| t.trim().parse::<u64>().ok())
                .is_none_or(|u| u <= unix_now());
            if over {
                let _ = std::fs::remove_file(e.path());
            }
        }
    }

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
            evict_oldest(&mut g.pairs, |p| {
                p.locked_until
                    .map_or(p.last.max(p.next_ok), |u| u.max(p.last))
            });
            evict_oldest(&mut g.clients, |c| {
                c.blocked_until.map_or(c.since, |b| b.max(c.since))
            });
            evict_oldest(&mut g.shares, |s| s.0);
            evict_oldest(&mut g.good, |t| *t);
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
            locked_until: None,
        });
        p.count += 1;
        p.last = now;
        p.next_ok = now + Duration::from_secs(delay_after(p.count));
        let mut lock_file = None;
        if self.lock_attempts > 0 && p.count >= self.lock_attempts {
            p.locked_until = Some(now + Duration::from_secs(self.lock_secs));
            p.count = 0;
            p.next_ok = now;
            lock_file = Some(unix_now() + self.lock_secs);
        }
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
        if let (Some(until), Some(path)) = (lock_file, self.lock_file(ip, id)) {
            let _ = std::fs::write(path, until.to_string());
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
    fn a_full_table_evicts_its_oldest_tenth_and_never_everything() {
        let t = Throttle::new(2, 3600, None);
        let base = Instant::now();
        let victim: IpAddr = "203.0.113.9".parse().unwrap();
        // a client that has just locked itself out of one link, and a link under attack with failures from several addresses
        t.fail(victim, "locked-link", base);
        t.fail(victim, "locked-link", base);
        assert!(t.locked(victim, "locked-link", base).is_some());
        for i in 0..40_u8 {
            let ip: IpAddr = format!("198.51.100.{i}").parse().unwrap();
            t.fail(ip, "attacked-link", base);
        }
        // a flood of distinct links fills every table to its cap
        for i in 0..(CAP as u32 + 10) {
            let ip: IpAddr = format!("10.{}.{}.{}", (i >> 16) & 255, (i >> 8) & 255, i & 255)
                .parse()
                .unwrap();
            let id = format!("flood-{i}");
            t.fail(ip, &id, base + Duration::from_millis(u64::from(i) + 1));
        }
        {
            let g = t.m.lock().unwrap();
            for n in [g.pairs.len(), g.shares.len(), g.clients.len()] {
                assert!(
                    (CAP / 2..=CAP).contains(&n),
                    "bounded, and not emptied: {n}"
                );
            }
            // the OLDEST went (the attacked link's entry is among the oldest, by time), the newest stayed
            assert!(g.shares.contains_key(&format!("flood-{}", CAP as u32 + 9)));
            assert!(!g.shares.contains_key("attacked-link"));
        }
        // a block that is still running is never the one that goes
        assert!(
            t.locked(victim, "locked-link", base + Duration::from_secs(1))
                .is_some()
        );
    }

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

#[cfg(test)]
mod lock_tests {
    use super::*;

    fn ip(s: &str) -> IpAddr {
        s.parse().unwrap()
    }

    #[test]
    fn ten_wrong_passwords_block_that_client_for_that_link_only() {
        let t = Throttle::new(10, 3600, None);
        let (a, b) = (ip("203.0.113.5"), ip("198.51.100.5"));
        let now = Instant::now();
        for _ in 0..9 {
            t.fail(a, "LINKONE", now);
        }
        assert_eq!(t.locked(a, "LINKONE", now), None);
        t.fail(a, "LINKONE", now);
        let left = t.locked(a, "LINKONE", now).unwrap();
        assert!((3500..=3600).contains(&left));
        // another link, another client: not blocked
        assert_eq!(t.locked(a, "LINKTWO", now), None);
        assert_eq!(t.locked(b, "LINKONE", now), None);
        // over after the hour
        assert_eq!(
            t.locked(a, "LINKONE", now + Duration::from_secs(3601)),
            None
        );
    }

    #[test]
    fn zero_attempts_means_never() {
        let t = Throttle::new(0, 3600, None);
        let now = Instant::now();
        for _ in 0..50 {
            t.fail(ip("203.0.113.5"), "LINKONE", now);
        }
        assert_eq!(t.locked(ip("203.0.113.5"), "LINKONE", now), None);
    }

    #[test]
    fn a_block_survives_a_restart() {
        let d = std::env::temp_dir().join(format!("erish-lock-{}", std::process::id()));
        let t = Throttle::new(3, 600, Some(d.clone()));
        let now = Instant::now();
        for _ in 0..3 {
            t.fail(ip("203.0.113.5"), "LINKONE", now);
        }
        let again = Throttle::new(3, 600, Some(d.clone()));
        assert!(again.locked(ip("203.0.113.5"), "LINKONE", now).is_some());
        assert!(again.locked(ip("203.0.113.6"), "LINKONE", now).is_none());
        // a file that says the block is over is cleaned up
        std::fs::write(d.join("old"), "1").unwrap();
        again.sweep_locks();
        assert!(!d.join("old").exists());
        let _ = std::fs::remove_dir_all(d);
    }
}
