// SPDX-License-Identifier: MPL-2.0
//! Names. The client never rewrites a name; it only decides whether two names are "the same".
//!
//! * `key` is the server's uniqueness key (`casefold(NFC(name))`, same function as
//!   `eri-files-core::names::name_key`; a test in the simulation against the real store keeps them equal).
//! * `same_name`: equal up to Unicode normalization (NFC vs NFD is NOT a rename: macOS may hand
//!   back the other form of a name it was given).
//! * a difference in case alone IS a rename (`a.txt` -> `A.txt` is an explicit `move`).

use unicode_normalization::UnicodeNormalization;

pub fn key(name: &str) -> String {
    name.nfc().collect::<String>().to_lowercase()
}

pub fn nfc(name: &str) -> String {
    name.nfc().collect()
}

/// Same name up to normalization (case still matters).
pub fn same_name(a: &str, b: &str) -> bool {
    a == b || nfc(a) == nfc(b)
}

pub fn parent_of(p: &str) -> &str {
    p.rsplit_once('/').map_or("", |(a, _)| a)
}

pub fn base_name(p: &str) -> &str {
    p.rsplit_once('/').map_or(p, |(_, b)| b)
}

pub fn join(a: &str, b: &str) -> String {
    if a.is_empty() {
        b.to_owned()
    } else {
        format!("{a}/{b}")
    }
}

/// `p` is `prefix` or below it.
pub fn is_under(p: &str, prefix: &str) -> bool {
    prefix.is_empty()
        || p == prefix
        || (p.len() > prefix.len() && p.starts_with(prefix) && p.as_bytes()[prefix.len()] == b'/')
}

/// Either path is the other or below it.
pub fn related(a: &str, b: &str) -> bool {
    is_under(a, b) || is_under(b, a)
}

/// Names the server never indexes and the client never syncs.
pub fn is_hidden(name: &str) -> bool {
    name == ".eri-root" || name.ends_with(".eri-part") || name == ".eri-sync"
}

/// Transient names used while breaking a rename cycle.
pub const SWAP_PREFIX: &str = ".eri-swap-";

/// What a platform cannot hold as a file name (macOS: `:`; Windows: more). Linux: nothing but `/` and NUL.
pub fn local_name_ok(name: &str, strict: bool) -> bool {
    if name.is_empty() || name == "." || name == ".." || name.contains(['/', '\0']) {
        return false;
    }
    !(strict && name.contains(':'))
}

/// `report.pdf` -> `report (conflict dev stamp).pdf`; a counter makes it unique when asked.
pub fn conflict_name(name: &str, dev: &str, stamp: &str, n: u32, is_dir: bool) -> String {
    let (stem, ext) = if is_dir {
        (name, "")
    } else {
        match name.rfind('.') {
            Some(i) if i > 0 && name.len() - i <= 12 => (&name[..i], &name[i..]),
            _ => (name, ""),
        }
    };
    if n <= 1 {
        format!("{stem} (conflict {dev} {stamp}){ext}")
    } else {
        format!("{stem} (conflict {dev} {stamp} {n}){ext}")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalization_is_not_a_rename_but_case_is() {
        assert!(same_name("caf\u{e9}.md", "cafe\u{301}.md"));
        assert!(!same_name("a.txt", "A.txt"));
        assert_eq!(key("A.txt"), key("a.txt"));
        assert_eq!(key("caf\u{e9}"), key("cafe\u{301}"));
    }

    #[test]
    fn prefixes() {
        assert!(is_under("a/b", "a"));
        assert!(!is_under("ab/c", "a"));
        assert!(related("a", "a/b/c"));
        assert!(is_under("x", ""));
    }
}
