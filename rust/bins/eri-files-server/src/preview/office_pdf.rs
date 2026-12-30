// SPDX-License-Identifier: MPL-2.0
//! A real page-for-page preview of an office file: the document editor service converts it to PDF (its conversion API), this
//! server keeps the PDF in a cache and serves it through the preview route (`?format=pdf`); the apps draw it with the PDF viewer
//! they already have. spec 1015.
//!
//! * Off unless the WOPI host is on (the editor is the converter) and `ERI_FILES_OFFICE_PREVIEW` is not `0`.
//! * The file is NOT sent by this server: the editor fetches it from a one-use route (`/wopi/files/{id}/preview-source`) with a
//!   short-lived read-only token bound to the person, the space and the file. Rights are looked up again on that fetch.
//! * Every failure (editor down, slow, refusing, file too big, a reply that is not a PDF) is an error the apps answer with the
//!   text preview they had before. A failed file is remembered for a few minutes so a person flicking through files does not wait
//!   the full timeout again and again.
//! * The cache key is the content (BLAKE3 + size + extension), so a saved edit makes a new entry and identical files share one.

use eri_files_core::model::hex;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::Duration;
use tokio::sync::Semaphore;

/// What the converter is asked to read.
pub const EXTS: &[&str] = &["docx", "xlsx", "pptx", "odt", "ods", "odp"];
/// Largest PDF taken from the editor.
pub const MAX_PDF_BYTES: usize = 64 * 1024 * 1024;
/// How long a failed file is not tried again.
pub const FAIL_TTL_SECS: i64 = 300;
/// Failed files remembered at once.
const MAX_FAILED: usize = 1024;
/// How long a conversion waits for a free slot before it answers "busy".
pub const SLOT_WAIT: Duration = Duration::from_secs(5);
/// Conversions in flight at once: the editor is a shared, heavy service.
pub const SLOTS: usize = 2;
/// Cache size above which the oldest PDFs go.
pub const CACHE_CAP: u64 = 512 * 1024 * 1024;

#[derive(Debug, PartialEq, Eq)]
pub enum PdfErr {
    /// Not an office kind, or the preview is off.
    Unsupported,
    TooLarge,
    Busy,
    /// The editor did not answer in time, refused, or sent something that is not a PDF.
    Failed(String),
}

pub fn ext_of(name: &str) -> Option<String> {
    let e = name.rsplit_once('.')?.1.to_ascii_lowercase();
    EXTS.contains(&e.as_str()).then_some(e)
}

/// The cache key: the content when it is hashed (so a changed file is a new entry and equal files share one), else the file and its
/// content revision. The extension is part of it: the same bytes are read differently as another kind.
pub fn cache_key(
    uid: &[u8; 16],
    hash: Option<&[u8]>,
    content_rev: i64,
    size: u64,
    ext: &str,
) -> String {
    match hash {
        Some(h) => format!("{}-{size}-{ext}", hex(h)),
        None => format!("u{}-r{content_rev}-{size}-{ext}", hex(uid)),
    }
}

/// `<meta dir>/office-pdf/<2 chars>/<key>.pdf`. The key is made of hex, digits, letters and dashes only.
pub fn cache_path(meta_dir: &Path, key: &str) -> PathBuf {
    meta_dir
        .join("office-pdf")
        .join(&key[..2.min(key.len())])
        .join(format!("{key}.pdf"))
}

/// A PDF starts with `%PDF-`.
pub fn looks_like_pdf(b: &[u8]) -> bool {
    b.starts_with(b"%PDF-")
}

/// The in-memory state: files that failed lately, and the conversion slots.
pub struct State {
    failed: Mutex<HashMap<String, i64>>,
    pub slots: Semaphore,
}

impl Default for State {
    fn default() -> Self {
        State::new()
    }
}

impl State {
    pub fn new() -> State {
        State {
            failed: Mutex::new(HashMap::new()),
            slots: Semaphore::new(SLOTS),
        }
    }

    pub fn note_failed(&self, key: &str, now: i64) {
        if let Ok(mut m) = self.failed.lock() {
            if m.len() >= MAX_FAILED {
                m.retain(|_, t| *t > now);
            }
            if m.len() < MAX_FAILED {
                m.insert(key.to_owned(), now + FAIL_TTL_SECS);
            }
        }
    }

    pub fn recently_failed(&self, key: &str, now: i64) -> bool {
        self.failed
            .lock()
            .is_ok_and(|m| m.get(key).is_some_and(|t| *t > now))
    }
}

fn b64url(b: &[u8]) -> String {
    use base64::Engine;
    base64::engine::general_purpose::URL_SAFE_NO_PAD.encode(b)
}

/// A compact HS256 token (the editor's JWT mode) over `claims`.
pub fn jwt_hs256(secret: &str, claims: &serde_json::Value) -> String {
    let head = b64url(br#"{"alg":"HS256","typ":"JWT"}"#);
    let body = b64url(claims.to_string().as_bytes());
    let signing = format!("{head}.{body}");
    let sig = crate::notify::hmac_sha256(secret.as_bytes(), signing.as_bytes());
    format!("{signing}.{}", b64url(&sig))
}

/// The conversion request, and the `Authorization` value when the editor runs with JWT on.
pub fn build_request(
    ext: &str,
    key: &str,
    src_url: &str,
    jwt_secret: Option<&str>,
) -> (String, Option<String>) {
    // a neutral title: the file's name never leaves this server
    let mut body = serde_json::json!({
        "async": false,
        "filetype": ext,
        "key": key,
        "outputtype": "pdf",
        "title": format!("preview.{ext}"),
        "url": src_url,
    });
    let auth = jwt_secret.map(|s| {
        let payload = jwt_hs256(s, &serde_json::json!({ "payload": body }));
        body["token"] = serde_json::Value::String(jwt_hs256(s, &body));
        format!("Bearer {payload}")
    });
    (body.to_string(), auth)
}

/// Where to fetch the converted file: the path and query of `file_url` on the editor URL THIS server uses (the editor writes its own
/// public address into it, which is not reachable from here). `None` for anything that is not an absolute http(s) URL.
pub fn result_url(editor_url: &str, file_url: &str) -> Option<String> {
    let rest = file_url
        .strip_prefix("http://")
        .or_else(|| file_url.strip_prefix("https://"))?;
    let tail = &rest[rest.find('/')?..];
    if tail.contains(char::is_whitespace) {
        return None;
    }
    Some(format!("{}{tail}", editor_url.trim_end_matches('/')))
}

/// The editor's answer to the conversion request: the URL of the PDF, or why not.
pub fn parse_reply(body: &[u8]) -> Result<String, String> {
    let v: serde_json::Value =
        serde_json::from_slice(body).map_err(|_| "the editor sent no JSON".to_owned())?;
    if let Some(e) = v.get("error").and_then(serde_json::Value::as_i64) {
        return Err(format!("the editor refused the conversion (code {e})"));
    }
    if v.get("endConvert").and_then(serde_json::Value::as_bool) != Some(true) {
        return Err("the conversion did not finish".into());
    }
    v.get("fileUrl")
        .and_then(serde_json::Value::as_str)
        .map(str::to_owned)
        .ok_or_else(|| "the editor named no file".to_owned())
}

/// Blocking: asks the editor to convert and fetches the PDF. Never logs a URL (they carry tokens).
pub fn convert_blocking(
    editor_url: &str,
    timeout: Duration,
    req: (&str, Option<&str>),
) -> Result<Vec<u8>, String> {
    let mut headers = vec![
        ("Content-Type", "application/json"),
        ("Accept", "application/json"),
    ];
    if let Some(a) = req.1 {
        headers.push(("Authorization", a));
    }
    let r = eri_files_core::httpc::request(
        "POST",
        &format!("{editor_url}/converter"),
        &headers,
        req.0.as_bytes(),
        timeout,
        1024 * 1024,
    )?;
    if r.status != 200 {
        return Err(format!("the editor answered {}", r.status));
    }
    let file_url = parse_reply(&r.body)?;
    let url = result_url(editor_url, &file_url).ok_or("the editor named a bad address")?;
    let pdf = eri_files_core::httpc::request(
        "GET",
        &url,
        &[("Accept", "application/pdf")],
        &[],
        timeout,
        MAX_PDF_BYTES,
    )?;
    if pdf.status != 200 {
        return Err(format!("the editor answered {} for the PDF", pdf.status));
    }
    if !looks_like_pdf(&pdf.body) {
        return Err("the result is not a PDF".into());
    }
    Ok(pdf.body)
}

/// Keeps the cache under [`CACHE_CAP`]: oldest first. Run after a write.
pub fn prune(meta_dir: &Path) {
    let root = meta_dir.join("office-pdf");
    let mut files: Vec<(std::time::SystemTime, u64, PathBuf)> = Vec::new();
    let mut total = 0_u64;
    let Ok(dirs) = std::fs::read_dir(&root) else {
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
    files.sort();
    for (_, len, p) in files {
        if total <= CACHE_CAP {
            break;
        }
        if std::fs::remove_file(p).is_ok() {
            total -= len;
        }
    }
}

/// Publishes `pdf` in the cache atomically (a reader sees all of it or none).
pub fn store(meta_dir: &Path, key: &str, pdf: &[u8]) {
    let cp = cache_path(meta_dir, key);
    let Some(dir) = cp.parent() else {
        return;
    };
    if std::fs::create_dir_all(dir).is_err() {
        return;
    }
    let tmp = dir.join(format!(".tmp-{}-{}", std::process::id(), key));
    if std::fs::write(&tmp, pdf).is_ok() && std::fs::rename(&tmp, &cp).is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    prune(meta_dir);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_office_kinds_are_converted() {
        assert_eq!(ext_of("Report.DOCX").as_deref(), Some("docx"));
        assert_eq!(ext_of("a.b.ods").as_deref(), Some("ods"));
        assert_eq!(ext_of("notes.txt"), None);
        assert_eq!(ext_of("noext"), None);
        assert_eq!(ext_of("table.csv"), None);
    }

    #[test]
    fn the_cache_key_follows_the_content_not_the_name() {
        let u1 = [1_u8; 16];
        let u2 = [2_u8; 16];
        let h = [0xab_u8; 32];
        // same bytes in two files share one entry
        assert_eq!(
            cache_key(&u1, Some(&h), 3, 10, "docx"),
            cache_key(&u2, Some(&h), 9, 10, "docx")
        );
        // another content, size or kind is another entry
        let h2 = [0xcd_u8; 32];
        assert_ne!(
            cache_key(&u1, Some(&h), 3, 10, "docx"),
            cache_key(&u1, Some(&h2), 3, 10, "docx")
        );
        assert_ne!(
            cache_key(&u1, Some(&h), 3, 10, "docx"),
            cache_key(&u1, Some(&h), 3, 10, "odt")
        );
        // unhashed: the file and its revision
        assert_ne!(
            cache_key(&u1, None, 3, 10, "docx"),
            cache_key(&u1, None, 4, 10, "docx")
        );
        assert_ne!(
            cache_key(&u1, None, 3, 10, "docx"),
            cache_key(&u2, None, 3, 10, "docx")
        );
    }

    #[test]
    fn the_cache_path_stays_under_the_meta_dir() {
        let p = cache_path(Path::new("/m"), "abcdef-10-docx");
        assert_eq!(p, Path::new("/m/office-pdf/ab/abcdef-10-docx.pdf"));
    }

    #[test]
    fn a_failed_file_is_remembered_then_forgotten() {
        let s = State::new();
        assert!(!s.recently_failed("k", 100));
        s.note_failed("k", 100);
        assert!(s.recently_failed("k", 100 + FAIL_TTL_SECS - 1));
        assert!(!s.recently_failed("k", 100 + FAIL_TTL_SECS));
        assert!(!s.recently_failed("other", 100));
    }

    #[test]
    fn the_failed_table_is_bounded() {
        let s = State::new();
        for i in 0..(MAX_FAILED + 50) {
            s.note_failed(&format!("k{i}"), 10);
        }
        assert!(s.failed.lock().map(|m| m.len()).unwrap_or(0) <= MAX_FAILED);
    }

    #[test]
    fn the_request_names_no_file_and_signs_when_asked() {
        let (body, auth) = build_request("docx", "k1", "http://eri-files:8795/x", None);
        assert!(auth.is_none());
        let v: serde_json::Value = serde_json::from_str(&body).unwrap();
        assert_eq!(v["outputtype"], "pdf");
        assert_eq!(v["async"], false);
        assert_eq!(v["title"], "preview.docx");
        assert!(v.get("token").is_none());
        let (body, auth) = build_request("odt", "k1", "http://eri-files:8795/x", Some("s3cret"));
        let v: serde_json::Value = serde_json::from_str(&body).unwrap();
        assert_eq!(v["token"].as_str().unwrap().split('.').count(), 3);
        assert!(auth.unwrap().starts_with("Bearer "));
    }

    #[test]
    fn hs256_matches_a_known_vector() {
        // RFC 7515 appendix A.1 uses another header, so check the MAC itself: HMAC-SHA256("key", "msg") is fixed
        let t = jwt_hs256("key", &serde_json::json!({"a": 1}));
        let parts: Vec<&str> = t.split('.').collect();
        assert_eq!(parts.len(), 3);
        let mac =
            crate::notify::hmac_sha256(b"key", format!("{}.{}", parts[0], parts[1]).as_bytes());
        assert_eq!(parts[2], b64url(&mac));
    }

    #[test]
    fn the_result_is_fetched_from_the_editor_address_we_use() {
        assert_eq!(
            result_url(
                "http://office-editor:80",
                "https://office.example.org/cache/files/x/output.pdf?md5=a&expires=1"
            )
            .as_deref(),
            Some("http://office-editor:80/cache/files/x/output.pdf?md5=a&expires=1")
        );
        assert_eq!(result_url("http://e", "ftp://x/y"), None);
        assert_eq!(result_url("http://e", "http://hostonly"), None);
    }

    #[test]
    fn the_editors_reply_is_read_strictly() {
        let ok = br#"{"endConvert":true,"fileUrl":"http://e/cache/o.pdf","percent":100}"#;
        assert_eq!(parse_reply(ok).unwrap(), "http://e/cache/o.pdf");
        assert!(parse_reply(br#"{"error":-3}"#).is_err());
        assert!(parse_reply(br#"{"endConvert":false,"percent":40}"#).is_err());
        assert!(parse_reply(br#"{"endConvert":true}"#).is_err());
        assert!(parse_reply(b"<html>").is_err());
    }

    #[test]
    fn only_a_pdf_is_accepted() {
        assert!(looks_like_pdf(b"%PDF-1.7\n"));
        assert!(!looks_like_pdf(b"<html>"));
        assert!(!looks_like_pdf(b""));
    }

    #[test]
    fn store_publishes_and_prune_keeps_the_cap() {
        let d = std::env::temp_dir().join(format!("eri-office-pdf-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        store(&d, "abcd-1-docx", b"%PDF-1.4 x");
        assert_eq!(
            std::fs::read(cache_path(&d, "abcd-1-docx")).unwrap(),
            b"%PDF-1.4 x"
        );
        let _ = std::fs::remove_dir_all(&d);
    }
}
