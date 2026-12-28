// SPDX-License-Identifier: MPL-2.0
//! The migration itself: inventory and plan (always), copy (only with `apply`), verify.
//!
//! What the process prints is counts and codes, never a name, a URL or a secret. Names live in the state file and, when asked for,
//! in the report file (both mode 0600).

use crate::dest::{Commit, Dest, OpenReq, open_refusal_is_permanent};
use crate::mapping::Mapping;
use crate::names::{Claims, NameRules};
use crate::pace::{Quiet, local_minute};
use crate::source::{Entry, Fetched, Kind, Meta, Source};
use crate::state::{Rec, State};
use serde_json::json;
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

pub struct Options {
    pub apply: bool,
    pub rules: NameRules,
    /// bytes per second, 0: unlimited
    pub rate: u64,
    pub quiet: Option<Quiet>,
    pub spool: PathBuf,
    pub retries: u32,
    pub update: bool,
    pub max_files: Option<u64>,
    pub report_file: Option<PathBuf>,
    pub sample: usize,
    pub full: bool,
}

impl Default for Options {
    fn default() -> Self {
        Options {
            apply: false,
            rules: NameRules::default(),
            rate: 0,
            quiet: None,
            spool: std::env::temp_dir(),
            retries: 2,
            update: false,
            max_files: None,
            report_file: None,
            sample: 50,
            full: false,
        }
    }
}

/// Counters by category, and the optional per-path detail file.
#[derive(Default)]
pub struct Report {
    pub c: BTreeMap<String, u64>,
    sink: Option<std::fs::File>,
}

impl Report {
    pub fn new(report_file: Option<&Path>) -> Result<Report, String> {
        let sink = match report_file {
            Some(p) => {
                use std::os::unix::fs::OpenOptionsExt;
                Some(
                    std::fs::OpenOptions::new()
                        .create(true)
                        .append(true)
                        .mode(0o600)
                        .open(p)
                        .map_err(|_| "report_unwritable".to_owned())?,
                )
            }
            None => None,
        };
        Ok(Report {
            c: BTreeMap::new(),
            sink,
        })
    }

    pub fn bump(&mut self, k: &str, n: u64) {
        *self.c.entry(k.to_owned()).or_insert(0) += n;
    }

    pub fn get(&self, k: &str) -> u64 {
        self.c.get(k).copied().unwrap_or(0)
    }

    /// A line of the detail file (never printed).
    pub fn event(&mut self, ev: &str, path: &str, code: &str) {
        if let Some(f) = &mut self.sink {
            let _ = writeln!(f, "{}", json!({"event": ev, "path": path, "code": code}));
        }
    }

    pub fn problem(&mut self, code: &str, path: &str) {
        self.bump(&format!("problem_{code}"), 1);
        self.event("problem", path, code);
    }

    pub fn problems(&self) -> u64 {
        self.c
            .iter()
            .filter(|(k, _)| k.starts_with("problem_") || k.starts_with("changed_during"))
            .map(|(_, v)| *v)
            .sum()
    }

    pub fn print(&self, out: &mut dyn Write) {
        for (k, v) in &self.c {
            let _ = writeln!(out, "{k}={v}");
        }
    }
}

pub struct PlanFile {
    pub src: Vec<String>,
    pub meta: Meta,
    pub space: String,
    pub dest: String,
}

#[derive(Default)]
pub struct Plan {
    /// (space, path, the source path it comes from when there is one), parents before children
    pub dirs: Vec<(String, String, Option<String>)>,
    pub files: Vec<PlanFile>,
}

struct Walk<'a> {
    src: &'a Source,
    map: &'a Mapping,
    rules: NameRules,
    state: &'a State,
    claims: Claims,
    plan: Plan,
    seen_dirs: BTreeSet<(String, String)>,
}

type Dst = Option<(String, Vec<String>)>;

fn folder_key(space: &str, comps: &[String]) -> String {
    format!("{space}/{}", comps.join("/"))
}

impl Walk<'_> {
    fn add_dir(&mut self, space: &str, comps: &[String], from: Option<&str>) {
        // every folder on the way down (a rule can point at `a/b/c`)
        for i in 1..=comps.len() {
            let key = (space.to_owned(), comps[..i].join("/"));
            if self.seen_dirs.insert(key.clone()) {
                let src = (i == comps.len())
                    .then(|| from.map(str::to_owned))
                    .flatten();
                self.plan.dirs.push((key.0, key.1, src));
            }
        }
    }

    fn walk(&mut self, rel: &[String], dest: &Dst, rep: &mut Report) {
        /// Deeper than any real tree: a loop of the source (a folder that lists itself) stops here.
        const MAX_DEPTH: usize = 64;
        if rel.len() > MAX_DEPTH {
            rep.problem("too_deep", &rel.join("/"));
            rep.bump("incomplete_listing", 1);
            return;
        }
        let mut kids: Vec<Entry> = match self.src.list(rel) {
            Ok(v) => v,
            Err(e) => {
                rep.problem(&format!("list_{}", e.0), &rel.join("/"));
                rep.bump("incomplete_listing", 1);
                return;
            }
        };
        kids.sort_by(|a, b| a.name.cmp(&b.name));
        if kids.is_empty() && !rel.is_empty() && dest.is_some() {
            rep.bump("empty_dirs", 1);
        }
        for e in kids {
            let mut crel = rel.to_vec();
            crel.push(e.name.clone());
            let key = crel.join("/");
            if self.map.excluded(&crel, e.kind == Kind::Dir) {
                rep.bump("skipped_excluded", 1);
                continue;
            }
            if e.kind == Kind::Other {
                rep.bump("skipped_symlink_or_special", 1);
                rep.event("skipped", &key, "symlink_or_special");
                continue;
            }
            let here: Dst = match self.map.rule_for(&crel) {
                None => None,
                Some((space, to, depth)) if crel.len() == depth => {
                    if e.kind == Kind::Dir {
                        Some((space.to_owned(), to.to_vec()))
                    } else {
                        None
                    }
                }
                Some((space, _, _)) => match dest {
                    Some((psp, pc)) if psp == space => {
                        let folder = folder_key(psp, pc);
                        let fixed = self
                            .state
                            .recs
                            .get(&key)
                            .filter(|r| r.space == *psp && !r.dest.is_empty())
                            .and_then(|r| {
                                let c: Vec<String> = r.dest.split('/').map(str::to_owned).collect();
                                (c.len() == pc.len() + 1 && c[..pc.len()] == pc[..])
                                    .then(|| c[pc.len()].clone())
                            });
                        let name = match fixed {
                            Some(n) => n,
                            None => {
                                let c = self.claims.claim(&folder, &e.name, self.rules);
                                if c.sanitized {
                                    rep.bump("renamed_sanitized", 1);
                                    rep.event("renamed", &key, "sanitized");
                                }
                                if c.collided {
                                    rep.bump("renamed_collision", 1);
                                    rep.event("renamed", &key, "collision");
                                }
                                if e.name.len() > crate::names::MAX_NAME {
                                    rep.bump("long_names", 1);
                                }
                                c.name
                            }
                        };
                        let mut d = pc.clone();
                        d.push(name);
                        Some((psp.clone(), d))
                    }
                    _ => None,
                },
            };
            match e.kind {
                Kind::Dir => match &here {
                    Some((space, comps)) => {
                        rep.bump("dirs_total", 1);
                        self.add_dir(space, comps, Some(&key));
                        self.walk(&crel, &here, rep);
                    }
                    None if self.map.rule_below(&crel) => self.walk(&crel, &None, rep),
                    None => {
                        rep.bump("skipped_unmapped", 1);
                        rep.event("skipped", &key, "unmapped");
                    }
                },
                _ => match here {
                    Some((space, comps)) => {
                        rep.bump("files_total", 1);
                        rep.bump("bytes_total", e.size);
                        self.plan.files.push(PlanFile {
                            src: crel,
                            meta: e.meta(),
                            space,
                            dest: comps.join("/"),
                        });
                    }
                    None => {
                        rep.bump("skipped_unmapped", 1);
                        rep.event("skipped", &key, "unmapped");
                    }
                },
            }
        }
    }
}

/// Walk the source and decide, for everything, where it goes. Reads the source (PROPFIND) and nothing else.
pub fn inventory(
    src: &Source,
    map: &Mapping,
    rules: NameRules,
    state: &State,
    rep: &mut Report,
) -> Plan {
    let mut claims = Claims::default();
    for r in state.recs.values().filter(|r| !r.dest.is_empty()) {
        if let Some((parent, name)) = r.dest.rsplit_once('/') {
            claims.reserve(&format!("{}/{parent}", r.space), name);
        } else {
            claims.reserve(&format!("{}/", r.space), &r.dest);
        }
    }
    let mut w = Walk {
        src,
        map,
        rules,
        state,
        claims,
        plan: Plan::default(),
        seen_dirs: BTreeSet::new(),
    };
    // a rule for the whole source (`from: ""`) has its destination folder before anything is listed
    let root: Dst = map
        .rules
        .iter()
        .find(|(f, _, _)| f.is_empty())
        .map(|(_, s, t)| (s.clone(), t.clone()));
    if let Some((s, t)) = &root {
        w.add_dir(s, t, None);
    }
    for (f, s, t) in &map.rules {
        if !f.is_empty() {
            w.add_dir(s, t, None);
        }
    }
    w.walk(&[], &root, rep);
    w.plan
}

pub(crate) fn hash_file(p: &Path) -> std::io::Result<(String, String, u64)> {
    let mut f = std::fs::File::open(p)?;
    let (mut sha, mut b3) = (Sha256::new(), blake3::Hasher::new());
    let mut buf = vec![0u8; 1 << 20];
    let mut n = 0u64;
    loop {
        let k = f.read(&mut buf)?;
        if k == 0 {
            break;
        }
        sha.update(&buf[..k]);
        b3.update(&buf[..k]);
        n += k as u64;
    }
    let hex = |b: &[u8]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
    Ok((hex(&sha.finalize()), b3.finalize().to_hex().to_string(), n))
}

pub(crate) fn spool_path(dir: &Path, key: &str) -> PathBuf {
    let d = Sha256::digest(key.as_bytes());
    let h: String = d[..12].iter().map(|b| format!("{b:02x}")).collect();
    dir.join(format!("migrate-{h}.part"))
}

fn same_meta(a: &Meta, b: &Meta) -> bool {
    a.size == b.size
        && (a.mtime.is_none() || b.mtime.is_none() || a.mtime == b.mtime)
        && (a.etag.is_none() || b.etag.is_none() || a.etag == b.etag)
}

fn rec_meta(r: &Rec) -> Meta {
    Meta {
        size: r.size,
        mtime: r.mtime,
        etag: r.etag.clone(),
    }
}

fn done_here(r: &Rec, f: &PlanFile) -> bool {
    r.st == "done" && r.space == f.space && r.dest == f.dest
}

enum Outcome {
    Copied,
    AlreadyThere,
    /// the source moved under the copy: tried again at the next run
    Changed,
    /// a code; `retry`: worth another attempt now
    Failed(String, bool),
}

pub struct Ctx<'a> {
    pub src: &'a Source,
    pub dest: &'a Dest,
    pub opts: &'a Options,
}

fn copy_one(
    cx: &Ctx,
    st: &mut State,
    f: &PlanFile,
    prev: Option<&Rec>,
    rep: &mut Report,
) -> Outcome {
    let key = f.src.join("/");
    let mut rec = st
        .recs
        .get(&key)
        .filter(|r| {
            r.st == "uploading" && r.space == f.space && r.dest == f.dest && rec_meta(r) == f.meta
        })
        .cloned()
        .unwrap_or_else(|| Rec {
            k: key.clone(),
            t: "f".into(),
            st: "uploading".into(),
            space: f.space.clone(),
            dest: f.dest.clone(),
            size: f.meta.size,
            mtime: f.meta.mtime,
            etag: f.meta.etag.clone(),
            op: uuid::Uuid::now_v7().to_string(),
            ..Rec::default()
        });
    if st.put(rec.clone()).is_err() {
        return Outcome::Failed("state_unwritable".into(), false);
    }
    let spool = spool_path(&cx.opts.spool, &key);
    match cx.src.fetch(&f.src, &f.meta, &spool, cx.opts.rate) {
        Ok(Fetched::Done) => {}
        Ok(Fetched::Changed) => return Outcome::Changed,
        Ok(Fetched::Refused(s)) => return Outcome::Failed(format!("source_{s}"), false),
        Err(e) => return Outcome::Failed(format!("source_{}", e.0), true),
    }
    let Ok((sha256, b3, n)) = hash_file(&spool) else {
        return Outcome::Failed("spool".into(), false);
    };
    if n != f.meta.size {
        let _ = std::fs::remove_file(&spool);
        return Outcome::Changed;
    }
    // the source must still be the file the copy started from
    match cx.src.head(&f.src) {
        Ok(Some(m)) if same_meta(&m, &f.meta) => {}
        Ok(_) => {
            let _ = std::fs::remove_file(&spool);
            return Outcome::Changed;
        }
        Err(e) => return Outcome::Failed(format!("source_{}", e.0), true),
    }
    if !rec.blake3.is_empty() && rec.blake3 != b3 {
        // not the bytes of the upload in flight: a new upload
        rec.up.clear();
        rec.op = uuid::Uuid::now_v7().to_string();
    }
    rec.sha256 = sha256;
    rec.blake3 = b3.clone();
    // A negative or future remote date is brought back inside what the server accepts (0 .. now) instead of failing the file.
    let now_s = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| i64::try_from(d.as_secs()).unwrap_or(i64::MAX));
    let mtime_ns = f
        .meta
        .mtime
        .and_then(|s| s.clamp(0, now_s).checked_mul(1_000_000_000));
    let mut base_rev = None;
    for attempt in 0..2 {
        let (id, offset) = if rec.up.is_empty() {
            (None, 0)
        } else {
            match cx.dest.offset(&f.space, &rec.up) {
                Ok(Some(o)) if o <= n => (Some(rec.up.clone()), o),
                Ok(_) => (None, 0),
                Err(e) => return Outcome::Failed(format!("dest_{}", e.0), true),
            }
        };
        let id = match id {
            Some(i) => i,
            None => match cx.dest.open(&OpenReq {
                space: &f.space,
                path: &f.dest,
                size: n,
                blake3: &b3,
                mtime_ns,
                op: &rec.op,
                base_content_rev: base_rev,
            }) {
                Ok(i) => i,
                Err(e) => {
                    // a refusal that repeating cannot change (413 over the upload limit, 507 quota, 4xx): report it once and
                    // free the spool, instead of fetching and hashing the same multi-GB file again for each retry
                    let permanent = open_refusal_is_permanent(&e.0);
                    if permanent {
                        let _ = std::fs::remove_file(&spool);
                    }
                    return Outcome::Failed(format!("dest_{}", e.0), !permanent);
                }
            },
        };
        rec.up.clone_from(&id);
        if st.put(rec.clone()).is_err() {
            return Outcome::Failed("state_unwritable".into(), false);
        }
        if let Err(e) = cx
            .dest
            .send_body(&f.space, &id, &spool, n, offset, cx.opts.rate)
        {
            return Outcome::Failed(format!("dest_{}", e.0), true);
        }
        match cx.dest.commit(&f.space, &id) {
            Ok(Commit::Done(item)) => {
                if item.size != n || item.hash.as_deref().is_some_and(|h| h != b3) {
                    return Outcome::Failed("dest_hash_mismatch".into(), false);
                }
                if f.meta.mtime.is_some_and(|m| m != item.mtime) {
                    rep.bump("mtime_not_kept", 1);
                }
                rec.st = "done".into();
                rec.up.clear();
                let _ = st.put(rec);
                let _ = std::fs::remove_file(&spool);
                return Outcome::Copied;
            }
            Ok(Commit::Exists(cur)) => {
                cx.dest.abort(&f.space, &id);
                rec.up.clear();
                match cur {
                    Some(c) if c.hash.as_deref() == Some(b3.as_str()) => {
                        rec.st = "done".into();
                        let _ = st.put(rec);
                        let _ = std::fs::remove_file(&spool);
                        return Outcome::AlreadyThere;
                    }
                    Some(c)
                        if attempt == 0
                            && cx.opts.update
                            && prev
                                .is_some_and(|p| c.hash.as_deref() == Some(p.blake3.as_str())) =>
                    {
                        // a copy this tool made, and the source changed since: a new version on top of it
                        base_rev = Some(c.content_rev);
                        rec.op = uuid::Uuid::now_v7().to_string();
                    }
                    _ => return Outcome::Failed("dest_differs".into(), false),
                }
            }
            Ok(Commit::Refused(code)) => {
                cx.dest.abort(&f.space, &id);
                rec.up.clear();
                let _ = st.put(rec);
                let _ = std::fs::remove_file(&spool);
                return Outcome::Failed(code, false);
            }
            Err(e) => return Outcome::Failed(format!("dest_{}", e.0), true),
        }
    }
    Outcome::Failed("dest_differs".into(), false)
}

pub(crate) fn wait_quiet(opts: &Options, rep: &mut Report) {
    let Some(q) = opts.quiet else { return };
    loop {
        let left = q.minutes_left(local_minute());
        if left == 0 {
            return;
        }
        rep.bump("quiet_waits", 1);
        std::thread::sleep(std::time::Duration::from_secs(u64::from(left.min(1)) * 60));
    }
}

/// The whole run. Without `apply` nothing is written anywhere (not even the state file) and the destination is not contacted.
pub fn run(
    src: &Source,
    dest: Option<&Dest>,
    map: &Mapping,
    st: &mut State,
    opts: &Options,
    rep: &mut Report,
) -> Result<(), String> {
    let plan = inventory(src, map, opts.rules, st, rep);
    // what is left to do, from the state
    let mut todo: Vec<(&PlanFile, Option<Rec>)> = Vec::new();
    for f in &plan.files {
        let key = f.src.join("/");
        match st.recs.get(&key) {
            Some(r) if done_here(r, f) && same_meta(&rec_meta(r), &f.meta) => {
                rep.bump("already_done", 1);
            }
            Some(r) if done_here(r, f) => {
                rep.bump("changed_since_copy", 1);
                if opts.update {
                    todo.push((f, Some(r.clone())));
                }
            }
            _ => todo.push((f, None)),
        }
    }
    rep.bump("files_to_copy", todo.len() as u64);
    rep.bump("bytes_to_copy", todo.iter().map(|(f, _)| f.meta.size).sum());
    if !opts.apply {
        return Ok(());
    }
    let dest = dest.ok_or("dest_missing")?;
    let spaces: Vec<String> = map
        .rules
        .iter()
        .map(|(_, s, _)| s.clone())
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    dest.check_spaces(&spaces).map_err(|e| e.0)?;
    std::fs::create_dir_all(&opts.spool).map_err(|_| "spool_unwritable".to_owned())?;
    for (space, path, from) in &plan.dirs {
        let key = from.clone().unwrap_or_else(|| format!("{space}:{path}"));
        if st
            .recs
            .get(&key)
            .is_some_and(|r| r.st == "done" && r.dest == *path && r.space == *space)
        {
            continue;
        }
        let op = uuid::Uuid::now_v7().to_string();
        match dest.mkdir(space, path, &op) {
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
    let cx = Ctx { src, dest, opts };
    for (attempted, (f, prev)) in todo.into_iter().enumerate() {
        if opts.max_files.is_some_and(|m| attempted as u64 >= m) {
            rep.bump("stopped_at_max_files", 1);
            break;
        }
        wait_quiet(opts, rep);
        let key = f.src.join("/");
        let mut tries = 0;
        loop {
            match copy_one(&cx, st, f, prev.as_ref(), rep) {
                Outcome::Copied => {
                    rep.bump("copied", 1);
                    rep.bump("bytes_copied", f.meta.size);
                    rep.event("copied", &key, "");
                    break;
                }
                Outcome::AlreadyThere => {
                    rep.bump("already_there", 1);
                    break;
                }
                Outcome::Changed => {
                    rep.bump("changed_during_copy", 1);
                    rep.event("changed_during_copy", &key, "");
                    break;
                }
                Outcome::Failed(code, retry) => {
                    tries += 1;
                    if retry && tries <= opts.retries {
                        std::thread::sleep(std::time::Duration::from_millis(
                            500 * u64::from(tries),
                        ));
                        continue;
                    }
                    rep.problem(&code, &key);
                    break;
                }
            }
        }
    }
    Ok(())
}

/// Counts from the state against a fresh inventory, then a spot check: `sample` copied files (a fixed pseudo-random pick, the same
/// at every run, or all of them with `full`) are read back from the destination and their SHA-256 compared with the one taken from
/// the source; the source is asked (HEAD) whether the file is still the one that was copied.
pub fn verify(
    src: &Source,
    dest: &Dest,
    map: &Mapping,
    st: &State,
    opts: &Options,
    rep: &mut Report,
) {
    let plan = inventory(src, map, opts.rules, st, rep);
    let mut remaining = 0u64;
    for f in &plan.files {
        match st.recs.get(&f.src.join("/")) {
            Some(r) if done_here(r, f) => {}
            _ => remaining += 1,
        }
    }
    rep.bump("remaining_files", remaining);
    let mut done: Vec<&Rec> = st
        .recs
        .values()
        .filter(|r| r.t == "f" && r.st == "done")
        .collect();
    rep.bump("copied_files", done.len() as u64);
    rep.bump("copied_bytes", done.iter().map(|r| r.size).sum());
    done.sort_by_key(|r| blake3::hash(r.k.as_bytes()).to_hex().to_string());
    let take = if opts.full {
        done.len()
    } else {
        opts.sample.min(done.len())
    };
    for r in done.into_iter().take(take) {
        rep.bump("checked", 1);
        match dest.content(&r.space, &r.dest) {
            Ok(Some(mut body)) => {
                let mut sha = Sha256::new();
                let mut n = 0u64;
                let mut buf = vec![0u8; 1 << 20];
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
        let rel: Vec<String> = r.k.split('/').map(str::to_owned).collect();
        match src.head(&rel) {
            Ok(Some(m)) if same_meta(&m, &rec_meta(r)) => {}
            Ok(_) => rep.bump("source_changed_since_copy", 1),
            Err(e) => rep.problem(&format!("source_{}", e.0), &r.k),
        }
    }
}
