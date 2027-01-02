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

/// Why the scanner saw an entry but could not read it. Such an entry is present with an unknown content: it holds its name,
/// and nothing is deleted, uploaded, downloaded or moved at it or below it until it can be read again.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Debug)]
pub enum Unreadable {
    /// The system refused (file mode, access list, a privacy setting of the platform).
    Permission,
    /// Reading failed (a disk, a share or a mount that answers with an error; a listing cut short).
    Io,
    /// A placeholder whose bytes live only in a cloud provider (opening it would download it, or fail offline).
    Dataless,
    /// A name that is not UTF-8 (the server keeps UTF-8 names only). Its path here is the lossy spelling.
    NotUtf8,
    /// A symbolic link: never followed, never synced, never written through.
    Symlink,
    /// Neither a file nor a folder (a pipe, a socket, a device).
    Special,
    /// A folder on another volume than the synced folder (a mount point), or a folder that was one and is now empty (the
    /// volume went away, whatever it holds since): never synced into, never taken for emptied, until a person releases it.
    Mount,
    /// A folder found emptied of everything it held by the first scan after an older client (what a volume unmounted before
    /// the upgrade looks like): held until a person releases it or its files are back.
    SuspectEmpty,
}

impl Unreadable {
    pub fn as_str(self) -> &'static str {
        match self {
            Unreadable::Permission => "permission",
            Unreadable::Io => "io",
            Unreadable::Dataless => "dataless",
            Unreadable::NotUtf8 => "not_utf8",
            Unreadable::Symlink => "symlink",
            Unreadable::Special => "special",
            Unreadable::Mount => "mount",
            Unreadable::SuspectEmpty => "suspect_empty",
        }
    }

    /// A condition that may pass by itself (a permission given back, a disk that answers again, a file downloaded): while
    /// it lasts the folder is not in step. A link, a special file or a name that is not UTF-8 stays what it is.
    pub fn may_pass(self) -> bool {
        matches!(
            self,
            Unreadable::Permission
                | Unreadable::Io
                | Unreadable::Dataless
                | Unreadable::SuspectEmpty
        )
    }

    /// The reason a plan reports for the path (`blocked`).
    pub fn why(self) -> String {
        format!("{WHY_UNREADABLE}{}", self.as_str())
    }
}

/// Prefix of the `blocked` reason of an entry the scanner could not read.
pub const WHY_UNREADABLE: &str = "unreadable: ";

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
    /// Creation time of the file in nanoseconds, where the platform gives one that can be trusted: a second proof that an
    /// inode number still names the same file. `None` where it is not known (and always on Android).
    pub born: Option<i64>,
    /// Not changed for long enough and not being written: safe to read now.
    pub stable: bool,
    /// Seen, but not readable (`hash` is then `None`). See [`Unreadable`].
    pub unreadable: Option<Unreadable>,
}

impl LocalEntry {
    /// An entry the scanner saw and could not read. `is_dir` and `fid` are what its own metadata said (`false`/`None` when
    /// even that could not be read).
    pub fn unreadable(path: String, is_dir: bool, fid: Option<u64>, why: Unreadable) -> LocalEntry {
        LocalEntry {
            path,
            is_dir,
            hash: None,
            size: 0,
            mtime_ns: 0,
            fid,
            born: None,
            stable: true,
            unreadable: Some(why),
        }
    }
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
    /// Creation time as of the last agreement. Absent in state written by an older client (read as `None`), and never
    /// written over a known value with `None`.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub born: Option<i64>,
}
