// SPDX-License-Identifier: MPL-2.0
//! `eri-files-migrate paperless`: import the documents of a document manager (originals + metadata) into ERI Files spaces.
//! Contract: `docs/dev/eri-files-docmanager-import.md`. Runbook: `docs/operate/files-migration.md`.
//!
//! The source is read with `GET` only. What goes out is counts and codes; names live in the state file and the report file (0600).

use crate::dest::{Commit, Dest, OpenReq};
use crate::http::{Auth, Client, Error, Result, err};
use crate::md5::{self, Md5};
use crate::names::{Claims, NameRules, clean};
use crate::pace::Quiet;
use crate::run::{Options, Report, hash_file, spool_path, wait_quiet};
use crate::state::{Rec, State};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

// ---- the source: GET only ---------------------------------------------------------------------------------------

pub struct Pl {
    client: Client,
}

/// The id of a document -> the pieces of it we use.
#[derive(Clone, Debug, Default)]
pub struct Doc {
    pub id: i64,
    pub title: String,
    /// `YYYY-MM-DD`, the first 10 characters of `created` (no time zone conversion), or empty
    pub date: String,
    pub owner: Option<i64>,
    pub correspondent: Option<i64>,
    pub doc_type: Option<i64>,
    pub tags: Vec<i64>,
    pub original_name: String,
    pub mime: String,
    pub notes: Vec<String>,
    /// (custom field id, value as text)
    pub fields: Vec<(i64, String)>,
    /// md5 of the stripped `content`, the hash the Second Brain ingest keys on (empty: no text)
    pub content_md5: String,
}

fn path_query(url: &str) -> String {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    rest.find('/')
        .map_or_else(String::new, |i| rest[i..].to_owned())
}

impl Pl {
    pub fn new(client: Client) -> Pl {
        Pl { client }
    }

    fn get(&self, path: &str) -> Result<crate::http::Response> {
        // `path` is absolute on the server; a configured prefix is added unless it is already there
        let b = &self.client.base_path;
        let target = if b.is_empty() || path.starts_with(&format!("{b}/")) {
            path.to_owned()
        } else {
            format!("{b}{path}")
        };
        self.client.send(
            "GET",
            &target,
            &[("Accept", "application/json; version=9".to_owned())],
            None,
        )
    }

    fn json(&self, path: &str) -> Result<Value> {
        let r = self.get(path)?;
        let (status, html) = (
            r.status,
            r.header("content-type")
                .is_some_and(|c| c.to_ascii_lowercase().contains("html")),
        );
        match status {
            200 => {}
            400 if html => return Err(err("host_not_allowed")),
            401 | 403 => return Err(err("unauthorized")),
            s => return Err(Error(format!("http_{s}"))),
        }
        let b = r.body(256 << 20)?;
        serde_json::from_slice(&b).map_err(|_| err("bad_json"))
    }

    /// Every page of a list endpoint.
    fn all(&self, first: &str) -> Result<Vec<Value>> {
        let mut out = Vec::new();
        let mut url = first.to_owned();
        for _ in 0..100_000 {
            let v = self.json(&url)?;
            out.extend(v["results"].as_array().cloned().unwrap_or_default());
            // `next` is absolute and may name the public host: path and query only
            match v["next"].as_str().filter(|n| !n.is_empty()) {
                Some(n) => url = path_query(n),
                None => return Ok(out),
            }
        }
        Err(err("too_many_pages"))
    }

    pub fn names(&self, path: &str, key: &str) -> Result<BTreeMap<i64, String>> {
        let mut m = BTreeMap::new();
        for v in self.all(&format!("{path}?page_size=100"))? {
            if let (Some(id), Some(n)) = (v["id"].as_i64(), v[key].as_str()) {
                m.insert(id, n.trim().to_owned());
            }
        }
        Ok(m)
    }

    /// `{id: (name, data_type)}`
    pub fn custom_fields(&self) -> Result<BTreeMap<i64, (String, String)>> {
        let mut m = BTreeMap::new();
        for v in self.all("/api/custom_fields/?page_size=100")? {
            if let Some(id) = v["id"].as_i64() {
                m.insert(
                    id,
                    (
                        v["name"].as_str().unwrap_or("").trim().to_owned(),
                        v["data_type"].as_str().unwrap_or("").to_owned(),
                    ),
                );
            }
        }
        Ok(m)
    }

    pub fn documents(&self) -> Result<Vec<Doc>> {
        let mut docs = Vec::new();
        for v in self.all("/api/documents/?page_size=50&ordering=id")? {
            let Some(id) = v["id"].as_i64() else { continue };
            let created = v["created"]
                .as_str()
                .or_else(|| v["created_date"].as_str())
                .unwrap_or("");
            let date: String = created.chars().take(10).collect();
            let date = if chrono::NaiveDate::parse_from_str(&date, "%Y-%m-%d").is_ok() {
                date
            } else {
                String::new()
            };
            let ids = |k: &str| -> Vec<i64> {
                v[k].as_array()
                    .map(|a| a.iter().filter_map(Value::as_i64).collect())
                    .unwrap_or_default()
            };
            let content = v["content"].as_str().unwrap_or("").trim();
            docs.push(Doc {
                id,
                title: v["title"].as_str().unwrap_or("").trim().to_owned(),
                date,
                owner: v["owner"].as_i64(),
                correspondent: v["correspondent"].as_i64(),
                doc_type: v["document_type"].as_i64(),
                tags: ids("tags"),
                original_name: v["original_file_name"].as_str().unwrap_or("").to_owned(),
                mime: v["mime_type"].as_str().unwrap_or("").to_owned(),
                notes: v["notes"]
                    .as_array()
                    .map(|a| {
                        a.iter()
                            .filter_map(|n| n["note"].as_str())
                            .map(|n| n.trim().to_owned())
                            .filter(|n| !n.is_empty())
                            .collect()
                    })
                    .unwrap_or_default(),
                fields: v["custom_fields"]
                    .as_array()
                    .map(|a| {
                        a.iter()
                            .filter_map(|f| {
                                let id = f["field"].as_i64()?;
                                let val = match &f["value"] {
                                    Value::String(s) => s.clone(),
                                    Value::Null => String::new(),
                                    o => o.to_string(),
                                };
                                Some((id, val))
                            })
                            .collect()
                    })
                    .unwrap_or_default(),
                content_md5: if content.is_empty() {
                    String::new()
                } else {
                    md5::hex_of(content.as_bytes())
                },
            });
        }
        Ok(docs)
    }

    /// `(original_checksum, original_size)`; either may be missing.
    pub fn metadata(&self, id: i64) -> Result<(Option<String>, Option<u64>)> {
        let v = self.json(&format!("/api/documents/{id}/metadata/"))?;
        Ok((
            v["original_checksum"]
                .as_str()
                .map(|s| s.to_ascii_lowercase()),
            v["original_size"].as_u64(),
        ))
    }

    /// The ORIGINAL file into `spool`; returns its MD5 and size. `Ok(Err(status))`: the source refused.
    fn fetch_original(
        &self,
        id: i64,
        spool: &Path,
        rate: u64,
    ) -> Result<std::result::Result<(String, u64), u16>> {
        let r = self.get(&format!("/api/documents/{id}/download/?original=true"))?;
        if r.status != 200 {
            return Ok(Err(r.status));
        }
        let declared = r
            .header("content-length")
            .and_then(|v| v.parse::<u64>().ok());
        let mut f = std::fs::File::create(spool).map_err(|_| err("spool"))?;
        let mut body = crate::pace::Paced::new(r.into_reader(), rate);
        let (mut m, mut n, mut buf) = (Md5::new(), 0u64, vec![0u8; 256 << 10]);
        loop {
            let k = match body.read(&mut buf) {
                Ok(0) => break,
                Ok(k) => k,
                Err(_) => return Err(err("net")),
            };
            m.update(&buf[..k]);
            f.write_all(&buf[..k]).map_err(|_| err("spool"))?;
            n += k as u64;
        }
        f.sync_data().ok();
        if declared.is_some_and(|d| d != n) {
            return Err(err("short_body"));
        }
        Ok(Ok((m.hex(), n)))
    }
}

// ---- the config -------------------------------------------------------------------------------------------------

#[derive(Clone, Debug)]
pub struct Rule {
    /// the source account name (lower case); `""` documents without an owner; `*` any other
    pub user: String,
    pub tags: Vec<String>,
    pub space: String,
    /// the user the Second Brain ingest routes the document to (never derived from the space)
    pub owner: String,
}

#[derive(Clone, Debug)]
pub struct Cfg {
    pub rules: Vec<Rule>,
    pub folder: String,
    pub name: String,
    pub no_correspondent: String,
    pub no_type: String,
    pub undated: String,
    pub amount_field: Option<String>,
    pub skip_tags: BTreeSet<String>,
    pub exclude_tags: BTreeSet<String>,
}

impl Cfg {
    pub fn load(p: &Path) -> std::result::Result<Cfg, String> {
        let b = std::fs::read(p).map_err(|_| "config_unreadable".to_owned())?;
        Cfg::parse(&b)
    }

    pub fn parse(b: &[u8]) -> std::result::Result<Cfg, String> {
        let v: Value = serde_json::from_slice(b).map_err(|_| "config_not_json".to_owned())?;
        if v["version"] != 1 {
            return Err("config_version".into());
        }
        let lc = |x: &Value| x.as_str().unwrap_or("").trim().to_lowercase();
        let set = |k: &str| -> BTreeSet<String> {
            v[k].as_array()
                .map(|a| a.iter().map(lc).filter(|s| !s.is_empty()).collect())
                .unwrap_or_default()
        };
        let mut rules = Vec::new();
        for r in v["owners"].as_array().ok_or("config_owners")? {
            let (space, owner) = (
                r["space"].as_str().unwrap_or("").trim().to_owned(),
                r["owner"].as_str().unwrap_or("").trim().to_owned(),
            );
            if space.is_empty() || owner.is_empty() {
                return Err("config_rule_needs_space_and_owner".into());
            }
            rules.push(Rule {
                user: lc(&r["user"]),
                tags: r["tags"]
                    .as_array()
                    .map(|a| a.iter().map(lc).collect())
                    .unwrap_or_default(),
                space,
                owner,
            });
        }
        if rules.is_empty() {
            return Err("config_owners".into());
        }
        let s = |k: &str, d: &str| {
            v[k].as_str()
                .map(str::trim)
                .filter(|x| !x.is_empty())
                .unwrap_or(d)
                .to_owned()
        };
        Ok(Cfg {
            rules,
            folder: s("folder", "Archive/{year}/{correspondent}"),
            name: s("name", "{date} {title}"),
            no_correspondent: s("no_correspondent", "No correspondent"),
            no_type: s("no_type", "No type"),
            undated: s("undated", "Undated"),
            amount_field: v["amount_field"]
                .as_str()
                .map(|x| x.trim().to_lowercase())
                .filter(|x| !x.is_empty()),
            skip_tags: set("skip_tags"),
            exclude_tags: set("exclude_tags"),
        })
    }

    /// The rule for a document: the first whose account and tags match (`*` matches any account).
    fn route(&self, user: &str, tags: &BTreeSet<String>) -> Option<&Rule> {
        self.rules.iter().find(|r| {
            (r.user == "*" || r.user == user)
                && (r.tags.is_empty() || r.tags.iter().any(|t| tags.contains(t)))
        })
    }
}

// ---- the plan ----------------------------------------------------------------------------------------------------

pub struct Lookups {
    pub correspondents: BTreeMap<i64, String>,
    pub types: BTreeMap<i64, String>,
    pub tags: BTreeMap<i64, String>,
    pub users: BTreeMap<i64, String>,
    pub fields: BTreeMap<i64, (String, String)>,
}

pub struct PlanItem {
    pub doc: Doc,
    pub key: String,
    pub space: String,
    pub owner: String,
    /// the path in the space: `folder/name.ext`
    pub dest: String,
    pub body: Value,
    pub fp: String,
}

#[derive(Default)]
pub struct Plan {
    pub items: Vec<PlanItem>,
    /// (space, path) of every folder, parents first
    pub dirs: Vec<(String, String)>,
}

fn seg(s: &str) -> String {
    s.replace(['/', '\\'], "-").trim().to_owned()
}

fn fill(tpl: &str, vars: &[(&str, String)]) -> String {
    let mut t = tpl.to_owned();
    for (k, v) in vars {
        t = t.replace(&format!("{{{k}}}"), &seg(v));
    }
    t
}

fn ext_of(d: &Doc) -> String {
    let e = d
        .original_name
        .rsplit_once('.')
        .map(|(_, e)| e.to_ascii_lowercase())
        .filter(|e| !e.is_empty() && e.len() <= 8 && e.chars().all(|c| c.is_ascii_alphanumeric()));
    match (e, d.mime.as_str()) {
        (Some(e), _) => format!(".{e}"),
        (None, "application/pdf") => ".pdf".into(),
        (None, "image/png") => ".png".into(),
        (None, "image/jpeg") => ".jpg".into(),
        (None, "text/plain") => ".txt".into(),
        _ => String::new(),
    }
}

/// `EUR12.50` -> (`12.50`, `EUR`); `12.50` -> (`12.50`, ``).
fn money(v: &str) -> (String, String) {
    let v = v.trim();
    let cur: String = v.chars().take(3).collect();
    if cur.len() == 3 && cur.chars().all(|c| c.is_ascii_uppercase()) {
        (v[3..].trim().to_owned(), cur)
    } else {
        (v.to_owned(), String::new())
    }
}

const NOTES_MAX: usize = 2000;

pub fn build_plan(
    docs: &[Doc],
    lk: &Lookups,
    cfg: &Cfg,
    st: &State,
    rules: NameRules,
    rep: &mut Report,
) -> Plan {
    let mut claims = Claims::default();
    for r in st
        .recs
        .values()
        .filter(|r| r.t == "f" && !r.dest.is_empty())
    {
        if let Some((parent, name)) = r.dest.rsplit_once('/') {
            claims.reserve(&format!("{}/{parent}", r.space), name);
        }
    }
    let mut plan = Plan::default();
    let mut seen_dirs = BTreeSet::new();
    let mut docs: Vec<&Doc> = docs.iter().collect();
    docs.sort_by_key(|d| d.id);
    for d in docs {
        let key = format!("paperless:{}", d.id);
        let tagset: BTreeSet<String> = d
            .tags
            .iter()
            .filter_map(|t| lk.tags.get(t))
            .map(|t| t.to_lowercase())
            .collect();
        if tagset.iter().any(|t| cfg.exclude_tags.contains(t)) {
            rep.bump("skipped_excluded_tag", 1);
            continue;
        }
        let user = d
            .owner
            .and_then(|o| lk.users.get(&o))
            .map(|u| u.to_lowercase())
            .unwrap_or_default();
        let Some(rule) = cfg.route(&user, &tagset) else {
            rep.bump("skipped_unmapped_owner", 1);
            continue;
        };
        let corr = d
            .correspondent
            .and_then(|c| lk.correspondents.get(&c))
            .cloned();
        let dtype = d.doc_type.and_then(|c| lk.types.get(&c)).cloned();
        if corr.is_none() {
            rep.bump("no_correspondent", 1);
        }
        if d.date.is_empty() {
            rep.bump("no_date", 1);
        }
        let year = d
            .date
            .get(..4)
            .map_or_else(|| cfg.undated.clone(), str::to_owned);
        let vars = [
            ("year", year),
            ("month", d.date.get(5..7).unwrap_or("00").to_owned()),
            (
                "date",
                if d.date.is_empty() {
                    "0000-00-00".into()
                } else {
                    d.date.clone()
                },
            ),
            (
                "correspondent",
                corr.clone().unwrap_or_else(|| cfg.no_correspondent.clone()),
            ),
            ("type", dtype.clone().unwrap_or_else(|| cfg.no_type.clone())),
            (
                "title",
                if d.title.is_empty() {
                    format!("document {}", d.id)
                } else {
                    d.title.clone()
                },
            ),
            ("id", d.id.to_string()),
        ];
        // the first path a document got is the path it keeps
        let dest = match st
            .recs
            .get(&key)
            .filter(|r| !r.dest.is_empty() && r.space == rule.space)
        {
            Some(r) => r.dest.clone(),
            None => {
                let mut folder = Vec::new();
                for s in fill(&cfg.folder, &vars).split('/') {
                    let (c, _) = clean(s, rules);
                    let c = c.trim().to_owned();
                    folder.push(match c.as_str() {
                        "" | "." | ".." => "_".to_owned(),
                        _ => c,
                    });
                }
                let folder = folder.join("/");
                let want = format!("{}{}", fill(&cfg.name, &vars), ext_of(d));
                let got = claims.claim(&format!("{}/{folder}", rule.space), &want, rules);
                if got.sanitized {
                    rep.bump("renamed_sanitized", 1);
                }
                if got.collided {
                    rep.bump("renamed_collision", 1);
                }
                format!("{folder}/{}", got.name)
            }
        };
        if let Some((parent, _)) = dest.rsplit_once('/') {
            let mut acc = String::new();
            for s in parent.split('/') {
                if !acc.is_empty() {
                    acc.push('/');
                }
                acc.push_str(s);
                if seen_dirs.insert((rule.space.clone(), acc.clone())) {
                    plan.dirs.push((rule.space.clone(), acc.clone()));
                }
            }
        }
        // the metadata that is carried: only non-empty fields (an empty one would clear and log a correction)
        let mut body = serde_json::Map::new();
        if !d.title.is_empty() {
            body.insert("title".into(), json!(d.title));
        }
        if let Some(c) = &corr {
            body.insert("correspondent".into(), json!(c));
        }
        if let Some(t) = &dtype {
            body.insert("doc_type".into(), json!(t));
        }
        if !d.date.is_empty() {
            body.insert("doc_date".into(), json!(d.date));
        }
        let tags: Vec<String> = tagset
            .iter()
            .filter(|t| !cfg.skip_tags.contains(*t))
            .take(20)
            .cloned()
            .collect();
        if !tags.is_empty() {
            body.insert("tags".into(), json!(tags));
        }
        let mut other_fields = false;
        let mut got_amount = false;
        for (fid, val) in &d.fields {
            let name = lk.fields.get(fid).map(|(n, _)| n.to_lowercase());
            if name.is_some() && name == cfg.amount_field {
                let (a, c) = money(val);
                if !a.is_empty() {
                    body.insert("amount".into(), json!(a));
                    got_amount = true;
                    if !c.is_empty() {
                        body.insert("currency".into(), json!(c));
                    }
                }
            } else if !val.is_empty() {
                other_fields = true;
            }
        }
        if cfg.amount_field.is_some() && !got_amount {
            rep.bump("no_amount", 1);
        }
        if other_fields {
            rep.bump("custom_fields_not_carried", 1);
        }
        if !d.notes.is_empty() {
            rep.bump("with_notes", 1);
            let mut n = d.notes.join("\n\n");
            if n.chars().count() > NOTES_MAX {
                n = n.chars().take(NOTES_MAX).collect();
                rep.bump("notes_truncated", 1);
            }
            body.insert("summary".into(), json!(n));
        }
        let body = Value::Object(body);
        let fp = blake3::hash(body.to_string().as_bytes()).to_hex()[..16].to_owned();
        plan.items.push(PlanItem {
            doc: d.clone(),
            key,
            space: rule.space.clone(),
            owner: rule.owner.clone(),
            dest,
            body,
            fp,
        });
    }
    plan
}

pub fn lookups(pl: &Pl, cfg: &Cfg) -> std::result::Result<Lookups, String> {
    let e = |c: Error| format!("source_{}", c.0);
    let needs_users = cfg.rules.iter().any(|r| r.user != "*");
    // the owner cannot be routed blind: without the users table the run stops (the ingest does the same)
    let users = match pl.names("/api/users/", "username") {
        Ok(u) => u,
        Err(x) if needs_users => return Err(format!("source_users_{}", x.0)),
        Err(_) => BTreeMap::new(),
    };
    Ok(Lookups {
        correspondents: pl.names("/api/correspondents/", "name").map_err(e)?,
        types: pl.names("/api/document_types/", "name").map_err(e)?,
        tags: pl.names("/api/tags/", "name").map_err(e)?,
        users,
        fields: if cfg.amount_field.is_some() {
            pl.custom_fields().map_err(e)?
        } else {
            BTreeMap::new()
        },
    })
}

// ---- the run -----------------------------------------------------------------------------------------------------

enum Out {
    Copied,
    AlreadyThere,
    MetaOnly,
    Failed(String, bool),
}

fn created_ns(date: &str) -> Option<i64> {
    let d = chrono::NaiveDate::parse_from_str(date, "%Y-%m-%d").ok()?;
    d.and_hms_opt(0, 0, 0)?
        .and_utc()
        .timestamp()
        .checked_mul(1_000_000_000)
}

fn patch(
    dest: &Dest,
    it: &PlanItem,
    rec: &mut Rec,
    st: &mut State,
    rep: &mut Report,
) -> std::result::Result<(), Out> {
    if it.body.as_object().is_some_and(|o| !o.is_empty()) {
        dest.doc_patch(&it.space, &rec.uid, &it.body)
            .map_err(|e| Out::Failed(format!("dest_{}", e.0), e.0 != "doc_item_missing"))?;
        rep.bump("meta_sent", 1);
    }
    rec.st = "done".into();
    rec.fp.clone_from(&it.fp);
    st.put(rec.clone()).map_err(|c| Out::Failed(c, false))
}

fn one(
    pl: &Pl,
    dest: &Dest,
    it: &PlanItem,
    st: &mut State,
    opts: &Options,
    rep: &mut Report,
) -> Out {
    let prev = st.recs.get(&it.key).cloned();
    let mut rec = prev
        .filter(|r| r.space == it.space && r.dest == it.dest)
        .unwrap_or_else(|| Rec {
            k: it.key.clone(),
            t: "f".into(),
            st: "uploading".into(),
            space: it.space.clone(),
            dest: it.dest.clone(),
            op: uuid::Uuid::now_v7().to_string(),
            ..Rec::default()
        });
    rec.owner.clone_from(&it.owner);
    rec.md5.clone_from(&it.doc.content_md5);
    // the bytes are already in the destination: only the metadata is missing or has changed
    if !rec.uid.is_empty() && (rec.st == "bytes" || rec.st == "done") {
        return match patch(dest, it, &mut rec, st, rep) {
            Ok(()) => Out::MetaOnly,
            Err(o) => o,
        };
    }
    if st.put(rec.clone()).is_err() {
        return Out::Failed("state_unwritable".into(), false);
    }
    let (want_md5, want_size) = match pl.metadata(it.doc.id) {
        Ok(m) => m,
        Err(e) => return Out::Failed(format!("source_{}", e.0), e.0 != "unauthorized"),
    };
    let spool = spool_path(&opts.spool, &it.key);
    let got_md5 = match pl.fetch_original(it.doc.id, &spool, opts.rate) {
        Ok(Ok((m, _))) => m,
        Ok(Err(s)) => return Out::Failed(format!("source_{s}"), false),
        Err(e) => return Out::Failed(format!("source_{}", e.0), true),
    };
    let Ok((sha256, b3, n)) = hash_file(&spool) else {
        return Out::Failed("spool".into(), false);
    };
    if want_md5.as_ref().is_some_and(|w| *w != got_md5) || want_size.is_some_and(|w| w != n) {
        let _ = std::fs::remove_file(&spool);
        return Out::Failed("checksum_mismatch".into(), false);
    }
    if want_md5.is_none() {
        rep.bump("checksum_unavailable", 1);
    }
    if !rec.blake3.is_empty() && rec.blake3 != b3 {
        rec.up.clear();
        rec.op = uuid::Uuid::now_v7().to_string();
    }
    rec.sha256 = sha256;
    rec.blake3 = b3.clone();
    rec.size = n;
    let mtime_ns = created_ns(&it.doc.date);
    let (id, offset) = if rec.up.is_empty() {
        (None, 0)
    } else {
        match dest.offset(&it.space, &rec.up) {
            Ok(Some(o)) if o <= n => (Some(rec.up.clone()), o),
            Ok(_) => (None, 0),
            Err(e) => return Out::Failed(format!("dest_{}", e.0), true),
        }
    };
    let id = match id {
        Some(i) => i,
        None => match dest.open(&OpenReq {
            space: &it.space,
            path: &it.dest,
            size: n,
            blake3: &b3,
            mtime_ns,
            op: &rec.op,
            base_content_rev: None,
        }) {
            Ok(i) => i,
            Err(e) => return Out::Failed(format!("dest_{}", e.0), true),
        },
    };
    rec.up.clone_from(&id);
    if st.put(rec.clone()).is_err() {
        return Out::Failed("state_unwritable".into(), false);
    }
    if let Err(e) = dest.send_body(&it.space, &id, &spool, n, offset, opts.rate) {
        return Out::Failed(format!("dest_{}", e.0), true);
    }
    let (item, there) = match dest.commit(&it.space, &id) {
        Ok(Commit::Done(i)) => (i, false),
        Ok(Commit::Exists(cur)) => {
            dest.abort(&it.space, &id);
            match cur {
                Some(c) if c.hash.as_deref() == Some(b3.as_str()) => (c, true),
                _ => {
                    rec.up.clear();
                    let _ = st.put(rec);
                    return Out::Failed("dest_differs".into(), false);
                }
            }
        }
        Ok(Commit::Refused(code)) => {
            dest.abort(&it.space, &id);
            rec.up.clear();
            let _ = st.put(rec);
            return Out::Failed(code, false);
        }
        Err(e) => return Out::Failed(format!("dest_{}", e.0), true),
    };
    if item.size != n || item.hash.as_deref().is_some_and(|h| h != b3) {
        return Out::Failed("dest_hash_mismatch".into(), false);
    }
    rec.up.clear();
    rec.uid = item.id;
    rec.st = "bytes".into();
    if st.put(rec.clone()).is_err() {
        return Out::Failed("state_unwritable".into(), false);
    }
    let _ = std::fs::remove_file(&spool);
    match patch(dest, it, &mut rec, st, rep) {
        Ok(()) if there => Out::AlreadyThere,
        Ok(()) => Out::Copied,
        Err(o) => o,
    }
}

/// `--identities-out`: one JSON line per imported document (mode 0600, written whole through a rename).
pub fn write_identities(st: &State, path: &Path) -> std::result::Result<u64, String> {
    use std::os::unix::fs::OpenOptionsExt;
    let tmp = path.with_extension("tmp");
    let mut f = std::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)
        .map_err(|_| "identities_unwritable".to_owned())?;
    let mut n = 0;
    for r in st
        .recs
        .values()
        .filter(|r| r.k.starts_with("paperless:") && !r.uid.is_empty())
    {
        let line = json!({"space": r.space, "id": r.uid, "source": "paperless", "owner": r.owner, "href": r.k, "content_md5": r.md5});
        writeln!(f, "{line}").map_err(|_| "identities_unwritable".to_owned())?;
        n += 1;
    }
    f.sync_all().ok();
    std::fs::rename(&tmp, path).map_err(|_| "identities_unwritable".to_owned())?;
    Ok(n)
}

pub struct Job<'a> {
    pub pl: &'a Pl,
    pub cfg: &'a Cfg,
    pub opts: &'a Options,
    pub identities_out: Option<&'a Path>,
}

/// The whole run. Without `apply` nothing is written anywhere and the destination is not contacted.
pub fn run(
    j: &Job,
    dest: Option<&Dest>,
    st: &mut State,
    rep: &mut Report,
) -> std::result::Result<(), String> {
    let lk = lookups(j.pl, j.cfg)?;
    let docs = j.pl.documents().map_err(|e| format!("source_{}", e.0))?;
    rep.bump("documents_total", docs.len() as u64);
    let plan = build_plan(&docs, &lk, j.cfg, st, j.opts.rules, rep);
    rep.bump("documents_planned", plan.items.len() as u64);
    let mut todo = Vec::new();
    for it in &plan.items {
        match st.recs.get(&it.key) {
            Some(r) if r.st == "done" && r.space == it.space && r.fp == it.fp => {
                rep.bump("already_done", 1)
            }
            Some(r) if r.st == "done" && r.space == it.space => {
                rep.bump("meta_to_update", 1);
                todo.push(it);
            }
            _ => {
                rep.bump("files_to_copy", 1);
                todo.push(it);
            }
        }
    }
    if !j.opts.apply {
        return Ok(());
    }
    let dest = dest.ok_or("dest_missing")?;
    let spaces: Vec<String> = plan
        .items
        .iter()
        .map(|i| i.space.clone())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    dest.check_spaces(&spaces).map_err(|e| e.0)?;
    std::fs::create_dir_all(&j.opts.spool).map_err(|_| "spool_unwritable".to_owned())?;
    for (space, path) in &plan.dirs {
        let key = format!("{space}:{path}");
        if st.recs.get(&key).is_some_and(|r| r.st == "done") {
            continue;
        }
        match dest.mkdir(space, path, &uuid::Uuid::now_v7().to_string()) {
            Ok(()) => {
                rep.bump("dirs_created", 1);
                st.put(Rec {
                    k: key,
                    t: "d".into(),
                    st: "done".into(),
                    space: space.clone(),
                    dest: path.clone(),
                    ..Rec::default()
                })?;
            }
            Err(e) => rep.problem(&format!("dest_{}", e.0), path),
        }
    }
    for (attempted, it) in todo.into_iter().enumerate() {
        if j.opts.max_files.is_some_and(|m| attempted as u64 >= m) {
            rep.bump("stopped_at_max_files", 1);
            break;
        }
        wait_quiet(j.opts, rep);
        let mut tries = 0;
        loop {
            match one(j.pl, dest, it, st, j.opts, rep) {
                Out::Copied => {
                    rep.bump("copied", 1);
                    rep.event("copied", &it.key, "");
                    break;
                }
                Out::AlreadyThere => {
                    rep.bump("already_there", 1);
                    break;
                }
                Out::MetaOnly => {
                    rep.bump("meta_updated", 1);
                    break;
                }
                Out::Failed(code, retry) => {
                    tries += 1;
                    if retry && tries <= j.opts.retries {
                        std::thread::sleep(std::time::Duration::from_millis(
                            500 * u64::from(tries),
                        ));
                        continue;
                    }
                    rep.problem(&code, &it.key);
                    break;
                }
            }
        }
    }
    if let Some(p) = j.identities_out {
        let n = write_identities(st, p)?;
        rep.bump("identities_written", n);
    }
    Ok(())
}

/// Counts against a fresh plan, then a read back of `sample` imported files (hash) and of their `doc` records (the fields that were sent).
pub fn verify(
    j: &Job,
    dest: &Dest,
    st: &State,
    rep: &mut Report,
) -> std::result::Result<(), String> {
    let lk = lookups(j.pl, j.cfg)?;
    let docs = j.pl.documents().map_err(|e| format!("source_{}", e.0))?;
    let plan = build_plan(&docs, &lk, j.cfg, st, j.opts.rules, rep);
    let mut remaining = 0u64;
    for it in &plan.items {
        if !st.recs.get(&it.key).is_some_and(|r| r.st == "done") {
            remaining += 1;
        }
    }
    rep.bump("remaining_documents", remaining);
    let mut done: Vec<&PlanItem> = plan
        .items
        .iter()
        .filter(|i| {
            st.recs
                .get(&i.key)
                .is_some_and(|r| r.st == "done" && !r.uid.is_empty())
        })
        .collect();
    rep.bump("imported_documents", done.len() as u64);
    done.sort_by_key(|i| blake3::hash(i.key.as_bytes()).to_hex().to_string());
    let take = if j.opts.full {
        done.len()
    } else {
        j.opts.sample.min(done.len())
    };
    for it in done.into_iter().take(take) {
        let r = &st.recs[&it.key];
        rep.bump("checked", 1);
        match dest.content(&r.space, &r.dest) {
            Ok(Some(mut body)) => {
                let (mut sha, mut n, mut buf) = (sha2::Sha256::default(), 0u64, vec![0u8; 1 << 20]);
                use sha2::Digest;
                let ok = loop {
                    match body.read(&mut buf) {
                        Ok(0) => break true,
                        Ok(k) => {
                            sha.update(&buf[..k]);
                            n += k as u64;
                        }
                        Err(_) => break false,
                    }
                };
                let hex: String = sha.finalize().iter().map(|b| format!("{b:02x}")).collect();
                if ok && n == r.size && hex == r.sha256 {
                    rep.bump("check_ok", 1);
                } else {
                    rep.problem("check_mismatch", &r.k);
                }
            }
            Ok(None) => rep.problem("check_missing", &r.k),
            Err(e) => rep.problem(&format!("check_{}", e.0), &r.k),
        }
        match dest.item(&r.space, &r.uid) {
            Ok(Some(v)) => {
                let d = &v["doc"];
                let sent = it.body.as_object().cloned().unwrap_or_default();
                let same = [
                    "title",
                    "correspondent",
                    "doc_type",
                    "doc_date",
                    "amount",
                    "currency",
                    "summary",
                ]
                .iter()
                .all(|k| sent.get(*k).is_none_or(|x| x == &d[*k]));
                let tags_ok = sent.get("tags").is_none_or(|t| {
                    let want: BTreeSet<&str> = t
                        .as_array()
                        .map(|a| a.iter().filter_map(Value::as_str).collect())
                        .unwrap_or_default();
                    let have: BTreeSet<&str> = d["tags"]
                        .as_array()
                        .map(|a| a.iter().filter_map(Value::as_str).collect())
                        .unwrap_or_default();
                    want == have
                });
                if same && tags_ok {
                    rep.bump("meta_ok", 1);
                } else {
                    rep.problem("meta_mismatch", &r.k);
                }
            }
            Ok(None) => rep.problem("meta_item_missing", &r.k),
            Err(e) => rep.problem(&format!("meta_{}", e.0), &r.k),
        }
    }
    Ok(())
}

// ---- the command line --------------------------------------------------------------------------------------------

pub const USAGE: &str = "usage: eri-files-migrate paperless <run|verify> --config FILE --state FILE [options]

  run       read the document manager, plan; with --apply also copy originals and carry the metadata
            (without --apply nothing is written and the destination is not contacted)
  verify    counts against a fresh plan, then a read-back of a sample (bytes and the doc record)

  --config FILE           owner rules, folder and name templates (JSON, see docs/operate/files-migration.md)
  --state FILE            the state file (resume and idempotence; holds names, mode 0600)
  --source URL            the document manager                    (or ERI_MIGRATE_PAPERLESS_URL)
  --dest URL              the ERI Files server                    (or ERI_MIGRATE_DEST_URL)
  --identities-out FILE   one line per document for `eri-files identity-import` (mode 0600)
  --spool DIR  --apply  --rate-mbit N  --quiet-hours HH:MM-HH:MM  --max-files N  --retries N
  --sample N | --full     verify: how many imported files to read back (default 50) or all
  --keep-reserved  --no-nfc  --report-file FILE  --ca-file FILE

Secrets only through the environment or a file: ERI_MIGRATE_PAPERLESS_TOKEN[_FILE] (read-only account),
ERI_MIGRATE_DEST_TOKEN[_FILE] (a device token, erif_...), ERI_MIGRATE_CA_FILE.";

pub fn cli(mut args: impl Iterator<Item = String>) -> std::process::ExitCode {
    use std::process::ExitCode;
    let fail = |c: &str| {
        eprintln!("error={c}");
        ExitCode::from(64)
    };
    let Some(cmd) = args.next() else {
        eprintln!("{USAGE}");
        return ExitCode::from(64);
    };
    if cmd == "--help" || cmd == "-h" {
        println!("{USAGE}");
        return ExitCode::SUCCESS;
    }
    let (mut config, mut state, mut source, mut dest, mut ids_out, mut report_file, mut ca) =
        (None, None, None, None, None, None, None);
    let mut opts = Options::default();
    let mut quiet = None;
    while let Some(a) = args.next() {
        let mut val = |n: &str| args.next().ok_or_else(|| format!("missing_value_{n}"));
        let r: std::result::Result<(), String> = (|| {
            match a.as_str() {
                "--config" => config = Some(PathBuf::from(val("config")?)),
                "--state" => state = Some(PathBuf::from(val("state")?)),
                "--source" => source = Some(val("source")?),
                "--dest" => dest = Some(val("dest")?),
                "--identities-out" => ids_out = Some(PathBuf::from(val("identities")?)),
                "--spool" => opts.spool = PathBuf::from(val("spool")?),
                "--report-file" => report_file = Some(PathBuf::from(val("report")?)),
                "--ca-file" => ca = Some(PathBuf::from(val("ca")?)),
                "--apply" => opts.apply = true,
                "--full" => opts.full = true,
                "--keep-reserved" => opts.rules.portable = false,
                "--no-nfc" => opts.rules.nfc = false,
                "--rate-mbit" => {
                    let n: f64 = val("rate")?.parse().map_err(|_| "bad_rate".to_owned())?;
                    opts.rate = (n * 125_000.0) as u64;
                }
                "--quiet-hours" => {
                    quiet = Some(Quiet::parse(&val("quiet")?).ok_or("bad_quiet_hours")?)
                }
                "--max-files" => {
                    opts.max_files = Some(val("max")?.parse().map_err(|_| "bad_max_files")?)
                }
                "--retries" => opts.retries = val("retries")?.parse().map_err(|_| "bad_retries")?,
                "--sample" => opts.sample = val("sample")?.parse().map_err(|_| "bad_sample")?,
                _ => return Err("unknown_option".into()),
            }
            Ok(())
        })();
        if let Err(c) = r {
            return fail(&c);
        }
    }
    opts.quiet = quiet;
    opts.report_file.clone_from(&report_file);
    let (Some(config), Some(state)) = (config, state) else {
        return fail("config_and_state_required");
    };
    let cfg = match Cfg::load(&config) {
        Ok(c) => c,
        Err(c) => return fail(&c),
    };
    let env = eri_config::Env;
    let get = |k: &str| eri_config::get(&env, k);
    let ca_pem = match ca.or_else(|| get("ERI_MIGRATE_CA_FILE").map(PathBuf::from)) {
        Some(p) => match std::fs::read(&p) {
            Ok(b) => b,
            Err(_) => return fail("ca_unreadable"),
        },
        None => Vec::new(),
    };
    let Some(source) = source.or_else(|| get("ERI_MIGRATE_PAPERLESS_URL")) else {
        return fail("source_url_required");
    };
    let auth = match eri_config::secret(&env, "ERI_MIGRATE_PAPERLESS_TOKEN") {
        Err(e) => return fail(&format!("{}_unreadable", e.key.to_lowercase())),
        Ok(Some(t)) => Auth::Header(format!("Token {t}")),
        Ok(None) => return fail("source_token_required"),
    };
    let pl = match Client::new(&source, auth, &ca_pem) {
        Ok(c) => Pl::new(c),
        Err(e) => return fail(&format!("source_{}", e.0)),
    };
    let dest_url = dest.or_else(|| get("ERI_MIGRATE_DEST_URL"));
    let dst = match (
        &dest_url,
        eri_config::secret(&env, "ERI_MIGRATE_DEST_TOKEN"),
    ) {
        (_, Err(e)) => return fail(&format!("{}_unreadable", e.key.to_lowercase())),
        (Some(u), Ok(Some(t))) => match Client::new(u, Auth::bearer(&t), &ca_pem) {
            Ok(c) => Some(Dest::new(c)),
            Err(e) => return fail(&format!("dest_{}", e.0)),
        },
        (None, _) | (_, Ok(None)) => None,
    };
    let write_state = cmd == "run" && opts.apply;
    let mut st = match State::open(&state, write_state) {
        Ok(s) => s,
        Err(c) => return fail(&c),
    };
    let mut rep = match Report::new(report_file.as_deref()) {
        Ok(r) => r,
        Err(c) => return fail(&c),
    };
    let job = Job {
        pl: &pl,
        cfg: &cfg,
        opts: &opts,
        identities_out: ids_out.as_deref(),
    };
    let result = match cmd.as_str() {
        "run" | "plan" => {
            if opts.apply && dst.is_none() {
                return fail("dest_url_and_token_required_with_apply");
            }
            run(&job, dst.as_ref(), &mut st, &mut rep)
        }
        "verify" => match &dst {
            Some(d) => verify(&job, d, &st, &mut rep),
            None => Err("dest_url_and_token_required".to_owned()),
        },
        _ => Err("unknown_command".to_owned()),
    };
    println!(
        "mode={}",
        if cmd == "verify" {
            "verify"
        } else if opts.apply {
            "apply"
        } else {
            "dry-run"
        }
    );
    rep.print(&mut std::io::stdout());
    match result {
        Err(c) => fail(&c),
        Ok(()) if rep.problems() > 0 => ExitCode::from(2),
        Ok(()) => ExitCode::SUCCESS,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn money_parts() {
        assert_eq!(money("EUR12.50"), ("12.50".into(), "EUR".into()));
        assert_eq!(money("12.50"), ("12.50".into(), String::new()));
        assert_eq!(money(" USD 3 "), ("3".into(), "USD".into()));
    }

    #[test]
    fn next_link_is_path_and_query_only() {
        assert_eq!(
            path_query("https://public.example.test/api/documents/?page=2"),
            "/api/documents/?page=2"
        );
        assert_eq!(path_query("/api/x/?page=3"), "/api/x/?page=3");
    }

    #[test]
    fn config_needs_rules() {
        assert!(Cfg::parse(br#"{"version":1,"owners":[]}"#).is_err());
        assert!(
            Cfg::parse(br#"{"version":2,"owners":[{"user":"a","space":"s","owner":"o"}]}"#)
                .is_err()
        );
        let c = Cfg::parse(br#"{"version":1,"owners":[{"user":"Alice","space":"s","owner":"o"}]}"#)
            .unwrap();
        assert_eq!(c.rules[0].user, "alice");
        assert_eq!(c.folder, "Archive/{year}/{correspondent}");
    }
}
