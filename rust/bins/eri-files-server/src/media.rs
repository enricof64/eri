// SPDX-License-Identifier: MPL-2.0
//! Thumbnails and quick previews (F2).
//!
//! This code decodes files that users uploaded, so everything here is bounded before it is trusted:
//! * the input is capped in bytes and, from the header alone, in pixels (`MAX_PIXELS`), and the decoder
//!   gets an allocation limit (`MAX_ALLOC`; the file bytes are held besides it: peak per decode is about
//!   `MAX_ALLOC` + `MAX_INPUT_BYTES`, times the worker count), so a decompression bomb is refused before it is decoded;
//! * at most `workers` decodes run at once (a semaphore); a request that is dropped while it waits for a
//!   permit never starts; a request that waits too long gets 503;
//! * a decode that is already running cannot be killed (the decoder is synchronous code): cancellation
//!   is checked between its steps, and the size, pixel and concurrency caps are what bound its cost;
//! * the output is always a NEW JPEG made by this server, never the user's bytes, so a hostile image
//!   cannot reach a browser through a preview;
//! * the cache is keyed by the content hash and size (identical files share an entry) and lives in
//!   `<volume>/.eri/thumbs`, outside every tree the scanner, export and verify walk. It is only ever
//!   served through `(space, item)` after the authorization check: there is no route by hash.

use eri_files_core::namesearch::Cancel;
use image::ImageDecoder;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use tokio::sync::Semaphore;

/// Largest file we try to decode.
pub const MAX_INPUT_BYTES: u64 = 40 * 1024 * 1024;
/// Largest picture (width x height) we try to decode: 24 MP is a phone photo (about 72 MB decoded).
pub const MAX_PIXELS: u64 = 50_000_000;
/// Allocation limit of the decoder.
pub const MAX_ALLOC: u64 = 256 * 1024 * 1024;
/// Thumbnail edge sizes the API accepts; the preview uses `PREVIEW_EDGE`.
pub const THUMB_SIZES: [u32; 3] = [128, 256, 512];
pub const PREVIEW_EDGE: u32 = 1600;
/// How long a request waits for a decode permit before it gets 503.
pub const QUEUE_WAIT: std::time::Duration = std::time::Duration::from_secs(8);
/// Largest text preview.
pub const TEXT_PREVIEW_BYTES: usize = 64 * 1024;

#[derive(Debug, PartialEq, Eq)]
pub enum MediaErr {
    /// Not a kind we decode (or the bytes are not that kind).
    Unsupported,
    TooLarge,
    Busy,
    Cancelled,
    Failed(String),
}

pub struct Media {
    sem: Semaphore,
    /// Decodes running now / most at once / started: what the tests assert about the bound.
    pub running: AtomicUsize,
    pub peak: AtomicUsize,
    pub started: AtomicU64,
    /// Pictures whose pixels were actually decoded (a refused header never counts).
    pub decoded: AtomicU64,
    /// Test hook: every decode sleeps this long once it has its permit.
    pub test_delay_ms: AtomicU64,
    cache_cap: u64,
    writes: AtomicU64,
}

impl Media {
    pub fn new(workers: usize, cache_cap: u64) -> Media {
        Media {
            sem: Semaphore::new(workers.max(1)),
            running: AtomicUsize::new(0),
            peak: AtomicUsize::new(0),
            started: AtomicU64::new(0),
            decoded: AtomicU64::new(0),
            test_delay_ms: AtomicU64::new(0),
            cache_cap,
            writes: AtomicU64::new(0),
        }
    }

    /// `<volume meta dir>/thumbs/ab/<hash>-<edge>.jpg`
    pub fn cache_path(meta_dir: &Path, hash: &[u8], edge: u32) -> PathBuf {
        let h = eri_files_core::model::hex(hash);
        meta_dir
            .join("thumbs")
            .join(&h[..2.min(h.len())])
            .join(format!("{h}-{edge}.jpg"))
    }

    /// A JPEG of the image at `src`, at most `edge` pixels on its long side, from the cache or made now.
    /// `hash` is the BLAKE3 of the content: the cache key. Waits for a permit; if the caller is dropped
    /// meanwhile the wait is dropped with it and nothing starts.
    pub async fn jpeg(
        self: &std::sync::Arc<Self>,
        root: PathBuf,
        src: PathBuf,
        meta_dir: PathBuf,
        hash: Option<Vec<u8>>,
        edge: u32,
        cancel: std::sync::Arc<Cancel>,
    ) -> Result<Vec<u8>, MediaErr> {
        // the cache key is the content hash; a file that has none yet (adopted, not hashed) is hashed
        // INSIDE the worker, after the permit, so that hashing is bounded like decoding
        if let Some(h) = &hash {
            let cp = Media::cache_path(&meta_dir, h, edge);
            if let Ok(b) = std::fs::read(&cp) {
                return Ok(b);
            }
        }
        let permit = match tokio::time::timeout(QUEUE_WAIT, self.sem.acquire()).await {
            Ok(Ok(p)) => p,
            _ => return Err(MediaErr::Busy),
        };
        if cancel.is_cancelled() {
            return Err(MediaErr::Cancelled);
        }
        let me = self.clone();
        let r = tokio::task::spawn_blocking(move || {
            // opened once, without following a link: the file that is hashed is the file that is decoded
            let mut f = eri_files_core::fsops::open_under(&root, &src)
                .map_err(|e| MediaErr::Failed(e.to_string()))?;
            let hash = match hash {
                Some(h) => h,
                None => {
                    let md = f.metadata().map_err(|e| MediaErr::Failed(e.to_string()))?;
                    if md.len() > MAX_INPUT_BYTES {
                        return Err(MediaErr::TooLarge);
                    }
                    let h = eri_files_core::store::hash_reader(&mut f)
                        .map_err(|e| MediaErr::Failed(e.to_string()))?
                        .0;
                    std::io::Seek::rewind(&mut f).map_err(|e| MediaErr::Failed(e.to_string()))?;
                    h
                }
            };
            let cp = Media::cache_path(&meta_dir, &hash, edge);
            me.make(f, &cp, edge, &cancel)
        })
        .await
        .map_err(|_| MediaErr::Failed("decoder panicked".into()))?;
        drop(permit);
        r
    }

    /// Runs `work` (synchronous, bounded by its own caps) under the same permits as picture decoding, so that
    /// pictures and documents together never exceed the worker count. A caller that is dropped while it waits
    /// never starts; one that is already running cannot be killed (see the module docs).
    pub async fn run_bounded<T: Send + 'static>(
        self: &std::sync::Arc<Self>,
        cancel: std::sync::Arc<Cancel>,
        work: impl FnOnce() -> Result<T, MediaErr> + Send + 'static,
    ) -> Result<T, MediaErr> {
        let permit = match tokio::time::timeout(QUEUE_WAIT, self.sem.acquire()).await {
            Ok(Ok(p)) => p,
            _ => return Err(MediaErr::Busy),
        };
        if cancel.is_cancelled() {
            return Err(MediaErr::Cancelled);
        }
        let me = self.clone();
        let r = tokio::task::spawn_blocking(move || {
            me.started.fetch_add(1, Ordering::SeqCst);
            let now = me.running.fetch_add(1, Ordering::SeqCst) + 1;
            me.peak.fetch_max(now, Ordering::SeqCst);
            let r = work();
            me.running.fetch_sub(1, Ordering::SeqCst);
            r
        })
        .await
        .map_err(|_| MediaErr::Failed("worker panicked".into()))?;
        drop(permit);
        r
    }

    fn make(
        &self,
        src: std::fs::File,
        cp: &Path,
        edge: u32,
        cancel: &Cancel,
    ) -> Result<Vec<u8>, MediaErr> {
        // somebody may have made it while this request waited
        if let Ok(b) = std::fs::read(cp) {
            return Ok(b);
        }
        self.started.fetch_add(1, Ordering::SeqCst);
        let now = self.running.fetch_add(1, Ordering::SeqCst) + 1;
        self.peak.fetch_max(now, Ordering::SeqCst);
        let out = self.decode_encode(src, edge, cancel);
        self.running.fetch_sub(1, Ordering::SeqCst);
        let bytes = out?;
        if cancel.is_cancelled() {
            return Err(MediaErr::Cancelled);
        }
        // atomic publication: a reader sees the whole file or none
        if let Some(dir) = cp.parent()
            && std::fs::create_dir_all(dir).is_ok()
        {
            let tmp = dir.join(format!(
                ".tmp-{}-{}",
                std::process::id(),
                self.writes.fetch_add(1, Ordering::Relaxed)
            ));
            if std::fs::write(&tmp, &bytes).is_ok() && std::fs::rename(&tmp, cp).is_err() {
                let _ = std::fs::remove_file(&tmp);
            }
            if self.writes.load(Ordering::Relaxed).is_multiple_of(64)
                && let Some(root) = dir.parent()
            {
                prune(root, self.cache_cap);
            }
        }
        Ok(bytes)
    }

    fn decode_encode(
        &self,
        f: std::fs::File,
        edge: u32,
        cancel: &Cancel,
    ) -> Result<Vec<u8>, MediaErr> {
        let ms = self.test_delay_ms.load(Ordering::Relaxed);
        if ms > 0 {
            std::thread::sleep(std::time::Duration::from_millis(ms));
        }
        let md = f.metadata().map_err(|e| MediaErr::Failed(e.to_string()))?;
        if md.len() > MAX_INPUT_BYTES {
            return Err(MediaErr::TooLarge);
        }
        // never read more than the cap, whatever the file grew into
        let mut buf = Vec::with_capacity(usize::try_from(md.len()).unwrap_or(0));
        f.take(MAX_INPUT_BYTES + 1)
            .read_to_end(&mut buf)
            .map_err(|e| MediaErr::Failed(e.to_string()))?;
        if buf.len() as u64 > MAX_INPUT_BYTES {
            return Err(MediaErr::TooLarge);
        }
        let reader = image::ImageReader::new(std::io::Cursor::new(buf))
            .with_guessed_format()
            .map_err(|e| MediaErr::Failed(e.to_string()))?;
        match reader.format() {
            Some(
                image::ImageFormat::Jpeg
                | image::ImageFormat::Png
                | image::ImageFormat::WebP
                | image::ImageFormat::Gif
                | image::ImageFormat::Tiff
                | image::ImageFormat::Bmp,
            ) => {}
            _ => return Err(MediaErr::Unsupported),
        }
        let mut dec = reader.into_decoder().map_err(|_| MediaErr::Unsupported)?;
        let (w, h) = dec.dimensions();
        if u64::from(w) * u64::from(h) > MAX_PIXELS {
            return Err(MediaErr::TooLarge);
        }
        let orientation = dec.orientation().ok();
        let mut limits = image::Limits::default();
        limits.max_alloc = Some(MAX_ALLOC);
        limits.max_image_width = Some(20_000);
        limits.max_image_height = Some(20_000);
        dec.set_limits(limits).map_err(|_| MediaErr::TooLarge)?;
        if cancel.is_cancelled() {
            return Err(MediaErr::Cancelled);
        }
        self.decoded.fetch_add(1, Ordering::SeqCst);
        let img =
            image::DynamicImage::from_decoder(dec).map_err(|e| MediaErr::Failed(e.to_string()))?;
        if cancel.is_cancelled() {
            return Err(MediaErr::Cancelled);
        }
        let mut small = if img.width().max(img.height()) > edge {
            img.thumbnail(edge, edge)
        } else {
            img
        };
        // rotate the SMALL picture: rotating the full-size one would copy it outside the decoder limits
        if let Some(o) = orientation {
            small.apply_orientation(o);
        }
        // JPEG has no alpha: flatten onto white
        let rgba = small.to_rgba8();
        let mut rgb = image::RgbImage::new(rgba.width(), rgba.height());
        for (x, y, p) in rgba.enumerate_pixels() {
            let a = u32::from(p[3]);
            let mix = |c: u8| ((u32::from(c) * a + 255 * (255 - a)) / 255) as u8;
            rgb.put_pixel(x, y, image::Rgb([mix(p[0]), mix(p[1]), mix(p[2])]));
        }
        let mut out = Vec::new();
        image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 80)
            .encode_image(&rgb)
            .map_err(|e| MediaErr::Failed(e.to_string()))?;
        Ok(out)
    }
}

/// Keep the cache under `cap` bytes: oldest files first. Cheap enough to run every few dozen writes.
fn prune(root: &Path, cap: u64) {
    let mut files: Vec<(std::time::SystemTime, u64, PathBuf)> = Vec::new();
    let mut total = 0_u64;
    let Ok(dirs) = std::fs::read_dir(root) else {
        return;
    };
    for d in dirs.flatten() {
        let Ok(rd) = std::fs::read_dir(d.path()) else {
            continue;
        };
        for e in rd.flatten() {
            if let Ok(md) = e.metadata()
                && md.is_file()
            {
                total += md.len();
                files.push((
                    md.modified().unwrap_or(std::time::UNIX_EPOCH),
                    md.len(),
                    e.path(),
                ));
            }
        }
    }
    if total <= cap {
        return;
    }
    files.sort();
    for (_, len, p) in files {
        if total <= cap {
            break;
        }
        if std::fs::remove_file(p).is_ok() {
            total -= len;
        }
    }
}

/// What a quick preview of a file can be, decided from its name (the bytes are checked afterwards).
#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Kind {
    Image,
    Text,
    Markdown,
    /// Rendered by the browser (vendored pdf.js) from the content route: the server decodes no PDF.
    Pdf,
    /// Read-only structured preview of an Office document (`preview::office`).
    Office(crate::preview::office::OfficeKind),
    None,
}

pub fn kind_of(name: &str) -> Kind {
    let ext = name
        .rsplit_once('.')
        .map(|(_, e)| e.to_ascii_lowercase())
        .unwrap_or_default();
    match ext.as_str() {
        "png" | "jpg" | "jpeg" | "webp" | "gif" | "tif" | "tiff" | "bmp" => Kind::Image,
        "md" | "markdown" => Kind::Markdown,
        "pdf" => Kind::Pdf,
        "txt" | "log" | "csv" | "tsv" | "json" | "xml" | "yaml" | "yml" | "toml" | "ini"
        | "conf" | "cfg" | "rs" | "py" | "js" | "ts" | "css" | "html" | "htm" | "sh" | "sql"
        | "ics" | "vcf" | "tex" | "go" | "c" | "h" | "java" | "kt" | "swift" => Kind::Text,
        _ => crate::preview::office::kind_of(name).map_or(Kind::None, Kind::Office),
    }
}

/// The first `TEXT_PREVIEW_BYTES` of a text file, cut on a character boundary. `None`: it is binary
/// (a NUL byte, or not UTF-8 apart from a character cut by the limit). Returns `(text, truncated)`.
pub fn read_text(f: std::fs::File) -> Result<Option<(String, bool)>, std::io::Error> {
    let mut buf = Vec::with_capacity(TEXT_PREVIEW_BYTES + 5);
    f.take(TEXT_PREVIEW_BYTES as u64 + 4)
        .read_to_end(&mut buf)?;
    let truncated = buf.len() > TEXT_PREVIEW_BYTES;
    buf.truncate(TEXT_PREVIEW_BYTES);
    if buf.contains(&0) {
        return Ok(None);
    }
    match std::str::from_utf8(&buf) {
        Ok(s) => Ok(Some((s.to_owned(), truncated))),
        // a multi-byte character cut by the limit: drop the partial tail, nothing else may be invalid
        Err(e) if truncated && e.error_len().is_none() => {
            let ok = &buf[..e.valid_up_to()];
            Ok(Some((String::from_utf8_lossy(ok).into_owned(), true)))
        }
        Err(_) => Ok(None),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn kinds_by_name() {
        assert_eq!(kind_of("A.PNG"), Kind::Image);
        assert_eq!(kind_of("notes.MD"), Kind::Markdown);
        assert_eq!(kind_of("x.pdf"), Kind::Pdf);
        assert_eq!(kind_of("a.TIFF"), Kind::Image);
        assert_eq!(
            kind_of("a.docx"),
            Kind::Office(crate::preview::office::OfficeKind::Docx)
        );
        assert_eq!(kind_of("old.doc"), Kind::None);
        assert_eq!(kind_of("a.html"), Kind::Text);
        assert_eq!(kind_of("archive.zip"), Kind::None);
        assert_eq!(kind_of("noext"), Kind::None);
    }

    #[test]
    fn text_is_cut_on_a_character_boundary_and_binary_is_refused() {
        let d = std::env::temp_dir().join(format!("erif-media-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let p = d.join("t.txt");
        // the limit falls in the middle of a 2-byte character
        let mut s = "a".repeat(TEXT_PREVIEW_BYTES - 1);
        s.push('\u{e9}');
        s.push_str("tail");
        std::fs::write(&p, &s).unwrap();
        let (t, trunc) = read_text(std::fs::File::open(&p).unwrap())
            .unwrap()
            .unwrap();
        assert!(trunc);
        assert_eq!(t.len(), TEXT_PREVIEW_BYTES - 1);
        std::fs::write(&p, b"hello\0world").unwrap();
        assert!(
            read_text(std::fs::File::open(&p).unwrap())
                .unwrap()
                .is_none()
        );
        std::fs::write(&p, [0xff_u8, 0xfe, b'a']).unwrap();
        assert!(
            read_text(std::fs::File::open(&p).unwrap())
                .unwrap()
                .is_none()
        );
        std::fs::write(&p, "short \u{e9}").unwrap();
        assert_eq!(
            read_text(std::fs::File::open(&p).unwrap()).unwrap(),
            Some(("short \u{e9}".to_owned(), false))
        );
        std::fs::remove_dir_all(&d).ok();
    }

    fn write_png(dir: &Path, name: &str, c: u8) -> PathBuf {
        let p = dir.join(name);
        image::RgbImage::from_pixel(64, 64, image::Rgb([c, 1, 1]))
            .save_with_format(&p, image::ImageFormat::Png)
            .unwrap();
        p
    }

    /// Deterministic (no HTTP, no timing guess about a client): with ONE worker busy, queued requests are
    /// aborted; when the worker frees up, none of them decodes.
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn queued_requests_that_are_dropped_never_decode() {
        let d = std::env::temp_dir().join(format!("erif-media-q-{}", std::process::id()));
        std::fs::create_dir_all(&d).unwrap();
        let media = std::sync::Arc::new(Media::new(1, 1 << 30));
        media.test_delay_ms.store(400, Ordering::SeqCst);
        let first = {
            let (m, r, p, d2) = (
                media.clone(),
                d.clone(),
                write_png(&d, "a.png", 10),
                d.join("cache"),
            );
            tokio::spawn(async move {
                m.jpeg(r, p, d2, None, 64, std::sync::Arc::new(Cancel::new()))
                    .await
            })
        };
        // wait (bounded) until the first one really holds the only permit
        for _ in 0..500 {
            if media.running.load(Ordering::SeqCst) == 1 {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        }
        assert_eq!(media.running.load(Ordering::SeqCst), 1);
        let queued: Vec<_> = (0..3)
            .map(|i| {
                let (m, r, p, d2) = (
                    media.clone(),
                    d.clone(),
                    write_png(&d, &format!("q{i}.png"), 100 + i),
                    d.join("cache"),
                );
                tokio::spawn(async move {
                    m.jpeg(r, p, d2, None, 64, std::sync::Arc::new(Cancel::new()))
                        .await
                })
            })
            .collect();
        tokio::time::sleep(std::time::Duration::from_millis(50)).await;
        for q in &queued {
            q.abort(); // the client left: the handler future (and its wait for a permit) is dropped
        }
        assert!(first.await.unwrap().is_ok());
        tokio::time::sleep(std::time::Duration::from_millis(600)).await;
        assert_eq!(
            media.started.load(Ordering::SeqCst),
            1,
            "only the first decoded"
        );
        assert_eq!(media.peak.load(Ordering::SeqCst), 1);
        std::fs::remove_dir_all(&d).ok();
    }
}
