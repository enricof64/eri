// SPDX-License-Identifier: MPL-2.0
//! The C ABI driven as the Android job drives it: C strings in, JSON out, freed with `eri_sync_free_string`, against a REAL
//! eri-files-server running in this process. Names and bytes are invented.

use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use eri_sync_ffi::*;
use serde_json::{Value, json};
use std::ffi::{CStr, CString};
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicUsize, Ordering};

struct Srv {
    base: String,
    store: Arc<Store>,
    token: String,
    dir: PathBuf,
    _rt: tokio::runtime::Runtime,
}
impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn tmpdir(tag: &str) -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let p = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erifsync-{tag}-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed)
        ));
    let _ = std::fs::remove_dir_all(&p);
    std::fs::create_dir_all(&p).unwrap();
    p
}

fn start() -> Srv {
    let dir = tmpdir("srv");
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(&map, r#"{"alice@example.com":"alice"}"#).unwrap();
    let mapp = map.display().to_string();
    let cfg = Config::from_source(
        &[
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ][..],
    )
    .unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    store
        .add_space("personal-alice", "personal", "alice", "main", None)
        .unwrap();
    let token = eri_files_server::auth::new_token().unwrap();
    store.add_device("alice-laptop", "alice", &token).unwrap();
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    rt.spawn(async move {
        let _ = axum::serve(l, router(app, true)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        store,
        token,
        dir,
        _rt: rt,
    }
}

impl Srv {
    /// A write by "another device", through the same sealed API.
    fn put(&self, path: &str, data: &[u8]) {
        let sp = self.store.space("personal-alice").unwrap();
        let st = self.store.stage_path(&sp);
        std::fs::write(&st, data).unwrap();
        let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
        for n in 1..rel.len() {
            let _ = self
                .store
                .commit_mkdir(&sp, &rel[..n], &Actor::new("other")); // exists already: fine
        }
        self.store
            .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &Actor::new("other")))
            .unwrap();
    }
}

/// Call an export that returns a JSON string, parse it and free it.
fn call(p: *mut std::ffi::c_char) -> (Value, String) {
    assert!(!p.is_null());
    // SAFETY: `p` was just returned by the library, and is freed exactly once below.
    let text = unsafe { CStr::from_ptr(p) }.to_str().unwrap().to_owned();
    // SAFETY: as above.
    unsafe { eri_sync_free_string(p) };
    (serde_json::from_str(&text).unwrap(), text)
}

/// A file as it is when the engine finds it settled: the engine leaves a file written in the last seconds for the next pass.
fn write_old(p: &std::path::Path, data: &[u8]) {
    std::fs::write(p, data).unwrap();
    let f = std::fs::File::options().write(true).open(p).unwrap();
    f.set_modified(std::time::SystemTime::now() - std::time::Duration::from_secs(60))
        .unwrap();
}

fn pass(cfg: &Value) -> (Value, String) {
    let c = CString::new(cfg.to_string()).unwrap();
    // SAFETY: a valid NUL-terminated string.
    call(unsafe { eri_sync_pass(c.as_ptr()) })
}

/// Passes until the folder is in step, as the periodic job does (a pass that is "waiting" is not wrong: it asks to be run again).
fn until_idle(c: &Value) -> (Value, String) {
    for i in 0..30 {
        let (v, t) = pass(c);
        assert_eq!(v["ok"], json!(true), "{t}");
        if v["status"]["state"] == json!("idle") {
            return (v, t);
        }
        assert!(i < 29, "never in step: {t}");
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    unreachable!()
}

fn cfg(srv: &Srv, dir: &std::path::Path) -> Value {
    json!({"dir": dir.display().to_string(), "url": srv.base, "space": "personal-alice",
        "token": srv.token, "device": "alice-phone", "adopt": true})
}

#[test]
fn a_pass_sends_the_phone_files_and_brings_the_server_ones() {
    assert_eq!(eri_sync_abi_version(), ABI_VERSION);
    let srv = start();
    srv.put("from-laptop.txt", b"hello from the laptop");
    let dir = tmpdir("phone");
    write_old(&dir.join("invoice-alice.pdf"), b"%PDF invented");
    let (v, text) = until_idle(&cfg(&srv, &dir));
    assert_eq!(v["status"]["state"], json!("idle"));
    assert_eq!(
        std::fs::read(dir.join("from-laptop.txt")).unwrap(),
        b"hello from the laptop"
    );
    assert!(
        !text.contains(&srv.token),
        "the token must not leave: {text}"
    );
    // shared storage can be read by other apps: the folder keeps no copy of the token, and every pass still works (it is sent each time)
    let on_disk = std::fs::read_to_string(dir.join(".eri-sync").join("config.json")).unwrap();
    assert!(
        !on_disk.contains(&srv.token),
        "the token is not kept in the folder"
    );

    // the file of the phone is on the server now: a second device sees it
    let dir2 = tmpdir("phone2");
    let mut c2 = cfg(&srv, &dir2);
    c2["device"] = json!("alice-tablet");
    let (v2, t2) = until_idle(&c2);
    assert_eq!(v2["status"]["state"], json!("idle"), "{t2}");
    assert_eq!(
        std::fs::read(dir2.join("invoice-alice.pdf")).unwrap(),
        b"%PDF invented"
    );

    // a later pass keeps the history (adopt is ignored), takes a change, and status answers without a pass
    srv.put("second.txt", b"two");
    let (v3, t3) = until_idle(&cfg(&srv, &dir));
    assert_eq!(v3["status"]["state"], json!("idle"), "{t3}");
    assert_eq!(std::fs::read(dir.join("second.txt")).unwrap(), b"two");
    let d = CString::new(dir.display().to_string()).unwrap();
    // SAFETY: a valid NUL-terminated string.
    let (s, _) = call(unsafe { eri_sync_status(d.as_ptr()) });
    assert_eq!(s["ok"], json!(true));
    assert_eq!(s["status"]["state"], json!("idle"));
}

#[test]
fn a_folder_set_up_by_an_earlier_version_loses_its_stored_token_on_the_next_pass() {
    let srv = start();
    let dir = tmpdir("phone-old");
    let c = cfg(&srv, &dir);
    until_idle(&c);
    // what an earlier version left behind: the device token in clear in the folder's configuration
    let path = dir.join(".eri-sync").join("config.json");
    let mut cur: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    cur["token"] = json!(srv.token);
    cur.as_object_mut().unwrap().remove("token_external");
    std::fs::write(&path, cur.to_string()).unwrap();
    assert!(std::fs::read_to_string(&path).unwrap().contains(&srv.token));
    // the app sends the token on every pass: the next one works and scrubs the stored copy, no sign-in needed
    until_idle(&c);
    let after = std::fs::read_to_string(&path).unwrap();
    assert!(!after.contains(&srv.token), "the old copy is gone");
    // a pass without a token is refused (there is nothing stored to fall back on)
    let mut no_token = c.clone();
    no_token["token"] = json!("");
    let (v, _) = pass(&no_token);
    assert_eq!(v["error"]["code"], json!("bad_config"));
}

#[test]
fn state_outside_the_folder_leaves_the_phone_folder_clean() {
    let srv = start();
    srv.put("from-laptop.txt", b"hello from the laptop");
    let dir = tmpdir("phone-ext");
    let state = tmpdir("phone-ext-state");
    write_old(&dir.join("invoice-alice.pdf"), b"%PDF invented");
    let mut c = cfg(&srv, &dir);
    c["state_dir"] = json!(state.display().to_string());
    let (v, text) = until_idle(&c);
    assert_eq!(v["status"]["state"], json!("idle"), "{text}");
    let mut names: Vec<String> = std::fs::read_dir(&dir)
        .unwrap()
        .flatten()
        .map(|e| e.file_name().to_string_lossy().into_owned())
        .collect();
    names.sort();
    assert_eq!(
        names,
        ["from-laptop.txt", "invoice-alice.pdf"],
        "nothing of ours in the folder"
    );
    assert!(state.join("status.json").exists() && state.join("state.sqlite").exists());
    // the status of such a folder is read from its state folder
    let d = CString::new(state.display().to_string()).unwrap();
    // SAFETY: a valid NUL-terminated string.
    let (s, _) = call(unsafe { eri_sync_status(d.as_ptr()) });
    assert_eq!(s["status"]["state"], json!("idle"));
}

#[test]
fn one_folder_of_the_space_can_be_the_whole_session() {
    let srv = start();
    srv.put("Downloads/in-folder.txt", b"inside");
    srv.put("Elsewhere/other.txt", b"outside");
    let dir = tmpdir("phone-folder");
    let mut c = cfg(&srv, &dir);
    c["folder"] = json!("Downloads");
    let (v, text) = until_idle(&c);
    assert_eq!(v["status"]["state"], json!("idle"), "{text}");
    assert_eq!(std::fs::read(dir.join("in-folder.txt")).unwrap(), b"inside");
    assert!(!dir.join("other.txt").exists() && !dir.join("Elsewhere").exists());
    // a folder that is not there is a configuration error, not a sync of everything
    let mut c = cfg(&srv, &tmpdir("phone-nofolder"));
    c["folder"] = json!("Nope");
    let (v, _) = pass(&c);
    assert_eq!(v["error"]["code"], json!("bad_config"));
}

#[test]
fn a_mirror_sends_and_never_receives() {
    let srv = start();
    srv.put("from-laptop.txt", b"hello from the laptop");
    let dir = tmpdir("phone-mirror");
    write_old(&dir.join("camera-1.jpg"), b"invented picture");
    let mut c = cfg(&srv, &dir);
    c["direction"] = json!("upload-only");
    let (v, text) = until_idle(&c);
    assert_eq!(v["status"]["state"], json!("idle"), "{text}");
    assert_eq!(v["status"]["direction"], json!("upload-only"));
    assert!(!dir.join("from-laptop.txt").exists(), "nothing came back");
    let dir2 = tmpdir("phone-mirror2");
    let (_, t2) = until_idle(&cfg(&srv, &dir2));
    assert_eq!(
        std::fs::read(dir2.join("camera-1.jpg")).unwrap(),
        b"invented picture",
        "{t2}"
    );
    // an unknown word is a configuration error
    let mut c = cfg(&srv, &tmpdir("phone-mirror3"));
    c["direction"] = json!("sideways");
    let (v, _) = pass(&c);
    assert_eq!(v["error"]["code"], json!("bad_config"));
}

#[test]
fn a_server_that_does_not_answer_is_a_state_not_an_error() {
    let srv = start();
    let dir = tmpdir("phone-off");
    let mut c = cfg(&srv, &dir);
    c["url"] = json!("http://127.0.0.1:1");
    let (v, text) = pass(&c);
    assert_eq!(v["ok"], json!(true), "{text}");
    assert_eq!(v["converged"], json!(false));
    assert!(
        ["offline", "waiting"].contains(&v["status"]["state"].as_str().unwrap()),
        "{text}"
    );
}

#[test]
fn bad_input_is_an_error_json_and_never_a_crash_or_a_leak() {
    // unreadable text: the answer says where, and does not quote it (it could hold a token)
    let (v, text) = pass(&Value::String("erif_secretsecret".into()));
    assert_eq!(v["error"]["code"], json!("bad_argument"));
    assert!(!text.contains("erif_secretsecret"), "{text}");
    // missing fields
    let (v, _) =
        pass(&json!({"dir": "", "url": "http://x", "space": "s", "token": "t", "device": "d"}));
    assert_eq!(v["error"]["code"], json!("bad_config"));
    // a null pointer
    // SAFETY: null is allowed and answered with an error.
    let (v, _) = call(unsafe { eri_sync_pass(std::ptr::null()) });
    assert_eq!(v["error"]["code"], json!("bad_argument"));
    // freeing null is a no-op
    // SAFETY: null is allowed.
    unsafe { eri_sync_free_string(std::ptr::null_mut()) };
}

#[test]
fn a_folder_paired_with_one_space_refuses_another() {
    let srv = start();
    let dir = tmpdir("phone-pair");
    let (v, t) = pass(&cfg(&srv, &dir));
    assert_eq!(v["ok"], json!(true), "{t}");
    let mut other = cfg(&srv, &dir);
    other["space"] = json!("personal-bob");
    other["token"] = json!("erif_the_other_token");
    let (v, text) = pass(&other);
    assert_eq!(v["error"]["code"], json!("bad_config"), "{text}");
    assert!(!text.contains("erif_the_other_token"));
}

#[test]
fn the_header_declares_every_export() {
    let h = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/include/eri_sync.h"))
        .unwrap();
    for name in [
        "eri_sync_abi_version",
        "eri_sync_pass",
        "eri_sync_status",
        "eri_sync_free_string",
    ] {
        assert!(
            h.contains(&format!("{name}(")),
            "{name} is not in the header"
        );
    }
    let lib = std::fs::read_to_string(concat!(env!("CARGO_MANIFEST_DIR"), "/src/lib.rs")).unwrap();
    let exports = lib.matches("extern \"C\" fn eri_sync_").count();
    assert_eq!(
        exports, 4,
        "a new export needs a line in the header and in this test"
    );
}

#[test]
fn adopt_false_leaves_the_existing_files_alone_and_still_takes_new_ones() {
    let srv = start();
    let dir = tmpdir("phone-keep");
    write_old(&dir.join("old-invoice-alice.pdf"), b"%PDF old");
    let mut c = cfg(&srv, &dir);
    c["adopt"] = json!(false);
    let (v, t) = until_idle_or_waiting(&c);
    // what happened to the old file is written down by this test, whatever it is: it decides what the app may offer
    eprintln!("adopt=false first passes: {t}");
    assert_eq!(
        std::fs::read(dir.join("old-invoice-alice.pdf")).unwrap(),
        b"%PDF old",
        "never touched locally"
    );
    // a file that appears later is the person's new download: it goes up
    write_old(&dir.join("new-ticket-bob.pdf"), b"%PDF new");
    let (_, t2) = until_idle_or_waiting(&c);
    eprintln!("after a new file: {t2}");
    let dir2 = tmpdir("phone-keep-2");
    let mut c2 = cfg(&srv, &dir2);
    c2["device"] = json!("alice-tablet");
    let _ = until_idle(&c2);
    assert!(
        dir2.join("new-ticket-bob.pdf").exists(),
        "a new file reaches the other device"
    );
    let old_on_server = dir2.join("old-invoice-alice.pdf").exists();
    let st = &v["status"];
    eprintln!(
        "old file on server: {old_on_server}; quarantined: {}",
        st["quarantined"]
    );
    // Measured (the app depends on it): the old file is kept aside as `no_sync_history`, never sent, never deleted, and it is the ONLY
    // thing in quarantine. The app shows those as «kept here», not as «needs you».
    assert!(!old_on_server);
    let q = v["status"]["quarantined"].as_array().unwrap();
    assert_eq!(q.len(), 1, "{q:?}");
    assert_eq!(q[0]["why"], json!("no_sync_history"));
    assert_eq!(v["status"]["state"], json!("idle"));
}

/// Up to 30 passes, stopping at `idle` or when two passes in a row leave the same state (a folder that waits for a person).
fn until_idle_or_waiting(c: &Value) -> (Value, String) {
    let mut last = (Value::Null, String::new());
    for _ in 0..30 {
        let (v, t) = pass(c);
        assert_eq!(v["ok"], json!(true), "{t}");
        let done = v["status"]["state"] == json!("idle");
        last = (v, t);
        if done {
            break;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    last
}
