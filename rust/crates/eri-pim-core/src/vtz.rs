// SPDX-License-Identifier: MPL-2.0
//! The rules of a `VTIMEZONE`, for a `TZID` that no zone database names.
//!
//! A calendar from a client that writes its own zone (`TZID:Customized Time Zone`, a vendor name, a zone this build does not
//! know) carries the rules with it. They are read here instead of being treated as UTC. What is understood is what real
//! clients write: one `STANDARD` and at most one `DAYLIGHT` observance that repeat every year (`FREQ=YEARLY;BYMONTH=m;BYDAY=nXX`,
//! or `BYMONTHDAY=d`), or a single fixed offset. The latest observance of each kind (by `DTSTART`) is applied to every year:
//! the history of a zone whose rules changed is not replayed. Anything else (several rule sets with different shapes,
//! `RDATE` onsets, an onset that is not yearly) is not understood, and the zone stays unresolved (read as UTC, flagged).
//!
//! RFC 5545 3.3.5: a wall time that does not exist (the hour skipped when the clocks go forward) is read with the offset in
//! force before the gap; one that exists twice (the hour repeated when they go back) is the first of the two.

use crate::ical::{Calendar, Component};
use chrono::{Datelike, Duration, NaiveDate, NaiveDateTime, Weekday};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Day {
    /// the n-th weekday of the month; `-1` is the last
    Nth(i8, Weekday),
    Of(u32),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Onset {
    month: u32,
    day: Day,
    /// seconds after midnight, on the wall clock in force just before the change
    secs: i64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Dst {
    off: i64,
    start: Onset,
    end: Onset,
}

/// The offsets of a zone, in seconds east of UTC.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Custom {
    std: i64,
    dst: Option<Dst>,
}

fn last_weekday(year: i32, month: u32, wd: Weekday) -> Option<NaiveDate> {
    let first_next = if month == 12 {
        NaiveDate::from_ymd_opt(year + 1, 1, 1)?
    } else {
        NaiveDate::from_ymd_opt(year, month + 1, 1)?
    };
    let mut d = first_next - Duration::days(1);
    while d.weekday() != wd {
        d -= Duration::days(1);
    }
    Some(d)
}

impl Onset {
    /// The wall time of the change in `year`, on the clock before it.
    fn wall(&self, year: i32) -> Option<NaiveDateTime> {
        let d = match self.day {
            Day::Of(n) => NaiveDate::from_ymd_opt(year, self.month, n)?,
            Day::Nth(-1, wd) => last_weekday(year, self.month, wd)?,
            Day::Nth(n, wd) => NaiveDate::from_weekday_of_month_opt(year, self.month, wd, n as u8)
                .or_else(|| last_weekday(year, self.month, wd))?,
        };
        Some(d.and_hms_opt(0, 0, 0)? + Duration::seconds(self.secs))
    }
}

impl Custom {
    /// A zone with one offset all year.
    pub fn fixed(secs: i64) -> Custom {
        Custom {
            std: secs,
            dst: None,
        }
    }

    /// The instants (as naive UTC) at which daylight time starts and ends in `year`.
    fn changes(&self, d: &Dst, year: i32) -> Option<(NaiveDateTime, NaiveDateTime)> {
        let s = d.start.wall(year)? - Duration::seconds(self.std);
        let e = d.end.wall(year)? - Duration::seconds(d.off);
        Some((s, e))
    }

    fn is_dst_at(&self, utc: NaiveDateTime) -> bool {
        let Some(d) = &self.dst else { return false };
        let year = (utc + Duration::seconds(self.std)).year();
        let Some((s, e)) = self.changes(d, year) else {
            return false;
        };
        if s < e {
            utc >= s && utc < e
        } else {
            utc >= s || utc < e
        }
    }

    /// The offset in force at a UTC instant.
    pub fn offset_at(&self, utc: NaiveDateTime) -> i64 {
        match &self.dst {
            Some(d) if self.is_dst_at(utc) => d.off,
            _ => self.std,
        }
    }

    /// The UTC instant of a wall time in this zone (gap: the offset before it; overlap: the first of the two).
    pub fn to_utc(&self, local: NaiveDateTime) -> NaiveDateTime {
        if let Some(d) = &self.dst {
            let as_dst = local - Duration::seconds(d.off);
            if self.is_dst_at(as_dst) {
                return as_dst;
            }
        }
        local - Duration::seconds(self.std)
    }

    /// The wall time in this zone of a UTC instant.
    pub fn to_local(&self, utc: NaiveDateTime) -> NaiveDateTime {
        utc + Duration::seconds(self.offset_at(utc))
    }
}

fn offset(s: &str) -> Option<i64> {
    let s = s.trim();
    let (sign, rest) = match s.as_bytes().first()? {
        b'+' => (1, &s[1..]),
        b'-' => (-1, &s[1..]),
        _ => return None,
    };
    if !(rest.len() == 4 || rest.len() == 6) || !rest.bytes().all(|c| c.is_ascii_digit()) {
        return None;
    }
    let n = |r: std::ops::Range<usize>| rest[r].parse::<i64>().ok();
    let secs = n(0..2)? * 3600 + n(2..4)? * 60 + if rest.len() == 6 { n(4..6)? } else { 0 };
    (secs < 24 * 3600).then_some(sign * secs)
}

fn weekday(s: &str) -> Option<Weekday> {
    Some(match s {
        "MO" => Weekday::Mon,
        "TU" => Weekday::Tue,
        "WE" => Weekday::Wed,
        "TH" => Weekday::Thu,
        "FR" => Weekday::Fri,
        "SA" => Weekday::Sat,
        "SU" => Weekday::Sun,
        _ => return None,
    })
}

struct Observance {
    from: i64,
    to: i64,
    start: NaiveDateTime,
    onset: Option<Onset>,
}

fn observance(c: &Component) -> Option<Observance> {
    let from = offset(&c.prop("TZOFFSETFROM")?.value)?;
    let to = offset(&c.prop("TZOFFSETTO")?.value)?;
    let start =
        NaiveDateTime::parse_from_str(c.prop("DTSTART")?.value.trim(), "%Y%m%dT%H%M%S").ok()?;
    let secs = (start - start.date().and_hms_opt(0, 0, 0)?).num_seconds();
    let onset = match c.prop("RRULE") {
        None => None,
        Some(r) => {
            let part = |k: &str| {
                r.value
                    .split(';')
                    .find_map(|p| p.trim().strip_prefix(k).and_then(|v| v.strip_prefix('=')))
            };
            if !part("FREQ").is_some_and(|f| f.eq_ignore_ascii_case("YEARLY"))
                || part("INTERVAL").is_some_and(|i| i != "1")
            {
                return None;
            }
            let month: u32 = part("BYMONTH")?
                .parse()
                .ok()
                .filter(|m| (1..=12).contains(m))?;
            let day = if let Some(d) = part("BYMONTHDAY") {
                Day::Of(d.parse().ok().filter(|d| (1..=31).contains(d))?)
            } else {
                let by = part("BYDAY")?;
                if by.contains(',') {
                    return None;
                }
                let split = by.len().checked_sub(2)?;
                let wd = weekday(by.get(split..)?)?;
                let n: i8 = match by.get(..split)? {
                    "" => part("BYSETPOS")?.parse().ok()?,
                    num => num.parse().ok()?,
                };
                if !(n == -1 || (1..=5).contains(&n)) {
                    return None;
                }
                Day::Nth(n, wd)
            };
            Some(Onset { month, day, secs })
        }
    };
    Some(Observance {
        from,
        to,
        start,
        onset,
    })
}

fn latest(c: &Component, kind: &str) -> Result<Option<Observance>, ()> {
    let mut all = Vec::new();
    for ch in c.children.iter().filter(|x| x.name == kind) {
        all.push(observance(ch).ok_or(())?);
    }
    Ok(all.into_iter().max_by_key(|o| o.start))
}

/// Read the zone a `VTIMEZONE` describes, or `None` for rules this module does not understand.
pub fn read(tz: &Component) -> Option<Custom> {
    let std = latest(tz, "STANDARD").ok()?;
    let day = latest(tz, "DAYLIGHT").ok()?;
    match (std, day) {
        (Some(s), None) => Some(Custom::fixed(s.to)),
        (None, Some(d)) => Some(Custom::fixed(d.to)),
        (Some(s), Some(d)) => match (s.onset, d.onset) {
            (Some(end), Some(start)) => Some(Custom {
                std: s.to,
                dst: Some(Dst {
                    off: d.to,
                    start,
                    end,
                }),
            }),
            // both observances are one-off changes: the later one is the offset in force
            (None, None) => Some(Custom::fixed(if s.start >= d.start { s.to } else { d.to })),
            _ => None,
        },
        (None, None) => None,
    }
}

/// The custom zones a calendar object carries.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Zones(Vec<(String, Option<Custom>)>);

impl Zones {
    pub fn none() -> Zones {
        Zones::default()
    }

    pub fn of(cal: &Calendar) -> Zones {
        Zones(
            cal.root
                .children
                .iter()
                .filter(|c| c.name == "VTIMEZONE")
                .filter_map(|c| {
                    let id = c.prop("TZID")?.value.trim().trim_matches('"').to_string();
                    Some((id, read(c)))
                })
                .collect(),
        )
    }

    pub fn get(&self, tzid: &str) -> Option<Custom> {
        let t = tzid.trim().trim_matches('"').trim();
        self.0.iter().find(|(id, _)| id == t).and_then(|(_, z)| *z)
    }
}
