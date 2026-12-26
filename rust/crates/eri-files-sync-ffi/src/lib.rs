// SPDX-License-Identifier: MPL-2.0
//! The C ABI of the provider-side sync core (`docs/dev/eri-files-file-provider.md`, header `include/eri_files_sync.h`).
//!
//! Rules of the boundary:
//!
//! * Every export takes plain C values and returns a JSON string the caller frees with `eri_fs_free_string`.
//! * Every export is wrapped in `catch_unwind`: a panic becomes `{"error":{"code":"internal"}}`, never an unwind
//!   across the C frame.
//! * A handle is a number looked up in a registry, not a pointer: a closed or invented handle is an error, never UB.
//! * The index is behind a `Mutex` (SQLite connections are not `Sync` and the system calls an extension from several
//!   threads). The network transport is NOT shared: each fetch or refresh builds its own (one connection per request
//!   anyway), so a long download does not hold up an enumeration.
//! * The token lives in the handle only, and is scrubbed from every message that leaves.
//!
//! This is the only file of the crate with `unsafe`.

use eri_files_sync::fetch::{FetchErr, fetch_to};
use eri_files_sync::index::{ChangeKind, Index};
use eri_files_sync::mirror::refresh;
use eri_sync_core::transport::TErr;
use eri_sync_core::types::{RItem, Rid};
use eri_sync_fs::http::HttpTransport;
use serde_json::{Value, json};
use std::collections::HashMap;
use std::ffi::{CStr, CString, c_char};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock};

/// Bumped on any incompatible change of the header.
pub const ABI_VERSION: u32 = 1;

struct Fail {
    code: &'static str,
    msg: String,
}
fn fail(code: &'static str, msg: impl Into<String>) -> Fail {
    Fail {
        code,
        msg: msg.into(),
    }
}

struct Inner {
    ix: Mutex<Index>,
    server: String,
    space: String,
    token: String,
    ca_pem: Option<Vec<u8>>,
}

impl Inner {
    fn transport(&self) -> Result<HttpTransport, Fail> {
        let t = HttpTransport::new(&self.server, &self.space, &self.token)
            .map_err(|e| fail("bad_config", e))?;
        match &self.ca_pem {
            Some(pem) => t.with_ca_pem(pem).map_err(|e| fail("bad_config", e)),
            None => Ok(t),
        }
    }
    fn index(&self) -> MutexGuard<'_, Index> {
        self.ix.lock().unwrap_or_else(|e| e.into_inner())
    }
    fn scrub(&self, s: &str) -> String {
        scrub(s, &self.token)
    }
}

fn scrub(s: &str, token: &str) -> String {
    if token.is_empty() {
        s.to_owned()
    } else {
        s.replace(token, "***")
    }
}

type Registry = Mutex<HashMap<u64, Arc<Inner>>>;
fn registry() -> &'static Registry {
    static R: OnceLock<Registry> = OnceLock::new();
    R.get_or_init(|| Mutex::new(HashMap::new()))
}
static NEXT: AtomicU64 = AtomicU64::new(1);

fn handle(h: u64) -> Result<Arc<Inner>, Fail> {
    registry()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(&h)
        .cloned()
        .ok_or_else(|| fail("bad_handle", "unknown or closed handle"))
}

/// A `*const c_char` argument as `&str`.
///
/// # Safety
/// `p` is null or points to a NUL-terminated string valid for the duration of the call (the header's contract).
unsafe fn arg<'a>(p: *const c_char, what: &str) -> Result<&'a str, Fail> {
    if p.is_null() {
        return Err(fail("bad_argument", format!("{what} is null")));
    }
    // SAFETY: non-null, and the caller guarantees a valid NUL-terminated string (see the function's contract).
    unsafe { CStr::from_ptr(p) }
        .to_str()
        .map_err(|_| fail("bad_argument", format!("{what} is not UTF-8")))
}

fn to_c(v: Value) -> *mut c_char {
    // serde_json escapes control characters, so the text holds no NUL.
    CString::new(v.to_string())
        .unwrap_or_else(|_| {
            c"{\"error\":{\"code\":\"internal\",\"message\":\"nul in output\"}}".to_owned()
        })
        .into_raw()
}

fn error_json(f: &Fail) -> Value {
    json!({"error": {"code": f.code, "message": f.msg}})
}

/// Run `f`, turning errors and panics into the error JSON.
fn guard(f: impl FnOnce() -> Result<Value, Fail>) -> *mut c_char {
    match catch_unwind(AssertUnwindSafe(f)) {
        Ok(Ok(mut v)) => {
            if let Some(o) = v.as_object_mut() {
                o.insert("ok".into(), Value::Bool(true));
            }
            to_c(v)
        }
        Ok(Err(f)) => to_c(error_json(&f)),
        Err(_) => to_c(error_json(&fail("internal", "panic"))),
    }
}

fn item_json(it: &RItem) -> Value {
    json!({
        "id": it.id.0,
        "parent": it.parent.as_ref().map(|p| p.0.clone()),
        "name": it.name,
        "is_dir": it.is_dir,
        "size": it.size,
        "hash": it.hash.map(|h| h.hex()),
        "content_version": it.content_rev,
        "metadata_version": it.place_rev,
        "etag": it.etag,
    })
}

/// "root" is the File Provider `.rootContainer`; any other string is a server item id.
fn resolve(ix: &Index, id: &str) -> Result<Rid, Fail> {
    if id == "root" {
        ix.root()
            .ok_or_else(|| fail("not_found", "no listing yet: call refresh first"))
    } else {
        Ok(Rid(id.to_owned()))
    }
}

/// The space root has no row of its own in the index: it is described here.
fn lookup(ix: &Index, id: &str) -> Result<RItem, Fail> {
    let rid = resolve(ix, id)?;
    if let Some(it) = ix.get(&rid) {
        return Ok(it);
    }
    if ix.root().as_ref() == Some(&rid) {
        return Ok(RItem {
            id: rid,
            parent: None,
            name: String::new(),
            is_dir: true,
            hash: None,
            size: 0,
            content_rev: 0,
            place_rev: 0,
            dir_rev: 0,
            etag: String::new(),
        });
    }
    Err(fail("not_found", "no such item"))
}

fn terr(inner: &Inner, e: &TErr) -> Fail {
    let msg = inner.scrub(&format!("{e:?}"));
    match e {
        TErr::NotFound => fail("not_found", msg),
        TErr::Net(_) => fail("offline", msg),
        TErr::Forbidden => fail("forbidden", msg),
        TErr::NoSpace => fail("io", msg),
        _ => fail("transport", msg),
    }
}

/// Version of the ABI.
#[unsafe(no_mangle)]
pub extern "C" fn eri_fs_abi_version() -> u32 {
    ABI_VERSION
}

/// Open (or create) the index and keep the connection settings. See the header for the config.
///
/// # Safety
/// `config_json` is null or a valid NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_fs_open(config_json: *const c_char) -> *mut c_char {
    // SAFETY: forwarded contract.
    let text = unsafe { arg(config_json, "config_json") };
    guard(|| {
        let text = text?;
        let cfg: Value = serde_json::from_str(text).map_err(|_| fail("bad_config", "not JSON"))?;
        let s = |k: &str| -> Result<String, Fail> {
            cfg.get(k)
                .and_then(Value::as_str)
                .map(str::to_owned)
                .ok_or_else(|| fail("bad_config", format!("`{k}` is required")))
        };
        let (server, space, token, index_path) =
            (s("server")?, s("space")?, s("token")?, s("index_path")?);
        let ca_pem = match cfg.get("ca_pem_file").and_then(Value::as_str) {
            Some(p) => Some(
                std::fs::read(p)
                    .map_err(|e| fail("bad_config", scrub(&format!("ca_pem_file: {e}"), &token)))?,
            ),
            None => None,
        };
        let ix =
            Index::open(&PathBuf::from(index_path)).map_err(|e| fail("io", scrub(&e, &token)))?;
        let inner = Inner {
            ix: Mutex::new(ix),
            server,
            space,
            token,
            ca_pem,
        };
        // Reject a bad address now rather than at the first refresh.
        inner.transport()?;
        let h = NEXT.fetch_add(1, Ordering::Relaxed);
        registry()
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(h, Arc::new(inner));
        Ok(json!({ "handle": h }))
    })
}

/// Bring the index up to date from the server.
#[unsafe(no_mangle)]
pub extern "C" fn eri_fs_refresh(h: u64) -> *mut c_char {
    guard(|| {
        let inner = handle(h)?;
        let mut t = inner.transport()?;
        let ix = inner.index();
        let r = refresh(&ix, &mut t).map_err(|e| {
            let code = if e.contains("Net(") {
                "offline"
            } else if e.contains("Forbidden") {
                "forbidden"
            } else {
                "transport"
            };
            fail(code, inner.scrub(&e))
        })?;
        Ok(
            json!({"full": r.full, "upserts": r.upserts, "removed": r.removed, "anchor": ix.anchor()}),
        )
    })
}

/// One item (or `"root"`).
///
/// # Safety
/// `id` is null or a valid NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_fs_item(h: u64, id: *const c_char) -> *mut c_char {
    // SAFETY: forwarded contract.
    let id = unsafe { arg(id, "id") };
    guard(|| {
        let inner = handle(h)?;
        let ix = inner.index();
        Ok(json!({ "item": item_json(&lookup(&ix, id?)?) }))
    })
}

/// A page of the children of a folder.
///
/// # Safety
/// `id` is null or a valid NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_fs_children(
    h: u64,
    id: *const c_char,
    offset: u64,
    limit: u64,
) -> *mut c_char {
    // SAFETY: forwarded contract.
    let id = unsafe { arg(id, "id") };
    guard(|| {
        let inner = handle(h)?;
        let ix = inner.index();
        let folder = lookup(&ix, id?)?;
        if !folder.is_dir {
            return Err(fail("not_found", "not a folder"));
        }
        let all = ix.children(&folder.id);
        let page: Vec<Value> = all
            .iter()
            .skip(usize::try_from(offset).unwrap_or(usize::MAX))
            .take(usize::try_from(limit).unwrap_or(usize::MAX))
            .map(item_json)
            .collect();
        Ok(json!({"items": page, "total": all.len()}))
    })
}

/// The anchor now.
#[unsafe(no_mangle)]
pub extern "C" fn eri_fs_current_anchor(h: u64) -> *mut c_char {
    guard(|| {
        let inner = handle(h)?;
        Ok(json!({ "anchor": inner.index().anchor() }))
    })
}

/// What changed after `anchor`, or "expired".
#[unsafe(no_mangle)]
pub extern "C" fn eri_fs_changes_since(h: u64, anchor: i64) -> *mut c_char {
    guard(|| {
        let inner = handle(h)?;
        let ix = inner.index();
        Ok(match ix.changes_since(anchor) {
            None => json!({"expired": true}),
            Some((list, head)) => json!({
                "expired": false,
                "anchor": head,
                "changes": list.iter().map(|(id, k)| json!({
                    "id": id.0,
                    "kind": if *k == ChangeKind::Delete { "delete" } else { "upsert" },
                })).collect::<Vec<_>>(),
            }),
        })
    })
}

/// Download one file to `dest_path`, verified and installed atomically.
///
/// # Safety
/// `id` and `dest_path` are null or valid NUL-terminated strings.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_fs_fetch(
    h: u64,
    id: *const c_char,
    dest_path: *const c_char,
) -> *mut c_char {
    // SAFETY: forwarded contract.
    let (id, dest) = unsafe { (arg(id, "id"), arg(dest_path, "dest_path")) };
    guard(|| {
        let inner = handle(h)?;
        let (id, dest) = (id?, dest?);
        // The index lock is held only to read the item: the download runs without it.
        let it = {
            let ix = inner.index();
            lookup(&ix, id)?
        };
        if it.is_dir {
            return Err(fail("not_a_file", "a folder has no content"));
        }
        let mut t = inner.transport()?;
        match fetch_to(&mut t, &it, Path::new(dest)) {
            Ok(hash) => Ok(json!({"hash": hash.hex(), "size": it.size})),
            Err(FetchErr::Changed) => Err(fail("changed", "the item changed while it was fetched")),
            Err(FetchErr::Transport(e)) => Err(terr(&inner, &e)),
            Err(FetchErr::Io(e)) => Err(fail("io", inner.scrub(&e))),
        }
    })
}

/// Release a handle.
#[unsafe(no_mangle)]
pub extern "C" fn eri_fs_close(h: u64) -> *mut c_char {
    guard(|| {
        registry()
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(&h);
        Ok(json!({}))
    })
}

/// Release a string returned by any export.
///
/// # Safety
/// `s` is null or a pointer returned by this library and not yet freed.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn eri_fs_free_string(s: *mut c_char) {
    if !s.is_null() {
        // SAFETY: it came from `CString::into_raw` in `to_c` and is freed once (the header's contract).
        drop(unsafe { CString::from_raw(s) });
    }
}
