// SPDX-License-Identifier: MPL-2.0
//! Plain data: hashes, ids, the three kinds of entry (local, remote, base).

use serde::{Deserialize, Deserializer, Serialize, Serializer};

/// BLAKE3 of a file's bytes.
#[derive(Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub struct Hash(pub [u8; 32]);

impl Hash {
    pub fn of(b: &[u8]) -> Hash {
        Hash(*blake3::hash(b).as_bytes())
    }
    pub fn hex(&self) -> String {
        self.0.iter().map(|b| format!("{b:02x}")).collect()
    }
    pub fn from_hex(s: &str) -> Option<Hash> {
        if s.len() != 64 || !s.is_ascii() {
            return None;
        }
        let mut o = [0u8; 32];
        for (i, b) in o.iter_mut().enumerate() {
            *b = u8::from_str_radix(&s[2 * i..2 * i + 2], 16).ok()?;
        }
        Some(Hash(o))
    }
}

impl std::fmt::Debug for Hash {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "#{}", &self.hex()[..8])
    }
}

impl Serialize for Hash {
    fn serialize<S: Serializer>(&self, s: S) -> Result<S::Ok, S::Error> {
        s.serialize_str(&self.hex())
    }
}

impl<'de> Deserialize<'de> for Hash {
    fn deserialize<D: Deserializer<'de>>(d: D) -> Result<Hash, D::Error> {
        let s = String::deserialize(d)?;
        Hash::from_hex(&s).ok_or_else(|| serde::de::Error::custom("bad hash"))
    }
}

/// The server's id of an item (a UUID in the real server, a counter in the model). Opaque.
#[derive(Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize, Debug)]
pub struct Rid(pub String);

/// One entry of the local folder as the scanner saw it. Paths are relative, `/`-separated,
/// exactly as the filesystem spelled them.
#[derive(Clone, PartialEq, Eq, Debug)]
pub struct LocalEntry {
    pub path: String,
    pub is_dir: bool,
    pub hash: Option<Hash>,
    pub size: u64,
    pub mtime_ns: i64,
    /// A stable identity of the file across renames (inode). `None` where the platform has none.
    pub fid: Option<u64>,
    /// Not changed for long enough and not being written: safe to read now.
    pub stable: bool,
}

/// One item of the server tree.
#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct RItem {
    pub id: Rid,
    pub parent: Option<Rid>,
    pub name: String,
    pub is_dir: bool,
    pub hash: Option<Hash>,
    pub size: u64,
    pub content_rev: i64,
    pub place_rev: i64,
    pub dir_rev: i64,
    pub etag: String,
}

/// The last state both sides agreed on, for one item (the "base" tree).
#[derive(Clone, PartialEq, Eq, Debug, Serialize, Deserialize)]
pub struct BaseEntry {
    pub rid: Rid,
    pub parent: Rid,
    pub name: String,
    pub is_dir: bool,
    pub hash: Option<Hash>,
    pub content_rev: i64,
    pub place_rev: i64,
    pub etag: String,
    pub fid: Option<u64>,
}
