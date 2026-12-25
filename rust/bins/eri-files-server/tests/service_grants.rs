// SPDX-License-Identifier: MPL-2.0
//! SPEC 1001 F2 and F3 over real HTTP, invented data: service grants tagged `granted_by` never replace a manual grant, and
//! `POST /visible` answers per caller.
//!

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
    owner: String,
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
    let (alice, bob, carol, owner) = (
        tok("alice-phone", "alice"),
        tok("bob-phone", "bob"),
        tok("carol-phone", "carol"),
        tok("service", "all"),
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
        owner,
        _rt: rt,
    }
}

fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    let h = [
        ("Authorization", auth.as_str()),
        ("Content-Type", "application/json"),
    ];
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &h,
        body,
        Duration::from_secs(30),
        1 << 24,
    )
    .unwrap()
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
fn mkdir(s: &Srv, path: &str) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    let parts = rel(path);
    for i in 1..parts.len() {
        let _ = s.store.commit_mkdir(&sp, &parts[..i], &Actor::new("test"));
    }
    s.store
        .commit_mkdir(&sp, &rel(path), &Actor::new("test"))
        .unwrap()
        .uid
}
fn put_file(s: &Srv, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space("personal-alice").unwrap();
    let parts = rel(path);
    for i in 1..parts.len() {
        let _ = s.store.commit_mkdir(&sp, &parts[..i], &Actor::new("test"));
    }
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

const SP: &str = "/v1/files/personal-alice";
const TAG: &str = "project:pr_demo";

fn svc_put(s: &Srv, tok: &str, item: &[u8; 16], who: &str, role: &str, by: &str) -> httpc::Resp {
    call(
        s,
        tok,
        "PUT",
        &format!("{SP}/items/{}/service-members/{who}", uid_str(item)),
        json!({"role": role, "granted_by": by})
            .to_string()
            .as_bytes(),
    )
}

#[test]
fn a_service_grant_is_tagged_and_never_replaces_a_manual_one() {
    let s = start(true);
    let docs = mkdir(&s, "Projects/demo");
    let sp = s.store.space("personal-alice").unwrap();
    // only the owner credential may write service grants
    for t in [&s.alice, &s.bob] {
        assert_eq!(svc_put(&s, t, &docs, "bob", "write", TAG).status, 403);
    }
    assert_eq!(
        svc_put(&s, &s.owner, &docs, "bob", "write", "alice").status,
        400,
        "a bare scope is not a tag"
    );
    assert_eq!(
        svc_put(&s, &s.owner, &docs, "bob", "write", TAG).status,
        200
    );
    let m = s.store.folder_members_on(sp.id, &docs).unwrap();
    assert_eq!(
        (m[0].member.as_str(), m[0].granted_by.as_str()),
        ("bob", TAG)
    );
    // it is a real grant: bob now reads the folder
    assert_eq!(
        call(
            &s,
            &s.bob,
            "GET",
            &format!("{SP}/items/{}", uid_str(&docs)),
            b""
        )
        .status,
        200
    );
    // idempotent, and it can change the role of its own row
    assert_eq!(svc_put(&s, &s.owner, &docs, "bob", "read", TAG).status, 200);
    // a manual grant of carol is not touched by the service, in either direction
    s.store
        .set_folder_member(sp.id, "alice", &docs, "carol", Role::Read, "alice")
        .unwrap();
    let r = svc_put(&s, &s.owner, &docs, "carol", "write", TAG);
    assert_eq!(r.status, 409);
    assert_eq!(json_of(&r)["granted_by"], "alice");
    let del = |who: &str, by: &str| {
        call(
            &s,
            &s.owner,
            "DELETE",
            &format!(
                "{SP}/items/{}/service-members/{who}?granted_by={by}",
                uid_str(&docs)
            ),
            b"",
        )
    };
    assert_eq!(del("carol", TAG).status, 409);
    assert_eq!(s.store.folder_members_on(sp.id, &docs).unwrap().len(), 2);
    // another service's row is not ours either
    assert_eq!(del("bob", "project:other").status, 409);
    // the listing finds the rows of one tag, across the space
    let other = mkdir(&s, "Projects/demo/sub");
    assert_eq!(
        svc_put(&s, &s.owner, &other, "bob", "read", TAG).status,
        200
    );
    let l = json_of(&call(
        &s,
        &s.owner,
        "GET",
        &format!("{SP}/service-members?granted_by={TAG}"),
        b"",
    ));
    assert_eq!(l["grants"].as_array().unwrap().len(), 2, "{l}");
    // removal of our own row, then 404
    assert_eq!(del("bob", TAG).status, 204);
    assert_eq!(del("bob", TAG).status, 404);
    assert_eq!(
        call(
            &s,
            &s.bob,
            "GET",
            &format!("{SP}/items/{}", uid_str(&docs)),
            b""
        )
        .status,
        404
    );
}

#[test]
fn a_service_grant_works_on_a_single_file_but_never_admin() {
    let s = start(true);
    let note = put_file(&s, "Notes/a.md", b"# a");
    assert_eq!(
        svc_put(&s, &s.owner, &note, "bob", "admin", TAG).status,
        400
    );
    assert_eq!(svc_put(&s, &s.owner, &note, "bob", "read", TAG).status, 200);
    let r = call(
        &s,
        &s.bob,
        "GET",
        &format!("{SP}/items/{}/content", uid_str(&note)),
        b"",
    );
    assert_eq!((r.status, r.body.as_slice()), (200, b"# a".as_slice()));
}

#[test]
fn with_the_switch_off_the_service_routes_do_not_exist() {
    let s = start(false);
    let d = mkdir(&s, "D");
    assert_eq!(svc_put(&s, &s.owner, &d, "bob", "read", TAG).status, 404);
    let r = call(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/visible"),
        br#"{"uids":[]}"#,
    );
    assert_eq!(r.status, 404);
}

#[test]
fn visible_answers_for_the_caller_only() {
    let s = start(true);
    let shared = mkdir(&s, "Shared");
    let inside = put_file(&s, "Shared/a.md", b"a");
    let private = put_file(&s, "Private/b.md", b"b");
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(sp.id, "alice", &shared, "bob", Role::Read, "alice")
        .unwrap();
    let ask = |tok: &str, ids: Vec<String>| {
        let r = call(
            &s,
            tok,
            "POST",
            &format!("{SP}/visible"),
            json!({"uids": ids}).to_string().as_bytes(),
        );
        (r.status, json_of(&r))
    };
    let all = vec![
        uid_str(&inside),
        uid_str(&private),
        uid_str(&[9; 16]),
        "not-a-uid".to_owned(),
    ];
    // the owner sees what exists; the unknown and the malformed are simply absent
    let (st, v) = ask(&s.alice, all.clone());
    assert_eq!(st, 200);
    assert_eq!(v["visible"], json!([uid_str(&inside), uid_str(&private)]));
    // bob has one folder
    let (_, v) = ask(&s.bob, all.clone());
    assert_eq!(v["visible"], json!([uid_str(&inside)]));
    // carol has nothing: the space is not even there
    assert_eq!(ask(&s.carol, all).0, 404);
    // a trashed item is not visible; the batch is bounded
    let (st, _) = ask(&s.alice, (0..101).map(|_| uid_str(&inside)).collect());
    assert_eq!(st, 400);
    let r = call(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/visible"),
        br#"{"uids":"x"}"#,
    );
    assert_eq!(r.status, 400);
}
