// SPDX-License-Identifier: MPL-2.0
//! Names on the way in. The server keeps a name as it is given and refuses two names of one folder with the same key
//! (`casefold(NFC(name))`, the same rule as `eri_files_core::names::name_key`, mirrored here on purpose: this binary does not link
//! the Files core). Phones, Macs and Windows machines that will sync the space are stricter than the server, so by default a name is
//!
//! * put in NFC (a name that differs from another only in normalisation is one name to a person);
//! * stripped of control characters and of `\ : * ? " < > |`, which become `_` (`--keep-reserved` leaves them);
//! * stripped of a trailing dot or space, and a Windows device name (`CON`, `NUL`, `COM1`...) gets a `_` in front;
//! * cut to 255 bytes, keeping the extension, with a short hash of the original so two long names stay two;
//! * made unique in its folder (`name (2).ext`) when it collides with an earlier one (the earlier in sorted order keeps the name).

use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use unicode_normalization::UnicodeNormalization;

pub const MAX_NAME: usize = 255;

#[derive(Clone, Copy, Debug)]
pub struct NameRules {
    pub nfc: bool,
    pub portable: bool,
}

impl Default for NameRules {
    fn default() -> Self {
        NameRules {
            nfc: true,
            portable: true,
        }
    }
}

/// `casefold(NFC(name))`, the server's uniqueness key.
pub fn name_key(name: &str) -> String {
    name.nfc().collect::<String>().to_lowercase()
}

const DEVICE: [&str; 22] = [
    "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8",
    "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
];

/// What a clean name looks like, and how: `(name, rewritten)`.
pub fn clean(name: &str, rules: NameRules) -> (String, bool) {
    let mut s: String = if rules.nfc {
        name.nfc().collect()
    } else {
        name.to_owned()
    };
    if rules.portable {
        s = s
            .chars()
            .map(|c| {
                if c.is_control() || "\\:*?\"<>|".contains(c) {
                    '_'
                } else {
                    c
                }
            })
            .collect();
        s = s.trim_end_matches(['.', ' ']).trim_start().to_owned();
        let stem = s.split('.').next().unwrap_or("").to_ascii_uppercase();
        if DEVICE.contains(&stem.as_str()) {
            s.insert(0, '_');
        }
    } else {
        s = s.replace(['\0', '/'], "_");
    }
    if s.is_empty() || s == "." || s == ".." {
        s = "_".to_owned();
    }
    if s.len() > MAX_NAME {
        s = shorten(&s, name);
    }
    let changed = s != name;
    (s, changed)
}

/// Cut `s` to `MAX_NAME` bytes: stem (on a character boundary) + `~` + 8 hex of the original + extension.
fn shorten(s: &str, original: &str) -> String {
    let (stem, ext) = match s.rfind('.') {
        Some(i) if i > 0 && s.len() - i <= 24 => (&s[..i], &s[i..]),
        _ => (s, ""),
    };
    let tag = {
        let d = Sha256::digest(original.as_bytes());
        d[..4]
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect::<String>()
    };
    let room = MAX_NAME - ext.len() - tag.len() - 1;
    let mut cut = room.min(stem.len());
    while !stem.is_char_boundary(cut) {
        cut -= 1;
    }
    format!("{}~{tag}{ext}", &stem[..cut])
}

/// `name (n).ext` for the n-th claimant of a key.
pub fn numbered(name: &str, n: u32) -> String {
    let (stem, ext) = match name.rfind('.') {
        Some(i) if i > 0 && name.len() - i <= 24 => (&name[..i], &name[i..]),
        _ => (name, ""),
    };
    let tail = format!(" ({n}){ext}");
    let mut cut = stem.len().min(MAX_NAME.saturating_sub(tail.len()));
    while !stem.is_char_boundary(cut) {
        cut -= 1;
    }
    format!("{}{tail}", &stem[..cut])
}

/// Which keys are taken, per destination folder (`space/dir`).
#[derive(Default)]
pub struct Claims {
    taken: BTreeMap<String, BTreeSet<String>>,
}

pub struct Claimed {
    pub name: String,
    pub sanitized: bool,
    pub collided: bool,
}

impl Claims {
    /// Reserve a name that is already decided (a copy that an earlier run made), whatever it collides with.
    pub fn reserve(&mut self, folder: &str, name: &str) {
        self.taken
            .entry(folder.to_owned())
            .or_default()
            .insert(name_key(name));
    }

    /// The name that `source` becomes in `folder`.
    pub fn claim(&mut self, folder: &str, source: &str, rules: NameRules) -> Claimed {
        let (base, sanitized) = clean(source, rules);
        let set = self.taken.entry(folder.to_owned()).or_default();
        let mut name = base.clone();
        let mut n = 1;
        let mut collided = false;
        while set.contains(&name_key(&name)) {
            collided = true;
            n += 1;
            name = numbered(&base, n);
        }
        set.insert(name_key(&name));
        Claimed {
            name,
            sanitized,
            collided,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nfd_becomes_nfc_and_reserved_characters_go() {
        let (n, c) = clean("cafe\u{301}.txt", NameRules::default());
        assert_eq!(n, "caf\u{e9}.txt");
        assert!(c);
        assert_eq!(clean("a:b*c?.txt", NameRules::default()).0, "a_b_c_.txt");
        assert_eq!(clean("report. ", NameRules::default()).0, "report");
        assert_eq!(clean("CON.txt", NameRules::default()).0, "_CON.txt");
        assert_eq!(
            clean("fine.txt", NameRules::default()),
            ("fine.txt".into(), false)
        );
    }

    #[test]
    fn a_long_name_keeps_its_extension_and_stays_distinct() {
        let a = format!("{}1.pdf", "x".repeat(300));
        let b = format!("{}2.pdf", "x".repeat(300));
        let (na, _) = clean(&a, NameRules::default());
        let (nb, _) = clean(&b, NameRules::default());
        assert!(na.len() <= MAX_NAME && na.ends_with(".pdf"));
        assert_ne!(na, nb);
        let m = format!("{}.txt", "é".repeat(200));
        assert!(clean(&m, NameRules::default()).0.len() <= MAX_NAME);
    }

    #[test]
    fn case_and_normalisation_collisions_get_numbers() {
        let mut c = Claims::default();
        let r = NameRules::default();
        assert_eq!(c.claim("s/d", "Report.PDF", r).name, "Report.PDF");
        let x = c.claim("s/d", "report.pdf", r);
        assert_eq!(x.name, "report (2).pdf");
        assert!(x.collided);
        assert_eq!(c.claim("s/d", "caf\u{e9}", r).name, "caf\u{e9}");
        assert_eq!(c.claim("s/d", "cafe\u{301}", r).name, "caf\u{e9} (2)");
        assert_eq!(c.claim("s/other", "report.pdf", r).name, "report.pdf");
    }
}
