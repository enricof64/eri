// SPDX-License-Identifier: MPL-2.0
//! Rate limit and quiet hours.

use std::io::Read;
use std::time::{Duration, Instant};

/// A reader that keeps to `rate` bytes per second on average (`0`: no limit).
pub struct Paced<R: Read> {
    inner: R,
    rate: u64,
    start: Instant,
    seen: u64,
}

impl<R: Read> Paced<R> {
    pub fn new(inner: R, rate: u64) -> Paced<R> {
        Paced {
            inner,
            rate,
            start: Instant::now(),
            seen: 0,
        }
    }
}

impl<R: Read> Read for Paced<R> {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        let n = self.inner.read(buf)?;
        if self.rate > 0 && n > 0 {
            self.seen += n as u64;
            let due = Duration::from_secs_f64(self.seen as f64 / self.rate as f64);
            if let Some(wait) = due.checked_sub(self.start.elapsed()) {
                std::thread::sleep(wait.min(Duration::from_secs(5)));
            }
        }
        Ok(n)
    }
}

/// `HH:MM-HH:MM`: the part of the day (local time) in which nothing is copied. A window that crosses midnight is fine.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Quiet {
    from: u32,
    to: u32,
}

impl Quiet {
    pub fn parse(s: &str) -> Option<Quiet> {
        let (a, b) = s.split_once('-')?;
        let m = |t: &str| {
            let (h, mi) = t.trim().split_once(':')?;
            let (h, mi): (u32, u32) = (h.parse().ok()?, mi.parse().ok()?);
            (h < 24 && mi < 60).then_some(h * 60 + mi)
        };
        let (from, to) = (m(a)?, m(b)?);
        (from != to).then_some(Quiet { from, to })
    }

    /// Minutes since local midnight.
    pub fn contains(&self, minute: u32) -> bool {
        if self.from < self.to {
            (self.from..self.to).contains(&minute)
        } else {
            minute >= self.from || minute < self.to
        }
    }

    /// Minutes until the window ends, from `minute` (0 outside it).
    pub fn minutes_left(&self, minute: u32) -> u32 {
        if !self.contains(minute) {
            return 0;
        }
        (self.to + 1440 - minute) % 1440
    }
}

pub fn local_minute() -> u32 {
    use chrono::Timelike;
    let n = chrono::Local::now();
    n.hour() * 60 + n.minute()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quiet_windows() {
        let q = Quiet::parse("08:00-23:00").unwrap();
        assert!(q.contains(8 * 60) && q.contains(22 * 60 + 59));
        assert!(!q.contains(23 * 60) && !q.contains(3 * 60));
        assert_eq!(q.minutes_left(22 * 60), 60);
        let w = Quiet::parse("22:00-06:00").unwrap();
        assert!(w.contains(23 * 60) && w.contains(5 * 60) && !w.contains(12 * 60));
        assert_eq!(w.minutes_left(23 * 60), 7 * 60);
        assert!(Quiet::parse("08:00-08:00").is_none() && Quiet::parse("25:00-01:00").is_none());
    }
}
