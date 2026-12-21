// SPDX-License-Identifier: MPL-2.0
//! Python string semantics that are observable in the verdicts.

use subtle::ConstantTimeEq;

/// `str.isspace()` of Python: Unicode White_Space plus `\x1c`-`\x1f`.
fn is_py_space(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{1c}'..='\u{1f}')
}

/// `str.strip()`.
pub(crate) fn strip(s: &str) -> &str {
    s.trim_matches(is_py_space)
}

/// `_n(v)`: `str(v or "").strip().lower()`.
pub(crate) fn norm(s: &str) -> String {
    strip(s).to_lowercase()
}

/// Same, for an optional value (`None` is `""`).
pub(crate) fn norm_opt(s: Option<&str>) -> String {
    norm(s.unwrap_or(""))
}

/// Length in code points, as Python's `len()`.
pub(crate) fn code_points(s: &str) -> usize {
    s.chars().count()
}

/// `s[:n]` by code points.
pub(crate) fn take_chars(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// `secrets.compare_digest(a.encode(), b.encode())`: constant time on equal lengths, false on
/// different lengths (the length of a secret is not a secret here: it is a fixed config value).
pub(crate) fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    a.ct_eq(b).into()
}

/// Python truthiness of a JSON value.
pub(crate) fn truthy(v: &serde_json::Value) -> bool {
    use serde_json::Value as V;
    match v {
        V::Null => false,
        V::Bool(b) => *b,
        V::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        V::String(s) => !s.is_empty(),
        V::Array(a) => !a.is_empty(),
        V::Object(o) => !o.is_empty(),
    }
}

/// `datetime.fromisoformat` for the forms a registry snapshot carries, as microseconds since the
/// epoch (a naive value is UTC, as `Membership.expired` treats it). `None` for anything else: a
/// malformed expiry is "no expiry", exactly as `_snapshot_membership` leaves it.
pub(crate) fn parse_iso_micros(s: &str) -> Option<i128> {
    let s = s.trim();
    let (date, rest) = match s.find(['T', 't', ' ']) {
        Some(i) => (&s[..i], Some(&s[i + 1..])),
        None => (s, None),
    };
    let mut d = date.split('-');
    let (y, mo, da) = (d.next()?, d.next()?, d.next()?);
    if d.next().is_some() || y.len() != 4 || mo.len() != 2 || da.len() != 2 {
        return None;
    }
    let (y, mo, da): (i64, i64, i64) = (y.parse().ok()?, mo.parse().ok()?, da.parse().ok()?);
    if !(1..=9999).contains(&y) || !(1..=12).contains(&mo) || da < 1 || da > days_in_month(y, mo) {
        return None;
    }
    let (mut h, mut mi, mut se, mut micro, mut off) = (0i64, 0i64, 0i64, 0i64, 0i64);
    if let Some(t) = rest {
        let (clock, tz) = match t.find(['Z', 'z', '+', '-']) {
            Some(i) => (&t[..i], Some(&t[i..])),
            None => (t, None),
        };
        let mut c = clock.split(':');
        h = c.next()?.parse().ok()?;
        mi = c.next().map_or(Some(0), |x| x.parse().ok())?;
        if let Some(sec) = c.next() {
            let (whole, frac) = sec.split_once('.').unwrap_or((sec, ""));
            se = whole.parse().ok()?;
            if frac.len() > 6 || !frac.bytes().all(|b| b.is_ascii_digit()) {
                return None;
            }
            micro = format!("{frac:0<6}").parse().ok()?;
        }
        if c.next().is_some()
            || !(0..24).contains(&h)
            || !(0..60).contains(&mi)
            || !(0..60).contains(&se)
        {
            return None;
        }
        if let Some(tz) = tz
            && tz != "Z"
            && tz != "z"
        {
            let sign = if tz.starts_with('-') { -1 } else { 1 };
            let mut p = tz[1..].split(':');
            let (oh, om): (i64, i64) = (
                p.next()?.parse().ok()?,
                p.next().map_or(Some(0), |x| x.parse().ok())?,
            );
            if p.next().is_some() || oh > 23 || om > 59 {
                return None;
            }
            off = sign * (oh * 3600 + om * 60);
        }
    }
    let secs = days_from_civil(y, mo, da) * 86_400 + h * 3600 + mi * 60 + se - off;
    Some(i128::from(secs) * 1_000_000 + i128::from(micro))
}

fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        _ if (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 => 29,
        _ => 28,
    }
}

/// Days since 1970-01-01 of a proleptic Gregorian date.
pub(crate) fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = if m <= 2 { y - 1 } else { y };
    let era = (if y >= 0 { y } else { y - 399 }) / 400;
    let yoe = y - era * 400;
    let doy = (153 * (if m > 2 { m - 3 } else { m + 9 }) + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strip_matches_python_isspace() {
        assert_eq!(strip("\u{1c} a \u{a0}\u{85}"), "a");
        assert_eq!(norm("  BoB\t"), "bob");
    }

    #[test]
    fn iso_forms_of_the_snapshot() {
        let day = 86_400_000_000i128;
        assert_eq!(parse_iso_micros("1970-01-02T00:00:00+00:00"), Some(day));
        assert_eq!(parse_iso_micros("1970-01-02"), Some(day));
        assert_eq!(parse_iso_micros("1970-01-02T01:00:00+01:00"), Some(day));
        assert_eq!(parse_iso_micros("1970-01-01T00:00:00.5Z"), Some(500_000));
        assert_eq!(parse_iso_micros("not a date"), None);
        assert_eq!(parse_iso_micros("2026-13-01"), None);
        assert_eq!(parse_iso_micros("2026-12-01"), Some(1_796_083_200_000_000));
    }
}
