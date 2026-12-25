// SPDX-License-Identifier: MPL-2.0
//! The manifest of a published bundle (section 4.2 of docs/dev/eri-files-share-links.md): the contract between the producer
//! that writes a bundle and the public gateway that serves it.
//!
//! The reader is strict, because the file is read by the public side: unknown fields, an unbounded list, a path that could
//! climb out, a password hash with foreign parameters or an `inline` flag on a risky kind all make the bundle not exist.

use crate::{ids, names, pass};
use serde::{Deserialize, Serialize};

pub const VERSION: u32 = 1;
pub const MAX_JSON: usize = 2 * 1024 * 1024;
pub const MAX_ENTRIES: usize = 2000;
pub const MAX_NOTE: usize = 500;
pub const MAX_TITLE: usize = 200;
pub const MAX_SHARER: usize = 60;
/// The longest TOTAL life of any bundle, whatever the producer (creation plus every extension). A producer or a gateway policy
/// may set a lower one.
pub const MAX_LIFE_SECS: i64 = 180 * 86400;
/// At creation, and for each extension counted from now.
pub const WINDOW_SECS: i64 = 30 * 86400;
pub const DEFAULT_LIFE_SECS: i64 = 7 * 86400;

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Entry {
    /// The blob is `f/<n>`; `n` is the position in the list.
    pub n: u32,
    pub path: String,
    pub size: u64,
    /// BLAKE3 of the content, lower-case hex.
    pub blake3: String,
    pub kind: String,
    pub inline: bool,
    /// The file did not go through the virus scan (too big for the scanner, or the scan was off): the public page says so for this file.
    /// Absent (false) for every scanned file, so a manifest without it reads as before.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub unscanned: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Manifest {
    pub v: u32,
    pub id: String,
    pub producer: String,
    pub created: i64,
    pub expires: i64,
    /// argon2id PHC string with the fixed parameters.
    pub password: String,
    /// Bumped when the password changes: a session of the old password stops working.
    pub epoch: u32,
    pub max_downloads: Option<u32>,
    /// `download` or `view`.
    pub mode: String,
    pub note: String,
    pub title: String,
    /// The sharer's first name, shown as "<name> shared files with you". Absent when the owner switched it off or the name is unknown:
    /// the page then keeps its neutral title. Plain text, bounded, no control or bidi characters.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub sharer_label: Option<String>,
    /// What the scan said: `clean`, or `unscanned` (the scanner did not answer or the file was too big). An infected file never
    /// makes a bundle. The page says so when it is `unscanned`.
    pub scan: String,
    pub entries: Vec<Entry>,
}

fn producer_ok(p: &str) -> bool {
    !p.is_empty()
        && p.len() <= 16
        && p.bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
}

fn text_ok(s: &str, max: usize) -> bool {
    s.chars().count() <= max
        && !s.chars().any(|c| c.is_control() && c != '\n')
        && !names::has_bidi(s)
}

impl Manifest {
    pub fn parse(bytes: &[u8]) -> Result<Manifest, String> {
        if bytes.len() > MAX_JSON {
            return Err("manifest too large".into());
        }
        let m: Manifest = serde_json::from_slice(bytes).map_err(|e| format!("manifest: {e}"))?;
        m.validate()?;
        Ok(m)
    }

    pub fn to_json(&self) -> Result<Vec<u8>, String> {
        self.validate()?;
        serde_json::to_vec_pretty(self).map_err(|e| e.to_string())
    }

    pub fn validate(&self) -> Result<(), String> {
        let bad = |m: &str| Err(m.to_owned());
        if self.v != VERSION {
            return bad("unknown manifest version");
        }
        if !ids::valid_id(&self.id) {
            return bad("bad id");
        }
        if !producer_ok(&self.producer) {
            return bad("bad producer");
        }
        if self.expires <= self.created || self.expires - self.created > MAX_LIFE_SECS {
            return bad("bad lifetime");
        }
        if !pass::phc_ok(&self.password) {
            return bad("bad password hash");
        }
        if !matches!(self.mode.as_str(), "download" | "view") {
            return bad("bad mode");
        }
        if !matches!(self.scan.as_str(), "clean" | "unscanned") {
            return bad("bad scan state");
        }
        if self.max_downloads == Some(0) {
            return bad("max_downloads must be positive");
        }
        if !text_ok(&self.note, MAX_NOTE) || !text_ok(&self.title, MAX_TITLE) {
            return bad("bad note or title");
        }
        if let Some(n) = &self.sharer_label
            && (n.trim().is_empty() || n.contains('\n') || !text_ok(n, MAX_SHARER))
        {
            return bad("bad sharer label");
        }
        if self.entries.is_empty() || self.entries.len() > MAX_ENTRIES {
            return bad("bad number of entries");
        }
        let mut seen = std::collections::HashSet::new();
        let mut total: u64 = 0;
        for (i, e) in self.entries.iter().enumerate() {
            if e.n as usize != i {
                return bad("entries are not numbered in order");
            }
            if names::clean_rel_path(&e.path).is_none() {
                return bad("bad entry path");
            }
            if !seen.insert(e.path.as_str()) {
                return bad("duplicate entry path");
            }
            if e.blake3.len() != 64
                || !e
                    .blake3
                    .bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
            {
                return bad("bad hash");
            }
            if !names::KINDS.contains(&e.kind.as_str()) {
                return bad("bad kind");
            }
            if e.inline && !names::inline_ok(&e.kind) {
                return bad("a kind that must not be shown inline is marked inline");
            }
            total = total.checked_add(e.size).ok_or("size overflow")?;
        }
        // a name that is a file AND the folder of another entry cannot be unpacked (the ZIP would hold both): refuse the bundle
        let mut folders = std::collections::HashSet::new();
        for e in &self.entries {
            let mut p = e.path.as_str();
            while let Some((up, _)) = p.rsplit_once('/') {
                folders.insert(up);
                p = up;
            }
        }
        if self
            .entries
            .iter()
            .any(|e| folders.contains(e.path.as_str()))
        {
            return bad("an entry is both a file and a folder");
        }
        Ok(())
    }

    pub fn total_bytes(&self) -> u64 {
        self.entries.iter().map(|e| e.size).sum()
    }

    pub fn expired(&self, now: i64) -> bool {
        now >= self.expires
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    pub fn sample() -> Manifest {
        Manifest {
            v: 1,
            id: "AAAAAAAAAAAAAAAAAAAAAA".into(),
            producer: "files".into(),
            created: 1_790_000_000,
            expires: 1_790_604_800,
            password: pass::hash_password("correct horse battery").unwrap(),
            epoch: 1,
            max_downloads: None,
            mode: "download".into(),
            note: "hello".into(),
            title: "Meeting".into(),
            sharer_label: None,
            scan: "clean".into(),
            entries: vec![Entry {
                n: 0,
                path: "a/b.png".into(),
                size: 10,
                blake3: "0".repeat(64),
                kind: "png".into(),
                inline: true,
                unscanned: false,
            }],
        }
    }

    #[test]
    fn roundtrip() {
        let m = sample();
        let j = m.to_json().unwrap();
        assert_eq!(Manifest::parse(&j).unwrap(), m);
    }

    #[test]
    fn an_unscanned_entry_is_written_only_when_it_is_one() {
        let mut m = sample();
        assert!(
            !String::from_utf8(m.to_json().unwrap())
                .unwrap()
                .contains("unscanned")
        );
        m.entries[0].unscanned = true;
        let j = m.to_json().unwrap();
        assert!(
            String::from_utf8(j.clone())
                .unwrap()
                .contains("\"unscanned\": true")
        );
        assert_eq!(Manifest::parse(&j).unwrap(), m);
        // a manifest written before the field existed reads as scanned
        let mut v: serde_json::Value = serde_json::to_value(sample()).unwrap();
        v["entries"][0].as_object_mut().unwrap().remove("unscanned");
        assert!(!Manifest::parse(v.to_string().as_bytes()).unwrap().entries[0].unscanned);
    }

    #[test]
    fn strict() {
        let mut v: serde_json::Value = serde_json::to_value(sample()).unwrap();
        v["extra"] = 1.into();
        assert!(Manifest::parse(v.to_string().as_bytes()).is_err());
        let ok = |f: &dyn Fn(&mut Manifest)| {
            let mut m = sample();
            f(&mut m);
            m.validate().is_ok()
        };
        assert!(ok(&|_| {}));
        assert!(!ok(&|m| m.v = 2));
        assert!(!ok(&|m| m.id = "../etc".into()));
        assert!(!ok(&|m| m.entries[0].path = "../x".into()));
        assert!(!ok(&|m| m.entries[0].kind = "svg".into()));
        assert!(!ok(&|m| {
            m.entries[0].kind = "pdf".into();
            m.entries[0].inline = true
        }));
        assert!(!ok(
            &|m| m.password = "$argon2id$v=19$m=4194304,t=9,p=8$x$y".into()
        ));
        assert!(!ok(&|m| m.expires = m.created));
        assert!(!ok(&|m| m.expires = m.created + 181 * 86400));
        assert!(!ok(&|m| m.entries.clear()));
        assert!(!ok(&|m| m.entries[0].n = 1));
        assert!(!ok(&|m| m.max_downloads = Some(0)));
        assert!(!ok(&|m| m.note = "x".repeat(501)));
        assert!(!ok(&|m| m.producer = "Files!".into()));
        assert!(!ok(&|m| m.entries.push(m.entries[0].clone())));
        assert!(!ok(&|m| m.title = "Report \u{202E}fdp.exe".into()));
        assert!(!ok(&|m| m.note = "see \u{2067}this".into()));
        assert!(!ok(&|m| m.entries[0].path = "x\u{202E}gpj.exe".into()));
        assert!(
            !ok(&|m| {
                let mut e = m.entries[0].clone();
                e.n = 1;
                e.path = "a/b.png/c".into();
                m.entries.push(e);
            }),
            "a/b.png is a file and a folder"
        );
    }

    #[test]
    fn oversized_json_is_refused() {
        assert!(Manifest::parse(&vec![b' '; MAX_JSON + 1]).is_err());
    }
}
