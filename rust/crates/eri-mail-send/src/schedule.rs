// SPDX-License-Identifier: MPL-2.0
//! Send-later times. A person says «tomorrow 08:00» in an IANA zone; the store keeps UTC seconds plus the zone name.
//! DST: a local time that does not exist (spring forward) moves forward to the first valid instant after the gap; an ambiguous one
//! (autumn back) takes its first occurrence.
use chrono::{Duration, LocalResult, NaiveDate, NaiveDateTime, NaiveTime, TimeZone, Utc};
use chrono_tz::Tz;

pub const MAX_HORIZON_S: i64 = 366 * 86_400;

pub fn parse_tz(name: &str) -> Option<Tz> {
    name.parse::<Tz>().ok()
}

/// UTC epoch seconds of a wall-clock time in `tz`.
pub fn local_to_utc(tz: Tz, local: NaiveDateTime) -> i64 {
    match tz.from_local_datetime(&local) {
        LocalResult::Single(t) => t.with_timezone(&Utc).timestamp(),
        LocalResult::Ambiguous(first, _) => first.with_timezone(&Utc).timestamp(),
        LocalResult::None => {
            // inside a gap: walk forward minute by minute (gaps are at most a few hours) to the first instant that exists
            let mut t = local;
            for _ in 0..(6 * 60) {
                t += Duration::minutes(1);
                if let LocalResult::Single(x) | LocalResult::Ambiguous(x, _) =
                    tz.from_local_datetime(&t)
                {
                    return x.with_timezone(&Utc).timestamp();
                }
            }
            local.and_utc().timestamp()
        }
    }
}

/// «Preset» -> UTC. `now` is UTC seconds. Presets: `later_today` (18:00, or +3 h when that has passed), `tomorrow` (08:00),
/// `weekend` (next Saturday 09:00), `next_week` (next Monday 08:00).
pub fn preset(name: &str, tz: Tz, now: i64) -> Option<i64> {
    use chrono::Datelike;
    let local_now = Utc
        .timestamp_opt(now, 0)
        .single()?
        .with_timezone(&tz)
        .naive_local();
    let day = |d: NaiveDate, h: u32| {
        local_to_utc(
            tz,
            d.and_time(NaiveTime::from_hms_opt(h, 0, 0).expect("valid hour")),
        )
    };
    let today = local_now.date();
    match name {
        "later_today" => {
            let t = day(today, 18);
            Some(if t > now + 600 { t } else { now + 3 * 3600 })
        }
        "tomorrow" => Some(day(today.succ_opt()?, 8)),
        "weekend" => {
            let add = (5 + 7 - i64::from(today.weekday().num_days_from_monday())) % 7;
            let add = if add == 0 { 7 } else { add };
            Some(day(today + Duration::days(add), 9))
        }
        "next_week" => {
            let add = 7 - i64::from(today.weekday().num_days_from_monday());
            Some(day(today + Duration::days(add), 8))
        }
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn at(tz: &str, y: i32, m: u32, d: u32, h: u32, mi: u32) -> i64 {
        local_to_utc(
            parse_tz(tz).unwrap(),
            NaiveDate::from_ymd_opt(y, m, d)
                .unwrap()
                .and_hms_opt(h, mi, 0)
                .unwrap(),
        )
    }

    #[test]
    fn dst_forward_gap_moves_to_the_first_valid_instant() {
        // Europe/Paris 2027-03-28 02:30 does not exist: 02:00 -> 03:00 local, i.e. 01:00 UTC -> so 03:00 CEST = 01:00 UTC
        assert_eq!(
            at("Europe/Paris", 2027, 3, 28, 2, 30),
            at("Europe/Paris", 2027, 3, 28, 3, 0)
        );
        // an ordinary winter and summer day differ by the offset
        assert_eq!(
            at("Europe/Paris", 2027, 1, 10, 8, 0),
            at("UTC", 2027, 1, 10, 7, 0)
        );
        assert_eq!(
            at("Europe/Paris", 2027, 7, 10, 8, 0),
            at("UTC", 2027, 7, 10, 6, 0)
        );
    }

    #[test]
    fn dst_back_ambiguity_takes_the_first_occurrence() {
        // 2027-10-31 02:30 happens twice in Paris (CEST then CET): the first is 00:30 UTC
        assert_eq!(
            at("Europe/Paris", 2027, 10, 31, 2, 30),
            at("UTC", 2027, 10, 31, 0, 30)
        );
    }

    #[test]
    fn tomorrow_morning_survives_the_change_of_offset() {
        let tz = parse_tz("Europe/Paris").unwrap();
        // Saturday 2027-03-27 22:00 Paris (CET = UTC+1): «tomorrow 08:00» is Sunday 08:00 CEST (UTC+2) = 06:00 UTC
        let now = at("Europe/Paris", 2027, 3, 27, 22, 0);
        assert_eq!(
            preset("tomorrow", tz, now),
            Some(at("UTC", 2027, 3, 28, 6, 0))
        );
    }

    #[test]
    fn weekend_and_next_week_presets() {
        let tz = parse_tz("UTC").unwrap();
        let wed = at("UTC", 2027, 1, 6, 10, 0); // a Wednesday
        assert_eq!(
            preset("weekend", tz, wed),
            Some(at("UTC", 2027, 1, 9, 9, 0))
        );
        assert_eq!(
            preset("next_week", tz, wed),
            Some(at("UTC", 2027, 1, 11, 8, 0))
        );
        assert_eq!(preset("nope", tz, wed), None);
    }
}
