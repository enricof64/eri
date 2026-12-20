// SPDX-License-Identifier: MPL-2.0
//! Unraid's own state files (`disks.ini`, `shares.ini`, spec 992.10): the share-to-pool mapping and the spin state of
//! every disk, read WITHOUT touching a data disk. Missing or unreadable files only mean "unknown".

use std::collections::HashMap;
use std::path::Path;

pub type Sections = HashMap<String, HashMap<String, String>>;

const MAX_INI: u64 = 4 * 1024 * 1024;

/// Parse Unraid's flavour of INI: `["name"]` sections and `key="value"` lines.
pub fn parse_ini(text: &str) -> Sections {
    let mut out: Sections = HashMap::new();
    let mut cur: Option<String> = None;
    for l in text.lines() {
        let l = l.trim();
        if l.is_empty() || l.starts_with(';') || l.starts_with('#') {
            continue;
        }
        if let Some(rest) = l.strip_prefix('[').and_then(|r| r.strip_suffix(']')) {
            let n = rest.trim().trim_matches('"').to_owned();
            out.entry(n.clone()).or_default();
            cur = Some(n);
        } else if let (Some(sec), Some((k, v))) = (&cur, l.split_once('='))
            && let Some(m) = out.get_mut(sec)
        {
            m.insert(k.trim().to_owned(), v.trim().trim_matches('"').to_owned());
        }
    }
    out
}

fn read(dir: &Path, name: &str) -> Sections {
    let p = dir.join(name);
    match std::fs::metadata(&p) {
        Ok(m) if m.len() <= MAX_INI => std::fs::read_to_string(p)
            .map(|t| parse_ini(&t))
            .unwrap_or_default(),
        _ => Sections::new(),
    }
}

#[derive(Clone, Debug, Default)]
pub struct Disk {
    pub device: String,
    pub spundown: Option<bool>,
    pub status: String,
    pub size_kb: Option<u64>,
}

#[derive(Clone, Debug, Default)]
pub struct Share {
    pub use_cache: String,
    pub cache_pool: String,
    pub include: String,
    pub exclude: String,
    pub allocator: String,
}

#[derive(Clone, Debug, Default)]
pub struct State {
    pub disks: HashMap<String, Disk>,
    pub shares: HashMap<String, Share>,
}

pub fn load(dir: Option<&Path>) -> State {
    let Some(dir) = dir else {
        return State::default();
    };
    let g = |m: &HashMap<String, String>, k: &str| m.get(k).cloned().unwrap_or_default();
    let disks = read(dir, "disks.ini")
        .into_iter()
        .map(|(name, m)| {
            let d = Disk {
                device: g(&m, "device"),
                spundown: m.get("spundown").map(|v| v == "1"),
                status: g(&m, "status"),
                size_kb: m.get("size").and_then(|v| v.parse().ok()),
            };
            (name, d)
        })
        .collect();
    let shares = read(dir, "shares.ini")
        .into_iter()
        .map(|(name, m)| {
            let s = Share {
                use_cache: g(&m, "useCache"),
                cache_pool: g(&m, "cachePool"),
                include: g(&m, "include"),
                exclude: g(&m, "exclude"),
                allocator: g(&m, "allocator"),
            };
            (name, s)
        })
        .collect();
    State { disks, shares }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_unraid_flavour() {
        let s = parse_ini(
            "[\"disk1\"]\nname=\"disk1\"\nspundown=\"1\"\ndevice=\"sdc\"\n\n[\"cache\"]\nspundown=\"0\"\n",
        );
        assert_eq!(s["disk1"]["spundown"], "1");
        assert_eq!(s["cache"]["spundown"], "0");
    }

    #[test]
    fn missing_dir_means_unknown() {
        let st = load(Some(Path::new("/nonexistent-dir-for-test")));
        assert!(st.disks.is_empty());
        assert!(load(None).shares.is_empty());
    }
}
