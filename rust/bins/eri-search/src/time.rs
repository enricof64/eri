// SPDX-License-Identifier: MPL-2.0
//! The clock and the UTC calendar keys of the caps. The clock can be fixed for a test (month rollover without waiting a month).

use std::sync::Arc;
use std::sync::atomic::{AtomicI64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone, Debug)]
pub struct Clock {
    fixed: Option<Arc<AtomicI64>>,
}

impl Clock {
    pub fn system() -> Self {
        Clock { fixed: None }
    }

    /// A clock that stands at `t` (seconds since the epoch) until `set` moves it.
    pub fn fixed(t: i64) -> (Self, Arc<AtomicI64>) {
        let a = Arc::new(AtomicI64::new(t));
        (
            Clock {
                fixed: Some(a.clone()),
            },
            a,
        )
    }

    pub fn now(&self) -> i64 {
        match &self.fixed {
            Some(a) => a.load(Ordering::SeqCst),
            None => SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs() as i64)
                .unwrap_or(0),
        }
    }
}

/// (year, month, day) of an epoch second, UTC (days-from-civil algorithm of H. Hinnant, public domain).
pub fn civil(t: i64) -> (i64, u32, u32) {
    let z = t.div_euclid(86_400) + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

/// `2026-12-24`
pub fn day_key(t: i64) -> String {
    let (y, m, d) = civil(t);
    format!("{y:04}-{m:02}-{d:02}")
}

/// `2026-12`
pub fn month_key(t: i64) -> String {
    let (y, m, _) = civil(t);
    format!("{y:04}-{m:02}")
}

/// `2026-12-24T01:02:03Z`
pub fn iso(t: i64) -> String {
    let (y, m, d) = civil(t);
    let s = t.rem_euclid(86_400);
    format!(
        "{y:04}-{m:02}-{d:02}T{:02}:{:02}:{:02}Z",
        s / 3600,
        (s / 60) % 60,
        s % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn calendar_keys() {
        assert_eq!(day_key(0), "1970-01-01");
        assert_eq!(day_key(1_798_070_400), "2026-12-24");
        assert_eq!(month_key(1_798_070_400), "2026-12");
        // the last second of a month and the first of the next
        assert_eq!(month_key(1_798_761_599), "2026-12");
        assert_eq!(month_key(1_798_761_600), "2027-01");
        assert_eq!(day_key(951_782_400), "2000-02-29");
        assert_eq!(iso(1_798_070_400 + 3723), "2026-12-24T01:02:03Z");
    }
}
