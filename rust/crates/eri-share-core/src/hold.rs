// SPDX-License-Identifier: MPL-2.0
//! The automatic hold of a reported link. Two writers, one decision:
//!
//! * the PUBLIC gateway records a report as a timestamp in its own state directory (`holds/<hash>`), and logs a `report` event;
//! * the producer's server records the owner's release as a timestamp in a `released` file inside the bundle (it owns the bundle).
//!
//! A link is held while its last report is NEWER than its last release. A release in the same second as a report wins, a later
//! report holds again. Revoking deletes the bundle, so nothing of this outlives it.

/// The file of the bundle that carries the time of the owner's last release.
pub const RELEASED_FILE: &str = "released";

/// A stamp read from a file: decimal seconds, nothing else, at most 20 bytes (the file is written by a peer, so it is hostile input).
pub fn parse_stamp(raw: &[u8]) -> Option<i64> {
    if raw.is_empty() || raw.len() > 20 {
        return None;
    }
    let t = std::str::from_utf8(raw).ok()?.trim();
    t.parse::<i64>().ok().filter(|n| *n > 0)
}

/// Held: there was a report and no release as recent.
pub fn is_held(reported: Option<i64>, released: Option<i64>) -> bool {
    match (reported, released) {
        (None, _) => false,
        (Some(_), None) => true,
        (Some(r), Some(rel)) => r > rel,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_report_holds_until_a_release_as_recent() {
        assert!(!is_held(None, None));
        assert!(!is_held(None, Some(5)));
        assert!(is_held(Some(10), None));
        assert!(is_held(Some(10), Some(9)));
        assert!(!is_held(Some(10), Some(10)));
        assert!(!is_held(Some(10), Some(11)));
    }

    #[test]
    fn stamps_are_read_strictly() {
        assert_eq!(parse_stamp(b"1790000000\n"), Some(1_790_000_000));
        for bad in [&b""[..], b"0", b"-4", b"abc", b"1 2", &[b'9'; 21][..]] {
            assert_eq!(parse_stamp(bad), None, "{bad:?}");
        }
    }
}
