// SPDX-License-Identifier: MPL-2.0
//! The state file: one JSON line per event, append only, the last line of a key wins. It is the only place that holds names of the
//! source (the key is the source path); it is written with mode 0600 and never printed. Losing it is safe: the run starts again,
//! and the destination answers "already there" (same bytes) for what was copied.

use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::Write;
use std::path::{Path, PathBuf};

#[derive(Clone, Debug, Default, Serialize, Deserialize, PartialEq, Eq)]
pub struct Rec {
    /// the source path, components joined with `/`
    pub k: String,
    /// `f` file, `d` folder
    #[serde(default)]
    pub t: String,
    /// `plan`, `uploading`, `done`, `changed`, `problem`
    pub st: String,
    #[serde(default)]
    pub space: String,
    #[serde(default)]
    pub dest: String,
    #[serde(default)]
    pub size: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mtime: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub etag: Option<String>,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub sha256: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub blake3: String,
    /// the operation id of the upload (a retry gets the stored answer)
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub op: String,
    /// the upload session the server holds
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub up: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub code: String,
    /// document-manager import: the id of the item in the destination
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub uid: String,
    /// document-manager import: the user the Second Brain ingest routes the document to
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub owner: String,
    /// document-manager import: fingerprint of the metadata that was sent
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub fp: String,
    /// document-manager import: md5 of the text, the content hash the ingest keys on
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub md5: String,
}

pub struct State {
    path: PathBuf,
    pub recs: BTreeMap<String, Rec>,
    file: Option<std::fs::File>,
}

impl State {
    /// Read the file (a missing one is an empty state). `write`: also open it for appending.
    pub fn open(path: &Path, write: bool) -> Result<State, String> {
        let mut recs = BTreeMap::new();
        match std::fs::read_to_string(path) {
            Ok(text) => {
                for l in text.lines().filter(|l| !l.trim().is_empty()) {
                    // a last line cut by a crash is dropped; the key it described is simply redone
                    if let Ok(r) = serde_json::from_str::<Rec>(l) {
                        recs.insert(r.k.clone(), r);
                    }
                }
            }
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(_) => return Err("state_unreadable".into()),
        }
        let file = if write {
            use std::os::unix::fs::OpenOptionsExt;
            Some(
                std::fs::OpenOptions::new()
                    .create(true)
                    .append(true)
                    .mode(0o600)
                    .open(path)
                    .map_err(|_| "state_unwritable".to_owned())?,
            )
        } else {
            None
        };
        Ok(State {
            path: path.to_owned(),
            recs,
            file,
        })
    }

    pub fn put(&mut self, r: Rec) -> Result<(), String> {
        if let Some(f) = &mut self.file {
            let mut line = serde_json::to_string(&r).map_err(|_| "state_encode".to_owned())?;
            line.push('\n');
            f.write_all(line.as_bytes())
                .and_then(|()| f.sync_data())
                .map_err(|_| "state_unwritable".to_owned())?;
        }
        self.recs.insert(r.k.clone(), r);
        Ok(())
    }

    pub fn path(&self) -> &Path {
        &self.path
    }
}
