// SPDX-License-Identifier: MPL-2.0
//! The few pieces of CPython string semantics the policy depends on.
//!
//! The Python proxy is the specification (shared/docker-proxy-golden). Where it
//! calls `str.strip()`, `int()`, `re` with `\d`, `str.isalnum()` or `repr()`,
//! this module does what CPython 3.14 does, with CPython's own Unicode tables
//! (`pytables.rs`), not Rust's.

use crate::pytables::{ALNUM, ND_ZEROS, NON_PRINTABLE, SPACES};

fn in_ranges(c: u32, table: &[(u32, u32)]) -> bool {
    table
        .binary_search_by(|&(lo, hi)| {
            if hi < c {
                std::cmp::Ordering::Less
            } else if lo > c {
                std::cmp::Ordering::Greater
            } else {
                std::cmp::Ordering::Equal
            }
        })
        .is_ok()
}

/// `str.isspace()` for one character (also what `\s` and `str.strip()` use).
pub fn is_space(c: char) -> bool {
    SPACES.binary_search(&(c as u32)).is_ok()
}

/// `str.strip()` without arguments.
pub fn strip(s: &str) -> &str {
    s.trim_matches(is_space)
}

/// The value of a Unicode decimal digit (`\d` in a `str` pattern, and what
/// `int()` accepts), or `None`.
pub fn digit(c: char) -> Option<u32> {
    if c.is_ascii_digit() {
        return Some(c as u32 - 0x30);
    }
    let c = c as u32;
    let i = ND_ZEROS.partition_point(|&z| z <= c);
    if i == 0 {
        return None;
    }
    let zero = ND_ZEROS[i - 1];
    (c - zero < 10).then_some(c - zero)
}

/// `str.isalnum()` for one character.
pub fn is_alnum(c: char) -> bool {
    c.is_ascii_alphanumeric() || (!c.is_ascii() && in_ranges(c as u32, ALNUM))
}

/// `str.isprintable()` for one character.
pub fn is_printable(c: char) -> bool {
    if c.is_ascii() {
        return (' '..='~').contains(&c);
    }
    !in_ranges(c as u32, NON_PRINTABLE)
}

/// `int(text)` for a base-10 string: surrounding whitespace, an optional sign,
/// Unicode decimal digits, single underscores between digits. `None` where
/// Python raises ValueError. Saturates at the i128 range (every bound the
/// policy compares with is far below it).
pub fn int(text: &str) -> Option<i128> {
    let s = strip(text);
    let (neg, digits) = match s.chars().next() {
        Some('-') => (true, &s[1..]),
        Some('+') => (false, &s[1..]),
        _ => (false, s),
    };
    if digits.is_empty() {
        return None;
    }
    let mut value: i128 = 0;
    let mut prev_underscore = true; // no leading underscore
    for c in digits.chars() {
        if c == '_' {
            if prev_underscore {
                return None;
            }
            prev_underscore = true;
            continue;
        }
        let d = digit(c)?;
        value = value.saturating_mul(10).saturating_add(i128::from(d));
        prev_underscore = false;
    }
    if prev_underscore {
        return None; // trailing underscore
    }
    Some(if neg { -value } else { value })
}

/// The ASCII form of a run of Unicode decimal digits, or `None`.
pub fn ascii_digits(s: &str) -> Option<String> {
    s.chars()
        .map(|c| digit(c).map(|d| char::from(b'0' + d as u8)))
        .collect()
}

/// `repr(s)` of a Python `str`.
pub fn repr_str(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            c if c == quote || c == '\\' => {
                out.push('\\');
                out.push(c);
            }
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            c if is_printable(c) => out.push(c),
            c if (c as u32) <= 0xff => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) <= 0xffff => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(quote);
    out
}

/// `repr(x)` of a Python `float` (also what `json.dumps` writes for a finite float).
pub fn repr_float(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    // Rust's `{:e}` is the shortest representation that round-trips, like
    // CPython's repr: only the layout differs.
    let e = format!("{x:e}");
    let (mant, exp) = e.split_once('e').unwrap_or((&e, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let (neg, mant) = match mant.strip_prefix('-') {
        Some(m) => (true, m),
        None => (false, mant),
    };
    let digits: String = mant.chars().filter(|c| *c != '.').collect();
    let decpt = exp + 1; // position of the decimal point after the first digit
    let mut out = String::new();
    if neg {
        out.push('-');
    }
    if decpt > -4 && decpt <= 16 {
        if decpt <= 0 {
            out.push_str("0.");
            out.extend(std::iter::repeat_n('0', (-decpt) as usize));
            out.push_str(&digits);
        } else {
            let d = decpt as usize;
            if digits.len() <= d {
                out.push_str(&digits);
                out.extend(std::iter::repeat_n('0', d - digits.len()));
                out.push_str(".0");
            } else {
                out.push_str(&digits[..d]);
                out.push('.');
                out.push_str(&digits[d..]);
            }
        }
    } else {
        out.push_str(&digits[..1]);
        if digits.len() > 1 {
            out.push('.');
            out.push_str(&digits[1..]);
        }
        let e = decpt - 1;
        out.push('e');
        out.push(if e < 0 { '-' } else { '+' });
        out.push_str(&format!("{:02}", e.abs()));
    }
    out
}

/// Python `str.lower()` compared with an ASCII-lowercase literal.
///
/// Only ASCII letters and U+212A KELVIN SIGN lower to ASCII letters, and
/// `want` never needs a `k` where this is used, so an ASCII comparison is
/// exact: any other non-ASCII character makes the strings differ.
pub fn lower_eq(s: &str, want: &str) -> bool {
    s.len() == want.len() && s.is_ascii() && s.eq_ignore_ascii_case(want)
}

/// The ASCII-case-insensitive prefix test that `s.lower().startswith(p)` is
/// for an ASCII lowercase `p` without `k` (see [`lower_eq`]).
pub fn lower_starts_with(s: &str, p: &str) -> bool {
    s.get(..p.len())
        .is_some_and(|h| h.is_ascii() && h.eq_ignore_ascii_case(p))
}

/// Characters that `re.IGNORECASE` makes equal to an ASCII letter in a `str`
/// pattern, besides its two ASCII cases: U+017F LATIN SMALL LETTER LONG S for
/// `s`, U+0130/U+0131 (dotted capital and dotless small I) for `i`, U+212A
/// KELVIN SIGN for `k` (checked against CPython 3.14 over every code point).
pub fn ic_eq(c: char, letter: char) -> bool {
    if c.eq_ignore_ascii_case(&letter) {
        return true;
    }
    matches!(
        (letter.to_ascii_lowercase(), c),
        ('s', '\u{17f}') | ('i', '\u{130}' | '\u{131}') | ('k', '\u{212a}')
    )
}

/// The request method rule: `method.isalpha() and method.isupper()` on a
/// latin-1 decoded request line (every character is below U+0100).
pub fn method_ok(m: &str) -> bool {
    let mut upper = false;
    for c in m.chars() {
        match c {
            'A'..='Z' | '\u{c0}'..='\u{d6}' | '\u{d8}'..='\u{de}' => upper = true,
            _ => return false, // lowercase (incl. ª º µ ß-ÿ), or not a letter
        }
    }
    upper
}

/// `s[:n]` by code points.
pub fn head(s: &str, n: usize) -> &str {
    match s.char_indices().nth(n) {
        Some((i, _)) => &s[..i],
        None => s,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spaces_and_strip() {
        assert!(is_space(' ') && is_space('\u{1c}') && is_space('\u{85}') && is_space('\u{3000}'));
        assert!(!is_space('\u{200b}') && !is_space('x'));
        assert_eq!(strip("\u{a0} a b\u{2003}\n"), "a b");
    }

    #[test]
    fn digits_and_int() {
        assert_eq!(digit('7'), Some(7));
        assert_eq!(digit('\u{665}'), Some(5)); // ARABIC-INDIC FIVE
        assert_eq!(digit('\u{ff11}'), Some(1)); // FULLWIDTH ONE
        assert_eq!(digit('\u{b2}'), None); // superscript two is No, not Nd
        assert_eq!(int(" 1_000 "), Some(1000));
        assert_eq!(int("-0"), Some(0));
        assert_eq!(int("+7"), Some(7));
        assert_eq!(int("\u{661}\u{662}"), Some(12));
        for bad in ["", "_1", "1_", "1__0", "0x5", "1 2", "-", "abc", "1.0"] {
            assert_eq!(int(bad), None, "{bad:?}");
        }
        assert_eq!(int(&"9".repeat(60)), Some(i128::MAX));
    }

    #[test]
    fn repr_of_strings() {
        assert_eq!(repr_str("abc"), "'abc'");
        assert_eq!(repr_str("it's"), "\"it's\"");
        assert_eq!(repr_str("both ' and \""), "'both \\' and \"'");
        assert_eq!(repr_str("t\tn\nr\rb\\"), "'t\\tn\\nr\\rb\\\\'");
        assert_eq!(
            repr_str("\u{7f}\u{85}\u{a0}\u{ad}\u{e9}"),
            "'\\x7f\\x85\\xa0\\xad\u{e9}'"
        );
        assert_eq!(
            repr_str("\u{2028}\u{feff}\u{1f600}"),
            "'\\u2028\\ufeff\u{1f600}'"
        );
        assert_eq!(repr_str("\u{e000}\u{10ffff}"), "'\\ue000\\U0010ffff'");
    }

    #[test]
    fn repr_of_floats() {
        for (x, want) in [
            (1.5, "1.5"),
            (100000.0, "100000.0"),
            (1e16, "1e+16"),
            (1e15, "1000000000000000.0"),
            (0.0001, "0.0001"),
            (1e-5, "1e-05"),
            (-0.0, "-0.0"),
            (0.0, "0.0"),
            (6442450944.0, "6442450944.0"),
            (1.2345678901234567e-300, "1.2345678901234568e-300"),
            (123.456, "123.456"),
            (f64::INFINITY, "inf"),
        ] {
            assert_eq!(repr_float(x), want, "{x}");
        }
    }

    #[test]
    fn case_rules() {
        assert!(lower_eq("NoExec", "noexec") && !lower_eq("noexe\u{212a}", "noexec"));
        assert!(
            lower_starts_with("NR_INODES=5", "nr_inodes=")
                && !lower_starts_with("nr_\u{130}nodes=", "nr_inodes=")
        );
        assert!(
            ic_eq('\u{17f}', 's')
                && ic_eq('\u{212a}', 'k')
                && ic_eq('\u{131}', 'I')
                && !ic_eq('\u{17f}', 'k')
        );
        assert!(
            method_ok("GET")
                && method_ok("G\u{c9}T")
                && !method_ok("G\u{aa}T")
                && !method_ok("Get")
                && !method_ok("")
        );
        assert!(is_alnum('\u{e9}') && is_alnum('\u{661}') && !is_alnum('-'));
        assert_eq!(head("h\u{e9}llo", 2), "h\u{e9}");
    }
}
