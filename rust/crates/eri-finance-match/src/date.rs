// SPDX-License-Identifier: MPL-2.0
//! Calendar dates as a day number (no time zones, no clock): ISO `YYYY-MM-DD` in and out.

use serde::{Deserialize, Deserializer, Serialize, Serializer};
use std::fmt;

/// Days since 1970-01-01 (proleptic Gregorian).
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub struct Date(pub i32);

fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = y.div_euclid(400);
    let yoe = y - era * 400;
    let mp = if m > 2 { m - 3 } else { m + 9 };
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

pub fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ => {
            if (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 {
                29
            } else {
                28
            }
        }
    }
}

impl Date {
    pub fn from_ymd(y: i64, m: i64, d: i64) -> Option<Date> {
        if !(1..=9999).contains(&y) || !(1..=12).contains(&m) || d < 1 || d > days_in_month(y, m) {
            return None;
        }
        Some(Date(days_from_civil(y, m, d) as i32))
    }

    pub fn ymd(self) -> (i64, i64, i64) {
        civil_from_days(i64::from(self.0))
    }

    pub fn year(self) -> i64 {
        self.ymd().0
    }

    pub fn month(self) -> i64 {
        self.ymd().1
    }

    pub fn day(self) -> i64 {
        self.ymd().2
    }

    /// 0 = Monday ... 6 = Sunday.
    pub fn weekday(self) -> i64 {
        (i64::from(self.0) + 3).rem_euclid(7)
    }

    pub fn add_days(self, n: i64) -> Date {
        Date((i64::from(self.0) + n) as i32)
    }

    pub fn parse(s: &str) -> Option<Date> {
        let b = s.as_bytes();
        if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
            return None;
        }
        let num = |r: std::ops::Range<usize>| -> Option<i64> {
            let t = &s[r];
            if t.bytes().all(|c| c.is_ascii_digit()) {
                t.parse().ok()
            } else {
                None
            }
        };
        Date::from_ymd(num(0..4)?, num(5..7)?, num(8..10)?)
    }

    /// `YYYY-MM`.
    pub fn month_key(self) -> String {
        let (y, m, _) = self.ymd();
        format!("{y:04}-{m:02}")
    }

    /// `n` months later, on `anchor_day` clamped to the length of that month.
    pub fn add_months(self, n: i64, anchor_day: i64) -> Date {
        let (y, m, _) = self.ymd();
        let t = y * 12 + (m - 1) + n;
        let (ny, nm) = (t.div_euclid(12), t.rem_euclid(12) + 1);
        Date::from_ymd(ny, nm, anchor_day.min(days_in_month(ny, nm))).unwrap_or(self)
    }
}

impl fmt::Display for Date {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let (y, m, d) = self.ymd();
        write!(f, "{y:04}-{m:02}-{d:02}")
    }
}

impl Serialize for Date {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.collect_str(self)
    }
}

impl<'de> Deserialize<'de> for Date {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Date, D::Error> {
        let s = String::deserialize(d)?;
        Date::parse(&s).ok_or_else(|| serde::de::Error::custom("a date is YYYY-MM-DD"))
    }
}

/// Whole business days from the earlier to the later date (0 = same day), Monday to Friday minus
/// `holidays`: the days in `(earlier, later]` that are business days.
pub fn business_days_between(a: Date, b: Date, holidays: &std::collections::HashSet<Date>) -> i64 {
    let (a, b) = if a > b { (b, a) } else { (a, b) };
    let mut n = 0;
    let mut d = a;
    while d < b {
        d = d.add_days(1);
        if d.weekday() < 5 && !holidays.contains(&d) {
            n += 1;
        }
    }
    n
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip_and_weekday() {
        let d = Date::parse("2026-12-22").unwrap();
        assert_eq!(d.to_string(), "2026-12-22");
        assert_eq!(d.weekday(), 1); // Tuesday
        assert_eq!(Date::parse("1970-01-01").unwrap().0, 0);
        assert!(Date::parse("2026-02-29").is_none());
        assert!(Date::parse("2028-02-29").is_some());
        assert_eq!(d.month_key(), "2026-12");
    }

    #[test]
    fn months_clamp() {
        let d = Date::parse("2026-01-31").unwrap();
        assert_eq!(d.add_months(1, 31).to_string(), "2026-02-28");
        assert_eq!(d.add_months(13, 31).to_string(), "2027-02-28");
        assert_eq!(d.add_months(-2, 31).to_string(), "2025-11-30");
    }

    #[test]
    fn business_days() {
        let none = std::collections::HashSet::new();
        let fri = Date::parse("2026-12-18").unwrap();
        let mon = Date::parse("2026-12-21").unwrap();
        assert_eq!(business_days_between(fri, mon, &none), 1);
        assert_eq!(business_days_between(mon, fri, &none), 1);
        assert_eq!(business_days_between(fri, fri, &none), 0);
    }
}
