// SPDX-License-Identifier: MPL-2.0
//! Read-only viewers for Office documents (F2b): docx, xlsx, pptx and their OpenDocument cousins.
//!
//! What this is: a small reader that pulls the TEXT, the headings, the tables and the place of the pictures
//! out of the package and hands the browser a JSON description. The browser draws it through its own escaping
//! (`escHtml`); no HTML, no style, no link and no embedded object ever travels from the document to the page.
//!
//! What this is not: a renderer. Fonts, colours, page layout, charts, equations, comments, tracked changes,
//! footnotes, headers and footers, number formats (a date in a sheet shows as its serial number) and every
//! picture are left out, and a macro or an embedded object is never read, let alone run: the parts we open are
//! named in this file (the main document, the shared strings, the sheets, the slides), nothing else.
//!
//! Everything is bounded BEFORE it is trusted (the document is hostile input):
//! * the file is capped in bytes; the zip may have few entries; an entry is read only through `take`, so a
//!   lying header cannot make us inflate more than the per-part and the total caps; an entry whose declared
//!   ratio is absurd, or that is encrypted, is refused;
//! * the XML reader refuses a DOCTYPE outright (so no entity can be defined; the five predefined entities and
//!   numeric references are the only ones expanded) and counts events;
//! * the output is capped (characters, blocks, table rows and columns, sheets, slides) and the parse checks a
//!   wall-clock deadline and the cancel flag every few hundred events. A parse that is already running cannot be
//!   killed from outside (synchronous code): these budgets, the byte caps and the shared worker semaphore are
//!   what bound its cost.

use crate::media::MediaErr;
use eri_files_core::namesearch::Cancel;
use quick_xml::Reader;
use quick_xml::events::Event;
use serde_json::{Value, json};
use std::io::Read;
use std::path::Path;
use std::time::{Duration, Instant};

/// Largest package we open.
pub const MAX_FILE_BYTES: u64 = 25 * 1024 * 1024;
const MAX_ENTRIES: usize = 4000;
/// Most bytes of ONE part we inflate (counted on the bytes really produced, not on the header).
const MAX_PART_BYTES: u64 = 32 * 1024 * 1024;
/// Most bytes inflated for one document, all parts together.
const MAX_TOTAL_BYTES: u64 = 96 * 1024 * 1024;
/// Declared uncompressed size over compressed size: above this the entry is a bomb, not a document.
const MAX_RATIO: u64 = 1000;
const MAX_EVENTS: u64 = 3_000_000;
const MAX_CHARS: usize = 400_000;
const MAX_BLOCKS: usize = 4000;
const MAX_CELL_CHARS: usize = 500;
const MAX_ROWS: usize = 200;
const MAX_COLS: usize = 40;
const MAX_SHEETS: usize = 8;
const MAX_SLIDES: usize = 60;
const MAX_SHARED_STRINGS: usize = 400_000;
const MAX_SHARED_CHARS: usize = 8_000_000;
const WALL: Duration = Duration::from_secs(8);

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum OfficeKind {
    Docx,
    Xlsx,
    Pptx,
    Odt,
    Ods,
    Odp,
}

/// The kind of a document from its name (the package is checked afterwards).
pub fn kind_of(name: &str) -> Option<OfficeKind> {
    let ext = name.rsplit_once('.')?.1.to_ascii_lowercase();
    Some(match ext.as_str() {
        "docx" | "docm" => OfficeKind::Docx,
        "xlsx" | "xlsm" => OfficeKind::Xlsx,
        "pptx" | "pptm" => OfficeKind::Pptx,
        "odt" => OfficeKind::Odt,
        "ods" => OfficeKind::Ods,
        "odp" => OfficeKind::Odp,
        _ => return None,
    })
}

// ---- the package ----------------------------------------------------------------------------------

struct Pkg {
    z: zip::ZipArchive<std::fs::File>,
    total: u64,
}

impl Pkg {
    fn open(path: &Path) -> Result<Pkg, MediaErr> {
        let f = std::fs::File::open(path).map_err(|e| MediaErr::Failed(e.to_string()))?;
        let len = f
            .metadata()
            .map_err(|e| MediaErr::Failed(e.to_string()))?
            .len();
        if len > MAX_FILE_BYTES {
            return Err(MediaErr::TooLarge);
        }
        let z = zip::ZipArchive::new(f).map_err(|_| MediaErr::Unsupported)?;
        if z.len() > MAX_ENTRIES {
            return Err(MediaErr::TooLarge);
        }
        Ok(Pkg { z, total: 0 })
    }

    /// The bytes of the part `name` (exact, case-sensitive), `None` if the package has none.
    fn part(&mut self, name: &str) -> Result<Option<Vec<u8>>, MediaErr> {
        let f = match self.z.by_name(name) {
            Ok(f) => f,
            Err(zip::result::ZipError::FileNotFound) => return Ok(None),
            Err(_) => return Err(MediaErr::Unsupported),
        };
        if f.encrypted() || f.is_dir() {
            return Err(MediaErr::Unsupported);
        }
        let (size, packed) = (f.size(), f.compressed_size());
        if size > MAX_PART_BYTES || size > packed.max(1).saturating_mul(MAX_RATIO) {
            return Err(MediaErr::TooLarge);
        }
        if self.total.saturating_add(size) > MAX_TOTAL_BYTES {
            return Err(MediaErr::TooLarge);
        }
        let mut out = Vec::with_capacity(usize::try_from(size.min(1 << 20)).unwrap_or(0));
        // the header may lie: the cap is on what is really produced
        let n = f
            .take(MAX_PART_BYTES + 1)
            .read_to_end(&mut out)
            .map_err(|_| MediaErr::Failed("zip".into()))?;
        if n as u64 > MAX_PART_BYTES {
            return Err(MediaErr::TooLarge);
        }
        self.total += n as u64;
        if self.total > MAX_TOTAL_BYTES {
            return Err(MediaErr::TooLarge);
        }
        Ok(Some(out))
    }
}

// ---- budgets and the XML walker ---------------------------------------------------------------------

enum Stop {
    /// A cap was reached: what was read so far is shown, marked as cut.
    Trunc,
    Err(MediaErr),
}

impl From<MediaErr> for Stop {
    fn from(e: MediaErr) -> Stop {
        Stop::Err(e)
    }
}

struct Ctx<'a> {
    start: Instant,
    events: u64,
    chars: usize,
    cancel: &'a Cancel,
}

impl Ctx<'_> {
    fn tick(&mut self) -> Result<(), Stop> {
        self.events += 1;
        if self.events > MAX_EVENTS {
            return Err(Stop::Trunc);
        }
        if self.events.is_multiple_of(256) {
            if self.cancel.is_cancelled() {
                return Err(Stop::Err(MediaErr::Cancelled));
            }
            if self.start.elapsed() > WALL {
                return Err(Stop::Trunc);
            }
        }
        Ok(())
    }
    fn add_chars(&mut self, s: &str) -> Result<(), Stop> {
        self.chars += s.chars().count();
        if self.chars > MAX_CHARS {
            return Err(Stop::Trunc);
        }
        Ok(())
    }
}

struct Tag {
    /// Local name (the namespace prefix dropped: `w:p` is `p`).
    name: String,
    attrs: Vec<(String, String)>,
}

impl Tag {
    /// The relationship id (`r:id`, whatever prefix the document gave the namespace).
    fn rid(&self) -> Option<&str> {
        self.attrs
            .iter()
            .find(|(n, _)| n.ends_with(":id"))
            .map(|(_, v)| v.as_str())
    }

    fn get(&self, k: &str) -> Option<&str> {
        self.attrs
            .iter()
            .find(|(n, _)| n == k)
            .map(|(_, v)| v.as_str())
    }
}

enum Ev {
    Start(Tag),
    Empty(Tag),
    End(String),
    Text(String),
    Eof,
}

struct Walk<'a> {
    r: Reader<&'a [u8]>,
}

fn local(q: quick_xml::name::LocalName<'_>) -> String {
    q.as_ref().to_owned()
}

fn tag_of(e: &quick_xml::events::BytesStart<'_>) -> Tag {
    let mut attrs = Vec::new();
    for a in e.attributes().flatten().take(24) {
        let raw = a.value.to_string();
        let v = quick_xml::escape::unescape(&raw).map_or(raw.clone(), |c| c.into_owned());
        // `r:id` and `id` are different attributes: keep the qualified name too (the first match of a name wins)
        let full = a.key.as_ref().to_owned();
        let loc = local(a.key.local_name());
        if full != loc {
            attrs.push((full, v.clone()));
        }
        attrs.push((loc, v));
    }
    Tag {
        name: local(e.local_name()),
        attrs,
    }
}

impl<'a> Walk<'a> {
    fn new(bytes: &'a [u8]) -> Walk<'a> {
        Walk {
            r: Reader::from_reader(bytes),
        }
    }

    fn next(&mut self, cx: &mut Ctx<'_>) -> Result<Ev, Stop> {
        loop {
            cx.tick()?;
            let ev = self
                .r
                .read_event()
                .map_err(|_| Stop::Err(MediaErr::Failed("xml".into())))?;
            return Ok(match ev {
                Event::Start(e) => Ev::Start(tag_of(&e)),
                Event::Empty(e) => Ev::Empty(tag_of(&e)),
                Event::End(e) => Ev::End(local(e.local_name())),
                Event::Text(t) => Ev::Text((*t).to_owned()),
                Event::CData(t) => Ev::Text((*t).to_owned()),
                // no DTD, so no entity can have been defined: nothing here is ever expanded or fetched
                Event::DocType(_) => return Err(Stop::Err(MediaErr::Unsupported)),
                Event::GeneralRef(r) => match &*r {
                    "lt" => Ev::Text("<".into()),
                    "gt" => Ev::Text(">".into()),
                    "amp" => Ev::Text("&".into()),
                    "apos" => Ev::Text("'".into()),
                    "quot" => Ev::Text("\"".into()),
                    _ => match r.resolve_char_ref() {
                        Ok(Some(c)) if !c.is_control() => Ev::Text(c.to_string()),
                        _ => continue,
                    },
                },
                Event::Comment(_) | Event::Decl(_) | Event::PI(_) => continue,
                Event::Eof => Ev::Eof,
            });
        }
    }

    /// After a `Start` whose content is not wanted: skip to its matching end.
    fn skip(&mut self, cx: &mut Ctx<'_>) -> Result<(), Stop> {
        let mut depth = 1_u32;
        while depth > 0 {
            match self.next(cx)? {
                Ev::Start(_) => depth += 1,
                Ev::End(_) => depth -= 1,
                Ev::Eof => break,
                _ => {}
            }
        }
        Ok(())
    }
}

// ---- the output -------------------------------------------------------------------------------------

enum Block {
    Heading(u8, String),
    Para(String),
    Item(String),
    Table {
        name: Option<String>,
        rows: Vec<Vec<String>>,
        more_rows: bool,
        more_cols: bool,
    },
    Image,
    /// A slide boundary (the page writes the label: it is interface text).
    Slide(usize),
}

struct Tbl {
    name: Option<String>,
    rows: Vec<Vec<String>>,
    row: Vec<String>,
    cell: String,
    depth: u32,
    more_rows: bool,
    more_cols: bool,
    /// A sheet: empty trailing cells and rows are not materialised (a spreadsheet may declare a million of them).
    sparse: bool,
    empty_cells: usize,
    empty_rows: usize,
}

#[derive(Default)]
struct Out {
    blocks: Vec<Block>,
    para: String,
    tbl: Option<Tbl>,
    truncated: bool,
}

fn clip(s: &str) -> String {
    let t = s.trim();
    if t.chars().count() > MAX_CELL_CHARS {
        let mut c: String = t.chars().take(MAX_CELL_CHARS).collect();
        c.push('\u{2026}');
        c
    } else {
        t.to_owned()
    }
}

impl Out {
    fn text(&mut self, cx: &mut Ctx<'_>, s: &str) -> Result<(), Stop> {
        cx.add_chars(s)?;
        self.para.push_str(s);
        Ok(())
    }

    fn push(&mut self, b: Block) -> Result<(), Stop> {
        if self.blocks.len() >= MAX_BLOCKS {
            return Err(Stop::Trunc);
        }
        self.blocks.push(b);
        Ok(())
    }

    /// The end of a paragraph: `level` = heading level, `item` = list item. Empty ones vanish.
    fn end_para(&mut self, level: Option<u8>, item: bool) -> Result<(), Stop> {
        let text = clip_para(&std::mem::take(&mut self.para));
        if text.is_empty() {
            return Ok(());
        }
        if let Some(t) = self.tbl.as_mut() {
            if !t.cell.is_empty() {
                t.cell.push(' ');
            }
            t.cell.push_str(&text);
            return Ok(());
        }
        self.push(match (level, item) {
            (Some(l), _) => Block::Heading(l, text),
            (None, true) => Block::Item(text),
            _ => Block::Para(text),
        })
    }

    fn image(&mut self) -> Result<(), Stop> {
        if self.tbl.is_some() {
            return Ok(());
        }
        self.push(Block::Image)
    }

    fn start_table(&mut self, name: Option<String>, sparse: bool) {
        match self.tbl.as_mut() {
            Some(t) => t.depth += 1,
            None => {
                self.tbl = Some(Tbl {
                    name,
                    rows: Vec::new(),
                    row: Vec::new(),
                    cell: String::new(),
                    depth: 1,
                    more_rows: false,
                    more_cols: false,
                    sparse,
                    empty_cells: 0,
                    empty_rows: 0,
                });
            }
        }
    }

    /// The end of a cell, repeated `n` times (ODF repeats identical cells).
    fn end_cell(&mut self, n: usize) {
        let Some(t) = self.tbl.as_mut() else { return };
        if t.depth != 1 {
            return;
        }
        let text = clip(&std::mem::take(&mut t.cell));
        if t.sparse && text.is_empty() {
            t.empty_cells = t.empty_cells.saturating_add(n);
            return;
        }
        let gap = std::mem::take(&mut t.empty_cells);
        let cells = std::iter::repeat_n(String::new(), gap)
            .chain(std::iter::repeat_n(text, n.clamp(1, MAX_COLS)));
        for c in cells {
            if t.row.len() >= MAX_COLS {
                t.more_cols = true;
                break;
            }
            t.row.push(c);
        }
    }

    fn end_row(&mut self, n: usize) {
        let Some(t) = self.tbl.as_mut() else { return };
        if t.depth != 1 {
            return;
        }
        t.empty_cells = 0;
        let row = std::mem::take(&mut t.row);
        if t.sparse && row.is_empty() {
            t.empty_rows = t.empty_rows.saturating_add(n);
            return;
        }
        let gap = std::mem::take(&mut t.empty_rows).min(20);
        let times = n.clamp(1, 50);
        let rows = std::iter::repeat_n(Vec::new(), gap).chain(std::iter::repeat_n(row, times));
        for r in rows {
            if t.rows.len() >= MAX_ROWS {
                t.more_rows = true;
                break;
            }
            t.rows.push(r);
        }
    }

    fn end_table(&mut self) -> Result<(), Stop> {
        let Some(t) = self.tbl.as_mut() else {
            return Ok(());
        };
        t.depth = t.depth.saturating_sub(1);
        if t.depth > 0 {
            return Ok(());
        }
        let Some(t) = self.tbl.take() else {
            return Ok(());
        };
        self.push(Block::Table {
            name: t.name,
            rows: t.rows,
            more_rows: t.more_rows,
            more_cols: t.more_cols,
        })
    }
}

/// A paragraph: whitespace runs collapsed to one space, except that a tab stays a tab.
fn clip_para(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut last_space = true;
    for c in s.chars() {
        if c == '\t' {
            out.push('\t');
            last_space = true;
        } else if c.is_whitespace() {
            if !last_space {
                out.push(' ');
                last_space = true;
            }
        } else {
            out.push(c);
            last_space = false;
        }
    }
    out.trim().to_owned()
}

fn heading_level(style: &str) -> Option<u8> {
    let s = style.to_ascii_lowercase();
    if s == "title" || s == "titolo" || s == "titre" {
        return Some(1);
    }
    if s == "subtitle" || s == "sottotitolo" || s == "sous-titre" {
        return Some(2);
    }
    for p in ["heading", "titolo", "titre", "berschrift", "encabezado"] {
        if let Some(rest) = s.strip_prefix(p) {
            let d: String = rest
                .trim()
                .chars()
                .take_while(char::is_ascii_digit)
                .collect();
            return d.parse::<u8>().ok().filter(|l| (1..=6).contains(l));
        }
    }
    None
}

// ---- docx -------------------------------------------------------------------------------------------

fn docx(pkg: &mut Pkg, cx: &mut Ctx<'_>, out: &mut Out) -> Result<(), Stop> {
    let xml = pkg
        .part("word/document.xml")?
        .ok_or(Stop::Err(MediaErr::Unsupported))?;
    let mut w = Walk::new(&xml);
    let (mut in_t, mut style, mut item, mut img) = (false, None::<String>, false, false);
    // a text box holds paragraphs inside a paragraph: only the outermost one starts a fresh text
    let mut depth = 0_u32;
    loop {
        match w.next(cx)? {
            Ev::Eof => break,
            Ev::Start(t) | Ev::Empty(t) if matches!(t.name.as_str(), "pStyle") => {
                style = t.get("val").map(str::to_owned);
            }
            Ev::Start(t) | Ev::Empty(t) if t.name == "numId" => {
                item = t.get("val").is_some_and(|v| v != "0");
            }
            Ev::Start(t) | Ev::Empty(t) if t.name == "tab" => out.text(cx, "\t")?,
            Ev::Start(t) | Ev::Empty(t) if matches!(t.name.as_str(), "br" | "cr") => {
                out.text(cx, " ")?;
            }
            Ev::Start(t) => match t.name.as_str() {
                // the text of an alternate (a fallback copy of a text box): shown once, from the choice
                "Fallback" => w.skip(cx)?,
                "p" => {
                    if depth == 0 {
                        out.para.clear();
                        style = None;
                        item = false;
                        img = false;
                    }
                    depth += 1;
                }
                "t" => in_t = true,
                "drawing" | "pict" => img = true,
                "tbl" => out.start_table(None, false),
                _ => {}
            },
            Ev::Empty(t) if matches!(t.name.as_str(), "drawing" | "pict") => img = true,
            Ev::End(n) => match n.as_str() {
                "t" => in_t = false,
                "p" => {
                    depth = depth.saturating_sub(1);
                    if depth > 0 {
                        // end of a paragraph inside a text box: its text joins the outer paragraph
                        out.text(cx, " ")?;
                        continue;
                    }
                    out.end_para(style.as_deref().and_then(heading_level), item)?;
                    if img {
                        out.image()?;
                        img = false;
                    }
                }
                "tc" => out.end_cell(1),
                "tr" => out.end_row(1),
                "tbl" => out.end_table()?,
                _ => {}
            },
            Ev::Text(s) if in_t => out.text(cx, &s)?,
            _ => {}
        }
    }
    Ok(())
}

// ---- OpenDocument (odt, odp; ods goes through `sheets_odf`) --------------------------------------------

fn odf(pkg: &mut Pkg, cx: &mut Ctx<'_>, out: &mut Out, kind: OfficeKind) -> Result<(), Stop> {
    let xml = pkg
        .part("content.xml")?
        .ok_or(Stop::Err(MediaErr::Unsupported))?;
    let mut w = Walk::new(&xml);
    let sheets = kind == OfficeKind::Ods;
    let (mut in_p, mut lists, mut slide, mut tables) = (0_u32, 0_u32, 0_usize, 0_usize);
    let mut level = None::<u8>;
    let mut rep_cell = 1_usize;
    let mut rep_row = 1_usize;
    loop {
        match w.next(cx)? {
            Ev::Eof => break,
            Ev::Start(t) => match t.name.as_str() {
                // comments and speaker notes are not part of the page
                "annotation" | "notes" | "note" => w.skip(cx)?,
                "h" | "p" => {
                    if in_p == 0 {
                        level = (t.name == "h").then(|| {
                            t.get("outline-level")
                                .and_then(|l| l.parse::<u8>().ok())
                                .map_or(1, |l| l.clamp(1, 6))
                        });
                    }
                    in_p += 1;
                }
                "list" => lists += 1,
                "page" if kind == OfficeKind::Odp => {
                    slide += 1;
                    if slide > MAX_SLIDES {
                        return Err(Stop::Trunc);
                    }
                    out.push(Block::Slide(slide))?;
                }
                "table" => {
                    tables += 1;
                    if sheets && tables > MAX_SHEETS {
                        return Err(Stop::Trunc);
                    }
                    out.start_table(t.get("name").map(clip), sheets);
                }
                "table-row" => {
                    rep_row = t
                        .get("number-rows-repeated")
                        .and_then(|n| n.parse().ok())
                        .unwrap_or(1);
                }
                "table-cell" | "covered-table-cell" => {
                    rep_cell = t
                        .get("number-columns-repeated")
                        .and_then(|n| n.parse().ok())
                        .unwrap_or(1);
                }
                "image" => out.image()?,
                "s" => out.text(cx, " ")?,
                "tab" => out.text(cx, "\t")?,
                "line-break" => out.text(cx, " ")?,
                _ => {}
            },
            Ev::Empty(t) => match t.name.as_str() {
                "s" => {
                    let n = t
                        .get("c")
                        .and_then(|c| c.parse::<usize>().ok())
                        .unwrap_or(1)
                        .min(8);
                    out.text(cx, &" ".repeat(n))?;
                }
                "tab" => out.text(cx, "\t")?,
                "line-break" => out.text(cx, " ")?,
                "image" => out.image()?,
                "table-cell" | "covered-table-cell" => {
                    let n = t
                        .get("number-columns-repeated")
                        .and_then(|n| n.parse().ok())
                        .unwrap_or(1);
                    out.end_cell(n);
                }
                "table-row" => {
                    let n = t
                        .get("number-rows-repeated")
                        .and_then(|n| n.parse().ok())
                        .unwrap_or(1);
                    out.end_row(n);
                }
                _ => {}
            },
            Ev::End(n) => match n.as_str() {
                "h" | "p" => {
                    in_p = in_p.saturating_sub(1);
                    if in_p == 0 {
                        out.end_para(level, lists > 0)?;
                    }
                }
                "list" => lists = lists.saturating_sub(1),
                "table-cell" | "covered-table-cell" => {
                    out.end_cell(rep_cell);
                    rep_cell = 1;
                }
                "table-row" => {
                    out.end_row(rep_row);
                    rep_row = 1;
                }
                "table" => out.end_table()?,
                _ => {}
            },
            Ev::Text(s) if in_p > 0 => out.text(cx, &s)?,
            _ => {}
        }
    }
    Ok(())
}

// ---- pptx -------------------------------------------------------------------------------------------

fn rels(
    pkg: &mut Pkg,
    name: &str,
    base: &str,
    cx: &mut Ctx<'_>,
) -> Result<Vec<(String, String)>, Stop> {
    let Some(xml) = pkg.part(name)? else {
        return Ok(Vec::new());
    };
    let mut w = Walk::new(&xml);
    let mut v = Vec::new();
    loop {
        match w.next(cx)? {
            Ev::Eof => break,
            Ev::Start(t) | Ev::Empty(t) if t.name == "Relationship" => {
                if let (Some(id), Some(target)) = (t.get("Id"), t.get("Target"))
                    && t.get("TargetMode") != Some("External")
                {
                    v.push((id.to_owned(), resolve(base, target)));
                }
            }
            _ => {}
        }
        if v.len() > 5000 {
            return Err(Stop::Trunc);
        }
    }
    Ok(v)
}

/// A relationship target as a package path: `/xl/a.xml` is absolute, otherwise relative to `base`.
fn resolve(base: &str, target: &str) -> String {
    let mut parts: Vec<&str> = if target.starts_with('/') {
        Vec::new()
    } else {
        base.split('/').filter(|s| !s.is_empty()).collect()
    };
    for seg in target.split('/') {
        match seg {
            "" | "." => {}
            ".." => {
                parts.pop();
            }
            s => parts.push(s),
        }
    }
    parts.join("/")
}

fn pptx(pkg: &mut Pkg, cx: &mut Ctx<'_>, out: &mut Out) -> Result<(), Stop> {
    let pres = pkg
        .part("ppt/presentation.xml")?
        .ok_or(Stop::Err(MediaErr::Unsupported))?;
    let rel = rels(pkg, "ppt/_rels/presentation.xml.rels", "ppt", cx)?;
    let mut w = Walk::new(&pres);
    let mut order = Vec::new();
    loop {
        match w.next(cx)? {
            Ev::Eof => break,
            Ev::Start(t) | Ev::Empty(t) if t.name == "sldId" => {
                if let Some(id) = t.rid()
                    && let Some((_, p)) = rel.iter().find(|(i, _)| i == id)
                {
                    order.push(p.clone());
                }
            }
            _ => {}
        }
        if order.len() > MAX_SLIDES {
            out.truncated = true;
            break;
        }
    }
    for (n, path) in order.iter().take(MAX_SLIDES).enumerate() {
        out.push(Block::Slide(n + 1))?;
        let Some(xml) = pkg.part(path)? else { continue };
        let mut w = Walk::new(&xml);
        let (mut in_t, mut title) = (false, false);
        loop {
            match w.next(cx)? {
                Ev::Eof => break,
                Ev::Start(t) | Ev::Empty(t) if t.name == "ph" => {
                    title = matches!(t.get("type"), Some("title" | "ctrTitle"));
                }
                Ev::Start(t) => match t.name.as_str() {
                    "sp" => title = false,
                    "p" if !out.para.is_empty() => out.para.clear(),
                    "t" => in_t = true,
                    "pic" => out.image()?,
                    "tbl" => out.start_table(None, false),
                    _ => {}
                },
                Ev::Empty(t) if t.name == "br" => out.text(cx, " ")?,
                Ev::Empty(t) if t.name == "pic" => out.image()?,
                Ev::End(e) => match e.as_str() {
                    "t" => in_t = false,
                    "p" => out.end_para(title.then_some(3), false)?,
                    "tc" => out.end_cell(1),
                    "tr" => out.end_row(1),
                    "tbl" => out.end_table()?,
                    _ => {}
                },
                Ev::Text(s) if in_t => out.text(cx, &s)?,
                _ => {}
            }
        }
    }
    Ok(())
}

// ---- xlsx -------------------------------------------------------------------------------------------

/// `B7` -> column index 1 (0-based).
fn col_of(r: &str) -> Option<usize> {
    let letters: String = r.chars().take_while(char::is_ascii_alphabetic).collect();
    if letters.is_empty() || letters.len() > 4 {
        return None;
    }
    let mut n = 0_usize;
    for c in letters.bytes() {
        n = n * 26 + usize::from(c.to_ascii_uppercase() - b'A' + 1);
    }
    Some(n - 1)
}

fn shared_strings(pkg: &mut Pkg, cx: &mut Ctx<'_>) -> Result<Vec<String>, Stop> {
    let Some(xml) = pkg.part("xl/sharedStrings.xml")? else {
        return Ok(Vec::new());
    };
    let mut w = Walk::new(&xml);
    let mut v = Vec::new();
    let (mut cur, mut in_t, mut phonetic, mut chars) = (String::new(), false, 0_u32, 0_usize);
    loop {
        match w.next(cx) {
            Ok(Ev::Eof) => break,
            Ok(Ev::Start(t)) => match t.name.as_str() {
                "si" => cur.clear(),
                "rPh" => phonetic += 1,
                "t" if phonetic == 0 => in_t = true,
                _ => {}
            },
            Ok(Ev::End(n)) => match n.as_str() {
                "t" => in_t = false,
                "rPh" => phonetic = phonetic.saturating_sub(1),
                "si" => {
                    let s = clip(&cur);
                    chars += s.len();
                    v.push(s);
                    if v.len() >= MAX_SHARED_STRINGS || chars > MAX_SHARED_CHARS {
                        break;
                    }
                }
                _ => {}
            },
            Ok(Ev::Text(s)) if in_t && cur.len() < 4 * MAX_CELL_CHARS => cur.push_str(&s),
            Ok(_) => {}
            Err(e) => return Err(e),
        }
    }
    Ok(v)
}

fn xlsx(pkg: &mut Pkg, cx: &mut Ctx<'_>, out: &mut Out) -> Result<(), Stop> {
    let wb = pkg
        .part("xl/workbook.xml")?
        .ok_or(Stop::Err(MediaErr::Unsupported))?;
    let rel = rels(pkg, "xl/_rels/workbook.xml.rels", "xl", cx)?;
    let mut w = Walk::new(&wb);
    let mut sheets: Vec<(String, String)> = Vec::new();
    loop {
        match w.next(cx)? {
            Ev::Eof => break,
            Ev::Start(t) | Ev::Empty(t) if t.name == "sheet" => {
                let hidden = matches!(t.get("state"), Some("hidden" | "veryHidden"));
                if !hidden
                    && let Some(id) = t.rid()
                    && let Some((_, p)) = rel.iter().find(|(i, _)| i == id)
                {
                    sheets.push((clip(t.get("name").unwrap_or("")), p.clone()));
                }
            }
            _ => {}
        }
        if sheets.len() > MAX_SHEETS {
            out.truncated = true;
            break;
        }
    }
    let strings = shared_strings(pkg, cx)?;
    for (name, path) in sheets.into_iter().take(MAX_SHEETS) {
        let Some(xml) = pkg.part(&path)? else {
            continue;
        };
        let mut w = Walk::new(&xml);
        let mut rows: Vec<Vec<String>> = Vec::new();
        let (mut more_rows, mut more_cols) = (false, false);
        let mut row: Vec<String> = Vec::new();
        let mut row_no = 0_usize;
        let (mut col, mut next_col) = (0_usize, 0_usize);
        let (mut ty, mut val, mut in_v, mut in_t, mut inline) =
            (String::new(), String::new(), false, false, false);
        'sheet: loop {
            match w.next(cx)? {
                Ev::Eof => break,
                Ev::Start(t) => match t.name.as_str() {
                    "row" => {
                        row.clear();
                        row_no = t
                            .get("r")
                            .and_then(|r| r.parse().ok())
                            .unwrap_or(row_no + 1);
                        next_col = 0;
                    }
                    "c" => {
                        col = t.get("r").and_then(col_of).unwrap_or(next_col);
                        next_col = col + 1;
                        ty = t.get("t").unwrap_or("").to_owned();
                        val.clear();
                        inline = false;
                    }
                    "v" => in_v = true,
                    "is" => inline = true,
                    "t" if inline => in_t = true,
                    _ => {}
                },
                Ev::Empty(t) if t.name == "c" => {
                    next_col = t.get("r").and_then(col_of).unwrap_or(next_col) + 1;
                }
                Ev::End(n) => match n.as_str() {
                    "v" => in_v = false,
                    "t" => in_t = false,
                    "is" => inline = false,
                    "c" => {
                        let text = match ty.as_str() {
                            "s" => val
                                .trim()
                                .parse::<usize>()
                                .ok()
                                .and_then(|i| strings.get(i))
                                .cloned()
                                .unwrap_or_default(),
                            "b" => (if val.trim() == "1" { "TRUE" } else { "FALSE" }).to_owned(),
                            _ => clip(&val),
                        };
                        if !text.is_empty() {
                            cx.add_chars(&text)?;
                            if col >= MAX_COLS {
                                more_cols = true;
                            } else {
                                if row.len() <= col {
                                    row.resize(col + 1, String::new());
                                }
                                row[col] = text;
                            }
                        }
                    }
                    "row" => {
                        // empty rows between two rows with content keep their place, up to a few
                        let want = row_no.saturating_sub(1).min(rows.len() + 20).min(MAX_ROWS);
                        while rows.len() < want {
                            rows.push(Vec::new());
                        }
                        if rows.len() >= MAX_ROWS {
                            more_rows = true;
                            break 'sheet;
                        }
                        if !row.is_empty() {
                            rows.push(std::mem::take(&mut row));
                        }
                    }
                    _ => {}
                },
                Ev::Text(s) if in_v && val.len() < 4 * MAX_CELL_CHARS => val.push_str(&s),
                Ev::Text(s) if in_t && val.len() < 4 * MAX_CELL_CHARS => val.push_str(&s),
                _ => {}
            }
        }
        out.push(Block::Table {
            name: Some(name),
            rows,
            more_rows,
            more_cols,
        })?;
    }
    Ok(())
}

// ---- the entry point --------------------------------------------------------------------------------

/// The document at `path` as JSON: `{format, truncated, blocks: [...]}`. Blocks are `heading` (`level`, `text`),
/// `para`, `item`, `table` (`name`, `rows`, `more_rows`, `more_cols`) and `image` (a placeholder: the picture is
/// never sent). A sheet is a `table` block with a `name`.
pub fn render(path: &Path, kind: OfficeKind, cancel: &Cancel) -> Result<Value, MediaErr> {
    let mut pkg = Pkg::open(path)?;
    let mut cx = Ctx {
        start: Instant::now(),
        events: 0,
        chars: 0,
        cancel,
    };
    let mut out = Out::default();
    let r = match kind {
        OfficeKind::Docx => docx(&mut pkg, &mut cx, &mut out),
        OfficeKind::Xlsx => xlsx(&mut pkg, &mut cx, &mut out),
        OfficeKind::Pptx => pptx(&mut pkg, &mut cx, &mut out),
        OfficeKind::Odt | OfficeKind::Ods | OfficeKind::Odp => {
            odf(&mut pkg, &mut cx, &mut out, kind)
        }
    };
    match r {
        Ok(()) => {}
        Err(Stop::Trunc) => out.truncated = true,
        Err(Stop::Err(e)) => return Err(e),
    }
    // what was being built when a cap hit is still shown
    if let Some(t) = out.tbl.as_mut() {
        t.depth = 1;
        out.end_row(1);
        let _ = out.end_table();
    } else if !out.para.is_empty() {
        let _ = out.end_para(None, false);
    }
    let blocks: Vec<Value> = out
        .blocks
        .into_iter()
        .map(|b| match b {
            Block::Heading(l, t) => json!({"t": "heading", "level": l, "text": t}),
            Block::Para(t) => json!({"t": "para", "text": t}),
            Block::Item(t) => json!({"t": "item", "text": t}),
            Block::Image => json!({"t": "image"}),
            Block::Slide(n) => json!({"t": "slide", "n": n}),
            Block::Table {
                name,
                rows,
                more_rows,
                more_cols,
            } => json!({"t": "table", "name": name, "rows": rows, "more_rows": more_rows, "more_cols": more_cols}),
        })
        .collect();
    Ok(json!({
        "format": match kind {
            OfficeKind::Docx => "docx", OfficeKind::Xlsx => "xlsx", OfficeKind::Pptx => "pptx",
            OfficeKind::Odt => "odt", OfficeKind::Ods => "ods", OfficeKind::Odp => "odp",
        },
        "truncated": out.truncated,
        "blocks": blocks,
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn headings_columns_paths_and_spacing() {
        assert_eq!(heading_level("Heading2"), Some(2));
        assert_eq!(heading_level("heading 3"), Some(3));
        assert_eq!(heading_level("Titolo1"), Some(1));
        assert_eq!(heading_level("Title"), Some(1));
        assert_eq!(heading_level("Heading9"), None);
        assert_eq!(heading_level("Normal"), None);
        assert_eq!(col_of("A1"), Some(0));
        assert_eq!(col_of("AA10"), Some(26));
        assert_eq!(col_of("12"), None);
        assert_eq!(col_of("ABCDEFG1"), None);
        assert_eq!(
            resolve("xl", "worksheets/sheet1.xml"),
            "xl/worksheets/sheet1.xml"
        );
        assert_eq!(resolve("xl", "/xl/worksheets/s.xml"), "xl/worksheets/s.xml");
        assert_eq!(resolve("ppt", "../media/x.xml"), "media/x.xml");
        assert_eq!(clip_para("  a \n b\t c  "), "a b\tc");
        assert_eq!(kind_of("A.XLSM"), Some(OfficeKind::Xlsx));
        assert_eq!(kind_of("a.doc"), None);
    }
}
