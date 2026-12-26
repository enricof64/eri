// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
//! Folder admin over real HTTP: a grant above `write` that may manage who else has the folder (docs/dev/eri-files-folder-sharing.md).
//! The effective role is the MAXIMUM over the space role and every grant on the folder or its ancestors.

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

const SP: &str = "/v1/files/personal-alice";

fn put_member(s: &Srv, who: &str, folder: &[u8; 16], member: &str, role: &str) -> httpc::Resp {
    call(
        s,
        who,
        "PUT",
        &format!("{SP}/items/{}/members/{member}", uid_str(folder)),
        json!({"role": role}).to_string().as_bytes(),
    )
}
fn del_member(s: &Srv, who: &str, folder: &[u8; 16], member: &str) -> httpc::Resp {
    call(
        s,
        who,
        "DELETE",
        &format!("{SP}/items/{}/members/{member}", uid_str(folder)),
        b"",
    )
}
fn list_members(s: &Srv, who: &str, folder: &[u8; 16]) -> httpc::Resp {
    get(s, who, &format!("{SP}/items/{}/members", uid_str(folder)))
}

#[test]
fn an_admin_of_a_folder_manages_its_members_and_those_of_the_folders_below() {
    let s = start(true);
    let top = mkdir(&s, "Top");
    let g = mkdir(&s, "Top/G");
    let sub = mkdir(&s, "Top/G/Sub");
    let side = mkdir(&s, "Top/Side");
    put_file(&s, "Top/G/Sub/f.txt", b"f");
    grant(&s, &g, "bob", Role::Admin);
    // at the folder and below it: list, grant (read, write, admin), revoke
    assert_eq!(list_members(&s, &s.bob, &g).status, 200);
    assert_eq!(put_member(&s, &s.bob, &g, "dave", "read").status, 200);
    assert_eq!(put_member(&s, &s.bob, &sub, "dave", "write").status, 200);
    assert_eq!(put_member(&s, &s.bob, &sub, "erin", "admin").status, 200);
    let sheet = json_of(&list_members(&s, &s.bob, &sub));
    let roles: Vec<(String, String)> = sheet["members"]
        .as_array()
        .unwrap()
        .iter()
        .map(|m| {
            (
                m["member"].as_str().unwrap().into(),
                m["role"].as_str().unwrap().into(),
            )
        })
        .collect();
    assert!(roles.contains(&("erin".into(), "admin".into())), "{sheet}");
    // the sheet of the folder shows what reaches it from the admin's own grant, and nothing from above it
    let inherited = sheet["inherited"].to_string();
    assert!(
        inherited.contains("bob") && !inherited.contains("Top\""),
        "{sheet}"
    );
    assert_eq!(del_member(&s, &s.bob, &sub, "dave").status, 204);
    // above and beside: not theirs (404, as for anybody who does not see it)
    assert_eq!(list_members(&s, &s.bob, &top).status, 404);
    assert_eq!(put_member(&s, &s.bob, &side, "dave", "read").status, 404);
    assert_eq!(del_member(&s, &s.bob, &side, "dave").status, 404);
    // an admin does not change their own access, and cannot give away what an ordinary person cannot
    assert_eq!(put_member(&s, &s.bob, &g, "bob", "read").status, 403);
    assert_eq!(del_member(&s, &s.bob, &g, "bob").status, 403);
    // a plain reader of the folder, even one the admin just made, cannot change grants
    grant(&s, &g, "carol", Role::Read);
    // (a person who holds nothing but folders does not even see the route: 404)
    assert_eq!(put_member(&s, &s.carol, &sub, "dave", "read").status, 404);
    let _ = side;
}

#[test]
fn the_role_is_the_maximum_over_the_space_and_all_ancestor_grants() {
    let s = start(true);
    let top = mkdir(&s, "Top");
    let g = mkdir(&s, "Top/G");
    let sub = mkdir(&s, "Top/G/Sub");
    let deep = mkdir(&s, "Top/G/Sub/Deep");
    // admin high, a lower direct grant of read changes nothing
    grant(&s, &g, "bob", Role::Admin);
    grant(&s, &sub, "bob", Role::Read);
    assert_eq!(put_member(&s, &s.bob, &deep, "dave", "write").status, 200);
    assert_eq!(put_member(&s, &s.bob, &sub, "dave", "write").status, 200);
    // and the file rights follow: write inside Deep, through the admin grant above
    assert_eq!(
        call(
            &s,
            &s.bob,
            "PUT",
            &format!("{SP}/content?path=Top/G/Sub/Deep/x.txt"),
            b"x"
        )
        .status,
        404,
        "a folder-only person addresses paths below a granted folder with root=, not from the space"
    );
    let r = call(
        &s,
        &s.bob,
        "PUT",
        &format!("{SP}/content?root={}&path=Sub/Deep/x.txt", uid_str(&g)),
        b"x",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    // an admin grant lower down does not give admin above it
    let s2 = start(true);
    mkdir(&s2, "Top");
    let g2 = mkdir(&s2, "Top/G");
    let sub2 = mkdir(&s2, "Top/G/Sub");
    grant(&s2, &sub2, "bob", Role::Admin);
    assert_eq!(put_member(&s2, &s2.bob, &sub2, "dave", "read").status, 200);
    assert_eq!(put_member(&s2, &s2.bob, &g2, "dave", "read").status, 404);
    let _ = top;
}

#[test]
fn a_space_member_with_a_folder_admin_grant_manages_only_that_folder() {
    let s = start(true);
    let g = mkdir(&s, "G");
    let h = mkdir(&s, "H");
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    // a reader of the space sees both folders: 403 on the one she does not administer, 200 on the other
    grant(&s, &g, "carol", Role::Admin);
    assert_eq!(put_member(&s, &s.carol, &g, "dave", "read").status, 200);
    assert_eq!(put_member(&s, &s.carol, &h, "dave", "read").status, 403);
    // the space members route stays the owner's alone
    assert_eq!(
        call(
            &s,
            &s.carol,
            "PUT",
            &format!("{SP}/members/dave"),
            br#"{"role":"read"}"#
        )
        .status,
        403
    );
    // a reader of the space cannot be given admin through the space routes, and a space role is never admin
    assert_eq!(
        call(
            &s,
            &s.alice,
            "PUT",
            &format!("{SP}/members/dave"),
            br#"{"role":"admin"}"#
        )
        .status,
        400
    );
    // the owner is unchanged: all the roles, all the folders
    assert_eq!(put_member(&s, &s.alice, &h, "dave", "admin").status, 200);
}

#[test]
fn with_the_switch_off_an_admin_grant_changes_nothing() {
    let s = start(true);
    mkdir(&s, "G");
    // with the switch off the routes do not exist, for the admin as for anybody
    let off = start(false);
    let g = mkdir(&off, "G");
    grant(&off, &g, "bob", Role::Admin);
    assert_eq!(put_member(&off, &off.bob, &g, "dave", "read").status, 404);
}

#[test]
fn the_shared_tab_says_admin_and_a_listed_admin_comes_back_as_admin() {
    let s = start(true);
    let g = mkdir(&s, "G");
    assert_eq!(put_member(&s, &s.alice, &g, "bob", "admin").status, 200);
    let sh = json_of(&get(&s, &s.bob, "/v1/files/shared"));
    assert_eq!(sh["with_me"][0]["role"], "admin", "{sh}");
    let by = json_of(&get(&s, &s.alice, "/v1/files/shared"));
    assert_eq!(by["by_me"][0]["members"][0]["role"], "admin", "{by}");
    // changing the role back is idempotent and drops the admin flag
    assert_eq!(put_member(&s, &s.alice, &g, "bob", "write").status, 200);
    assert_eq!(put_member(&s, &s.alice, &g, "bob", "write").status, 200);
    assert_eq!(
        json_of(&get(&s, &s.bob, "/v1/files/shared"))["with_me"][0]["role"],
        "write"
    );
    assert_eq!(put_member(&s, &s.bob, &g, "dave", "read").status, 404);
}

/// principal x route x position -> status, in `shared/authz-golden/files-folder-admin-routes.jsonl`.
#[test]
fn the_admin_route_matrix_matches_the_golden_file() {
    let s = start(true);
    mkdir(&s, "Top");
    let g = mkdir(&s, "Top/G");
    let inside = mkdir(&s, "Top/G/Sub");
    let beside = mkdir(&s, "Top/Side");
    let nothing = [9_u8; 16];
    let sp = s.store.space("personal-alice").unwrap();
    let above = s
        .store
        .lookup(sp.id, &rel("Top"))
        .unwrap()
        .map(|m| m.uid)
        .unwrap();
    s.store
        .set_member(sp.id, "alice", "carol", Role::Read, "alice")
        .unwrap();
    let principals: Vec<(&str, String, &str, Option<Role>, &str)> = vec![
        ("folder-admin", s.bob.clone(), "bob", Some(Role::Admin), "G"),
        ("folder-write", s.bob.clone(), "bob", Some(Role::Write), "G"),
        ("folder-read", s.bob.clone(), "bob", Some(Role::Read), "G"),
        (
            "admin-on-parent",
            s.bob.clone(),
            "bob",
            Some(Role::Admin),
            "Top",
        ),
        ("no-grant", s.bob.clone(), "bob", None, "G"),
        (
            "space-reader+folder-admin",
            s.carol.clone(),
            "carol",
            Some(Role::Admin),
            "G",
        ),
        ("space-reader", s.carol.clone(), "carol", None, "G"),
        ("owner", s.alice.clone(), "alice", None, "G"),
    ];
    let positions: Vec<(&str, [u8; 16])> = vec![
        ("at", g),
        ("inside", inside),
        ("above", above),
        ("beside", beside),
        ("nothing", nothing),
    ];
    let mut lines = Vec::new();
    for (label, tok, who, role, at) in &principals {
        for fld in [g, above] {
            s.store.remove_folder_member(sp.id, &fld, who).ok();
        }
        if let Some(r) = role {
            let f = if *at == "Top" { above } else { g };
            grant(&s, &f, who, *r);
        }
        for (pos, uid) in &positions {
            let u = uid_str(uid);
            let routes: Vec<(&str, String, Vec<u8>)> = vec![
                ("GET", format!("{SP}/items/{u}/members"), vec![]),
                (
                    "PUT",
                    format!("{SP}/items/{u}/members/dave"),
                    br#"{"role":"read"}"#.to_vec(),
                ),
                ("DELETE", format!("{SP}/items/{u}/members/dave"), vec![]),
            ];
            for (m, p, b) in routes {
                let r = call(&s, tok, m, &p, &b);
                lines.push(json!({"principal": label, "method": m, "route": p.replace(&u, "<id>"), "pos": pos, "status": r.status}).to_string());
            }
        }
    }
    let text = lines.join("\n") + "\n";
    let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/files-folder-admin-routes.jsonl");
    if std::env::var_os("ERI_FILES_GOLDEN_WRITE").is_some() {
        std::fs::write(&path, &text).unwrap();
    }
    let want = std::fs::read_to_string(&path).unwrap_or_default();
    assert_eq!(
        want, text,
        "stale: ERI_FILES_GOLDEN_WRITE=1 cargo test -p eri-files-server --test folder_admin"
    );
    // whatever the file says: only an admin on the chain (or the owner) is ever allowed to change a grant
    for l in text.lines() {
        let v: Value = serde_json::from_str(l).unwrap();
        if v["method"] != "GET" && v["status"].as_i64().is_some_and(|s| s < 300) {
            let ok = matches!(
                v["principal"].as_str().unwrap(),
                "folder-admin" | "admin-on-parent" | "space-reader+folder-admin" | "owner"
            );
            assert!(ok, "{l}");
        }
    }
}
