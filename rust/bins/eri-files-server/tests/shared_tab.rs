// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
//! `GET /v1/files/shared` edge cases: the one-call Shared tab (docs/dev/eri-files-folder-sharing.md).

//!
//! The grants are written straight into the store here: the routes that manage them are tested with the routes themselves.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

struct Srv {
    base: String,
    store: Arc<Store>,
    dir: PathBuf,
    alice: String,
    bob: String,
    carol: String,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start(sharing: bool) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-fs-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let mut env = vec![
        ("ERI_FILES_VOLUMES", vol.as_str()),
        ("ERI_FILES_RESERVE_MB", "0"),
    ];
    if sharing {
        env.push(("ERI_FILES_FOLDER_SHARING", "1"));
    }
    let cfg = Config::from_source(&env[..]).unwrap();
    let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
    for (n, scope) in [("personal-alice", "alice"), ("personal-bob", "bob")] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob, carol) = (
        tok("alice-phone", "alice"),
        tok("bob-phone", "bob"),
        tok("carol-phone", "carol"),
    );
    let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    rt.spawn(async move {
        let _ = axum::serve(l, router(a2, true)).await;
    });
    Srv {
        base: format!("http://{addr}"),
        store,
        dir,
        alice,
        bob,
        carol,
        _rt: rt,
    }
}

fn call_h(
    s: &Srv,
    tok: &str,
    method: &str,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let mut h = vec![
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
    ];
    h.extend_from_slice(extra);
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    call_h(s, tok, method, path, body, &[])
}
fn get(s: &Srv, tok: &str, path: &str) -> httpc::Resp {
    call(s, tok, "GET", path, b"")
}
fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn rel(p: &str) -> Vec<String> {
    p.split('/')
        .filter(|c| !c.is_empty())
        .map(str::to_owned)
        .collect()
}
fn put_file(s: &Srv, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    s.store
        .commit_put(
            &sp,
            &rel(path),
            &st,
            &Put::new(&Base::Any, &Actor::new("test")),
        )
        .unwrap()
        .uid
}
fn mkdir(s: &Srv, path: &str) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_mkdir(&sp, &rel(path), &Actor::new("test"))
        .unwrap()
        .uid
}
fn uid_str(u: &[u8; 16]) -> String {
    let h = eri_files_core::model::hex(u);
    format!(
        "{}-{}-{}-{}-{}",
        &h[..8],
        &h[8..12],
        &h[12..16],
        &h[16..20],
        &h[20..]
    )
}
fn grant(s: &Srv, folder: &[u8; 16], who: &str, role: Role) {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(sp.id, "alice", folder, who, role, "alice")
        .unwrap();
}
fn ungrant(s: &Srv, folder: &[u8; 16], who: &str) {
    let sp = s.store.space("personal-alice").unwrap();
    assert!(s.store.remove_folder_member(sp.id, folder, who).unwrap());
}

fn shared(s: &Srv, tok: &str) -> Value {
    let r = get(s, tok, "/v1/files/shared");
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    json_of(&r)
}
fn by_name<'a>(v: &'a Value, key: &str, name: &str) -> Vec<&'a Value> {
    v[key]
        .as_array()
        .unwrap()
        .iter()
        .filter(|x| x["name"] == name)
        .collect()
}

#[test]
fn nothing_shared_is_two_empty_lists_and_no_token_is_a_401() {
    let s = start(true);
    mkdir(&s, "Pics");
    for tok in [&s.alice, &s.bob, &s.carol] {
        let v = shared(&s, tok);
        assert_eq!(v["with_me"], json!([]), "{v}");
        assert_eq!(v["by_me"], json!([]), "{v}");
    }
    assert_eq!(call(&s, "", "GET", "/v1/files/shared", b"").status, 401);
    assert_eq!(
        call(&s, "not-a-token", "GET", "/v1/files/shared", b"").status,
        401
    );
}

#[test]
fn nested_grants_are_one_entry_at_the_topmost_folder_and_the_role_is_the_one_there() {
    let s = start(true);
    let a = mkdir(&s, "A");
    let b = mkdir(&s, "A/B");
    mkdir(&s, "A/B/C");
    grant(&s, &a, "bob", Role::Read);
    grant(&s, &b, "bob", Role::Write);
    let v = shared(&s, &s.bob);
    assert_eq!(v["with_me"].as_array().unwrap().len(), 1, "{v}");
    assert_eq!(v["with_me"][0]["name"], "A");
    assert_eq!(v["with_me"][0]["role"], "read");
    // the owner lists both grants, each under its own folder
    let o = shared(&s, &s.alice);
    assert_eq!(o["by_me"].as_array().unwrap().len(), 2, "{o}");
    // only the lower grant: it is its own root
    ungrant(&s, &a, "bob");
    let v = shared(&s, &s.bob);
    assert_eq!(v["with_me"].as_array().unwrap().len(), 1);
    assert_eq!(v["with_me"][0]["name"], "B");
    assert_eq!(v["with_me"][0]["role"], "write");
}

#[test]
fn rename_and_move_keep_the_entry_and_show_the_new_name() {
    let s = start(true);
    let sp = s.store.space("personal-alice").unwrap();
    let a = mkdir(&s, "A");
    mkdir(&s, "Dest");
    grant(&s, &a, "bob", Role::Read);
    let act = Actor::new("t");
    s.store
        .commit_move(&sp, &rel("A"), &rel("Dest/A2"), false, &Base::Any, &act)
        .unwrap();
    let v = shared(&s, &s.bob);
    assert_eq!(v["with_me"].as_array().unwrap().len(), 1, "{v}");
    assert_eq!(v["with_me"][0]["name"], "A2");
    assert_eq!(v["with_me"][0]["item"], json!(uid_str(&a)));
    let o = shared(&s, &s.alice);
    assert_eq!(by_name(&o, "by_me", "A2").len(), 1, "{o}");
}

#[test]
fn a_deleted_folder_leaves_both_lists_and_a_restore_does_not_bring_the_grant_back() {
    let s = start(true);
    let sp = s.store.space("personal-alice").unwrap();
    let a = mkdir(&s, "A");
    grant(&s, &a, "bob", Role::Write);
    s.store
        .commit_delete(&sp, &rel("A"), &Base::Any, &Actor::new("t"))
        .unwrap();
    for tok in [&s.alice, &s.bob] {
        let v = shared(&s, tok);
        assert_eq!(v["with_me"], json!([]), "{v}");
        assert_eq!(v["by_me"], json!([]), "{v}");
    }
    let (tid, ..) = s.store.trash_list(sp.id).unwrap().remove(0);
    s.store.restore_trash(&sp, tid, &Actor::new("t")).unwrap();
    let v = shared(&s, &s.bob);
    assert_eq!(v["with_me"], json!([]), "{v}");
}

#[test]
fn a_space_member_with_a_folder_grant_sees_the_space_and_the_folder_with_the_higher_role() {
    let s = start(true);
    let sp = s.store.space("personal-alice").unwrap();
    let a = mkdir(&s, "A");
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    grant(&s, &a, "carol", Role::Write);
    let v = shared(&s, &s.carol);
    let w = v["with_me"].as_array().unwrap();
    assert_eq!(w.len(), 2, "{v}");
    let sp_e = w.iter().find(|x| x["kind"] == "space").unwrap();
    assert_eq!(
        (sp_e["role"].as_str(), sp_e["item"].is_null()),
        (Some("read"), true)
    );
    let f = w.iter().find(|x| x["kind"] == "folder").unwrap();
    assert_eq!(f["role"], "write");
    assert_eq!(f["owner"], "alice");
}

#[test]
fn what_i_gave_groups_the_people_per_folder_and_never_shows_what_belongs_to_somebody_else() {
    let s = start(true);
    let a = mkdir(&s, "A");
    grant(&s, &a, "bob", Role::Read);
    grant(&s, &a, "carol", Role::Write);
    let o = shared(&s, &s.alice);
    let e = by_name(&o, "by_me", "A");
    assert_eq!(e.len(), 1, "{o}");
    let ms = e[0]["members"].as_array().unwrap();
    assert_eq!(ms.len(), 2);
    assert_eq!(
        (ms[0]["member"].as_str(), ms[1]["member"].as_str()),
        (Some("bob"), Some("carol"))
    );
    // bob owns a space of his own: nothing of alice's grants appears in his by_me, nor his in hers
    let sp = s.store.space("personal-bob").unwrap();
    let bf = s
        .store
        .commit_mkdir(&sp, &rel("Mine"), &Actor::new("t"))
        .unwrap()
        .uid;
    s.store
        .set_folder_member(sp.id, "bob", &bf, "carol", Role::Read, "bob")
        .unwrap();
    let b = shared(&s, &s.bob);
    assert_eq!(b["by_me"].as_array().unwrap().len(), 1, "{b}");
    assert_eq!(b["by_me"][0]["name"], "Mine");
    assert!(!b["by_me"].to_string().contains("alice"));
    let o = shared(&s, &s.alice);
    assert!(!o.to_string().contains("Mine"), "{o}");
    // carol sees both folders, each with its owner
    let c = shared(&s, &s.carol);
    assert_eq!(c["with_me"].as_array().unwrap().len(), 2, "{c}");
    assert!(
        c["with_me"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["owner"] == "bob" && x["name"] == "Mine")
    );
}

#[test]
fn a_member_removed_leaves_the_tab_at_once_and_the_switch_off_hides_the_route() {
    let s = start(true);
    let a = mkdir(&s, "A");
    grant(&s, &a, "bob", Role::Read);
    assert_eq!(shared(&s, &s.bob)["with_me"].as_array().unwrap().len(), 1);
    ungrant(&s, &a, "bob");
    assert_eq!(shared(&s, &s.bob)["with_me"], json!([]));
    assert_eq!(shared(&s, &s.alice)["by_me"], json!([]));
    let off = start(false);
    assert_eq!(get(&off, &off.alice, "/v1/files/shared").status, 404);
}
