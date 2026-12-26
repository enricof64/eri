// SPDX-License-Identifier: MPL-2.0
//! Telephone numbers: the E.164 form used as a lookup key (the caller index, duplicate detection).

/// `+<country><number>`, or `None` when the text has too few or too many digits. `default_cc` (digits only, e.g. `39`)
/// is added in front of a national number that starts with a single `0`. Deliberately simple: it is an index key, the
/// number the person typed stays in the card untouched.
pub fn normalize_e164(raw: &str, default_cc: &str) -> Option<String> {
    let t = raw.trim();
    let t = t
        .strip_prefix("tel:")
        .or_else(|| t.strip_prefix("TEL:"))
        .unwrap_or(t);
    let t = t.split([';', ',']).next().unwrap_or(t); // `tel:+1555…;ext=12`
    let plus = t.starts_with('+');
    let digits: String = t.chars().filter(|c| c.is_ascii_digit()).collect();
    if digits.is_empty() {
        return None;
    }
    let full = if plus {
        digits
    } else if let Some(rest) = digits.strip_prefix("00") {
        rest.to_string()
    } else if let Some(rest) = digits.strip_prefix('0') {
        format!("{}{}", default_cc.trim_start_matches('+'), rest)
    } else {
        digits
    };
    if (7..=15).contains(&full.len()) {
        Some(format!("+{full}"))
    } else {
        None
    }
}
