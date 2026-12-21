// SPDX-License-Identifier: MPL-2.0
//! The `/v1/files` API of eri-files-server over plain HTTP/1.1, `Connection: close`, std only (the same
//! choice as `eri_files_core::httpc`: no async runtime and no TLS stack in the sync engine; `https://`
//! needs the Mac checklist's item "TLS": rustls or the system's NSURLSession).

use eri_sync_core::transport::{Changes, Head, OpAnswer, Page, PutBase, TErr, TResult, Transport};
use eri_sync_core::types::{Hash, RItem, Rid};
use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::{Value, json};
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::Duration;

pub struct HttpTransport {
    host: String,
    port: u16,
    space: String,
    token: String,
    pub timeout: Duration,
}

struct Resp {
    status: u16,
    headers: Vec<(String, String)>,
    reader: BufReader<TcpStream>,
}

impl Resp {
    fn header(&self, k: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(h, _)| h.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.as_str())
    }
    fn body(mut self) -> std::io::Result<Vec<u8>> {
        let mut b = Vec::new();
        match self
            .header("content-length")
            .and_then(|v| v.parse::<u64>().ok())
        {
            Some(n) => {
                (&mut self.reader).take(n).read_to_end(&mut b)?;
                if b.len() as u64 != n {
                    return Err(std::io::ErrorKind::UnexpectedEof.into());
                }
            }
            None => {
                self.reader.read_to_end(&mut b)?;
            }
        }
        Ok(b)
    }
}

fn net(e: impl std::fmt::Display) -> TErr {
    TErr::Net(e.to_string())
}

impl HttpTransport {
    /// `base`: `http://host:port`.
    pub fn new(base: &str, space: &str, token: &str) -> Result<HttpTransport, String> {
        let rest = base
            .strip_prefix("http://")
            .ok_or("only http:// is supported (TLS: see the Mac checklist)")?;
        let hp = rest.trim_end_matches('/');
        let (host, port) = match hp.rsplit_once(':') {
            Some((h, p)) => (h.to_owned(), p.parse::<u16>().map_err(|_| "bad port")?),
            None => (hp.to_owned(), 80),
        };
        Ok(HttpTransport {
            host,
            port,
            space: space.to_owned(),
            token: token.to_owned(),
            timeout: Duration::from_secs(30),
        })
    }

    fn send(
        &self,
        method: &str,
        target: &str,
        headers: &[(&str, String)],
        len: Option<u64>,
        body: &mut dyn Read,
    ) -> TResult<Resp> {
        let addr = (self.host.as_str(), self.port)
            .to_socket_addrs()
            .map_err(net)?
            .next()
            .ok_or_else(|| net("no address"))?;
        let mut s = TcpStream::connect_timeout(&addr, self.timeout).map_err(net)?;
        s.set_read_timeout(Some(self.timeout)).map_err(net)?;
        s.set_write_timeout(Some(self.timeout)).map_err(net)?;
        let mut head = format!(
            "{method} {target} HTTP/1.1\r\nHost: {}:{}\r\nAuthorization: Bearer {}\r\nConnection: close\r\n",
            self.host, self.port, self.token
        );
        for (k, v) in headers {
            head.push_str(&format!("{k}: {v}\r\n"));
        }
        if let Some(n) = len {
            head.push_str(&format!("Content-Length: {n}\r\n"));
        }
        head.push_str("\r\n");
        s.write_all(head.as_bytes()).map_err(net)?;
        if let Some(n) = len {
            let sent = std::io::copy(&mut body.take(n), &mut s).map_err(net)?;
            if sent != n {
                return Err(net("the file ended before its declared size"));
            }
        }
        s.flush().map_err(net)?;
        let mut r = BufReader::new(s);
        let mut line = String::new();
        r.read_line(&mut line).map_err(net)?;
        let status: u16 = line
            .split_whitespace()
            .nth(1)
            .and_then(|c| c.parse().ok())
            .ok_or_else(|| net("no status line"))?;
        let mut headers = Vec::new();
        loop {
            line.clear();
            if r.read_line(&mut line).map_err(net)? == 0 {
                return Err(net("connection closed in the headers"));
            }
            let l = line.trim_end();
            if l.is_empty() {
                break;
            }
            if let Some((k, v)) = l.split_once(':') {
                headers.push((k.trim().to_owned(), v.trim().to_owned()));
            }
        }
        Ok(Resp {
            status,
            headers,
            reader: r,
        })
    }

    fn json(&self, method: &str, path: &str, body: Option<Value>) -> TResult<(u16, Value)> {
        let target = format!("/v1/files{path}");
        let bytes = body.map(|b| b.to_string().into_bytes());
        let (hdr, len): (Vec<(&str, String)>, Option<u64>) = match &bytes {
            Some(b) => (
                vec![("Content-Type", "application/json".into())],
                Some(b.len() as u64),
            ),
            None => (vec![], None),
        };
        let r = self.send(
            method,
            &target,
            &hdr,
            len,
            &mut bytes.as_deref().unwrap_or(&[]),
        )?;
        let status = r.status;
        let b = r.body().map_err(net)?;
        let v: Value = serde_json::from_slice(&b).unwrap_or(Value::Null);
        Ok((status, v))
    }

    fn sp(&self) -> String {
        utf8_percent_encode(&self.space, NON_ALPHANUMERIC).to_string()
    }
}

fn item_of(v: &Value) -> Option<RItem> {
    Some(RItem {
        id: Rid(v["id"].as_str()?.to_owned()),
        parent: v["parent"].as_str().map(|p| Rid(p.to_owned())),
        name: v["name"].as_str()?.to_owned(),
        is_dir: v["is_dir"].as_bool()?,
        hash: v["hash"].as_str().and_then(Hash::from_hex),
        size: v["size"].as_u64().unwrap_or(0),
        content_rev: v["content_rev"].as_i64().unwrap_or(0),
        place_rev: v["place_rev"].as_i64().unwrap_or(0),
        dir_rev: v["dir_rev"].as_i64().unwrap_or(0),
        etag: v["etag"].as_str().unwrap_or("").to_owned(),
    })
}

/// Turn a refusal into a `TErr` (`{"error":{"code","message","current"}}`).
fn refusal(status: u16, v: &Value) -> TErr {
    let e = &v["error"];
    let code = e["code"].as_str().unwrap_or("");
    match (status, code) {
        (412, _) => TErr::Stale(item_of(&e["current"]).map(Box::new)),
        (409, "name_exists") => TErr::NameExists,
        (409, "parent_missing") => TErr::ParentMissing,
        (409, "cycle") => TErr::Cycle,
        (409, "op_id_reused") => TErr::OpIdReused,
        (410, _) => TErr::Resync,
        (428, _) => TErr::DirRevRequired,
        (507, _) => TErr::NoSpace,
        // `no such space`: the space is gone for this device (a revoked share); never "the item is deleted"
        (404, _) if e["message"].as_str().is_some_and(|m| m.contains("space")) => TErr::Forbidden,
        (404, _) => TErr::NotFound,
        (401 | 403, _) => TErr::Forbidden,
        (400, "hash_mismatch" | "size_mismatch") => TErr::HashMismatch,
        (400, "invalid_name") => TErr::InvalidName,
        (429 | 500..=599, _) => TErr::Net(format!("server answered {status}")),
        _ => TErr::Other(format!("{status} {code}")),
    }
}

impl Transport for HttpTransport {
    fn op_lookup(&mut self, op: &str, sent_epoch: i64, sent_ts: Option<i64>) -> TResult<OpAnswer> {
        let mut q = format!("/{}/ops/{op}?epoch={sent_epoch}", self.sp());
        if let Some(t) = sent_ts {
            q.push_str(&format!("&sent={t}"));
        }
        let (st, v) = self.json("GET", &q, None)?;
        match st {
            200 => Ok(OpAnswer::Applied {
                item: Rid(v["item"].as_str().unwrap_or_default().to_owned()),
                hash: v["hash"].as_str().and_then(Hash::from_hex),
                content_rev: v["content_rev"].as_i64().unwrap_or(0),
                place_rev: v["place_rev"].as_i64().unwrap_or(0),
                deleted: v["deleted"].as_bool().unwrap_or(false),
            }),
            404 if v["error"]["code"] == "unknown_op"
                && v["error"]["epoch"].as_i64() == Some(sent_epoch) =>
            {
                Ok(OpAnswer::NotApplied)
            }
            // op_expired, or another epoch: unknown whatever the clocks say
            404 if v["error"]["code"] == "unknown_op" || v["error"]["code"] == "op_expired" => {
                Ok(OpAnswer::Unknown)
            }
            _ => Err(refusal(st, &v)),
        }
    }

    /// The server's own `POST /reconcile`: a probe path that does not exist makes it answer from its trash and
    /// version evidence alone (`quarantine` / `deleted_on_server`).
    fn deleted_evidence(&mut self, hashes: &[Hash]) -> TResult<std::collections::BTreeSet<Hash>> {
        let mut out = std::collections::BTreeSet::new();
        for chunk in hashes.chunks(5000) {
            let files: Vec<Value> = chunk.iter().map(|h| json!({"path": format!(".eri-probe/{}", h.hex()), "hash": h.hex(), "mtime_ns": 0})).collect();
            let (st, v) = self.json(
                "POST",
                &format!("/{}/reconcile", self.sp()),
                Some(json!({ "files": files })),
            )?;
            if st != 200 {
                return Err(refusal(st, &v));
            }
            for (h, r) in chunk
                .iter()
                .zip(v["results"].as_array().into_iter().flatten())
            {
                if r["action"] == "quarantine" && r["reason"] == "deleted_on_server" {
                    out.insert(*h);
                }
            }
        }
        Ok(out)
    }

    fn head(&mut self) -> TResult<Head> {
        let (st, v) = self.json("GET", "/spaces", None)?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let me = v["spaces"]
            .as_array()
            .and_then(|a| a.iter().find(|s| s["name"] == self.space.as_str()))
            .ok_or(TErr::Forbidden)?;
        Ok(Head {
            epoch: me["epoch"].as_i64().unwrap_or(0),
            seq: me["head"].as_i64().unwrap_or(0),
            root: Rid(me["root"].as_str().ok_or(TErr::Forbidden)?.to_owned()),
        })
    }

    fn list(&mut self, parent: &Rid, after: Option<&str>) -> TResult<Page> {
        let mut q = format!("/{}/tree?parent={}&limit=500", self.sp(), parent.0);
        if let Some(a) = after {
            q.push_str(&format!(
                "&after={}",
                utf8_percent_encode(a, NON_ALPHANUMERIC)
            ));
        }
        let (st, v) = self.json("GET", &q, None)?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let items = v["items"]
            .as_array()
            .map(|a| a.iter().filter_map(item_of).collect())
            .unwrap_or_default();
        Ok(Page {
            items,
            next: v["next"].as_str().map(str::to_owned),
        })
    }

    fn changes(&mut self, epoch: i64, cursor: i64) -> TResult<Changes> {
        let (st, v) = self.json(
            "GET",
            &format!("/{}/changes?cursor={epoch}.{cursor}&limit=500", self.sp()),
            None,
        )?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let touched = v["changes"]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|c| c["id"].as_str().map(|s| Rid(s.to_owned())))
                    .collect()
            })
            .unwrap_or_default();
        let cur = v["cursor"]
            .as_str()
            .and_then(|c| c.split_once('.'))
            .and_then(|(_, s)| s.parse::<i64>().ok())
            .unwrap_or(cursor);
        Ok(Changes {
            epoch: v["epoch"].as_i64().unwrap_or(epoch),
            touched,
            cursor: cur,
            more: v["more"].as_bool().unwrap_or(false),
        })
    }

    fn stat(&mut self, id: &Rid) -> TResult<Option<RItem>> {
        let (st, v) = self.json("GET", &format!("/{}/items/{}", self.sp(), id.0), None)?;
        match st {
            200 => Ok(item_of(&v)),
            404 => match refusal(st, &v) {
                TErr::Forbidden => Err(TErr::Forbidden), // the whole space vanished: not a deletion
                _ => Ok(None),
            },
            _ => Err(refusal(st, &v)),
        }
    }

    fn mkdir(&mut self, op: &str, path: &str) -> TResult<RItem> {
        self.one_op(json!({"op": "mkdir", "path": path, "op_id": op}))
    }

    fn mv(
        &mut self,
        op: &str,
        from: &str,
        to: &str,
        base_place_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.one_op(json!({"op": "move", "from": from, "to": to, "base_place_rev": base_place_rev, "op_id": op}))
    }

    fn delete(
        &mut self,
        op: &str,
        path: &str,
        base_content_rev: Option<i64>,
        base_dir_rev: Option<i64>,
    ) -> TResult<RItem> {
        self.one_op(json!({"op": "delete", "path": path, "base_content_rev": base_content_rev, "base_dir_rev": base_dir_rev, "op_id": op}))
    }

    fn put(
        &mut self,
        op: &str,
        path: &str,
        base: &PutBase,
        hash: &Hash,
        size: u64,
        body: &mut dyn Read,
    ) -> TResult<RItem> {
        let target = format!(
            "/v1/files/{}/content?path={}",
            self.sp(),
            utf8_percent_encode(path, NON_ALPHANUMERIC)
        );
        let mut h = vec![
            ("X-Op-Id", op.to_owned()),
            ("X-Content-Blake3", hash.hex()),
            ("Content-Type", "application/octet-stream".into()),
        ];
        match base {
            PutBase::Create => h.push(("If-None-Match", "*".into())),
            PutBase::Etag(e) => h.push(("If-Match", format!("\"{e}\""))),
        }
        let r = self.send("PUT", &target, &h, Some(size), body)?;
        let st = r.status;
        let b = r.body().map_err(net)?;
        let v: Value = serde_json::from_slice(&b).unwrap_or(Value::Null);
        if st == 200 {
            return item_of(&v).ok_or_else(|| TErr::Other("unreadable item".into()));
        }
        Err(refusal(st, &v))
    }

    fn get(&mut self, id: &Rid, out: &mut dyn Write) -> TResult<()> {
        let target = format!("/v1/files/{}/items/{}/content", self.sp(), id.0);
        let mut r = self.send("GET", &target, &[], None, &mut std::io::empty())?;
        if r.status != 200 {
            let st = r.status;
            let b = r.body().map_err(net)?;
            return Err(refusal(
                st,
                &serde_json::from_slice(&b).unwrap_or(Value::Null),
            ));
        }
        let want = r
            .header("content-length")
            .and_then(|v| v.parse::<u64>().ok());
        let n = std::io::copy(&mut r.reader, out).map_err(net)?;
        if want.is_some_and(|w| w != n) {
            return Err(net("the transfer was cut"));
        }
        Ok(())
    }
}

impl HttpTransport {
    fn one_op(&mut self, op: Value) -> TResult<RItem> {
        let (st, v) = self.json(
            "POST",
            &format!("/{}/ops", self.sp()),
            Some(json!({ "ops": [op] })),
        )?;
        if st != 200 {
            return Err(refusal(st, &v));
        }
        let r = &v["results"][0];
        if r["ok"].as_bool() == Some(true) {
            return item_of(&r["item"]).ok_or_else(|| TErr::Other("unreadable item".into()));
        }
        let status = r["status"].as_u64().unwrap_or(500) as u16;
        Err(refusal(status, &json!({ "error": r["error"] })))
    }
}
