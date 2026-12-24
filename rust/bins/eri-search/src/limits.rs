// SPDX-License-Identifier: MPL-2.0
//! The circuit breaker (negative cache per provider) and the token bucket that keeps bursts away from the internal SearXNG.

use crate::providers::ErrorKind;
use std::collections::HashMap;
use std::sync::Mutex;

#[derive(Clone, Copy, Debug)]
pub struct BreakerCfg {
    /// consecutive plain failures (timeouts, 5xx) before the breaker opens
    pub threshold: u32,
    pub base_secs: i64,
    pub max_secs: i64,
}

#[derive(Default)]
struct Slot {
    fails: u32,
    open_until: i64,
    last: Option<ErrorKind>,
}

/// One slot per provider. Open means "do not ask until `open_until`"; after that one request is let through as the probe, and a
/// second failure backs off for twice as long (up to `max_secs`).
pub struct Breaker {
    cfg: Mutex<BreakerCfg>,
    slots: Mutex<HashMap<&'static str, Slot>>,
}

impl Breaker {
    pub fn new(cfg: BreakerCfg) -> Self {
        Breaker {
            cfg: Mutex::new(cfg),
            slots: Mutex::new(HashMap::new()),
        }
    }

    fn slots(&self) -> std::sync::MutexGuard<'_, HashMap<&'static str, Slot>> {
        self.slots.lock().unwrap_or_else(|p| p.into_inner())
    }

    pub fn set_cfg(&self, cfg: BreakerCfg) {
        *self.cfg.lock().unwrap_or_else(|p| p.into_inner()) = cfg;
    }

    /// Seconds until the provider may be asked again, or 0.
    pub fn open_for(&self, provider: &str, now: i64) -> i64 {
        self.slots()
            .get(provider)
            .map(|s| (s.open_until - now).max(0))
            .unwrap_or(0)
    }

    pub fn last_error(&self, provider: &str) -> Option<ErrorKind> {
        self.slots().get(provider).and_then(|s| s.last)
    }

    pub fn success(&self, provider: &'static str) {
        self.slots().remove(provider);
    }

    pub fn failure(&self, provider: &'static str, kind: ErrorKind, now: i64) {
        let c = *self.cfg.lock().unwrap_or_else(|p| p.into_inner());
        let mut g = self.slots();
        let s = g.entry(provider).or_default();
        s.fails = s.fails.saturating_add(1);
        s.last = Some(kind);
        // a refused key, an empty quota or a rate limit will not heal in a second: open at once
        let at_once = matches!(
            kind,
            ErrorKind::Auth | ErrorKind::Quota | ErrorKind::RateLimited
        );
        let threshold = if at_once { 1 } else { c.threshold.max(1) };
        if s.fails >= threshold {
            let steps = (s.fails - threshold).min(16);
            let mut wait = c.base_secs.saturating_mul(1i64 << steps);
            if matches!(kind, ErrorKind::Auth | ErrorKind::Quota) {
                wait = wait.max(600);
            }
            s.open_until = now + wait.clamp(1, c.max_secs.max(1));
        }
    }
}

/// A token bucket: `rate` tokens a second, up to `burst`.
pub struct Bucket {
    rate: f64,
    burst: f64,
    state: Mutex<(f64, f64)>, // tokens, last refill (seconds, monotonic)
    start: std::time::Instant,
}

impl Bucket {
    pub fn new(rate: f64, burst: u32) -> Self {
        let burst = f64::from(burst.max(1));
        Bucket {
            rate,
            burst,
            state: Mutex::new((burst, 0.0)),
            start: std::time::Instant::now(),
        }
    }

    /// Take a token now, or say how many seconds until one is there.
    pub fn take(&self) -> Result<(), f64> {
        let now = self.start.elapsed().as_secs_f64();
        let mut g = self.state.lock().unwrap_or_else(|p| p.into_inner());
        g.0 = (g.0 + (now - g.1) * self.rate).min(self.burst);
        g.1 = now;
        if g.0 >= 1.0 {
            g.0 -= 1.0;
            Ok(())
        } else {
            Err((1.0 - g.0) / self.rate)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn b() -> Breaker {
        Breaker::new(BreakerCfg {
            threshold: 2,
            base_secs: 30,
            max_secs: 300,
        })
    }

    #[test]
    fn plain_failures_back_off_and_success_resets() {
        let b = b();
        b.failure("x", ErrorKind::Unavailable, 1000);
        assert_eq!(b.open_for("x", 1000), 0, "one timeout is not enough");
        b.failure("x", ErrorKind::Unavailable, 1000);
        assert_eq!(b.open_for("x", 1000), 30);
        b.failure("x", ErrorKind::Unavailable, 1100);
        assert_eq!(b.open_for("x", 1100), 60);
        for _ in 0..10 {
            b.failure("x", ErrorKind::Unavailable, 2000);
        }
        assert_eq!(b.open_for("x", 2000), 300, "capped");
        b.success("x");
        assert_eq!(b.open_for("x", 2000), 0);
    }

    #[test]
    fn quota_and_auth_open_at_once_and_long() {
        let b = b();
        b.failure("q", ErrorKind::Quota, 0);
        assert_eq!(
            b.open_for("q", 0),
            300,
            "max_secs bounds even the long wait"
        );
        b.failure("r", ErrorKind::RateLimited, 0);
        assert_eq!(b.open_for("r", 0), 30);
    }

    #[test]
    fn bucket_refills() {
        let k = Bucket::new(1000.0, 2);
        assert!(k.take().is_ok() && k.take().is_ok());
        assert!(k.take().is_err());
        std::thread::sleep(std::time::Duration::from_millis(10));
        assert!(k.take().is_ok());
    }
}
