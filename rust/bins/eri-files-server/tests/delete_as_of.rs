// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
//! Deleting a folder "as of" the state the caller has seen, over real HTTP: nothing added or changed after that point is swept into the
//! trash, the answer names the changed items (ids and a count only), an old or forged position is refused, a retry is idempotent.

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

/// The journal position of the space now, as the `cursor` a client would hold.
fn cursor(s: &Srv) -> String {
    let r = get(s, &s.alice, &format!("{SP}/changes?cursor=1.0&limit=1"));
    let j = json_of(&r);
    format!(
        "{}.{}",
        j["epoch"].as_i64().unwrap(),
        j["head"].as_i64().unwrap()
    )
}
fn delete(s: &Srv, tok: &str, path: &str, extra: Value) -> Value {
    let mut op = serde_json::json!({"op": "delete", "path": path});
    for (k, v) in extra.as_object().unwrap() {
        op[k] = v.clone();
    }
    let r = call(
        s,
        tok,
        "POST",
        &format!("{SP}/ops"),
        serde_json::json!({"ops": [op]}).to_string().as_bytes(),
    );
    assert_eq!(r.status, 200);
    json_of(&r)["results"][0].clone()
}
fn live(s: &Srv, path: &str) -> bool {
    let sp = s.store.space("personal-alice").unwrap();
    s.store.lookup(sp.id, &rel(path)).unwrap().is_some()
}
fn mv(s: &Srv, from: &str, to: &str) {
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_move(
            &sp,
            &rel(from),
            &rel(to),
            false,
            &Base::Any,
            &Actor::new("t"),
        )
        .unwrap();
}

#[test]
fn without_as_of_nothing_changes_for_existing_clients() {
    let s = start(false);
    mkdir(&s, "Proj");
    put_file(&s, "Proj/a.txt", b"a");
    // a non-empty folder still needs the folder revision
    let r = delete(&s, &s.alice, "Proj", serde_json::json!({}));
    assert_eq!(
        (r["ok"].as_bool(), r["status"].as_i64()),
        (Some(false), Some(428)),
        "{r}"
    );
    assert!(live(&s, "Proj/a.txt"));
    // and with it, the delete works as before
    let sp = s.store.space("personal-alice").unwrap();
    let rev = s
        .store
        .lookup(sp.id, &rel("Proj"))
        .unwrap()
        .unwrap()
        .dir_rev;
    let r = delete(
        &s,
        &s.alice,
        "Proj",
        serde_json::json!({"base_dir_rev": rev}),
    );
    assert_eq!(r["ok"], true, "{r}");
    assert!(!live(&s, "Proj"));
}

#[test]
fn nothing_changed_since_the_state_the_caller_saw_deletes_the_folder() {
    let s = start(false);
    mkdir(&s, "Proj");
    mkdir(&s, "Proj/sub");
    put_file(&s, "Proj/sub/a.txt", b"a");
    put_file(&s, "Proj/b.txt", b"b");
    let c = cursor(&s);
    // other parts of the space moving on do not matter
    put_file(&s, "elsewhere.txt", b"e");
    let r = delete(&s, &s.alice, "Proj", serde_json::json!({"as_of": c}));
    assert_eq!(r["ok"], true, "{r}");
    assert!(!live(&s, "Proj") && live(&s, "elsewhere.txt"));
    let sp = s.store.space("personal-alice").unwrap();
    assert_eq!(s.store.trash_list(sp.id).unwrap().len(), 1);
}

#[test]
fn a_file_added_or_changed_after_as_of_is_never_swept_into_the_trash() {
    let s = start(false);
    mkdir(&s, "Proj");
    mkdir(&s, "Proj/sub");
    put_file(&s, "Proj/old.txt", b"old");
    put_file(&s, "Proj/sub/keep.txt", b"keep");
    let c = cursor(&s);
    // another device adds a file, changes one, and moves one in, all after `c`
    let added = put_file(&s, "Proj/sub/new-from-elsewhere.txt", b"n");
    put_file(&s, "Proj/old.txt", b"old, edited");
    put_file(&s, "loose.txt", b"l");
    mv(&s, "loose.txt", "Proj/loose.txt");
    let r = delete(&s, &s.alice, "Proj", serde_json::json!({"as_of": c}));
    assert_eq!(
        (r["ok"].as_bool(), r["status"].as_i64()),
        (Some(false), Some(409)),
        "{r}"
    );
    assert_eq!(r["error"]["code"], "changed_since");
    assert_eq!(r["error"]["changed_count"], 3);
    let names: Vec<String> = r["error"]["changed"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap().to_owned())
        .collect();
    assert_eq!(names.len(), 3);
    assert!(names.contains(&uid_str(&added)));
    // nothing moved: every file, the new ones included, is still live and the trash is empty
    for p in [
        "Proj/old.txt",
        "Proj/sub/keep.txt",
        "Proj/sub/new-from-elsewhere.txt",
        "Proj/loose.txt",
    ] {
        assert!(live(&s, p), "{p}");
    }
    let sp = s.store.space("personal-alice").unwrap();
    assert!(s.store.trash_list(sp.id).unwrap().is_empty());
    // after the caller has seen the new state the delete goes through
    let r = delete(
        &s,
        &s.alice,
        "Proj",
        serde_json::json!({"as_of": cursor(&s)}),
    );
    assert_eq!(r["ok"], true, "{r}");
}

#[test]
fn the_answer_is_short_and_names_no_file() {
    let s = start(false);
    mkdir(&s, "Proj");
    let c = cursor(&s);
    for i in 0..30 {
        put_file(&s, &format!("Proj/very-private-name-{i}.txt"), b"x");
    }
    let sp = s.store.space("personal-alice").unwrap();
    let r = call(
        &s,
        &s.alice,
        "POST",
        &format!("{SP}/ops"),
        serde_json::json!({"ops": [{"op": "delete", "path": "Proj", "as_of": c}]})
            .to_string()
            .as_bytes(),
    );
    let text = String::from_utf8_lossy(&r.body).to_string();
    assert!(!text.contains("very-private-name"), "{text}");
    let j = json_of(&r)["results"][0].clone();
    assert_eq!(j["error"]["changed_count"], 30);
    assert_eq!(j["error"]["changed"].as_array().unwrap().len(), 20);
    assert!(s.store.trash_list(sp.id).unwrap().is_empty());
}

#[test]
fn a_bad_a_foreign_or_a_stale_position_is_refused_and_nothing_is_deleted() {
    let s = start(false);
    mkdir(&s, "Proj");
    put_file(&s, "Proj/a.txt", b"a");
    for (v, status) in [("nonsense", 400), ("1.x", 400), ("99.0", 410)] {
        let r = delete(&s, &s.alice, "Proj", serde_json::json!({"as_of": v}));
        assert_eq!(r["status"], status, "{v}: {r}");
        assert!(live(&s, "Proj/a.txt"));
    }
    // an older position than the journal horizon cannot be decided: resync, nothing deleted
    let sp = s.store.space("personal-alice").unwrap();
    let epoch = sp.epoch;
    let r = delete(
        &s,
        &s.alice,
        "Proj",
        serde_json::json!({"as_of": format!("{epoch}.0")}),
    );
    assert_ne!(r["ok"], true, "{r}");
    assert!(live(&s, "Proj/a.txt"));
}

#[test]
fn a_retry_with_the_same_op_id_answers_the_same_and_deletes_once() {
    let s = start(false);
    mkdir(&s, "Proj");
    put_file(&s, "Proj/a.txt", b"a");
    let c = cursor(&s);
    let op = serde_json::json!({"as_of": c, "op_id": "7b7b7b7b-0000-4000-8000-000000000001"});
    let a = delete(&s, &s.alice, "Proj", op.clone());
    assert_eq!(a["ok"], true, "{a}");
    // the same request again, even though the journal has moved on (the delete itself is a change)
    let b = delete(&s, &s.alice, "Proj", op);
    assert_eq!(b["ok"], true, "{b}");
    assert_eq!(a["item"]["id"], b["item"]["id"]);
    let sp = s.store.space("personal-alice").unwrap();
    assert_eq!(s.store.trash_list(sp.id).unwrap().len(), 1);
}

/// A deterministic sequence of other people's changes: the folder is deleted as of the start, and the invariants hold after every step.
#[test]
fn any_sequence_of_foreign_changes_after_as_of_blocks_the_delete_and_loses_nothing() {
    let mut seed: u64 = 0x9e37_79b9_7f4a_7c15;
    let mut next = move |n: u64| {
        seed = seed
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        (seed >> 33) % n
    };
    for round in 0..12 {
        let s = start(false);
        mkdir(&s, "Proj");
        mkdir(&s, "Proj/d1");
        mkdir(&s, "Proj/d1/d2");
        let dirs = ["Proj", "Proj/d1", "Proj/d1/d2"];
        let mut files: Vec<String> = Vec::new();
        for i in 0..4 {
            let p = format!("{}/seed{i}.txt", dirs[next(3) as usize]);
            put_file(&s, &p, b"seed");
            files.push(p);
        }
        let c = cursor(&s);
        let steps = next(4); // 0..=3 foreign changes; 0 means none
        let mut added: Vec<String> = Vec::new();
        for k in 0..steps {
            match next(3) {
                0 => {
                    let p = format!("{}/foreign{round}-{k}.txt", dirs[next(3) as usize]);
                    put_file(&s, &p, b"new");
                    added.push(p);
                }
                1 => {
                    let p = files[next(files.len() as u64) as usize].clone();
                    put_file(&s, &p, format!("edit {k}").as_bytes());
                }
                _ => {
                    let from = format!("outside{round}-{k}.txt");
                    put_file(&s, &from, b"o");
                    let to = format!("{}/moved{round}-{k}.txt", dirs[next(3) as usize]);
                    mv(&s, &from, &to);
                    added.push(to);
                }
            }
        }
        let r = delete(&s, &s.alice, "Proj", serde_json::json!({"as_of": c}));
        let sp = s.store.space("personal-alice").unwrap();
        if steps == 0 {
            assert_eq!(r["ok"], true, "round {round}: {r}");
            assert!(!live(&s, "Proj"));
        } else {
            assert_eq!(r["status"], 409, "round {round}: {r}");
            assert!(
                s.store.trash_list(sp.id).unwrap().is_empty(),
                "round {round}"
            );
            for p in files.iter().chain(added.iter()) {
                assert!(live(&s, p), "round {round}: {p}");
            }
        }
    }
}

#[test]
fn a_person_who_sees_one_folder_uses_the_sealed_cursor_and_cannot_forge_one() {
    let s = start(true);
    let shared = mkdir(&s, "Shared");
    mkdir(&s, "Shared/Proj");
    put_file(&s, "Shared/Proj/a.txt", b"a");
    grant(&s, &shared, "bob", Role::Write);
    // the position a folder-only person holds: the cursor of the answer that tells them to list the folder first
    let r = get(&s, &s.bob, &format!("{SP}/changes"));
    assert_eq!(r.status, 410);
    let sealed = json_of(&r)["cursor"].as_str().unwrap().to_owned();
    // a position in the plain format is not theirs
    let r = delete(
        &s,
        &s.bob,
        "Proj",
        serde_json::json!({"root": uid_str(&shared), "as_of": "1.0"}),
    );
    assert_eq!(r["status"], 410, "{r}");
    put_file(&s, "Shared/Proj/from-alice.txt", b"n");
    let r = delete(
        &s,
        &s.bob,
        "Proj",
        serde_json::json!({"root": uid_str(&shared), "as_of": sealed}),
    );
    assert_eq!(r["status"], 409, "{r}");
    assert!(live(&s, "Shared/Proj/from-alice.txt"));
    // the sealed cursor of a fresh read (which sees the new file) lets the delete through
    let r = get(&s, &s.bob, &format!("{SP}/changes"));
    let fresh = json_of(&r)["cursor"].as_str().unwrap().to_owned();
    let r = delete(
        &s,
        &s.bob,
        "Proj",
        serde_json::json!({"root": uid_str(&shared), "as_of": fresh}),
    );
    assert_eq!(r["ok"], true, "{r}");
}
