// SPDX-License-Identifier: MPL-2.0
//! The plain-file mirror: the whole address book and calendar as ordinary files that open on any phone or computer
//! without ERI, and from which the database can be rebuilt.
//!
//! ```text
//! export/
//!   README.txt                         how to use the files without ERI
//!   manifest.json                      format, generation time, the collections
//!   addressbooks/<slug>/manifest.json  the collection's name, owner, sync_seq and the file <-> href <-> uid <-> etag table
//!   addressbooks/<slug>/<name>.vcf     ONE card, the exact bytes the client sent (3.0 or 4.0)
//!   addressbooks/<slug>/_all.vcf       every card in one file: open it to import the lot (derived, never read back)
//!   calendars/<slug>/manifest.json     same
//!   calendars/<slug>/<name>.ics        ONE object (master + exceptions), exact bytes
//!   calendars/<slug>/_all.ics          the whole calendar as one VCALENDAR (derived, never read back)
//!   brain-data/<scope>.json            the Brain's own data about people (notes, interactions, reminders), per scope
//! ```
//!
//! [`export`] and [`rebuild`] are pure functions over file lists; [`apply`] is the one function that touches the disk,
//! and writes each file to a temporary name and renames it. `rebuild(export(t)) == t` byte for byte (golden test).

use crate::{Error, etag, ical, vcard};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

pub const FORMAT: u32 = 1;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum CollKind {
    AddressBook,
    Calendar,
}

impl CollKind {
    fn dir(self) -> &'static str {
        match self {
            CollKind::AddressBook => "addressbooks",
            CollKind::Calendar => "calendars",
        }
    }
    fn ext(self) -> &'static str {
        match self {
            CollKind::AddressBook => "vcf",
            CollKind::Calendar => "ics",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Item {
    /// the resource name inside the collection, as the DAV client sees it
    pub href: String,
    pub uid: String,
    pub raw: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Collection {
    pub kind: CollKind,
    pub slug: String,
    pub display_name: String,
    pub owner_scope: String,
    pub color: Option<String>,
    pub components: Vec<String>,
    pub shared: bool,
    pub sync_seq: u64,
    pub items: Vec<Item>,
}

/// Everything the mirror holds. `generated_at` is injected (RFC 3339), never read from a clock here.
#[derive(Debug, Clone, PartialEq)]
pub struct Tree {
    pub generated_at: String,
    pub collections: Vec<Collection>,
    /// (scope, JSON document) per scope
    pub brain_data: Vec<(String, serde_json::Value)>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct File {
    /// relative, `/` separated, no `..`
    pub path: String,
    pub bytes: Vec<u8>,
}

#[derive(Serialize, Deserialize)]
struct RootManifest {
    format: u32,
    generated_at: String,
    collections: Vec<String>,
    brain_data: Vec<String>,
}

#[derive(Serialize, Deserialize)]
struct ItemEntry {
    file: String,
    href: String,
    uid: String,
    etag: String,
}

#[derive(Serialize, Deserialize)]
struct CollManifest {
    format: u32,
    kind: CollKind,
    slug: String,
    display_name: String,
    owner_scope: String,
    color: Option<String>,
    components: Vec<String>,
    shared: bool,
    sync_seq: u64,
    items: Vec<ItemEntry>,
}

const README: &str = "ERI contacts and calendar, plain-file copy.\r\n\r\n\
These files do not need ERI. Cards (.vcf) and calendar objects (.ics) are standard formats:\r\n\
\x20 * phone or Mac: open or share a _all.vcf / _all.ics file to import everything at once;\r\n\
\x20 * any contacts or calendar app: import the individual files;\r\n\
\x20 * ERI: `eri-pim rebuild <this folder>` rebuilds the database from it.\r\n\
manifest.json lists every file with its address and checksum. brain-data/ holds notes and reminders about people:\r\n\
keep it as private as the rest of the backup.\r\n";

/// A file name that is safe on every file system and stable for a given href.
pub fn safe_name(href: &str, ext: &str) -> String {
    let ok = |c: char| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '@' | '+' | '=' | '-');
    let clean: String = href.chars().map(|c| if ok(c) { c } else { '_' }).collect();
    let clean = clean.trim_start_matches(['.', '_']).to_string();
    let needs_hash = clean != href || clean.is_empty() || clean.len() > 100;
    let stem: String = clean
        .strip_suffix(&format!(".{ext}"))
        .unwrap_or(&clean)
        .chars()
        .take(80)
        .collect();
    let stem = if needs_hash {
        let h = etag(href.as_bytes());
        format!(
            "{}~{}",
            if stem.is_empty() {
                "item".to_string()
            } else {
                stem
            },
            &h[1..9]
        )
    } else {
        stem
    };
    format!("{stem}.{ext}")
}

fn pretty<T: Serialize>(v: &T) -> Result<Vec<u8>, Error> {
    let mut b = serde_json::to_vec_pretty(v).map_err(|e| Error::Manifest(e.to_string()))?;
    b.push(b'\n');
    Ok(b)
}

/// Every file of the mirror, sorted by path, deterministic.
pub fn export(tree: &Tree) -> Result<Vec<File>, Error> {
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    files.insert("README.txt".into(), README.as_bytes().to_vec());
    let mut dirs = Vec::new();
    for c in &tree.collections {
        let dir = format!(
            "{}/{}",
            c.kind.dir(),
            safe_name(&c.slug, "x").trim_end_matches(".x")
        );
        dirs.push(dir.clone());
        let mut entries = Vec::new();
        let mut used = BTreeSet::new();
        let mut items: Vec<&Item> = c.items.iter().collect();
        items.sort_by(|a, b| a.href.cmp(&b.href));
        for it in items {
            let mut name = safe_name(&it.href, c.kind.ext());
            let mut n = 2;
            while !used.insert(name.clone()) {
                name = format!(
                    "{}-{n}.{}",
                    name.trim_end_matches(&format!(".{}", c.kind.ext())),
                    c.kind.ext()
                );
                n += 1;
            }
            files.insert(format!("{dir}/{name}"), it.raw.clone());
            entries.push(ItemEntry {
                file: name,
                href: it.href.clone(),
                uid: it.uid.clone(),
                etag: etag(&it.raw),
            });
        }
        let m = CollManifest {
            format: FORMAT,
            kind: c.kind,
            slug: c.slug.clone(),
            display_name: c.display_name.clone(),
            owner_scope: c.owner_scope.clone(),
            color: c.color.clone(),
            components: c.components.clone(),
            shared: c.shared,
            sync_seq: c.sync_seq,
            items: entries,
        };
        files.insert(format!("{dir}/manifest.json"), pretty(&m)?);
        let all_name = format!("_all.{}", c.kind.ext());
        files.insert(format!("{dir}/{all_name}"), combined(c));
    }
    let mut brain = Vec::new();
    for (scope, v) in &tree.brain_data {
        let p = format!("brain-data/{}", safe_name(scope, "json"));
        brain.push(p.clone());
        files.insert(p, pretty(v)?);
    }
    let root = RootManifest {
        format: FORMAT,
        generated_at: tree.generated_at.clone(),
        collections: dirs,
        brain_data: brain,
    };
    files.insert("manifest.json".into(), pretty(&root)?);
    Ok(files
        .into_iter()
        .map(|(path, bytes)| File { path, bytes })
        .collect())
}

/// The derived "everything in one file" form. Cards are concatenated as stored; calendar objects are merged into one
/// `VCALENDAR` (time zones once). An object that does not parse is left out of this convenience copy only.
fn combined(c: &Collection) -> Vec<u8> {
    match c.kind {
        CollKind::AddressBook => {
            let mut out = Vec::new();
            for it in &c.items {
                out.extend_from_slice(&it.raw);
                if !it.raw.ends_with(b"\n") {
                    out.extend_from_slice(b"\r\n");
                }
            }
            out
        }
        CollKind::Calendar => {
            use crate::content::{Line, write_line};
            let mut out = String::new();
            write_line(&mut out, &Line::new("BEGIN", "VCALENDAR"));
            write_line(&mut out, &Line::new("VERSION", "2.0"));
            write_line(&mut out, &Line::new("PRODID", "-//ERI//PIM mirror//EN"));
            let esc = |s: &str| {
                s.replace('\\', "\\\\")
                    .replace(';', r"\;")
                    .replace(',', "\\,")
                    .replace('\n', "\\n")
            };
            write_line(&mut out, &Line::new("X-WR-CALNAME", &esc(&c.display_name)));
            if let Some(col) = &c.color {
                write_line(&mut out, &Line::new("X-APPLE-CALENDAR-COLOR", col));
            }
            let mut tz_seen = BTreeSet::new();
            let mut body = String::new();
            for it in &c.items {
                let Ok(cal) = ical::parse(&it.raw) else {
                    continue;
                };
                for ch in &cal.root.children {
                    if ch.name == "VTIMEZONE" {
                        let id = ch
                            .props
                            .iter()
                            .find(|l| l.name == "TZID")
                            .map(|l| l.value.clone())
                            .unwrap_or_default();
                        if !tz_seen.insert(id) {
                            continue;
                        }
                    }
                    let one = ical::Calendar {
                        root: ical::Component {
                            name: "X".into(),
                            props: vec![],
                            children: vec![ch.clone()],
                        },
                    };
                    // the component only: drop the wrapper's BEGIN/END lines
                    let s = one.to_string_canonical();
                    let inner: Vec<&str> = s.split_inclusive("\r\n").collect();
                    body.push_str(&inner[1..inner.len() - 1].concat());
                }
            }
            out.push_str(&body);
            write_line(&mut out, &Line::new("END", "VCALENDAR"));
            out.into_bytes()
        }
    }
}

/// What a rebuild found besides the data it restored. Nothing here is silent.
#[derive(Debug, Default, Clone, PartialEq, Eq)]
pub struct Report {
    pub restored: usize,
    /// listed in the manifest, file missing
    pub missing: Vec<String>,
    /// the file's checksum differs from the manifest (edited by hand, or damaged): skipped unless `accept_edited`
    pub edited: Vec<String>,
    /// the bytes no longer parse: skipped
    pub unparsable: Vec<String>,
    /// a file in a collection folder that the manifest does not list: reported, not imported
    pub orphans: Vec<String>,
}

/// Rebuild the in-memory tree from the files of a mirror (read from disk or a zip). `accept_edited` imports the files
/// whose checksum changed (a person fixed a card by hand); their etag is recomputed from the bytes by the importer.
pub fn rebuild(files: &[File], accept_edited: bool) -> Result<(Tree, Report), Error> {
    let by_path: BTreeMap<&str, &File> = files.iter().map(|f| (f.path.as_str(), f)).collect();
    let root: RootManifest = serde_json::from_slice(
        &by_path
            .get("manifest.json")
            .ok_or_else(|| Error::Manifest("no manifest".into()))?
            .bytes,
    )
    .map_err(|e| Error::Manifest(e.to_string()))?;
    if root.format != FORMAT {
        return Err(Error::Manifest("format".into()));
    }
    let mut rep = Report::default();
    let mut collections = Vec::new();
    for dir in &root.collections {
        let mp = format!("{dir}/manifest.json");
        let m: CollManifest = serde_json::from_slice(
            &by_path
                .get(mp.as_str())
                .ok_or_else(|| Error::Manifest(format!("missing {mp}")))?
                .bytes,
        )
        .map_err(|e| Error::Manifest(e.to_string()))?;
        let mut items = Vec::new();
        let mut listed = BTreeSet::new();
        for e in &m.items {
            let p = format!("{dir}/{}", e.file);
            listed.insert(p.clone());
            let Some(f) = by_path.get(p.as_str()) else {
                rep.missing.push(p);
                continue;
            };
            let parses = match m.kind {
                CollKind::AddressBook => vcard::parse(&f.bytes).is_ok(),
                CollKind::Calendar => ical::parse(&f.bytes)
                    .map(|c| c.index().is_ok())
                    .unwrap_or(false),
            };
            if !parses {
                rep.unparsable.push(p);
                continue;
            }
            if etag(&f.bytes) != e.etag && !accept_edited {
                rep.edited.push(p);
                continue;
            }
            if etag(&f.bytes) != e.etag {
                rep.edited.push(p.clone());
            }
            items.push(Item {
                href: e.href.clone(),
                uid: e.uid.clone(),
                raw: f.bytes.clone(),
            });
            rep.restored += 1;
        }
        let ext = m.kind.ext();
        for f in files
            .iter()
            .filter(|f| f.path.starts_with(&format!("{dir}/")))
        {
            let name = &f.path[dir.len() + 1..];
            if name == "manifest.json"
                || name.starts_with("_all.")
                || !name.ends_with(&format!(".{ext}"))
            {
                continue;
            }
            if !listed.contains(&f.path) {
                rep.orphans.push(f.path.clone());
            }
        }
        collections.push(Collection {
            kind: m.kind,
            slug: m.slug,
            display_name: m.display_name,
            owner_scope: m.owner_scope,
            color: m.color,
            components: m.components,
            shared: m.shared,
            sync_seq: m.sync_seq,
            items,
        });
    }
    let mut brain_data = Vec::new();
    for p in &root.brain_data {
        let f = by_path
            .get(p.as_str())
            .ok_or_else(|| Error::Manifest(format!("missing {p}")))?;
        let v: serde_json::Value =
            serde_json::from_slice(&f.bytes).map_err(|e| Error::Manifest(e.to_string()))?;
        let scope = Path::new(p)
            .file_stem()
            .and_then(|s| s.to_str())
            .unwrap_or("")
            .to_string();
        brain_data.push((scope, v));
    }
    Ok((
        Tree {
            generated_at: root.generated_at,
            collections,
            brain_data,
        },
        rep,
    ))
}

/// Write `files` under `root`: each one to `<name>.tmp-<pid>` then renamed over the target, so a reader never sees half
/// a file; unchanged files are not touched; files under the managed folders that are no longer in the set are removed.
/// Returns the number of files written.
pub fn apply(root: &Path, files: &[File]) -> Result<usize, Error> {
    let io = |e: std::io::Error| Error::Io(e.kind().to_string());
    let want: BTreeSet<&str> = files.iter().map(|f| f.path.as_str()).collect();
    let mut written = 0;
    for f in files {
        if f.path
            .split('/')
            .any(|s| s.is_empty() || s == ".." || s == ".")
        {
            return Err(Error::Io("path".into()));
        }
        let target = root.join(&f.path);
        if std::fs::read(&target)
            .map(|b| b == f.bytes)
            .unwrap_or(false)
        {
            continue;
        }
        if let Some(parent) = target.parent() {
            std::fs::create_dir_all(parent).map_err(io)?;
        }
        let tmp = target.with_extension(format!("tmp-{}", std::process::id()));
        {
            use std::io::Write;
            let mut h = std::fs::File::create(&tmp).map_err(io)?;
            h.write_all(&f.bytes).map_err(io)?;
            h.sync_all().map_err(io)?;
        }
        std::fs::rename(&tmp, &target).map_err(io)?;
        written += 1;
    }
    for managed in ["addressbooks", "calendars", "brain-data"] {
        for p in walk(&root.join(managed)) {
            let rel = p
                .strip_prefix(root)
                .ok()
                .and_then(|r| r.to_str())
                .unwrap_or("")
                .replace('\\', "/");
            if !want.contains(rel.as_str()) {
                std::fs::remove_file(&p).map_err(io)?;
            }
        }
    }
    Ok(written)
}

/// Read a mirror from disk.
pub fn read_dir(root: &Path) -> Result<Vec<File>, Error> {
    let mut out = Vec::new();
    for p in walk(root) {
        let rel = p
            .strip_prefix(root)
            .ok()
            .and_then(|r| r.to_str())
            .unwrap_or("")
            .replace('\\', "/");
        let bytes = std::fs::read(&p).map_err(|e| Error::Io(e.kind().to_string()))?;
        out.push(File { path: rel, bytes });
    }
    out.sort_by(|a, b| a.path.cmp(&b.path));
    Ok(out)
}

fn walk(dir: &Path) -> Vec<PathBuf> {
    let mut out = Vec::new();
    let Ok(rd) = std::fs::read_dir(dir) else {
        return out;
    };
    for e in rd.flatten() {
        let p = e.path();
        match e.file_type() {
            Ok(t) if t.is_dir() => out.extend(walk(&p)),
            Ok(t) if t.is_file() => out.push(p),
            _ => {}
        }
    }
    out
}

/// The whole mirror as one zip (the "full export" of the API and the CLI). Fixed timestamps: the same tree gives the
/// same bytes.
pub fn to_zip(files: &[File]) -> Result<Vec<u8>, Error> {
    use std::io::Write;
    let ze = |e: zip::result::ZipError| Error::Io(e.to_string());
    let mut z = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
    let opts = zip::write::SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Deflated)
        .last_modified_time(zip::DateTime::default());
    for f in files {
        z.start_file(&f.path, opts).map_err(ze)?;
        z.write_all(&f.bytes)
            .map_err(|e| Error::Io(e.kind().to_string()))?;
    }
    Ok(z.finish().map_err(ze)?.into_inner())
}

/// Read a zip made by [`to_zip`] (entries over 64 MiB, or more than 100 000 entries, are refused).
pub fn from_zip(bytes: &[u8]) -> Result<Vec<File>, Error> {
    use std::io::Read;
    let ze = |e: zip::result::ZipError| Error::Io(e.to_string());
    let mut z = zip::ZipArchive::new(std::io::Cursor::new(bytes)).map_err(ze)?;
    if z.len() > 100_000 {
        return Err(Error::TooLarge);
    }
    let mut out = Vec::new();
    for i in 0..z.len() {
        let f = z.by_index(i).map_err(ze)?;
        if f.is_dir() {
            continue;
        }
        let name = f.name().map_err(ze)?.to_string();
        if name.split('/').any(|s| s.is_empty() || s == "..") {
            return Err(Error::Io("path".into()));
        }
        let mut b = Vec::new();
        f.take(64 << 20)
            .read_to_end(&mut b)
            .map_err(|e| Error::Io(e.kind().to_string()))?;
        out.push(File {
            path: name,
            bytes: b,
        });
    }
    Ok(out)
}
