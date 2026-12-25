// SPDX-License-Identifier: MPL-2.0
//! The source: a WebDAV tree, **read only**. The only verbs this module can put on the wire are the three of [`Verb`] (there is no
//! other way to build a request from here), and the tests of the fake server assert that nothing else ever arrived.

use crate::http::{Client, Error, Result, err};
use percent_encoding::{AsciiSet, CONTROLS, percent_decode_str, utf8_percent_encode};
use quick_xml::Reader;
use quick_xml::events::Event;
use std::io::{Read, Write};
use std::path::Path;

#[derive(Clone, Copy, Debug)]
pub enum Verb {
    Propfind,
    Get,
    Head,
}

impl Verb {
    fn as_str(self) -> &'static str {
        match self {
            Verb::Propfind => "PROPFIND",
            Verb::Get => "GET",
            Verb::Head => "HEAD",
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    Dir,
    File,
    /// neither a collection nor a file with a length: a link or a special file that the server lists but cannot give as bytes
    Other,
}

#[derive(Clone, Debug)]
pub struct Entry {
    pub name: String,
    pub kind: Kind,
    pub size: u64,
    pub mtime: Option<i64>,
    pub etag: Option<String>,
}

/// What a file looked like in a listing: what a copy must still find when it is done.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Meta {
    pub size: u64,
    pub mtime: Option<i64>,
    pub etag: Option<String>,
}

impl Entry {
    pub fn meta(&self) -> Meta {
        Meta {
            size: self.size,
            mtime: self.mtime,
            etag: self.etag.clone(),
        }
    }
}

const SEG: &AsciiSet = &CONTROLS
    .add(b' ')
    .add(b'"')
    .add(b'#')
    .add(b'%')
    .add(b'<')
    .add(b'>')
    .add(b'?')
    .add(b'`')
    .add(b'{')
    .add(b'}')
    .add(b'[')
    .add(b']')
    .add(b'|')
    .add(b'\\')
    .add(b'^');

pub struct Source {
    client: Client,
}

#[derive(Debug)]
pub enum Fetched {
    /// the bytes are in the file, `len` of them
    Done,
    /// the source answered something that is not the file (gone, moved, refused): the code
    Refused(u16),
    /// the file is not what the listing said
    Changed,
}

impl Source {
    pub fn new(client: Client) -> Source {
        Source { client }
    }

    fn target(&self, rel: &[String], dir: bool) -> String {
        let mut t = self.client.base_path.clone();
        for c in rel {
            t.push('/');
            t.push_str(&utf8_percent_encode(c, SEG).to_string());
        }
        if dir || t.is_empty() {
            t.push('/');
        }
        t
    }

    fn send(
        &self,
        verb: Verb,
        rel: &[String],
        dir: bool,
        headers: &[(&str, String)],
        body: Option<&[u8]>,
    ) -> Result<crate::http::Response> {
        let t = self.target(rel, dir);
        match body {
            Some(b) => {
                let mut r: &[u8] = b;
                self.client
                    .send(verb.as_str(), &t, headers, Some((b.len() as u64, &mut r)))
            }
            None => self.client.send(verb.as_str(), &t, headers, None),
        }
    }

    /// The children of a folder (`Depth: 1`).
    pub fn list(&self, rel: &[String]) -> Result<Vec<Entry>> {
        let body = br#"<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/><d:getcontentlength/><d:getlastmodified/><d:getetag/></d:prop></d:propfind>"#;
        let r = self.send(
            Verb::Propfind,
            rel,
            true,
            &[
                ("Depth", "1".into()),
                ("Content-Type", "application/xml".into()),
            ],
            Some(body),
        )?;
        if r.status != 207 {
            return Err(Error(format!("propfind_{}", r.status)));
        }
        let xml = r.body(256 << 20)?;
        let me = self.target(rel, true);
        parse_multistatus(&xml, &self.client.base_path, &me)
    }

    pub fn head(&self, rel: &[String]) -> Result<Option<Meta>> {
        let r = self.send(Verb::Head, rel, false, &[], None)?;
        match r.status {
            200 => Ok(Some(Meta {
                size: r
                    .header("content-length")
                    .and_then(|v| v.parse().ok())
                    .unwrap_or(0),
                mtime: r.header("last-modified").and_then(parse_http_date),
                etag: r.header("etag").map(str::to_owned),
            })),
            404 | 410 => Ok(None),
            s => Err(Error(format!("head_{s}"))),
        }
    }

    /// Copy a file to `spool`, continuing a part that is already there (`Range` with `If-Range`: a part is only continued when the
    /// source says it is still the same file). `rate`: bytes per second, 0 for unlimited.
    pub fn fetch(&self, rel: &[String], want: &Meta, spool: &Path, rate: u64) -> Result<Fetched> {
        let have = std::fs::metadata(spool).map_or(0, |m| m.len());
        let mut headers = Vec::new();
        let resume = have > 0 && have < want.size && want.etag.is_some();
        if resume {
            headers.push(("Range", format!("bytes={have}-")));
            headers.push(("If-Range", want.etag.clone().unwrap_or_default()));
        }
        let r = self.send(Verb::Get, rel, false, &headers, None)?;
        let (append, status) = match r.status {
            206 if resume => (true, 206),
            200 => (false, 200),
            404 | 410 => return Ok(Fetched::Refused(404)),
            s => return Ok(Fetched::Refused(s)),
        };
        // the answer must still be the file the listing described
        if let (Some(a), Some(b)) = (&want.etag, r.header("etag"))
            && a != b
        {
            let _ = std::fs::remove_file(spool);
            return Ok(Fetched::Changed);
        }
        if status == 200
            && r.header("content-length")
                .and_then(|v| v.parse::<u64>().ok())
                .is_some_and(|n| n != want.size)
        {
            let _ = std::fs::remove_file(spool);
            return Ok(Fetched::Changed);
        }
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .append(append)
            .truncate(!append)
            .open(spool)
            .map_err(|_| err("spool"))?;
        let mut body = crate::pace::Paced::new(r.into_reader(), rate);
        let mut buf = vec![0u8; 256 << 10];
        loop {
            // a cut connection leaves what arrived in the part: the next run asks for the rest
            let n = match body.read(&mut buf) {
                Ok(0) => break,
                Ok(n) => n,
                Err(_) => return Err(err("net")),
            };
            f.write_all(&buf[..n]).map_err(|_| err("spool"))?;
        }
        f.sync_data().ok();
        let got = std::fs::metadata(spool).map_or(0, |m| m.len());
        if got < want.size {
            return Err(err("short_body"));
        }
        if got > want.size {
            let _ = std::fs::remove_file(spool);
            return Ok(Fetched::Changed);
        }
        Ok(Fetched::Done)
    }
}

/// `Wed, 09 Jun 2021 10:18:14 GMT` -> seconds since the epoch.
pub fn parse_http_date(s: &str) -> Option<i64> {
    chrono::DateTime::parse_from_rfc2822(s)
        .ok()
        .map(|d| d.timestamp())
}

/// The entries of a multistatus, without the folder itself (`me`). A DOCTYPE is refused (no entities of our own), and only the
/// properties of a `2xx` propstat count.
fn parse_multistatus(xml: &[u8], base: &str, me: &str) -> Result<Vec<Entry>> {
    #[derive(Default)]
    struct Acc {
        href: String,
        collection: bool,
        len: Option<u64>,
        mtime: Option<i64>,
        etag: Option<String>,
    }
    const MAX_RESPONSES: usize = 1_000_000;
    let bad = || err("bad_multistatus");
    let mut rd = Reader::from_reader(xml);
    rd.config_mut().trim_text(false);
    rd.config_mut().expand_empty_elements = true;
    let mut out = Vec::new();
    let mut resp: Option<Acc> = None;
    let mut ps = Acc::default();
    let mut ps_ok = true;
    let mut stack: Vec<String> = Vec::new();
    let mut text = String::new();
    let base_dec = percent_decode_str(base).decode_utf8_lossy().to_string();
    let me_dec = percent_decode_str(me.trim_end_matches('/'))
        .decode_utf8_lossy()
        .to_string();
    loop {
        match rd.read_event().map_err(|_| bad())? {
            Event::Eof => break,
            Event::DocType(_) => return Err(bad()),
            Event::Start(e) => {
                let n = e.local_name().as_ref().to_owned();
                text.clear();
                match n.as_str() {
                    "response" => resp = Some(Acc::default()),
                    "propstat" => {
                        ps = Acc::default();
                        ps_ok = true;
                    }
                    "collection" => ps.collection = true,
                    _ => {}
                }
                stack.push(n);
            }
            Event::Text(t) => text.push_str(&t),
            Event::CData(t) => text.push_str(&t),
            Event::GeneralRef(g) => match &*g {
                "lt" => text.push('<'),
                "gt" => text.push('>'),
                "amp" => text.push('&'),
                "apos" => text.push('\''),
                "quot" => text.push('"'),
                _ => {
                    if let Ok(Some(c)) = g.resolve_char_ref() {
                        text.push(c);
                    }
                }
            },
            Event::End(_) => {
                let Some(n) = stack.pop() else {
                    return Err(bad());
                };
                let parent = stack.last().map(String::as_str);
                match (parent, n.as_str()) {
                    (Some("response"), "href") => {
                        if let Some(r) = resp.as_mut() {
                            r.href = text.trim().to_owned();
                        }
                    }
                    (Some("propstat"), "status") => {
                        ps_ok = text
                            .split_whitespace()
                            .nth(1)
                            .and_then(|c| c.parse::<u16>().ok())
                            .is_none_or(|s| (200..300).contains(&s));
                    }
                    (Some("prop"), "getcontentlength") => ps.len = text.trim().parse().ok(),
                    (Some("prop"), "getlastmodified") => ps.mtime = parse_http_date(text.trim()),
                    (Some("prop"), "getetag") => ps.etag = Some(text.trim().to_owned()),
                    (_, "propstat") => {
                        if ps_ok && let Some(r) = resp.as_mut() {
                            r.collection |= ps.collection;
                            r.len = r.len.or(ps.len);
                            r.mtime = r.mtime.or(ps.mtime);
                            if r.etag.is_none() {
                                r.etag.clone_from(&ps.etag);
                            }
                        }
                    }
                    (_, "response") => {
                        let Some(acc) = resp.take() else { continue };
                        if out.len() >= MAX_RESPONSES {
                            return Err(bad());
                        }
                        let h = acc.href;
                        let p = match h.find("://") {
                            Some(i) => h[i + 3..]
                                .find('/')
                                .map_or("", |j| &h[i + 3 + j..])
                                .to_owned(),
                            None => h,
                        };
                        let p = p.split('?').next().unwrap_or("").to_owned();
                        let dec = percent_decode_str(&p).decode_utf8_lossy().to_string();
                        let trimmed = dec.trim_end_matches('/');
                        // the folder itself, and anything outside the base, is not a child
                        if trimmed == me_dec || !dec.starts_with(&base_dec) {
                            continue;
                        }
                        let name = trimmed.rsplit('/').next().unwrap_or("").to_owned();
                        let parent = trimmed.rsplit_once('/').map_or("", |x| x.0);
                        // `/..` and `/.` hrefs are never children: a walk would recurse into them
                        if name.is_empty() || name == "." || name == ".." || parent != me_dec {
                            continue;
                        }
                        let kind = if acc.collection {
                            Kind::Dir
                        } else if acc.len.is_some() {
                            Kind::File
                        } else {
                            Kind::Other
                        };
                        out.push(Entry {
                            name,
                            kind,
                            size: acc.len.unwrap_or(0),
                            mtime: acc.mtime,
                            etag: acc.etag,
                        });
                    }
                    _ => {}
                }
                text.clear();
            }
            _ => {}
        }
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_multistatus_is_read_without_the_folder_itself() {
        let xml = br#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">
<d:response><d:href>/dav/u/Docs/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/dav/u/Docs/a%20b.txt</d:href><d:propstat><d:prop><d:resourcetype/><d:getcontentlength>12</d:getcontentlength><d:getlastmodified>Wed, 09 Jun 2021 10:18:14 GMT</d:getlastmodified><d:getetag>"abc"</d:getetag></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/dav/u/Docs/sub/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/dav/u/Docs/link</d:href><d:propstat><d:prop><d:resourcetype/></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
</d:multistatus>"#;
        let v = parse_multistatus(xml, "/dav/u", "/dav/u/Docs/").unwrap();
        assert_eq!(v.len(), 3);
        assert_eq!(v[0].name, "a b.txt");
        assert_eq!(v[0].kind, Kind::File);
        assert_eq!(v[0].size, 12);
        assert_eq!(v[0].mtime, Some(1_623_233_894));
        assert_eq!(v[0].etag.as_deref(), Some("\"abc\""));
        assert_eq!((v[1].name.as_str(), v[1].kind), ("sub", Kind::Dir));
        assert_eq!(v[2].kind, Kind::Other);
    }

    #[test]
    fn dot_hrefs_are_not_children() {
        let xml = br#"<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">
<d:response><d:href>/dav/u/Docs/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/dav/u/Docs/..</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
<d:response><d:href>/dav/u/Docs/.</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>
</d:multistatus>"#;
        assert!(
            parse_multistatus(xml, "/dav/u", "/dav/u/Docs/")
                .unwrap()
                .is_empty()
        );
    }
}
