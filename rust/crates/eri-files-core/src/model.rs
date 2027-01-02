// SPDX-License-Identifier: MPL-2.0
//! Plain data types of the store: items, spaces, bases of a conditional write, errors.

use std::fmt;
use std::io;
use std::path::PathBuf;

/// A file or folder of a space (one row of `item`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Meta {
    pub id: i64,
    /// Stable public id (UUIDv7, 16 bytes): survives renames and moves.
    pub uid: [u8; 16],
    pub space: i64,
    /// 0 for the root of a space.
    pub parent: i64,
    pub name: String,
    pub is_dir: bool,
    pub size: u64,
    pub mtime_ns: i64,
    /// BLAKE3 of the content (files only; `None` for a folder or an unhashed adopted file).
    pub hash: Option<Vec<u8>>,
    /// Changes only when the content changes (an identical write is a no-op).
    pub content_rev: i64,
    /// Changes with a rename or a move.
    pub place_rev: i64,
    /// Folders: the journal `seq` that last touched the subtree.
    pub dir_rev: i64,
    pub dev: i64,
    pub ino: i64,
    /// Which indexer policy applies: `index` or `nobrain`.
    pub index_policy: String,
    /// Another item this one is the conflict copy of.
    pub conflict_of: Option<i64>,
}

impl Meta {
    /// The HTTP ETag value (without quotes) AND the revision a client sends back in `If-Match`:
    /// files `"{content_rev}-{hash16}"`, folders `d{dir_rev}`. WebDAV and the native API use the
    /// same value, so the two bridges cannot race each other: there is one commit.
    pub fn etag(&self) -> String {
        if self.is_dir {
            return format!("d{}", self.dir_rev);
        }
        match &self.hash {
            Some(h) => format!("{}-{}", self.content_rev, hex(&h[..h.len().min(8)])),
            None => format!("{}-m{:x}", self.content_rev, self.mtime_ns),
        }
    }

    pub fn uid_string(&self) -> String {
        uuid::Uuid::from_bytes(self.uid).to_string()
    }
}

pub fn hex(b: &[u8]) -> String {
    use std::fmt::Write as _;
    b.iter()
        .fold(String::with_capacity(b.len() * 2), |mut s, x| {
            let _ = write!(s, "{x:02x}");
            s
        })
}

pub fn parse_hex(s: &str) -> Option<Vec<u8>> {
    if !s.len().is_multiple_of(2) || !s.is_ascii() {
        return None;
    }
    (0..s.len() / 2)
        .map(|i| u8::from_str_radix(&s[2 * i..2 * i + 2], 16).ok())
        .collect()
}

/// A space: one tree of files with one owner scope, a quota and a journal.
#[derive(Clone, Debug)]
pub struct SpaceInfo {
    pub id: i64,
    pub name: String,
    pub kind: String,
    /// The scope that owns it (`alice`, `family`, `ws_<ulid>`): the unit of authorisation, the same
    /// strings `brain_core.auth.tokens.verdict` returns in `allowed_scopes`.
    pub scope: String,
    pub volume: String,
    /// Physical directory of the tree.
    pub root: PathBuf,
    pub quota_bytes: Option<u64>,
    pub epoch: i64,
    pub root_item: i64,
}

/// Who writes. Goes into the journal; never a person's name in a log.
#[derive(Clone, Debug)]
pub struct Actor(pub String);

impl Actor {
    pub fn new(s: &str) -> Actor {
        Actor(s.to_owned())
    }
}

/// The base revision of a conditional write.
#[derive(Clone, Debug)]
pub enum Base {
    /// No base: the last writer wins, the previous content stays as a version.
    Any,
    /// `If-Match`: the ETag the writer saw (`*` matches anything that exists).
    IfMatch(String),
    /// Native API: the revisions the writer saw. `None` skips that check. `item` is the identity
    /// the writer expects at the path (spec 0994): a different item there is `ItemMismatch`, not
    /// a stale revision, so a client that addresses by path cannot hit a recreated name by mistake.
    Revs {
        content: Option<i64>,
        place: Option<i64>,
        item: Option<[u8; 16]>,
    },
    /// `If-None-Match: *`: create only.
    IfNoneMatch,
}

#[derive(Debug)]
pub enum Error {
    NotFound,
    ParentMissing,
    /// Another live item of the folder has the same `name_key` (case/NFC), or a folder is in the way.
    NameExists,
    /// 412: the base revision does not match. Carries the current item.
    Stale(Option<Box<Meta>>),
    /// 409: the item at the path is not the one the caller expected (`expected_item`). Carries the
    /// item that is there.
    ItemMismatch(Option<Box<Meta>>),
    /// 409: the move would put a folder inside itself.
    Cycle,
    /// The received bytes differ from the declared size: never committed.
    SizeMismatch {
        expected: u64,
        got: u64,
    },
    /// The received bytes differ from the declared BLAKE3.
    HashMismatch,
    /// 507: over the space quota.
    Quota {
        used: u64,
        limit: u64,
        /// What the refused write would have added (the declared size, minus what it replaces).
        incoming: u64,
    },
    /// 507: the volume is (nearly) full.
    NoSpace,
    InvalidName,
    /// 409 `external_change`: the live file does not match the index (written outside ERI Files).
    /// Nothing was touched; the change is in the `anomaly` table until somebody accepts it.
    ExternalChange(String),
    /// 409: this operation id was already used for a DIFFERENT request.
    OpIdReused,
    /// 428: deleting a non-empty folder needs the folder revision the caller saw.
    DirRevRequired,
    /// 409 `changed_since`: a delete of a folder named the journal position the caller had seen (`as_of`), and something below
    /// the folder changed after it. `count` is how many live descendants changed; `ids` the first few (item uids, never names).
    ChangedSince {
        count: u64,
        ids: Vec<[u8; 16]>,
    },
    /// The cursor is older than the journal horizon or from another epoch: resync (410).
    Resync,
    /// The volume cannot do atomic no-replace renames (shfs, for one).
    BadVolume(String),
    Io(io::Error),
    Db(rusqlite::Error),
    Other(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::NotFound => f.write_str("not found"),
            Error::ParentMissing => f.write_str("parent folder missing"),
            Error::NameExists => f.write_str("name already exists"),
            Error::Stale(_) => f.write_str("stale revision"),
            Error::ItemMismatch(_) => f.write_str("another item is at that path"),
            Error::Cycle => f.write_str("a folder cannot move into itself"),
            Error::SizeMismatch { expected, got } => {
                write!(f, "size mismatch (declared {expected}, received {got})")
            }
            Error::HashMismatch => f.write_str("content hash mismatch"),
            Error::Quota {
                used,
                limit,
                incoming,
            } => write!(
                f,
                "quota exceeded ({used} used + {incoming} incoming of {limit} bytes)"
            ),
            Error::NoSpace => f.write_str("volume full"),
            Error::InvalidName => f.write_str("invalid name"),
            Error::ExternalChange(p) => write!(f, "`{p}` was changed outside ERI Files"),
            Error::OpIdReused => f.write_str("operation id already used for another request"),
            Error::DirRevRequired => {
                f.write_str("a folder revision is required to delete a non-empty folder")
            }
            Error::ChangedSince { count, .. } => {
                write!(
                    f,
                    "{count} item(s) below the folder changed after the state you saw"
                )
            }
            Error::Resync => f.write_str("resync required"),
            Error::BadVolume(s) => write!(f, "unusable volume: {s}"),
            Error::Io(e) => write!(f, "io: {e}"),
            Error::Db(e) => write!(f, "db: {e}"),
            Error::Other(s) => f.write_str(s),
        }
    }
}

impl std::error::Error for Error {}

impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        if e.raw_os_error() == Some(rustix::io::Errno::NOSPC.raw_os_error()) {
            return Error::NoSpace;
        }
        Error::Io(e)
    }
}

impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        Error::Db(e)
    }
}

pub type Result<T> = std::result::Result<T, Error>;

/// One line of the journal: what clients read to follow a space.
#[derive(Clone, Debug)]
pub struct Change {
    pub seq: i64,
    pub op: String,
    pub item: [u8; 16],
    pub is_dir: bool,
    pub parent: Option<[u8; 16]>,
    pub name: String,
    pub content_rev: i64,
    pub place_rev: i64,
    pub size: u64,
    pub hash: Option<Vec<u8>>,
    pub ts: i64,
    pub actor: String,
}

/// Validate one path component. The server accepts any name a Linux filesystem accepts
/// (clients flag the ones they cannot sync); it never rewrites a name.
pub fn valid_name(n: &str) -> bool {
    !n.is_empty()
        && n != "."
        && n != ".."
        && n.len() <= 255
        && !n.contains(['/', '\0'])
        // a control character (newline, escape, DEL...) can break a PROPFIND answer or a terminal listing
        && !n.chars().any(char::is_control)
}

/// Names the tree never indexes: the sentinel a client folder carries and our own staging suffix.
pub fn is_hidden_name(n: &str) -> bool {
    n == ".eri-root" || n.ends_with(".eri-part")
}

#[cfg(test)]
mod name_tests {
    use super::valid_name;

    #[test]
    fn control_characters_are_refused() {
        assert!(valid_name("Report 2026.pdf"));
        assert!(valid_name("caf\u{e9}.txt"));
        assert!(valid_name("back\\slash.txt"));
        for bad in [
            "a\nb", "a\tb", "a\u{1b}b", "a\u{7f}", "a\u{85}b", ".", "..", "", "a/b", "a\0b",
        ] {
            assert!(!valid_name(bad), "{bad:?}");
        }
    }
}
