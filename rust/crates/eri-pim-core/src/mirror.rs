// SPDX-License-Identifier: MPL-2.0
//! The plain-file mirror: the whole address book and calendar as ordinary files that open on any phone or computer
//! without ERI, and from which the database can be rebuilt.
//!
//! ```text
//! export/
//!   README.txt                         how to use the files without ERI
//!   manifest.json                      format, generation time, the collections, the brain-data files
//!   addressbooks/<owner>/<slug>/manifest.json  name, owner, shares, sync_seq and the file <-> href <-> uid <-> etag table
//!   addressbooks/<owner>/<slug>/<name>.vcf     ONE card as vCard 4.0 (a rendering of the stored card; a 4.0 card is the stored bytes)
//!   addressbooks/<owner>/<slug>/original/<name>.vcf   the card EXACTLY as the client sent it, only when it is not 4.0
//!   addressbooks/<owner>/<slug>/_all.vcf       every card of the book in one file (4.0): open it to import the lot (never read back)
//!   calendars/<owner>/<slug>/manifest.json     same
//!   calendars/<owner>/<slug>/<name>.ics        ONE object (master + exceptions), exact bytes
//!   calendars/<owner>/<slug>/_all.ics          the whole calendar as one VCALENDAR (never read back)
//!   brain-data/<scope>.json            the Brain's own data about people, per scope (typed: `model::BrainData`)
//! ```
//!
//! [`export`] and [`rebuild`] are pure functions over file lists; [`apply`] is the one function that touches the disk,
//! and writes each file to a temporary name and renames it. `rebuild(export(t)) == t` byte for byte (golden test): the
//! stored bytes come back from `original/` (or from the file itself when it is already 4.0), never from the rendering.
//! If an `original/` file is gone, the 4.0 rendering is used and the report says so (the bytes then differ).

use crate::model::{Acl, BrainData, Source};
use crate::{Error, etag, ical, vcard};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};

pub const FORMAT: u32 = 1;

/// The slug of the derived birthdays-and-special-dates calendar (docs/dev/eri-pim-special-dates.md). It is exported like any
/// other collection, so the plain files hold the `.ics` copy, but `rebuild` never restores it: it is regenerated from the
/// cards and the special dates, which are restored.
pub const DERIVED_CALENDAR_SLUG: &str = "special-dates";

/// The slug of the derived task-deadlines calendar (docs/dev/eri-pim-due-calendar.md): one all-day event per open task that has a
/// due date, read-only, never written back to a task. Exported like any collection, never restored by `rebuild` (the tasks are).
pub const DUE_CALENDAR_SLUG: &str = "due-dates";

/// Is `slug` one of the reserved slugs of the derived calendars? (A person cannot make a collection with it, and `rebuild` does
/// not restore it when its source is `import`.)
pub fn is_derived_slug(slug: &str) -> bool {
    slug == DERIVED_CALENDAR_SLUG || slug == DUE_CALENDAR_SLUG
}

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
    /// the person this card belongs to (`pim.card.person_id`)
    pub person_id: Option<i64>,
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
    /// shares with other ERI users
    pub acl: Vec<Acl>,
    pub source: Source,
    pub sync_seq: u64,
    pub items: Vec<Item>,
}

/// Everything the mirror holds. `generated_at` is injected (RFC 3339), never read from a clock here.
#[derive(Debug, Clone, PartialEq)]
pub struct Tree {
    pub generated_at: String,
    pub collections: Vec<Collection>,
    /// what the Brain keeps about the people of each scope
    pub brain_data: Vec<BrainData>,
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
    brain_data: Vec<BrainEntry>,
}

#[derive(Serialize, Deserialize)]
struct BrainEntry {
    file: String,
    scope: String,
}

#[derive(Serialize, Deserialize)]
struct ItemEntry {
    file: String,
    href: String,
    uid: String,
    /// hash of the stored bytes
    etag: String,
    person_id: Option<i64>,
    /// the original bytes when the card file is a 4.0 rendering of them
    original: Option<String>,
    /// hash of the 4.0 rendering as written (to notice a hand edit)
    rendered_etag: Option<String>,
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
    acl: Vec<Acl>,
    source: Source,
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

/// The text of the card file: the stored bytes when it is a 4.0 card (or does not parse), else the 4.0 rendering.
fn card_file(raw: &[u8]) -> (Vec<u8>, bool) {
    match vcard::parse(raw) {
        Ok(c) if c.version == vcard::Version::V3 => {
            (c.to_v4().to_string_canonical().into_bytes(), true)
        }
        _ => (raw.to_vec(), false),
    }
}

/// Every file of the mirror, sorted by path, deterministic.
pub fn export(tree: &Tree) -> Result<Vec<File>, Error> {
    let mut files: BTreeMap<String, Vec<u8>> = BTreeMap::new();
    files.insert("README.txt".into(), README.as_bytes().to_vec());
    let mut dirs = Vec::new();
    for c in &tree.collections {
        let seg = |t: &str| safe_name(t, "x").trim_end_matches(".x").to_string();
        let dir = format!("{}/{}/{}", c.kind.dir(), seg(&c.owner_scope), seg(&c.slug));
        dirs.push(dir.clone());
        let ext = c.kind.ext();
        let mut entries = Vec::new();
        let mut used = BTreeSet::new();
        let mut rendered_all: Vec<Vec<u8>> = Vec::new();
        let mut items: Vec<&Item> = c.items.iter().collect();
        items.sort_by(|a, b| a.href.cmp(&b.href));
        for it in items {
            let mut name = safe_name(&it.href, ext);
            let mut n = 2;
            while !used.insert(name.clone()) {
                name = format!("{}-{n}.{ext}", name.trim_end_matches(&format!(".{ext}")));
                n += 1;
            }
            let (shown, rendered) = if c.kind == CollKind::AddressBook {
                card_file(&it.raw)
            } else {
                (it.raw.clone(), false)
            };
            files.insert(format!("{dir}/{name}"), shown.clone());
            let original = if rendered {
                files.insert(format!("{dir}/original/{name}"), it.raw.clone());
                Some(format!("original/{name}"))
            } else {
                None
            };
            entries.push(ItemEntry {
                file: name,
                href: it.href.clone(),
                uid: it.uid.clone(),
                etag: etag(&it.raw),
                person_id: it.person_id,
                original,
                rendered_etag: rendered.then(|| etag(&shown)),
            });
            rendered_all.push(shown);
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
            acl: c.acl.clone(),
            source: c.source,
            sync_seq: c.sync_seq,
            items: entries,
        };
        files.insert(format!("{dir}/manifest.json"), pretty(&m)?);
        files.insert(format!("{dir}/_all.{ext}"), combined(c, &rendered_all));
    }
    let mut brain = Vec::new();
    for b in &tree.brain_data {
        let file = format!("brain-data/{}", safe_name(&b.scope, "json"));
        brain.push(BrainEntry {
            file: file.clone(),
            scope: b.scope.clone(),
        });
        files.insert(file, pretty(b)?);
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

/// The derived "everything in one file" form. Cards are concatenated as shown (4.0); calendar objects are merged into
/// one `VCALENDAR` (time zones once). An object that does not parse is left out of this convenience copy only.
fn combined(c: &Collection, shown_cards: &[Vec<u8>]) -> Vec<u8> {
    match c.kind {
        CollKind::AddressBook => {
            let mut out = Vec::new();
            for raw in shown_cards {
                out.extend_from_slice(raw);
                if !raw.ends_with(b"\n") {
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
    /// listed in the manifest, no usable file
    pub missing: Vec<String>,
    /// the stored bytes' checksum differs from the manifest (edited by hand, or damaged): skipped unless `accept_edited`
    pub edited: Vec<String>,
    /// the 4.0 file of a card was edited by hand after it was written: the stored original is used, unless `accept_edited`
    pub edited_rendering: Vec<String>,
    /// the original bytes were unusable and the 4.0 rendering was restored instead (the bytes differ from what the client sent)
    pub from_rendering: Vec<String>,
    /// the bytes no longer parse: skipped
    pub unparsable: Vec<String>,
    /// a file in a collection folder that the manifest does not list: reported, not imported
    pub orphans: Vec<String>,
    /// derived collections found in the files and deliberately not restored (they are generated again from the cards)
    pub derived_skipped: Vec<String>,
}

fn parses(kind: CollKind, bytes: &[u8]) -> bool {
    match kind {
        CollKind::AddressBook => vcard::parse(bytes).is_ok(),
        CollKind::Calendar => ical::parse(bytes)
            .map(|c| c.index().is_ok())
            .unwrap_or(false),
    }
}

/// Rebuild the in-memory tree from the files of a mirror (read from disk or a zip). `accept_edited` imports what a
/// person changed by hand; the importer recomputes the etag from the bytes it gets.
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
            let shown_path = format!("{dir}/{}", e.file);
            listed.insert(shown_path.clone());
            let orig_path = e.original.as_ref().map(|o| format!("{dir}/{o}"));
            if let Some(o) = &orig_path {
                listed.insert(o.clone());
            }
            let shown = by_path.get(shown_path.as_str());
            let orig = orig_path.as_deref().and_then(|p| by_path.get(p));
            // the stored bytes live in `original/` when the card file is a rendering, else in the file itself
            let stored = if orig_path.is_some() { orig } else { shown };
            let shown_edited = match (&e.rendered_etag, shown) {
                (Some(r), Some(f)) => etag(&f.bytes) != *r,
                _ => false,
            };
            let chosen: Option<(Vec<u8>, bool)> = match stored {
                Some(f) if parses(m.kind, &f.bytes) && etag(&f.bytes) == e.etag => {
                    if shown_edited
                        && accept_edited
                        && parses(m.kind, &shown.map(|s| s.bytes.clone()).unwrap_or_default())
                    {
                        rep.edited_rendering.push(shown_path.clone());
                        shown.map(|s| (s.bytes.clone(), false))
                    } else {
                        if shown_edited {
                            rep.edited_rendering.push(shown_path.clone());
                        }
                        Some((f.bytes.clone(), false))
                    }
                }
                Some(f) if parses(m.kind, &f.bytes) => {
                    // checksum differs: a hand edit or damage
                    rep.edited
                        .push(orig_path.clone().unwrap_or_else(|| shown_path.clone()));
                    if accept_edited {
                        Some((f.bytes.clone(), false))
                    } else if let (Some(r), Some(s)) = (&e.rendered_etag, shown) {
                        // fall back on the untouched rendering
                        (etag(&s.bytes) == *r && parses(m.kind, &s.bytes))
                            .then(|| (s.bytes.clone(), true))
                    } else {
                        None
                    }
                }
                Some(_) => {
                    rep.unparsable
                        .push(orig_path.clone().unwrap_or_else(|| shown_path.clone()));
                    match (&e.rendered_etag, shown) {
                        (Some(r), Some(s)) if etag(&s.bytes) == *r && parses(m.kind, &s.bytes) => {
                            Some((s.bytes.clone(), true))
                        }
                        _ => None,
                    }
                }
                None => match (&e.rendered_etag, shown) {
                    (Some(r), Some(s)) if etag(&s.bytes) == *r && parses(m.kind, &s.bytes) => {
                        Some((s.bytes.clone(), true))
                    }
                    _ => {
                        rep.missing
                            .push(orig_path.clone().unwrap_or_else(|| shown_path.clone()));
                        None
                    }
                },
            };
            if let Some((raw, from_rendering)) = chosen {
                if from_rendering {
                    rep.from_rendering.push(shown_path.clone());
                }
                items.push(Item {
                    href: e.href.clone(),
                    uid: e.uid.clone(),
                    person_id: e.person_id,
                    raw,
                });
                rep.restored += 1;
            }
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
        if m.kind == CollKind::Calendar && is_derived_slug(&m.slug) && m.source == Source::Import {
            rep.restored -= items.len();
            rep.derived_skipped.push(dir.clone());
            continue;
        }
        collections.push(Collection {
            kind: m.kind,
            slug: m.slug,
            display_name: m.display_name,
            owner_scope: m.owner_scope,
            color: m.color,
            components: m.components,
            shared: m.shared,
            acl: m.acl,
            source: m.source,
            sync_seq: m.sync_seq,
            items,
        });
    }
    let mut brain_data = Vec::new();
    for b in &root.brain_data {
        let f = by_path
            .get(b.file.as_str())
            .ok_or_else(|| Error::Manifest(format!("missing {}", b.file)))?;
        let d: BrainData = serde_json::from_slice(&f.bytes)
            .map_err(|e| Error::Manifest(format!("{}: {e}", b.file)))?;
        if d.scope != b.scope {
            return Err(Error::Manifest(format!("{}: scope", b.file)));
        }
        brain_data.push(d);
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
        // a scope that was erased leaves its folders behind: they name the scope, so they go too (`remove_dir` refuses a
        // folder that still holds something)
        prune_empty_dirs(&root.join(managed));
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

/// Remove every empty folder below `dir` (never `dir` itself).
fn prune_empty_dirs(dir: &Path) {
    let Ok(rd) = std::fs::read_dir(dir) else {
        return;
    };
    for e in rd.flatten() {
        if e.file_type().is_ok_and(|t| t.is_dir()) {
            prune_empty_dirs(&e.path());
            let _ = std::fs::remove_dir(e.path());
        }
    }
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
