// SPDX-License-Identifier: MPL-2.0
//! The destination: the `/v1/files` API of an ERI Files server with a device token (`erif_...`). Writes go through the resumable
//! upload (`POST /uploads`, `PATCH` from the offset the server holds, `POST commit`), whatever the size of the file: one path for
//! all of them, and the server checks the size and the BLAKE3 hash before it commits.

use crate::http::{Client, Error, Result, err};
use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Value, json};
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

/// Bytes per `PATCH`: the most a cut connection costs to send again.
pub const CHUNK: u64 = 4 << 20;

#[derive(Clone, Debug)]
pub struct Item {
    pub id: String,
    pub size: u64,
    pub mtime: i64,
    pub hash: Option<String>,
    pub content_rev: i64,
}

fn item_of(v: &Value) -> Option<Item> {
    Some(Item {
        id: v["id"].as_str()?.to_owned(),
        size: v["size"].as_u64()?,
        mtime: v["mtime"].as_i64().unwrap_or(0),
        hash: v["hash"].as_str().map(str::to_owned),
        content_rev: v["content_rev"].as_i64().unwrap_or(0),
    })
}

pub struct OpenReq<'a> {
    pub space: &'a str,
    pub path: &'a str,
    pub size: u64,
    pub blake3: &'a str,
    pub mtime_ns: Option<i64>,
    pub op: &'a str,
    /// `None`: create only (the name must be free); `Some`: a new version on top of this revision
    pub base_content_rev: Option<i64>,
}

pub struct Dest {
    client: Client,
}

/// Is a failed `open` a refusal that no retry can change (a file over the server's upload limit, a full quota, a bad request or
/// a credential that may not write), as opposed to a network or server hiccup? The error text is `upload_open_<status>_<code>`.
/// Retrying a permanent refusal would download and hash the whole file again, per attempt, to be told the same thing.
pub fn open_refusal_is_permanent(code: &str) -> bool {
    let Some(rest) = code.strip_prefix("upload_open_") else {
        return false;
    };
    let status: u16 = rest
        .split('_')
        .next()
        .and_then(|n| n.parse().ok())
        .unwrap_or(0);
    match status {
        // too slow, in conflict with another request, locked, too early, too many: try again
        408 | 409 | 423 | 425 | 429 => false,
        400..=499 | 507 => true,
        _ => false,
    }
}

/// What a commit said.
#[derive(Debug)]
pub enum Commit {
    Done(Item),
    /// 412: the name is taken; the item that holds it
    Exists(Option<Item>),
    /// refused for good (a code)
    Refused(String),
}

impl Dest {
    pub fn new(client: Client) -> Dest {
        Dest { client }
    }

    fn sp(space: &str) -> String {
        utf8_percent_encode(space, NON_ALPHANUMERIC).to_string()
    }

    fn json(&self, method: &str, path: &str, body: Option<&Value>) -> Result<(u16, Value)> {
        let bytes = body.map(|b| b.to_string().into_bytes());
        let target = format!("{}/v1/files{path}", self.client.base_path);
        let hdr = vec![("Content-Type", "application/json".to_owned())];
        let r = match &bytes {
            Some(b) => {
                let mut rd: &[u8] = b;
                self.client
                    .send(method, &target, &hdr, Some((b.len() as u64, &mut rd)))?
            }
            None => self.client.send(method, &target, &[], None)?,
        };
        let status = r.status;
        let b = r.body(64 << 20)?;
        Ok((status, serde_json::from_slice(&b).unwrap_or(Value::Null)))
    }

    /// Is the token good, and can it write to each of these spaces?
    pub fn check_spaces(&self, wanted: &[String]) -> Result<()> {
        let (st, v) = self.json("GET", "/spaces", None)?;
        match st {
            200 => {}
            401 | 403 => return Err(err("dest_unauthorized")),
            _ => return Err(Error(format!("dest_spaces_{st}"))),
        }
        let list = v["spaces"].as_array().cloned().unwrap_or_default();
        for w in wanted {
            let ok = list
                .iter()
                .any(|s| s["name"] == *w && s["writable"].as_bool() == Some(true));
            if !ok {
                return Err(err("dest_space_missing_or_read_only"));
            }
        }
        Ok(())
    }

    pub fn mkdir(&self, space: &str, path: &str, op: &str) -> Result<()> {
        let (st, v) = self.json(
            "POST",
            &format!("/{}/ops", Self::sp(space)),
            Some(&json!({"ops": [{"op": "mkdir", "path": path, "op_id": op}]})),
        )?;
        if st != 200 {
            return Err(Error(format!("mkdir_{st}")));
        }
        let r = &v["results"][0];
        if r["ok"].as_bool() == Some(true) {
            return Ok(());
        }
        // a folder that is already there is what was wanted
        let code = r["error"]["code"].as_str().unwrap_or("");
        if code == "name_exists" || r["status"].as_u64() == Some(409) {
            return Ok(());
        }
        Err(Error(format!(
            "mkdir_{}",
            r["status"].as_u64().unwrap_or(0)
        )))
    }

    /// The offset an open upload holds (`None`: the server no longer has it).
    pub fn offset(&self, space: &str, id: &str) -> Result<Option<u64>> {
        let t = format!(
            "{}/v1/files/{}/uploads/{id}",
            self.client.base_path,
            Self::sp(space)
        );
        let r = self.client.send("HEAD", &t, &[], None)?;
        match r.status {
            200 | 204 => Ok(r.header("upload-offset").and_then(|v| v.parse().ok())),
            404 => Ok(None),
            s => Err(Error(format!("upload_head_{s}"))),
        }
    }

    pub fn open(&self, q: &OpenReq) -> Result<String> {
        let mut b = json!({"path": q.path, "size": q.size, "hash": q.blake3, "op_id": q.op});
        match q.base_content_rev {
            Some(r) => b["base_content_rev"] = json!(r),
            None => b["create_only"] = json!(true),
        }
        if let Some(n) = q.mtime_ns {
            b["mtime_ns"] = json!(n);
        }
        let (st, v) = self.json("POST", &format!("/{}/uploads", Self::sp(q.space)), Some(&b))?;
        if st != 201 {
            return Err(Error(format!(
                "upload_open_{st}_{}",
                v["error"]["code"].as_str().unwrap_or("")
            )));
        }
        v["id"]
            .as_str()
            .map(str::to_owned)
            .ok_or_else(|| err("upload_open_no_id"))
    }

    /// Send `file` from `offset` on (`PATCH`es of [`CHUNK`]); returns when the server holds all `size` bytes.
    pub fn send_body(
        &self,
        space: &str,
        id: &str,
        file: &Path,
        size: u64,
        mut offset: u64,
        rate: u64,
    ) -> Result<()> {
        let mut f = std::fs::File::open(file).map_err(|_| err("spool"))?;
        let mut races = 0;
        while offset < size {
            f.seek(SeekFrom::Start(offset)).map_err(|_| err("spool"))?;
            let n = (size - offset).min(CHUNK);
            let mut part = crate::pace::Paced::new((&mut f).take(n), rate);
            let t = format!(
                "{}/v1/files/{}/uploads/{id}",
                self.client.base_path,
                Self::sp(space)
            );
            let r = self.client.send(
                "PATCH",
                &t,
                &[
                    ("Upload-Offset", offset.to_string()),
                    ("Content-Type", "application/octet-stream".into()),
                ],
                Some((n, &mut part)),
            )?;
            match r.status {
                200 | 204 => {
                    offset = r
                        .header("upload-offset")
                        .and_then(|v| v.parse().ok())
                        .ok_or_else(|| err("upload_no_offset"))?;
                }
                409 if races < 5 => {
                    // the server was still taking in the end of a cut PATCH: ask where it is
                    races += 1;
                    std::thread::sleep(std::time::Duration::from_millis(200));
                    match self.offset(space, id)? {
                        Some(o) if o <= size => offset = o,
                        _ => return Err(err("upload_lost")),
                    }
                }
                s => return Err(Error(format!("upload_patch_{s}"))),
            }
        }
        Ok(())
    }

    pub fn commit(&self, space: &str, id: &str) -> Result<Commit> {
        let (st, v) = self.json(
            "POST",
            &format!("/{}/uploads/{id}/commit", Self::sp(space)),
            None,
        )?;
        match st {
            200 => item_of(&v)
                .map(Commit::Done)
                .ok_or_else(|| err("commit_unreadable")),
            412 => Ok(Commit::Exists(item_of(&v["error"]["current"]))),
            400 | 409 | 413 | 507 => Ok(Commit::Refused(format!(
                "commit_{st}_{}",
                v["error"]["code"].as_str().unwrap_or("")
            ))),
            _ => Err(Error(format!("commit_{st}"))),
        }
    }

    /// Send the carried metadata to the per-file `doc` record (`PATCH /docs/{uid}`: marks it as a person's, so the classifier keeps it).
    pub fn doc_patch(&self, space: &str, uid: &str, body: &Value) -> Result<()> {
        let (st, _) = self.json(
            "PATCH",
            &format!("/{}/docs/{}", Self::sp(space), Self::sp(uid)),
            Some(body),
        )?;
        match st {
            200 => Ok(()),
            404 => Err(err("doc_item_missing")),
            s => Err(Error(format!("doc_patch_{s}"))),
        }
    }

    /// The item as the server shows it, with its `doc` record (`None`: no such item).
    pub fn item(&self, space: &str, uid: &str) -> Result<Option<Value>> {
        let (st, v) = self.json(
            "GET",
            &format!("/{}/items/{}", Self::sp(space), Self::sp(uid)),
            None,
        )?;
        match st {
            200 => Ok(Some(v)),
            404 => Ok(None),
            s => Err(Error(format!("item_{s}"))),
        }
    }

    pub fn abort(&self, space: &str, id: &str) {
        let t = format!(
            "{}/v1/files/{}/uploads/{id}",
            self.client.base_path,
            Self::sp(space)
        );
        let _ = self.client.send("DELETE", &t, &[], None);
    }

    /// The content of a file of the space, as a stream.
    pub fn content(&self, space: &str, path: &str) -> Result<Option<Box<dyn Read>>> {
        let t = format!(
            "{}/v1/files/{}/content?path={}",
            self.client.base_path,
            Self::sp(space),
            utf8_percent_encode(path, NON_ALPHANUMERIC)
        );
        let r = self.client.send("GET", &t, &[], None)?;
        match r.status {
            200 => Ok(Some(r.into_reader())),
            404 => Ok(None),
            s => Err(Error(format!("content_{s}"))),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::open_refusal_is_permanent as perm;

    #[test]
    fn a_refusal_that_repeating_cannot_change_is_permanent() {
        assert!(perm("upload_open_413_too_large"));
        assert!(perm("upload_open_507_quota"));
        assert!(perm("upload_open_400_bad_request"));
        assert!(perm("upload_open_403_forbidden"));
        assert!(perm("upload_open_404_not_found"));
    }

    #[test]
    fn a_hiccup_or_a_busy_server_is_retried() {
        assert!(!perm("upload_open_429_too_many_uploads"));
        assert!(!perm("upload_open_409_conflict"));
        assert!(!perm("upload_open_408_"));
        assert!(!perm("upload_open_500_"));
        assert!(!perm("upload_open_503_"));
        assert!(!perm("upload_open_no_id"));
        assert!(!perm("upload_open_"));
        assert!(!perm("send_failed"));
    }
}
