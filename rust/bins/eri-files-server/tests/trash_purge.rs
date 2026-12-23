// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
//! Deleting from the trash for good, over real HTTP: one entry, the whole trash, the role it needs, idempotency.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::Value;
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
const OP1: &str = "5a5a5a5a-0000-4000-8000-000000000001";
const OP2: &str = "5a5a5a5a-0000-4000-8000-000000000002";

fn trash_ids(s: &Srv) -> Vec<i64> {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .trash_list(sp.id)
        .unwrap()
        .into_iter()
        .map(|r| r.0)
        .collect()
}
fn trash_files(s: &Srv) -> usize {
    fn walk(d: &std::path::Path) -> usize {
        std::fs::read_dir(d).map_or(0, |rd| {
            rd.flatten()
                .map(|e| {
                    if e.path().is_dir() {
                        walk(&e.path())
                    } else {
                        1
                    }
                })
                .sum()
        })
    }
    walk(&s.dir.join("vol/.eri/trash"))
}
fn trash_it(s: &Srv, path: &str) -> i64 {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_delete(&sp, &rel(path), &Base::Any, &Actor::new("t"))
        .unwrap();
    trash_ids(s)[0]
}

#[test]
fn the_owner_deletes_one_entry_for_good_and_a_retry_with_the_same_op_id_answers_the_same() {
    let s = start(true);
    put_file(&s, "a.txt", b"aaa");
    put_file(&s, "b.txt", b"bbbb");
    let a = trash_it(&s, "a.txt");
    let _b = trash_it(&s, "b.txt");
    assert_eq!(trash_files(&s), 2);
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/trash/{a}?op_id={OP1}"),
        b"",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    let v = json_of(&r);
    assert_eq!(
        (v["removed"].as_i64(), v["bytes"].as_i64()),
        (Some(1), Some(3))
    );
    assert_eq!(trash_files(&s), 1);
    // the same retry: same answer, nothing else removed
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/trash/{a}?op_id={OP1}"),
        b"",
    );
    assert_eq!((r.status, json_of(&r)["removed"].as_i64()), (200, Some(1)));
    // the same id for another request is a 409; without an id a second delete is a 404
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/trash?op_id={OP1}"),
        b"",
    );
    assert_eq!(r.status, 409);
    assert_eq!(
        call(&s, &s.alice, "DELETE", &format!("{SP}/trash/{a}"), b"").status,
        404
    );
    assert_eq!(
        call(&s, &s.alice, "DELETE", &format!("{SP}/trash/99999"), b"").status,
        404
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("{SP}/trash/{a}?op_id=nope"),
            b""
        )
        .status,
        400
    );
    // it cannot be restored any more
    assert_eq!(
        call(
            &s,
            &s.alice,
            "POST",
            &format!("{SP}/trash/{a}/restore"),
            b""
        )
        .status,
        404
    );
    // the listing shows only the other one
    let t = json_of(&get(&s, &s.alice, &format!("{SP}/trash")));
    assert_eq!(t["trash"].as_array().unwrap().len(), 1);
}

#[test]
fn emptying_the_trash_is_idempotent_and_leaves_the_tree_and_the_versions_alone() {
    let s = start(true);
    put_file(&s, "keep.txt", b"one");
    put_file(&s, "keep.txt", b"two");
    put_file(&s, "x.txt", b"xx");
    put_file(&s, "y.txt", b"yyy");
    trash_it(&s, "x.txt");
    trash_it(&s, "y.txt");
    let sp = s.store.space("personal-alice").unwrap();
    let keep = s.store.lookup(sp.id, &rel("keep.txt")).unwrap().unwrap();
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/trash?op_id={OP2}"),
        b"",
    );
    assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
    let v = json_of(&r);
    assert_eq!(
        (v["removed"].as_i64(), v["bytes"].as_i64()),
        (Some(2), Some(5))
    );
    assert!(trash_ids(&s).is_empty());
    assert_eq!(trash_files(&s), 0);
    // new trash after the first call: the retry must not empty it
    put_file(&s, "z.txt", b"z");
    trash_it(&s, "z.txt");
    let r = call(
        &s,
        &s.alice,
        "DELETE",
        &format!("{SP}/trash?op_id={OP2}"),
        b"",
    );
    assert_eq!((r.status, json_of(&r)["removed"].as_i64()), (200, Some(2)));
    assert_eq!(trash_ids(&s).len(), 1);
    // without an id the trash is emptied again, and an empty trash is not an error
    assert_eq!(
        json_of(&call(&s, &s.alice, "DELETE", &format!("{SP}/trash"), b""))["removed"],
        1
    );
    assert_eq!(
        json_of(&call(&s, &s.alice, "DELETE", &format!("{SP}/trash"), b""))["removed"],
        0
    );
    // the live file and its version are intact
    assert_eq!(s.store.versions(keep.id).unwrap().len(), 1);
    assert!(s.store.lookup(sp.id, &rel("keep.txt")).unwrap().is_some());
    // the change feed still tells a client that is behind about the deletes
    let c = json_of(&get(
        &s,
        &s.alice,
        &format!("{SP}/changes?cursor=1.0&limit=100"),
    ));
    assert!(c.to_string().contains("x.txt"), "{c}");
}

#[test]
fn only_write_may_purge_and_nothing_outside_the_granted_folder_is_reachable() {
    let s = start(true);
    let pics = mkdir(&s, "Pics");
    let shared = mkdir(&s, "Shared");
    mkdir(&s, "Work");
    put_file(&s, "Pics/p.txt", b"p");
    put_file(&s, "Shared/d.txt", b"dd");
    put_file(&s, "Work/w.txt", b"www");
    grant(&s, &pics, "bob", Role::Read);
    grant(&s, &shared, "bob", Role::Write);
    let p = trash_it(&s, "Pics/p.txt");
    let d = trash_it(&s, "Shared/d.txt");
    let w = trash_it(&s, "Work/w.txt");
    // a stranger: the space does not exist for them
    assert_eq!(
        call(&s, &s.carol, "DELETE", &format!("{SP}/trash/{d}"), b"").status,
        404
    );
    assert_eq!(
        call(&s, &s.carol, "DELETE", &format!("{SP}/trash"), b"").status,
        404
    );
    // read folder: visible, so 403; outside: 404, exactly like an id that does not exist
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/trash/{p}"), b"").status,
        403
    );
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/trash/{w}"), b"").status,
        404
    );
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/trash/99999"), b"").status,
        404
    );
    assert_eq!(trash_ids(&s).len(), 3);
    // write folder: allowed
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/trash/{d}"), b"").status,
        200
    );
    assert_eq!(trash_ids(&s).len(), 2);
    // bob empties "the trash": only what he can write in, the rest is not touched and not counted
    let sp = s.store.space("personal-alice").unwrap();
    let d2 = {
        put_file(&s, "Shared/e.txt", b"e");
        s.store
            .commit_delete(&sp, &rel("Shared/e.txt"), &Base::Any, &Actor::new("t"))
            .unwrap();
        trash_ids(&s)[0]
    };
    let r = call(&s, &s.bob, "DELETE", &format!("{SP}/trash"), b"");
    assert_eq!(
        (r.status, json_of(&r)["removed"].as_i64()),
        (200, Some(1)),
        "{d2}"
    );
    let left = trash_ids(&s);
    assert!(left.contains(&p) && left.contains(&w) && left.len() == 2);
    // a reader of the whole space cannot purge at all
    s.store
        .set_member(sp.id, "alice", "bob", Role::Read, "alice")
        .unwrap();
    assert_eq!(
        call(&s, &s.bob, "DELETE", &format!("{SP}/trash/{w}"), b"").status,
        403
    );
    // the owner can empty the rest
    assert_eq!(
        json_of(&call(&s, &s.alice, "DELETE", &format!("{SP}/trash"), b""))["removed"],
        2
    );
}
