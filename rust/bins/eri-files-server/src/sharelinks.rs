// SPDX-License-Identifier: MPL-2.0
//! Public links, producer side (docs/dev/eri-files-share-links.md): the owner's routes, the snapshot, the expiry sweep and the
//! report. The PUBLIC gateway (`eri-share`) only reads what this module writes under `<volume>/.eri/shares`.
//!
//! * Off unless `ERI_FILES_PUBLIC_LINKS=1`: every route answers 404.
//! * Creating needs `manage` on the space (its owner): an external link is a bigger leak than an internal re-share, so neither an
//!   editor nor a reader can, and a person who holds one folder never learns the route exists. The effective role on the items
//!   (the maximum over the space and every folder grant above them) still applies: the owner reads everything.
//! * A share is a COPY (reflink, or a full copy where the filesystem cannot): never a hard link, so an in-place edit of the
//!   original cannot change what the recipient downloads.
//! * Nothing here talks to the gateway. The gateway's events are read from a directory mounted read-only, as hostile input.

use crate::App;
use crate::api::{ApiErr, err, from_core, uid_of};
use crate::auth::Principal;
use crate::config::OverLimit;
use crate::scope::scope_for;
use axum::Json;
use axum::extract::{Path, Query, State};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use eri_files_core::fsops;
use eri_files_core::sharelink::ShareRow;
use eri_files_core::time::now_secs;
use eri_files_core::{Meta, SpaceInfo, Store};
use eri_share_core::event::{self, Event};
use eri_share_core::manifest::{self, Entry, Manifest};
use eri_share_core::{ids, names, pass};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::io::{Read, Seek, SeekFrom, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path as FsPath, PathBuf};
use std::sync::Arc;
use std::time::Duration;

type A = State<Arc<App>>;
type Pr = axum::Extension<Arc<Principal>>;
type R = Result<Response, ApiErr>;

const PRODUCER: &str = "files";

/// One writer at a time for everything that changes a share (create with its quota check, change, revoke, sweep): a password change
/// cannot be undone by a concurrent note update, and two creations cannot both pass the same quota. Creation is rare and a copy is
/// quick on a copy-on-write filesystem; one Files server owns the index, so a process lock is the right size.
static WRITER: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn writer() -> std::sync::MutexGuard<'static, ()> {
    WRITER
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}
const REPORT_TAIL: u64 = 1024 * 1024;

pub fn routes() -> axum::Router<Arc<App>> {
    axum::Router::new()
        .route("/v1/share-links", get(list).post(create))
        .route("/v1/share-links/config", get(settings))
        .route(
            "/v1/share-links/settings",
            get(admin_get).patch(admin_patch).delete(admin_reset),
        )
        .route(
            "/v1/share-links/{id}",
            get(one).patch(update).delete(revoke),
        )
        .route("/v1/share-links/{id}/report", get(report))
        .route("/v1/share-links/{id}/release", post(release))
}

fn not_found() -> ApiErr {
    err(StatusCode::NOT_FOUND, "not_found", "no such share")
}

/// With the feature off the routes do not exist.
fn on(app: &App) -> Result<(), ApiErr> {
    if app.cfg.public_links {
        Ok(())
    } else {
        Err(err(StatusCode::NOT_FOUND, "not_found", "not found"))
    }
}

async fn blk<T: Send + 'static>(
    f: impl FnOnce() -> Result<T, ApiErr> + Send + 'static,
) -> Result<T, ApiErr> {
    tokio::task::spawn_blocking(f).await.map_err(|_| {
        err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal",
            "internal error",
        )
    })?
}

/// `(published, work)`: the gateway mounts ONLY the first. Staging and retirement live in the second, on the same filesystem, so
/// a rename moves a bundle in and out of the gateway's view and unpublished data is never inside it.
fn dirs(app: &App) -> Result<(PathBuf, PathBuf), ApiErr> {
    app.store
        .meta_dir(&app.cfg.share_volume)
        .map(|d| (d.join("shares"), d.join("shares-work")))
        .ok_or_else(|| {
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "internal",
                "no share volume",
            )
        })
}

fn io_err(_: std::io::Error) -> ApiErr {
    err(
        StatusCode::INTERNAL_SERVER_ERROR,
        "internal",
        "the snapshot could not be written",
    )
}

fn mk_dir(p: &FsPath) -> std::io::Result<()> {
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o750)
        .create(p)
}

/// Only the owner of the space creates external links (decision of the owner of the installation).
pub fn create_allowed(manage: bool) -> bool {
    manage
}

// ---- create -----------------------------------------------------------------------------------------------------------

struct Req {
    space: String,
    items: Vec<[u8; 16]>,
    days: i64,
    password: Option<String>,
    max_downloads: Option<u32>,
    note: String,
    mode: String,
    title: Option<String>,
    /// `show_name: false` keeps the sharer's name off the public page for this link.
    show_name: bool,
}

fn bad(m: &str) -> ApiErr {
    err(StatusCode::BAD_REQUEST, "bad_request", m)
}

/// The longest life a link can ask for, in whole days (`ERI_FILES_SHARE_MAX_LIFE_DAYS`, at most 90).
fn max_days(cfg: &crate::config::Config) -> i64 {
    (cfg.share_max_life_secs / 86_400).clamp(1, crate::config::MAX_LIFE_DAYS)
}

fn parse_req(b: &Value, default_days: i64, max_days: i64) -> Result<Req, ApiErr> {
    let space = b["space"]
        .as_str()
        .ok_or_else(|| bad("space is required"))?
        .to_owned();
    let arr = b["items"]
        .as_array()
        .ok_or_else(|| bad("items is required"))?;
    if arr.is_empty() || arr.len() > 50 {
        return Err(bad("items must have between 1 and 50 entries"));
    }
    let items = arr
        .iter()
        .map(|v| {
            v.as_str()
                .and_then(uid_of)
                .ok_or_else(|| bad("bad item id"))
        })
        .collect::<Result<Vec<_>, _>>()?;
    let days = match b.get("days") {
        None | Some(Value::Null) => default_days.min(max_days),
        Some(v) => v
            .as_i64()
            .filter(|d| (1..=max_days).contains(d))
            .ok_or_else(|| bad(&format!("days must be 1 to {max_days}")))?,
    };
    let password = match b.get("password") {
        None | Some(Value::Null) => None,
        Some(v) => Some(v.as_str().ok_or_else(|| bad("bad password"))?.to_owned()),
    };
    if let Some(p) = &password {
        pass::check_policy(p).map_err(bad)?;
    }
    let max_downloads = match b.get("max_downloads") {
        None | Some(Value::Null) => None,
        Some(v) => Some(
            v.as_u64()
                .filter(|n| (1..=100_000).contains(n))
                .and_then(|n| u32::try_from(n).ok())
                .ok_or_else(|| bad("max_downloads must be 1 to 100000"))?,
        ),
    };
    let note = b
        .get("note")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_owned();
    let mode = b
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("download")
        .to_owned();
    if !matches!(mode.as_str(), "download" | "view") {
        return Err(bad("mode must be download or view"));
    }
    let title = b.get("title").and_then(Value::as_str).map(str::to_owned);
    if note.chars().count() > manifest::MAX_NOTE
        || title
            .as_ref()
            .is_some_and(|t| t.chars().count() > manifest::MAX_TITLE)
    {
        return Err(bad("note or title too long"));
    }
    if note
        .chars()
        .chain(title.iter().flat_map(|t| t.chars()))
        .any(|c| c.is_control() && c != '\n')
    {
        return Err(bad(
            "control characters are not allowed in the note or title",
        ));
    }
    Ok(Req {
        space,
        items,
        days,
        password,
        max_downloads,
        note,
        mode,
        title,
        show_name: b.get("show_name").and_then(Value::as_bool).unwrap_or(true),
    })
}

struct Src {
    path: String,
    meta: Meta,
    /// The path of the file inside its space: opened component by component, never through a link.
    rel: Vec<String>,
}

/// The files of the chosen items, with their path inside the bundle. Folders are walked (bounded); a name the bundle cannot hold
/// refuses the share instead of being renamed.
fn collect(
    store: &Store,
    sp: &SpaceInfo,
    items: &[Meta],
    max_bytes: u64,
) -> Result<Vec<Src>, ApiErr> {
    let mut out: Vec<Src> = Vec::new();
    let mut total = 0_u64;
    let mut tops = std::collections::HashSet::new();
    for m in items {
        if m.space != sp.id || m.parent == 0 {
            return Err(bad("an item cannot be shared"));
        }
        if !tops.insert(m.name.clone()) {
            return Err(bad("two chosen items have the same name"));
        }
        let rel = store.path_of(m.id).map_err(|e| from_core(e, store))?;
        let mut stack = vec![(m.clone(), m.name.clone(), rel)];
        while let Some((cur, bpath, rel)) = stack.pop() {
            if names::clean_rel_path(&bpath).is_none() {
                return Err(err(
                    StatusCode::UNPROCESSABLE_ENTITY,
                    "bad_name",
                    "a name in the selection cannot be shared (control characters, a backslash, too long or too deep)",
                ));
            }
            if cur.is_dir {
                for ch in store.children(cur.id).map_err(|e| from_core(e, store))? {
                    let mut r2 = rel.clone();
                    r2.push(ch.name.clone());
                    stack.push((ch.clone(), format!("{bpath}/{}", ch.name), r2));
                }
                continue;
            }
            total = total.saturating_add(cur.size);
            if total > max_bytes {
                return Err(err(
                    StatusCode::PAYLOAD_TOO_LARGE,
                    "too_large",
                    "the selection is bigger than the limit for one share",
                ));
            }
            if out.len() >= manifest::MAX_ENTRIES {
                return Err(err(
                    StatusCode::PAYLOAD_TOO_LARGE,
                    "too_many_files",
                    "too many files in one share",
                ));
            }
            // the names are checked once here; the file is opened later by `open_regular_beneath`, which does not follow links
            store
                .phys(sp, &rel)
                .ok_or_else(|| bad("an item cannot be shared"))?;
            out.push(Src {
                path: bpath,
                meta: cur,
                rel,
            });
        }
    }
    out.sort_by(|a, b| a.path.cmp(&b.path));
    if out.is_empty() {
        return Err(bad("there is no file to share in the selection"));
    }
    Ok(out)
}

struct ScanCfg {
    url: String,
    token: Option<String>,
    owner: String,
}

/// What the gate said about one file (a verdict against it is an `Err`).
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum Scan {
    Clean,
    /// The scanner cannot take it: over the gate's size limit, or clamd stopped at one of its own limits (`av_size_limit`).
    /// Not a malware verdict, and the scanner is not down: `ERI_FILES_SHARE_SCAN_OVER_LIMIT` decides.
    TooBig,
    /// The copy could not be read, the gate did not answer or timed out, or it answered without a verdict, or its antivirus is down.
    NoAnswer,
}

/// The refusal for a file the scanner cannot take while `ERI_FILES_SHARE_SCAN_OVER_LIMIT=block`, or whose scan failed while the scan is required.
fn unscannable(name: &str, why: Scan) -> ApiErr {
    let leaf = names::leaf(name);
    match why {
        Scan::TooBig => err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "unscanned",
            &format!(
                "`{leaf}` is too big to be scanned for viruses, so no public link was created: send the file another way, or ask the administrator of this server to allow links to files that are not scanned (ERI_FILES_SHARE_SCAN_OVER_LIMIT=allow_unscanned)"
            ),
        ),
        _ => err(
            StatusCode::SERVICE_UNAVAILABLE,
            "scan_unavailable",
            &format!(
                "`{leaf}` could not be scanned for viruses (the scanner did not answer), so no public link was created: try again later"
            ),
        ),
    }
}

/// How long the gate may stay silent after the body went out, for a file of `size` bytes: a base, plus the size at 1 MiB/s (the gate
/// allows 2 MiB/s). Connecting and every write keep the short 120 s: a gate that stops reading is dropped long before that.
fn scan_timeout(size: u64) -> Duration {
    Duration::from_secs(120 + size / (1024 * 1024))
}

/// What the gate's answer to one file means. Pure, so it is tested without a gate.
fn verdict_of(status: u16, body: &[u8], name: &str) -> Result<Scan, ApiErr> {
    let refused = || {
        err(
            StatusCode::UNPROCESSABLE_ENTITY,
            "blocked",
            &format!("the scan refused `{}`", names::leaf(name)),
        )
    };
    match status {
        200 => {
            let v: Value = serde_json::from_slice(body).unwrap_or_default();
            let reason = v["reason"].as_str().unwrap_or("");
            match (v["verdict"].as_str(), reason) {
                (Some("delivered"), _) => Ok(Scan::Clean),
                // the scanner could not take it (the gate's cap, or clamd's own limits): not malware
                (Some("rejected"), "too_large" | "av_size_limit") => Ok(Scan::TooBig),
                // clamd is down or broke: that is "the scanner does not answer", never "clean" and never "infected"
                (Some("blocked"), "av_unavailable") => Ok(Scan::NoAnswer),
                (Some(_), _) => Err(refused()),
                (None, _) => Ok(Scan::NoAnswer),
            }
        }
        413 => Ok(Scan::TooBig),
        _ => Ok(Scan::NoAnswer),
    }
}

fn scan_one(
    c: &ScanCfg,
    name: &str,
    path: &FsPath,
    size: u64,
    max_bytes: u64,
) -> Result<Scan, ApiErr> {
    if size > max_bytes {
        return Ok(Scan::TooBig);
    }
    let Ok(mut file) = std::fs::File::open(path) else {
        return Ok(Scan::NoAnswer);
    };
    let enc = |s: &str| {
        percent_encoding::utf8_percent_encode(s, percent_encoding::NON_ALPHANUMERIC).to_string()
    };
    let (o, n) = (enc(&c.owner), enc(names::leaf(name)));
    let auth = c.token.as_ref().map(|t| format!("Bearer {t}"));
    let mut h = vec![
        ("Content-Type", "application/octet-stream"),
        ("X-Attach-Owner", o.as_str()),
        ("X-Attach-Name", n.as_str()),
        ("X-Attach-Channel", "share"),
        ("X-Attach-Trust", "trusted"),
    ];
    if let Some(a) = &auth {
        h.push(("Authorization", a.as_str()));
    }
    let url = format!("{}/v1/scan", c.url.trim_end_matches('/'));
    // the file goes from disk to the socket in pieces: a 2 GiB file is never in this process's memory
    match eri_files_core::httpc::request_reader(
        "POST",
        &url,
        &h,
        (&mut file, size),
        (Duration::from_secs(120), scan_timeout(size)),
        1024 * 1024,
    ) {
        Ok(r) => verdict_of(r.status, &r.body, name),
        Err(_) => Ok(Scan::NoAnswer),
    }
}

struct Made {
    id: String,
    password: Option<String>,
    expires: i64,
    entries: usize,
    bytes: u64,
    scan: String,
    title: String,
}

fn build(
    store: &Store,
    cfg: &crate::config::Config,
    (shares, work): (&FsPath, &FsPath),
    sp: &SpaceInfo,
    owner: &str,
    req: &Req,
    metas: Vec<Meta>,
) -> Result<Made, ApiErr> {
    let now = now_secs();
    let (n_active, bytes_active) = store
        .share_usage(owner, PRODUCER)
        .map_err(|e| from_core(e, store))?;
    let lim = cfg.share_limits(owner);
    if lim.max_active.is_some_and(|m| n_active >= m) {
        return Err(err(
            StatusCode::CONFLICT,
            "quota",
            "too many active shares: revoke or wait for one to expire",
        ));
    }
    if cfg.share_scan && cfg.share_scan_url.is_none() {
        return Err(err(
            StatusCode::SERVICE_UNAVAILABLE,
            "scan_unavailable",
            "public links need the virus scan and no scanner is configured on this server: ask the administrator (ERI_FILES_SHARE_SCAN_URL, or ERI_FILES_SHARE_SCAN=0 to publish without a scan)",
        ));
    }
    let files = collect(store, sp, &metas, lim.max_bytes.unwrap_or(u64::MAX))?;
    let total: u64 = files.iter().map(|f| f.meta.size).sum();
    if lim
        .quota_bytes
        .is_some_and(|q| bytes_active.saturating_add(total) > q)
    {
        return Err(err(
            StatusCode::CONFLICT,
            "quota",
            "the active shares of this person would take too much room",
        ));
    }
    mk_dir(shares).map_err(io_err)?;
    mk_dir(work).map_err(io_err)?;
    if let Ok((free, all)) = fsops::space(shares)
        && (free < total.saturating_add(all / 10))
    {
        return Err(err(
            StatusCode::INSUFFICIENT_STORAGE,
            "no_space",
            "not enough free space for a snapshot",
        ));
    }
    let id = ids::new_id().map_err(io_err)?;
    let (password, generated) = match &req.password {
        Some(p) => (p.clone(), false),
        None => (ids::new_password().map_err(io_err)?, true),
    };
    let phc = pass::hash_password(&password).map_err(|_| {
        err(
            StatusCode::INTERNAL_SERVER_ERROR,
            "internal",
            "internal error",
        )
    })?;
    let stage = work.join(format!("stage-{id}"));
    let result = (|| -> Result<Made, ApiErr> {
        mk_dir(&stage.join("f")).map_err(io_err)?;
        let scan = cfg.share_scan_url.as_ref().map(|u| ScanCfg {
            url: u.clone(),
            token: cfg.share_scan_token.clone(),
            owner: owner.to_owned(),
        });
        let mut all_scanned = true;
        let mut entries = Vec::with_capacity(files.len());
        for (n, f) in files.iter().enumerate() {
            // ONE open of the source, beneath the space root, with no link followed on the way; what is checked (a regular file of the
            // size the index says) and what is copied is that same descriptor, so nothing can be swapped in between
            let src = fsops::open_regular_beneath(&sp.root, &f.rel).map_err(|_| changed())?;
            let md = src.metadata().map_err(|_| changed())?;
            if !md.is_file() || md.len() != f.meta.size {
                return Err(changed());
            }
            let dst = stage.join("f").join(n.to_string());
            fsops::reflink_or_copy_file(&src, &dst).map_err(io_err)?;
            // the source did not change under the copy
            let after = src.metadata().map_err(|_| changed())?;
            if after.len() != md.len() || after.modified().ok() != md.modified().ok() {
                return Err(changed());
            }
            let (hash, len) = eri_files_core::store::hash_file(&dst).map_err(io_err)?;
            if len != f.meta.size || f.meta.hash.as_ref().is_some_and(|h| *h != hash) {
                return Err(changed());
            }
            std::fs::set_permissions(&dst, std::fs::Permissions::from_mode(0o640))
                .map_err(io_err)?;
            let mut head = [0_u8; 16];
            let got = std::fs::File::open(&dst)
                .and_then(|mut x| x.read(&mut head))
                .map_err(io_err)?;
            let kind = names::sniff(&head[..got]);
            let outcome = match &scan {
                Some(sc) => scan_one(sc, &f.path, &dst, f.meta.size, cfg.share_scan_max_bytes)?,
                None => Scan::NoAnswer,
            };
            let unscanned = match outcome {
                Scan::Clean => false,
                // above what the scanner can take: published and marked "not scanned" (the default), or refused
                Scan::TooBig
                    if cfg.share_over_limit == OverLimit::AllowUnscanned || !cfg.share_scan =>
                {
                    true
                }
                Scan::TooBig => return Err(unscannable(&f.path, Scan::TooBig)),
                // a scanner that is down or times out is fail closed while the scan is required; `ERI_FILES_SHARE_SCAN=0` publishes anyway
                Scan::NoAnswer if cfg.share_scan => {
                    return Err(unscannable(&f.path, Scan::NoAnswer));
                }
                Scan::NoAnswer => true,
            };
            all_scanned &= !unscanned;
            entries.push(Entry {
                n: u32::try_from(n).unwrap_or(u32::MAX),
                path: f.path.clone(),
                size: len,
                blake3: hash.iter().map(|b| format!("{b:02x}")).collect(),
                kind: kind.to_owned(),
                inline: names::inline_ok(kind),
                unscanned,
            });
        }
        let expires = now + req.days * 86_400;
        let title = req.title.clone().unwrap_or_else(|| {
            let first = &metas[0].name;
            if metas.len() > 1 {
                format!("{first} and {} more", metas.len() - 1)
            } else {
                first.clone()
            }
        });
        let m = Manifest {
            v: manifest::VERSION,
            id: id.clone(),
            producer: PRODUCER.into(),
            created: now,
            expires,
            password: phc.clone(),
            epoch: 1,
            max_downloads: req.max_downloads,
            mode: req.mode.clone(),
            note: req.note.clone(),
            title: title.chars().take(manifest::MAX_TITLE).collect(),
            sharer_label: if req.show_name {
                cfg.share_sharer_label(owner)
            } else {
                None
            },
            scan: if all_scanned { "clean" } else { "unscanned" }.to_owned(),
            entries,
        };
        let json = m
            .to_json()
            .map_err(|_| bad("the selection cannot be published"))?;
        write_manifest(&stage.join("manifest.json"), &json, true).map_err(io_err)?;
        // what is about to become visible to the public gateway is exactly what the manifest says, and nothing else
        verify_stage(&stage, &m).map_err(|why| {
            eri_obs::tracing::error!("a snapshot did not pass its own check: {why}");
            err(
                StatusCode::INTERNAL_SERVER_ERROR,
                "internal",
                "internal error",
            )
        })?;
        fsops::fsync_dir(&stage.join("f")).map_err(io_err)?;
        fsops::fsync_dir(&stage).map_err(io_err)?;
        std::fs::set_permissions(&stage, std::fs::Permissions::from_mode(0o750)).map_err(io_err)?;
        std::fs::set_permissions(stage.join("f"), std::fs::Permissions::from_mode(0o750))
            .map_err(io_err)?;
        fsops::rename_noreplace(&stage, &shares.join(&id)).map_err(io_err)?;
        let _ = fsops::fsync_dir(shares);
        Ok(Made {
            id: id.clone(),
            password: generated.then_some(password),
            expires,
            entries: m.entries.len(),
            bytes: m.total_bytes(),
            scan: if all_scanned { "clean" } else { "unscanned" }.to_owned(),
            title: m.title.clone(),
        })
    })();
    if result.is_err() {
        let _ = std::fs::remove_dir_all(&stage);
    }
    result
}

/// The staged tree before it is renamed into the gateway's view: only `manifest.json` and `f/`, in `f/` exactly the blobs `0..n`, each a
/// regular file with ONE name (a second name would be a live view of another file), of the size the manifest says.
pub fn verify_stage(stage: &FsPath, m: &Manifest) -> Result<(), String> {
    use std::os::unix::fs::MetadataExt;
    let mut top: Vec<String> = std::fs::read_dir(stage)
        .map_err(|e| e.to_string())?
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    top.sort();
    if top != ["f", "manifest.json"] {
        return Err("unexpected entries in the bundle".into());
    }
    let plain = |p: &FsPath| std::fs::symlink_metadata(p).map_err(|e| e.to_string());
    if !plain(&stage.join("f"))?.is_dir() || !plain(&stage.join("manifest.json"))?.is_file() {
        return Err("the bundle is not made of a folder and a file".into());
    }
    let mut blobs: Vec<String> = std::fs::read_dir(stage.join("f"))
        .map_err(|e| e.to_string())?
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    blobs.sort();
    let mut want: Vec<String> = (0..m.entries.len()).map(|n| n.to_string()).collect();
    want.sort();
    if blobs != want {
        return Err("the blobs are not exactly the entries".into());
    }
    for e in &m.entries {
        let md = plain(&stage.join("f").join(e.n.to_string()))?;
        if !md.is_file() || md.nlink() != 1 || md.len() != e.size {
            return Err(format!(
                "blob {} is not a lone regular file of its size",
                e.n
            ));
        }
    }
    Ok(())
}

fn changed() -> ApiErr {
    err(
        StatusCode::CONFLICT,
        "changed",
        "a file changed while the snapshot was being made: try again",
    )
}

/// Write a manifest. `fresh`: a new file (`create_new`); otherwise the file is replaced through a rename.
fn write_manifest(path: &FsPath, json: &[u8], fresh: bool) -> std::io::Result<()> {
    let target = if fresh {
        path.to_owned()
    } else {
        path.with_extension("json.new")
    };
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o640)
        .open(&target)?;
    f.write_all(json)?;
    f.sync_all()?;
    if !fresh {
        std::fs::rename(&target, path)?;
    }
    Ok(())
}

async fn create(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    on(&app)?;
    let eff = app.share_settings.effective(&app.cfg);
    let req = parse_req(&b, eff.share_default_days, max_days(&eff))?;
    let sc = scope_for(&app, &pr, &req.space)?;
    if !create_allowed(sc.manage) {
        if sc.folder_only() {
            // somebody who sees one folder of the space learns nothing about it, not even that this route is for owners
            return Err(err(StatusCode::NOT_FOUND, "not_found", "no such space"));
        }
        return Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "only the owner of this space can publish a link outside",
        ));
    }
    let (shares, work) = dirs(&app)?;
    let (cfg, owner) = (eff, pr.subject.clone());
    let sp = sc.sp.clone();
    let space_id = sp.id;
    let made = blk({
        let app = app.clone();
        move || {
            let _w = writer();
            let store = &app.store;
            // one person cannot create links in a loop: generous (default 120 an hour), counted in the index so it survives a restart
            if let Some(max) = cfg.share_rate(&owner) {
                let n = store
                    .share_created_since(&owner, now_secs() - 3600)
                    .map_err(|e| from_core(e, store))?;
                if n >= max {
                    return Err(err(
                        StatusCode::TOO_MANY_REQUESTS,
                        "rate_limited",
                        "too many links created in the last hour: try again later",
                    ));
                }
            }
            // every item must exist in this space and be readable by the caller (the owner reads everything)
            let mut metas = Vec::new();
            for u in &req.items {
                let m = store
                    .get_uid(u)
                    .map_err(|e| from_core(e, store))?
                    .filter(|m| m.space == sp.id)
                    .ok_or_else(|| err(StatusCode::NOT_FOUND, "not_found", "no such item"))?;
                // the owner reads everything in the space; the effective role is still checked
                sc.item_ok(store, &m, false)?;
                metas.push(m);
            }
            let made = build(store, &cfg, (&shares, &work), &sp, &owner, &req, metas)?;
            let row = ShareRow {
                id: made.id.clone(),
                producer: PRODUCER.into(),
                owner: owner.clone(),
                space: Some(space_id),
                title: made.title.clone(),
                created: now_secs(),
                expires: made.expires,
                state: "active".into(),
                bytes: made.bytes,
                entries: u32::try_from(made.entries).unwrap_or(u32::MAX),
                max_downloads: req.max_downloads,
                mode: req.mode.clone(),
                ended: None,
                scan: made.scan.clone(),
            };
            if let Err(e) = store.share_insert(&row, &owner) {
                let _ = remove_bundle(&shares, &work, &made.id);
                return Err(from_core(e, store));
            }
            // which items it was made from: a later delete tells the owner the file is also on a link (best effort, never blocks it)
            let _ = store.share_items_set(&made.id, &req.items);
            Ok(made)
        }
    })
    .await?;
    eri_obs::tracing::info!(share = %ids::short(&made.id), entries = made.entries, bytes = made.bytes, "share created");
    let path = format!("/{PRODUCER}/{}", made.id);
    let mut j = json!({
        "id": made.id, "url_path": path, "title": made.title, "expires": made.expires,
        "entries": made.entries, "bytes": made.bytes, "scan": made.scan,
        "share_base": app.cfg.share_public_url,
        "url": app.cfg.share_public_url.as_ref().map(|b| format!("{b}{path}")),
    });
    if let Some(p) = made.password {
        j["password"] = json!(p);
    }
    Ok((StatusCode::CREATED, Json(j)).into_response())
}

// ---- read ------------------------------------------------------------------------------------------------------------

fn row_json(app: &App, pr: &Principal, r: &ShareRow, with_events: bool) -> Value {
    let now = now_secs();
    let state = if r.state == "active" && r.expires <= now {
        "expired"
    } else {
        r.state.as_str()
    };
    let mut j = json!({
        "id": r.id, "producer": r.producer, "title": r.title, "state": state, "created": r.created, "expires": r.expires,
        "bytes": r.bytes, "entries": r.entries, "max_downloads": r.max_downloads, "mode": r.mode, "scan": r.scan,
        "url_path": format!("/{}/{}", r.producer, r.id),
        "share_base": app.cfg.share_public_url,
        "url": app.cfg.share_public_url.as_ref().map(|b| format!("{b}/{}/{}", r.producer, r.id)),
        "owner": r.owner, "mine": r.owner == pr.subject,
        "space": r.space.and_then(|s| app.store.space_by_id(s)).map(|s| s.name),
    });
    if with_events {
        let s = summary(app, &r.id);
        j["downloads"] = json!(s.downloads);
        j["last_access"] = json!(s.last);
        j["failed_attempts"] = json!(s.failed);
        // a reported link is held by the gateway until its owner releases it (or revokes it)
        j["held"] = json!(is_held(app, &r.id, s.reported));
        j["reported_at"] = json!(s.reported);
    }
    j
}

/// The time of the owner's last release (the file the gateway reads), if any.
fn released_at(app: &App, id: &str) -> Option<i64> {
    let (shares, _) = dirs(app).ok()?;
    let raw = std::fs::read(shares.join(id).join(eri_share_core::hold::RELEASED_FILE)).ok()?;
    eri_share_core::hold::parse_stamp(&raw)
}

fn is_held(app: &App, id: &str, reported: Option<i64>) -> bool {
    eri_share_core::hold::is_held(reported, released_at(app, id))
}

/// The creator, a CURRENT manager of the space the share came from, and the administrator. A creator who lost the space does
/// not see it any more, and the manager who replaced them can revoke it.
fn visible(app: &App, pr: &Principal, r: &ShareRow) -> bool {
    pr.admin
        || r.owner == pr.subject
            && r.space
                .and_then(|s| app.store.space_by_id(s))
                .is_none_or(|sp| scope_for(app, pr, &sp.name).is_ok())
        || r.space
            .and_then(|s| app.store.space_by_id(s))
            .is_some_and(|sp| pr.access(&app.store, &sp).manage)
}

/// What this server will do with a link made by the caller, so a client shows the real day range, the scan policy and the person's own
/// limits before they choose anything. `null` = no limit. Read-only and the same for everybody who can sign in; it holds no secret.
async fn settings(State(app): A, axum::Extension(pr): Pr) -> R {
    on(&app)?;
    let v = blk(move || {
        let eff = app.share_settings.effective(&app.cfg);
        let cfg = &eff;
        let lim = cfg.share_limits(&pr.subject);
        let (active, bytes) = app
            .store
            .share_usage(&pr.subject, PRODUCER)
            .map_err(|e| from_core(e, &app.store))?;
        let max = max_days(cfg);
        Ok(json!({
            "min_days": 1,
            "default_days": cfg.share_default_days.min(max),
            "max_days": max,
            "scan": cfg.share_scan,
            "over_limit": match cfg.share_over_limit {
                crate::config::OverLimit::AllowUnscanned => "allow_unscanned",
                crate::config::OverLimit::Block => "block",
            },
            "scan_max_bytes": cfg.share_scan.then_some(cfg.share_scan_max_bytes),
            "limits": {"max_bytes": lim.max_bytes, "max_active": lim.max_active, "quota_bytes": lim.quota_bytes},
            "usage": {"active": active, "bytes": bytes},
        }))
    })
    .await?;
    Ok(Json(v).into_response())
}

// ---- administrator settings -------------------------------------------------------------------------------------------

fn admin_only(pr: &Principal) -> Result<(), ApiErr> {
    if pr.admin {
        Ok(())
    } else {
        Err(err(
            StatusCode::FORBIDDEN,
            "forbidden",
            "only the administrator of this server changes these settings",
        ))
    }
}

/// What the administrator set, what the environment says, and what runs now. Same shape in the three so a screen can show "default: X".
fn settings_view(app: &App) -> Value {
    let env = &app.cfg;
    let eff = app.share_settings.effective(env);
    let one = |c: &crate::config::Config| {
        json!({
            "default_days": c.share_default_days.min(max_days(c)),
            "max_days": max_days(c),
            "max_mb": c.share_max_bytes / (1024 * 1024),
            "max_active": c.share_max_active,
            "quota_mb": c.share_quota_bytes / (1024 * 1024),
            "scan": c.share_scan,
            "over_limit": match c.share_over_limit {
                OverLimit::AllowUnscanned => "allow_unscanned",
                OverLimit::Block => "block",
            },
            "scan_max_mb": c.share_scan_max_bytes / (1024 * 1024),
        })
    };
    json!({
        "stored": app.share_settings.stored(),
        "environment": one(env),
        "effective": one(&eff),
        "ceilings": {
            "max_days": crate::config::MAX_LIFE_DAYS,
            "max_mb": crate::sharesettings::MAX_LIMIT_MB,
            "max_active": crate::sharesettings::MAX_ACTIVE_CEILING,
            "scan_max_mb": env.share_scan_max_bytes / (1024 * 1024),
        },
    })
}

async fn admin_get(State(app): A, axum::Extension(pr): Pr) -> R {
    on(&app)?;
    admin_only(&pr)?;
    Ok(Json(settings_view(&app)).into_response())
}

/// Merge: a field set to a value changes it, a field set to `null` goes back to the environment value, a field left out is untouched.
async fn admin_patch(State(app): A, axum::Extension(pr): Pr, Json(b): Json<Value>) -> R {
    on(&app)?;
    admin_only(&pr)?;
    let v = blk(move || {
        let _w = writer();
        app.share_settings
            .patch(&app.cfg, &b)
            .map_err(|m| bad(&m))?;
        Ok(settings_view(&app))
    })
    .await?;
    Ok(Json(v).into_response())
}

async fn admin_reset(State(app): A, axum::Extension(pr): Pr) -> R {
    on(&app)?;
    admin_only(&pr)?;
    let v = blk(move || {
        let _w = writer();
        app.share_settings.reset().map_err(|m| bad(&m))?;
        Ok(settings_view(&app))
    })
    .await?;
    Ok(Json(v).into_response())
}

async fn list(
    State(app): A,
    axum::Extension(pr): Pr,
    Query(q): Query<HashMap<String, String>>,
) -> R {
    on(&app)?;
    let all = pr.admin && q.get("all").is_some_and(|v| v == "1");
    let v = blk({
        let app = app.clone();
        move || {
            let rows = app
                .store
                .share_list(None, 1000)
                .map_err(|e| from_core(e, &app.store))?;
            Ok(rows
                .iter()
                .filter(|r| if all { pr.admin } else { visible(&app, &pr, r) })
                .take(100)
                .map(|r| row_json(&app, &pr, r, true))
                .collect::<Vec<_>>())
        }
    })
    .await?;
    Ok(Json(json!({ "shares": v })).into_response())
}

fn load(app: &App, pr: &Principal, id: &str) -> Result<ShareRow, ApiErr> {
    if !ids::valid_id(id) {
        return Err(not_found());
    }
    app.store
        .share_get(id)
        .map_err(|e| from_core(e, &app.store))?
        .filter(|r| visible(app, pr, r))
        .ok_or_else(not_found)
}

async fn one(State(app): A, axum::Extension(pr): Pr, Path(id): Path<String>) -> R {
    on(&app)?;
    let v = blk(move || {
        let r = load(&app, &pr, &id)?;
        Ok(row_json(&app, &pr, &r, true))
    })
    .await?;
    Ok(Json(v).into_response())
}

#[derive(Default)]
struct Summary {
    first: Option<i64>,
    last: Option<i64>,
    downloads: u64,
    zips: u64,
    failed: u64,
    /// The last `report` event: somebody reported the link through the gateway.
    reported: Option<i64>,
    events: Vec<Event>,
}

/// The gateway's events of one share, read as hostile input: the tail of the file, bounded, each line strictly parsed.
fn summary(app: &App, id: &str) -> Summary {
    let mut s = Summary::default();
    let Some(dir) = &app.cfg.share_events_dir else {
        return s;
    };
    // the directory itself must not have been turned into a link by the (untrusted) writer of its parent
    if !std::fs::symlink_metadata(dir).is_ok_and(|m| m.is_dir()) {
        return s;
    }
    let path = dir.join(event::file_name(id));
    // the directory is the gateway's: open ONE file by its computed name, never following a link and never blocking on a pipe
    let Ok(mut f) = std::fs::OpenOptions::new()
        .read(true)
        .custom_flags((rustix::fs::OFlags::NOFOLLOW | rustix::fs::OFlags::NONBLOCK).bits() as i32)
        .open(&path)
    else {
        return s;
    };
    let Ok(md) = f.metadata() else { return s };
    if !md.is_file() {
        return s;
    }
    let len = md.len();
    let skip = len.saturating_sub(REPORT_TAIL);
    if f.seek(SeekFrom::Start(skip)).is_err() {
        return s;
    }
    let mut buf = Vec::new();
    if f.take(REPORT_TAIL).read_to_end(&mut buf).is_err() {
        return s;
    }
    let text = String::from_utf8_lossy(&buf);
    for (i, line) in text.lines().enumerate() {
        if i == 0 && skip > 0 {
            continue; // a cut line
        }
        let Some(e) = Event::parse(line) else {
            continue;
        };
        s.first = Some(s.first.map_or(e.ts, |x| x.min(e.ts)));
        s.last = Some(s.last.map_or(e.ts, |x| x.max(e.ts)));
        match e.kind.as_str() {
            "download" => s.downloads += 1,
            "zip" => {
                s.downloads += 1;
                s.zips += 1;
            }
            "unlock_fail" => s.failed += 1,
            "report" => s.reported = Some(s.reported.map_or(e.ts, |x| x.max(e.ts))),
            _ => {}
        }
        s.events.push(e);
    }
    let n = s.events.len();
    if n > 200 {
        s.events.drain(..n - 200);
    }
    s
}

async fn report(State(app): A, axum::Extension(pr): Pr, Path(id): Path<String>) -> R {
    on(&app)?;
    let v = blk(move || {
        let r = load(&app, &pr, &id)?;
        let s = summary(&app, &r.id);
        let available = app.cfg.share_events_dir.is_some();
        Ok(json!({
            "id": r.id, "available": available, "first_access": s.first, "last_access": s.last,
            "downloads": s.downloads, "zip_downloads": s.zips, "failed_attempts": s.failed,
            "held": is_held(&app, &r.id, s.reported), "reported_at": s.reported,
            "events": s.events.iter().map(|e| json!({"ts": e.ts, "kind": e.kind, "entry": e.n, "client": e.client})).collect::<Vec<_>>(),
            "audit": app.store.share_audit(&r.id).unwrap_or_default().iter()
                .map(|(ts, actor, op, d)| json!({"ts": ts, "actor": actor, "op": op, "detail": d})).collect::<Vec<_>>(),
        }))
    })
    .await?;
    Ok(Json(v).into_response())
}

// ---- change -----------------------------------------------------------------------------------------------------------

async fn update(
    State(app): A,
    axum::Extension(pr): Pr,
    Path(id): Path<String>,
    Json(b): Json<Value>,
) -> R {
    on(&app)?;
    let (shares, _) = dirs(&app)?;
    let v = blk(move || {
        let _w = writer();
        let r = load(&app, &pr, &id)?;
        let now = now_secs();
        if r.state != "active" || r.expires <= now {
            return Err(err(
                StatusCode::CONFLICT,
                "not_active",
                "the share is no longer active",
            ));
        }
        let mpath = shares.join(&r.id).join("manifest.json");
        let mut m = std::fs::read(&mpath)
            .map_err(|_| not_found())
            .and_then(|t| Manifest::parse(&t).map_err(|_| not_found()))?;
        let mut what = Vec::new();
        let mut new_password = None;
        if let Some(d) = b.get("days") {
            let eff = app.share_settings.effective(&app.cfg);
            let maxd = max_days(&eff);
            let d = d
                .as_i64()
                .filter(|d| (1..=maxd).contains(d))
                .ok_or_else(|| bad(&format!("days must be 1 to {maxd}")))?;
            // each extension reaches at most the maximum life ahead of NOW, and the total life has the same cap counted from creation
            let wanted = now + d * 86_400;
            let capped = wanted.min(m.created + eff.share_max_life_secs);
            if wanted > m.expires && capped <= m.expires {
                return Err(err(
                    StatusCode::CONFLICT,
                    "lifetime_cap",
                    "this link already has the longest life it can have: create a new one",
                ));
            }
            m.expires = capped;
            what.push(format!("expiry={capped}"));
        }
        if let Some(n) = b.get("note") {
            let n = n.as_str().ok_or_else(|| bad("bad note"))?;
            if n.chars().count() > manifest::MAX_NOTE
                || n.chars().any(|c| c.is_control() && c != '\n')
            {
                return Err(bad("bad note"));
            }
            m.note = n.to_owned();
            what.push("note".to_owned());
        }
        if let Some(x) = b.get("max_downloads") {
            m.max_downloads = match x {
                Value::Null => None,
                v => Some(
                    v.as_u64()
                        .filter(|n| (1..=100_000).contains(n))
                        .and_then(|n| u32::try_from(n).ok())
                        .ok_or_else(|| bad("max_downloads must be 1 to 100000"))?,
                ),
            };
            what.push("max_downloads".to_owned());
        }
        let pw = match (
            b.get("password").and_then(Value::as_str),
            b.get("regenerate_password").and_then(Value::as_bool),
        ) {
            (Some(p), _) => {
                pass::check_policy(p).map_err(bad)?;
                Some((p.to_owned(), false))
            }
            (None, Some(true)) => Some((ids::new_password().map_err(io_err)?, true)),
            _ => None,
        };
        if let Some((p, generated)) = pw {
            m.password = pass::hash_password(&p).map_err(|_| {
                err(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "internal",
                    "internal error",
                )
            })?;
            m.epoch += 1;
            what.push("password".to_owned());
            if generated {
                new_password = Some(p);
            }
        }
        if what.is_empty() {
            return Err(bad("nothing to change"));
        }
        let json = m.to_json().map_err(|_| bad("invalid change"))?;
        let _ = std::fs::remove_file(mpath.with_extension("json.new"));
        write_manifest(&mpath, &json, false).map_err(io_err)?;
        app.store
            .share_update(
                &r.id,
                m.expires,
                m.max_downloads,
                &pr.subject,
                &what.join(","),
            )
            .map_err(|e| from_core(e, &app.store))?;
        let r = app.store.share_get(&r.id).ok().flatten().unwrap_or(r);
        if what.iter().any(|w| w.starts_with("expiry")) && pr.subject != r.owner {
            notify_creator(&app, &r, &pr.subject);
        }
        let mut j = row_json(&app, &pr, &r, false);
        if let Some(p) = new_password {
            j["password"] = json!(p);
        }
        Ok(j)
    })
    .await?;
    Ok(Json(v).into_response())
}

/// The owner lets a reported link go live again. The gateway compares this stamp with the time of the report, so a LATER report holds
/// the link again. Revoking stays the other way out. Works the same whether or not the events are readable here.
async fn release(State(app): A, axum::Extension(pr): Pr, Path(id): Path<String>) -> R {
    on(&app)?;
    let (shares, _) = dirs(&app)?;
    let v = blk(move || {
        let r = load(&app, &pr, &id)?;
        let _w = writer();
        if r.state != "active" || r.expires <= now_secs() {
            return Err(err(StatusCode::CONFLICT, "not_active", "this link is over"));
        }
        let live = shares.join(&r.id);
        if !live.is_dir() {
            return Err(not_found());
        }
        let tmp = live.join("released.new");
        std::fs::write(&tmp, now_secs().to_string()).map_err(io_err)?;
        std::fs::rename(&tmp, live.join(eri_share_core::hold::RELEASED_FILE)).map_err(io_err)?;
        app.store
            .share_audit_add(&r.id, &pr.subject, "released", "")
            .map_err(|e| from_core(e, &app.store))?;
        Ok(row_json(&app, &pr, &r, true))
    })
    .await?;
    Ok(Json(v).into_response())
}

/// Reports taken by the gateway since the last pass: one audit line and one notification to the owner per report (best effort).
/// Only the files that changed are read again.
fn notice_reports(app: &App) {
    static SEEN: std::sync::Mutex<Option<HashMap<String, std::time::SystemTime>>> =
        std::sync::Mutex::new(None);
    let Some(dir) = app.cfg.share_events_dir.clone() else {
        return;
    };
    let Ok(rows) = app.store.share_list(None, 1000) else {
        return;
    };
    for r in rows.iter().filter(|r| r.state == "active") {
        let Ok(mt) =
            std::fs::symlink_metadata(dir.join(event::file_name(&r.id))).and_then(|m| m.modified())
        else {
            continue;
        };
        {
            let mut g = SEEN
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            let m = g.get_or_insert_with(HashMap::new);
            if m.get(&r.id) == Some(&mt) {
                continue;
            }
            m.insert(r.id.clone(), mt);
        }
        let Some(at) = summary(app, &r.id).reported else {
            continue;
        };
        let tag = format!("at={at}");
        let known = app
            .store
            .share_audit(&r.id)
            .unwrap_or_default()
            .iter()
            .any(|(_, _, op, d)| op == "reported" && *d == tag);
        if known {
            continue;
        }
        if app
            .store
            .share_audit_add(&r.id, "gateway", "reported", &tag)
            .is_ok()
        {
            eri_obs::tracing::warn!(share = %ids::short(&r.id), "a link was reported and is on hold");
            let body = json!({"kind": "share_reported", "to": r.owner, "title": r.title, "reported_at": at, "held": true}).to_string();
            send_notify(app, body);
        }
    }
}

/// The creator is told when somebody else extends a link of theirs (best effort, never blocks the change). Only the title and the new
/// date travel: never the id, the link or the password.
fn notify_creator(app: &Arc<App>, r: &ShareRow, by: &str) {
    let body = json!({"kind": "share_extended", "to": r.owner, "by": by, "title": r.title, "expires": r.expires}).to_string();
    send_notify(app, body);
}

/// Hand a small JSON to the notification hook (`ERI_FILES_SHARE_NOTIFY_URL`, optional bearer), on a thread, never blocking the caller.
fn send_notify(app: &App, body: String) {
    let Some(url) = app.cfg.share_notify_url.clone() else {
        return;
    };
    let token = app.cfg.share_notify_token.clone();
    std::thread::spawn(move || {
        let auth = token.as_ref().map(|t| format!("Bearer {t}"));
        // with a token the body is also SIGNED (HMAC-SHA256 of the raw body, keyed by the token, the form of the assistant's internal push
        // routes), so a receiver can check it without trusting the bearer alone
        let sig = token
            .as_ref()
            .map(|t| format!("sha256={}", hmac_sha256_hex(t.as_bytes(), body.as_bytes())));
        let mut h = vec![("Content-Type", "application/json")];
        if let Some(a) = &auth {
            h.push(("Authorization", a.as_str()));
        }
        if let Some(g) = &sig {
            h.push(("X-Hub-Signature-256", g.as_str()));
        }
        let ok = eri_files_core::httpc::request(
            "POST",
            &url,
            &h,
            body.as_bytes(),
            Duration::from_secs(10),
            64 * 1024,
        )
        .is_ok_and(|r| r.status < 300);
        if !ok {
            eri_obs::tracing::warn!(
                kind = "share_notify",
                "the owner could not be told about a link event"
            );
        }
    });
}

/// HMAC-SHA256 (RFC 2104) as lower-case hex.
pub fn hmac_sha256_hex(key: &[u8], msg: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    let mut k = [0_u8; 64];
    if key.len() > 64 {
        k[..32].copy_from_slice(&Sha256::digest(key));
    } else {
        k[..key.len()].copy_from_slice(key);
    }
    let mut inner = Sha256::new();
    inner.update(k.map(|b| b ^ 0x36));
    inner.update(msg);
    let mut outer = Sha256::new();
    outer.update(k.map(|b| b ^ 0x5c));
    outer.update(inner.finalize());
    outer
        .finalize()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Take a bundle out of the gateway's reach at once (a rename), then delete it.
fn remove_bundle(shares: &FsPath, work: &FsPath, id: &str) -> std::io::Result<()> {
    let live = shares.join(id);
    if !live.exists() {
        return Ok(());
    }
    mk_dir(work)?;
    let gone = work.join(format!("del-{id}"));
    let _ = std::fs::remove_dir_all(&gone);
    std::fs::rename(&live, &gone)?;
    std::fs::remove_dir_all(&gone)
}

async fn revoke(State(app): A, axum::Extension(pr): Pr, Path(id): Path<String>) -> R {
    on(&app)?;
    let (shares, work) = dirs(&app)?;
    let v = blk(move || {
        let r = load(&app, &pr, &id)?;
        // out of the gateway's view FIRST and without the writer lock: a revoke never waits behind a long create (a copy and a scan)
        remove_bundle(&shares, &work, &r.id).map_err(io_err)?;
        let _w = writer();
        app.store
            .share_end(&r.id, "revoked", &pr.subject)
            .map_err(|e| from_core(e, &app.store))?;
        let r = app.store.share_get(&r.id).ok().flatten().unwrap_or(r);
        Ok(row_json(&app, &pr, &r, false))
    })
    .await?;
    Ok(Json(v).into_response())
}

// ---- sweep ------------------------------------------------------------------------------------------------------------

/// Every minute: expired bundles are deleted, stale staging is removed, and a bundle the index does not know (a rebuilt index) is
/// removed once its own manifest says it is over. The gateway does not depend on this: it checks the expiry itself.
pub fn sweep(app: &App, now: i64) {
    if !app.cfg.public_links {
        return;
    }
    let Some(meta) = app.store.meta_dir(&app.cfg.share_volume) else {
        return;
    };
    let (dir, work) = (meta.join("shares"), meta.join("shares-work"));
    let _w = writer();
    notice_reports(app);
    for id in app.store.share_due(now).unwrap_or_default() {
        if remove_bundle(&dir, &work, &id).is_ok() {
            let _ = app.store.share_end(&id, "expired", "sweep");
            eri_obs::tracing::info!(share = %ids::short(&id), "share expired and deleted");
        }
    }
    if let Ok(rd) = std::fs::read_dir(&work) {
        for e in rd.flatten() {
            let old = e
                .metadata()
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.elapsed().ok())
                .is_some_and(|d| d > Duration::from_secs(3600));
            if old {
                let _ = std::fs::remove_dir_all(e.path());
            }
        }
    }
    let Ok(rd) = std::fs::read_dir(&dir) else {
        return;
    };
    for e in rd.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        let p = e.path();
        if ids::valid_id(&name)
            && app
                .store
                .share_get(&name)
                .ok()
                .flatten()
                .is_none_or(|r| r.state != "active")
        {
            let over = std::fs::read(p.join("manifest.json"))
                .ok()
                .and_then(|t| Manifest::parse(&t).ok())
                .is_none_or(|m| m.expired(now));
            if over {
                let _ = remove_bundle(&dir, &work, &name);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn hmac_matches_the_rfc_4231_vectors() {
        assert_eq!(
            super::hmac_sha256_hex(&[0x0b; 20], b"Hi There"),
            "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"
        );
        assert_eq!(
            super::hmac_sha256_hex(b"Jefe", b"what do ya want for nothing?"),
            "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"
        );
        // a key longer than the block is hashed first
        assert_eq!(
            super::hmac_sha256_hex(
                &[0xaa; 131],
                b"Test Using Larger Than Block-Size Key - Hash Key First"
            ),
            "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"
        );
    }

    use super::*;
    use eri_share_core::manifest::Entry;
    use std::os::unix::fs::symlink;

    fn manifest(sizes: &[u64]) -> Manifest {
        let mut m = eri_share_core::manifest::Manifest {
            v: 1,
            id: "AAAAAAAAAAAAAAAAAAAAAA".into(),
            producer: "files".into(),
            created: 1_790_000_000,
            expires: 1_790_086_400,
            password: pass::hash_password("correct horse battery").unwrap(),
            epoch: 1,
            max_downloads: None,
            mode: "download".into(),
            note: String::new(),
            title: "t".into(),
            sharer_label: None,
            scan: "clean".into(),
            entries: vec![],
        };
        for (n, size) in sizes.iter().enumerate() {
            m.entries.push(Entry {
                n: n as u32,
                path: format!("f{n}.txt"),
                size: *size,
                blake3: "0".repeat(64),
                kind: "other".into(),
                inline: false,
                unscanned: false,
            });
        }
        m
    }

    fn stage(tag: &str, blobs: &[&[u8]]) -> (PathBuf, Manifest) {
        let d = std::env::temp_dir().join(format!("erif-vs-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(d.join("f")).unwrap();
        for (n, b) in blobs.iter().enumerate() {
            std::fs::write(d.join("f").join(n.to_string()), b).unwrap();
        }
        let m = manifest(&blobs.iter().map(|b| b.len() as u64).collect::<Vec<_>>());
        std::fs::write(d.join("manifest.json"), m.to_json().unwrap()).unwrap();
        (d, m)
    }

    #[test]
    fn a_staged_bundle_is_exactly_what_its_manifest_says() {
        let (d, m) = stage("ok", &[b"one", b"three"]);
        assert!(verify_stage(&d, &m).is_ok());
        // an extra blob, an extra top-level file, a missing blob
        std::fs::write(d.join("f/2"), b"x").unwrap();
        assert!(verify_stage(&d, &m).is_err());
        std::fs::remove_file(d.join("f/2")).unwrap();
        std::fs::write(d.join("stowaway"), b"x").unwrap();
        assert!(verify_stage(&d, &m).is_err());
        std::fs::remove_file(d.join("stowaway")).unwrap();
        std::fs::remove_file(d.join("f/1")).unwrap();
        assert!(verify_stage(&d, &m).is_err());
        // a second name for a blob: a hard link is a live view of another file
        std::fs::write(d.join("f/1"), b"three").unwrap();
        assert!(verify_stage(&d, &m).is_ok());
        std::fs::hard_link(d.join("f/1"), d.join("alias")).unwrap();
        assert!(verify_stage(&d, &m).is_err(), "the alias is an extra entry");
        std::fs::remove_file(d.join("alias")).unwrap();
        let other = std::env::temp_dir().join(format!("erif-vs-other-{}", std::process::id()));
        std::fs::write(&other, b"three").unwrap();
        std::fs::remove_file(d.join("f/1")).unwrap();
        std::fs::hard_link(&other, d.join("f/1")).unwrap();
        assert!(verify_stage(&d, &m).is_err(), "a blob with two names");
        std::fs::remove_file(d.join("f/1")).unwrap();
        // a link in place of a blob, a wrong size, a link in place of the folder
        symlink(&other, d.join("f/1")).unwrap();
        assert!(verify_stage(&d, &m).is_err());
        std::fs::remove_file(d.join("f/1")).unwrap();
        std::fs::write(d.join("f/1"), b"thr").unwrap();
        assert!(verify_stage(&d, &m).is_err());
        std::fs::write(d.join("f/1"), b"three").unwrap();
        std::fs::rename(d.join("f"), d.join("g")).unwrap();
        symlink(d.join("g"), d.join("f")).unwrap();
        assert!(verify_stage(&d, &m).is_err());
        let _ = std::fs::remove_dir_all(&d);
        let _ = std::fs::remove_file(&other);
    }
}
