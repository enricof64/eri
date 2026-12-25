// SPDX-License-Identifier: MPL-2.0
//! `POST /v1/files/ask` over real HTTP, with a stand-in for the document index and for the model service (invented data only).
//!
//! The stand-in index is deliberately careless: it answers every question with EVERYTHING that was ever indexed, whatever prefix
//! it was asked for. The route must still show a person nothing they may not read, so the tests prove the second check (the store),
//! and separately that the request to the index was already narrowed to the places the person may read.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::model::hex;
use eri_files_core::{Actor, Base, Put, Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::net::TcpListener;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::time::Duration;

type Handler = Box<dyn Fn(&str, &Value) -> (u16, Value) + Send + 'static>;

/// A tiny HTTP server: records `(path, body)` of every request and answers with what `h` says.
struct Fake {
    base: String,
    seen: Arc<Mutex<Vec<(String, Value)>>>,
}

fn fake(h: Handler) -> Fake {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let base = format!("http://{}", l.local_addr().unwrap());
    let seen: Arc<Mutex<Vec<(String, Value)>>> = Arc::default();
    let s2 = seen.clone();
    std::thread::spawn(move || {
        for conn in l.incoming() {
            let Ok(mut c) = conn else { continue };
            let mut buf = Vec::new();
            let mut tmp = [0_u8; 8192];
            let (head_end, len) = loop {
                let n = c.read(&mut tmp).unwrap_or(0);
                if n == 0 {
                    break (0, 0);
                }
                buf.extend_from_slice(&tmp[..n]);
                if let Some(p) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
                    let head = String::from_utf8_lossy(&buf[..p]).to_ascii_lowercase();
                    let len = head
                        .lines()
                        .find_map(|l| l.strip_prefix("content-length:"))
                        .and_then(|v| v.trim().parse::<usize>().ok())
                        .unwrap_or(0);
                    break (p + 4, len);
                }
            };
            while head_end > 0 && buf.len() < head_end + len {
                let n = c.read(&mut tmp).unwrap_or(0);
                if n == 0 {
                    break;
                }
                buf.extend_from_slice(&tmp[..n]);
            }
            if head_end == 0 {
                continue;
            }
            let path = String::from_utf8_lossy(&buf)
                .split_whitespace()
                .nth(1)
                .unwrap_or("")
                .to_owned();
            let body: Value = serde_json::from_slice(&buf[head_end..]).unwrap_or_default();
            s2.lock().unwrap().push((path.clone(), body.clone()));
            let (st, out) = h(&path, &body);
            let out = out.to_string();
            let _ = write!(
                c,
                "HTTP/1.1 {st} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{out}",
                out.len()
            );
        }
    });
    Fake { base, seen }
}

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

fn start(env_extra: &[(&str, &str)]) -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-ask-{}-{}",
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
        ("ERI_FILES_FOLDER_SHARING", "1"),
    ];
    env.extend_from_slice(env_extra);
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

fn post(s: &Srv, tok: &str, path: &str, body: &Value) -> (u16, Value) {
    let auth = format!("Bearer {tok}");
    let r = httpc::request(
        "POST",
        &format!("{}{path}", s.base),
        &[
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
        ],
        body.to_string().as_bytes(),
        Duration::from_secs(30),
        8 << 20,
    )
    .unwrap();
    (
        r.status,
        serde_json::from_slice(&r.body).unwrap_or_default(),
    )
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

fn hash_of(s: &Srv, path: &str) -> String {
    let sp = s.store.space("personal-alice").unwrap();
    hex(&s
        .store
        .lookup(sp.id, &rel(path))
        .unwrap()
        .unwrap()
        .hash
        .unwrap())
}

/// One indexed passage, as the index returns it.
fn passage(path: &str, hash: &str, text: &str, page: Option<i64>) -> Value {
    json!({
        "text": text, "source": "files", "title": path.rsplit('/').next(), "score": 0.9,
        "doc_id": format!("/files/alice/{}", eri_files_core::nchref::encode_path(path.as_bytes())),
        "user_id": "alice", "content_hash": hash, "page_start": page, "page": page,
    })
}

/// The files of the test world, and what the careless index says about all of them (and about two that are not what they seem).
struct World {
    index: Vec<Value>,
}

fn world(s: &Srv) -> World {
    mkdir(s, "Pics");
    put_file(s, "Pics/trip.txt", b"We hiked the Ridge Trail in May.");
    mkdir(s, "Work");
    put_file(s, "Work/budget.txt", b"The Northwind budget is 4200 units.");
    mkdir(s, "Private");
    put_file(s, "Private/.nobrain", b"");
    put_file(s, "Private/diary.txt", b"Dear diary, a secret.");
    put_file(s, "Work/changed.txt", b"new text after indexing");
    let mut index = vec![
        passage(
            "Pics/trip.txt",
            &hash_of(s, "Pics/trip.txt"),
            "We hiked the Ridge Trail in May.",
            Some(1),
        ),
        passage(
            "Work/budget.txt",
            &hash_of(s, "Work/budget.txt"),
            "The Northwind budget is 4200 units.",
            Some(3),
        ),
        // indexed before the .nobrain marker was dropped in: must not come back
        passage(
            "Private/diary.txt",
            &hash_of(s, "Private/diary.txt"),
            "Dear diary, a secret.",
            None,
        ),
        // the file changed after it was indexed: the old text is not today's text
        passage(
            "Work/changed.txt",
            &"00".repeat(32),
            "old text before change",
            None,
        ),
        // the file is gone
        passage(
            "Work/deleted.txt",
            &"11".repeat(32),
            "text of a deleted file",
            None,
        ),
    ];
    // an adversarial or confused index: a doc_id that tries to climb out
    index.push(passage(
        "Pics/../Work/budget.txt",
        &hash_of(s, "Work/budget.txt"),
        "climbing",
        None,
    ));
    World { index }
}

/// The server with ask on, its careless index and (when `llm`) a model stand-in, over the world above.
struct Ctx {
    s: Srv,
    index: Fake,
    llm: Option<Fake>,
}

fn setup(llm: bool) -> Ctx {
    let cell: Arc<Mutex<Vec<Value>>> = Arc::default();
    let c2 = cell.clone();
    let index = fake(Box::new(move |path, _| {
        if path == "/v1/search" {
            (200, json!({"results": *c2.lock().unwrap()}))
        } else {
            (404, json!({}))
        }
    }));
    let model = llm.then(|| {
        fake(Box::new(|path, _| {
            if path == "/v1/chat/completions" {
                (
                    200,
                    json!({"choices": [{"message": {"content": "The budget is 4200 units [1]."}}]}),
                )
            } else {
                (404, json!({}))
            }
        }))
    });
    let mut env = vec![
        ("ERI_FILES_ASK", "1"),
        ("ERI_FILES_RAG_URL", index.base.as_str()),
    ];
    if let Some(m) = &model {
        env.push(("ERI_FILES_LLM_URL", m.base.as_str()));
    }
    let s = start(&env);
    *cell.lock().unwrap() = world(&s).index;
    Ctx {
        s,
        index,
        llm: model,
    }
}

fn paths(v: &Value) -> Vec<String> {
    let mut p: Vec<String> = v["sources"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["path"].as_str().unwrap().to_owned())
        .collect();
    p.sort();
    p
}

#[test]
fn off_by_default_is_a_missing_route() {
    let s = start(&[]);
    let (st, _) = post(&s, &s.alice, "/v1/files/ask", &json!({"query": "budget"}));
    assert_eq!(st, 404);
    let (st, _) = post(
        &s,
        &s.alice,
        "/v1/files/personal-alice/ask",
        &json!({"query": "budget"}),
    );
    assert_eq!(st, 404);
}

#[test]
fn asking_needs_an_index() {
    let env = [("ERI_FILES_VOLUMES", "a=/x"), ("ERI_FILES_ASK", "1")];
    assert!(Config::from_source(&env[..]).is_err());
}

#[test]
fn the_owner_gets_cited_passages_and_never_a_nobrain_stale_or_missing_file() {
    let c = setup(false);
    let (st, v) = post(
        &c.s,
        &c.s.alice,
        "/v1/files/ask",
        &json!({"query": "Northwind budget", "answer": false}),
    );
    assert_eq!(st, 200, "{v}");
    assert_eq!(paths(&v), ["Pics/trip.txt", "Work/budget.txt"]);
    let b = v["sources"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["path"] == "Work/budget.txt")
        .unwrap();
    assert_eq!(b["page"], 3);
    assert_eq!(b["space"], "personal-alice");
    assert!(b["snippet"].as_str().unwrap().contains("4200"));
    assert!(v["answer"].is_null());
    // the request to the index was narrowed to the caller's space and to files
    let seen = c.index.seen.lock().unwrap();
    let (path, body) = &seen[0];
    assert_eq!(path, "/v1/search");
    assert_eq!(body["source"], "files");
    assert_eq!(body["doc_id_prefixes"], json!(["/files/alice/"]));
    assert_eq!(body["user_ids"], json!(["alice"]));
}

#[test]
fn a_nobrain_marker_added_after_the_indexing_takes_effect_at_once() {
    let c = setup(false);
    put_file(&c.s, "Work/.nobrain", b"");
    let (_, v) = post(
        &c.s,
        &c.s.alice,
        "/v1/files/ask",
        &json!({"query": "budget", "answer": false}),
    );
    assert_eq!(paths(&v), ["Pics/trip.txt"]);
}

#[test]
fn a_person_with_one_folder_gets_that_folder_and_nothing_else() {
    let c = setup(false);
    let sp = c.s.store.space("personal-alice").unwrap();
    let pics = c.s.store.lookup(sp.id, &rel("Pics")).unwrap().unwrap().uid;
    c.s.store
        .set_folder_member(sp.id, "alice", &pics, "bob", Role::Read, "alice")
        .unwrap();
    let (st, v) = post(
        &c.s,
        &c.s.bob,
        "/v1/files/ask",
        &json!({"query": "budget", "answer": false}),
    );
    assert_eq!(st, 200, "{v}");
    // the careless index returned the budget too; the store says it is not bob's. The path is relative to the granted folder
    assert_eq!(paths(&v), ["trip.txt"]);
    assert!(v["sources"][0]["root"].is_string());
    let seen = c.index.seen.lock().unwrap();
    // bob's own (empty) space adds its prefix; of alice's he is asked about the granted folder only
    let mut all: Vec<&str> = seen[0].1["doc_id_prefixes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_str().unwrap())
        .collect();
    all.sort_unstable();
    assert_eq!(all, ["/files/alice/Pics/", "/files/bob/"]);
}

#[test]
fn losing_the_grant_loses_the_passages_on_the_next_question() {
    let c = setup(false);
    let sp = c.s.store.space("personal-alice").unwrap();
    let pics = c.s.store.lookup(sp.id, &rel("Pics")).unwrap().unwrap().uid;
    c.s.store
        .set_folder_member(sp.id, "alice", &pics, "bob", Role::Read, "alice")
        .unwrap();
    let (_, v) = post(
        &c.s,
        &c.s.bob,
        "/v1/files/ask",
        &json!({"query": "trip", "answer": false}),
    );
    assert_eq!(paths(&v), ["trip.txt"]);
    assert!(c.s.store.remove_folder_member(sp.id, &pics, "bob").unwrap());
    let (_, v) = post(
        &c.s,
        &c.s.bob,
        "/v1/files/ask",
        &json!({"query": "trip", "answer": false}),
    );
    assert!(paths(&v).is_empty());
}

#[test]
fn a_stranger_gets_nothing_and_the_index_is_not_even_asked() {
    let c = setup(false);
    let (st, v) = post(
        &c.s,
        &c.s.carol,
        "/v1/files/ask",
        &json!({"query": "budget", "answer": false}),
    );
    assert_eq!(st, 200);
    assert!(paths(&v).is_empty());
    assert!(c.index.seen.lock().unwrap().is_empty());
    // naming alice's space does not help: it is "no such space"
    let (st, _) = post(
        &c.s,
        &c.s.carol,
        "/v1/files/personal-alice/ask",
        &json!({"query": "budget"}),
    );
    assert_eq!(st, 404);
    let (st, _) = post(
        &c.s,
        &c.s.carol,
        "/v1/files/ask",
        &json!({"query": "budget", "space": "personal-alice"}),
    );
    assert_eq!(st, 404);
}

#[test]
fn the_answer_comes_from_the_passages_and_can_be_declined() {
    let c = setup(true);
    let (_, v) = post(
        &c.s,
        &c.s.alice,
        "/v1/files/personal-alice/ask",
        &json!({"query": "What is the budget?"}),
    );
    assert_eq!(v["answer"], "The budget is 4200 units [1].");
    let llm = c.llm.as_ref().unwrap();
    {
        let seen = llm.seen.lock().unwrap();
        assert_eq!(seen.len(), 1);
        let prompt = seen[0].1["messages"][1]["content"].as_str().unwrap();
        assert!(prompt.contains("Work/budget.txt"));
        // nothing the caller may not read reaches the model
        assert!(!prompt.contains("secret") && !prompt.contains("old text"));
    }
    let (_, v) = post(
        &c.s,
        &c.s.alice,
        "/v1/files/personal-alice/ask",
        &json!({"query": "What is the budget?", "answer": false}),
    );
    assert!(v["answer"].is_null());
    assert_eq!(llm.seen.lock().unwrap().len(), 1);
}

#[test]
fn bad_questions_and_a_dead_index() {
    let c = setup(false);
    let (st, _) = post(&c.s, &c.s.alice, "/v1/files/ask", &json!({"query": "  "}));
    assert_eq!(st, 400);
    let (st, _) = post(&c.s, &c.s.alice, "/v1/files/ask", &json!({}));
    assert_eq!(st, 400);
    // an index that is not there: 502 with a typed code, no detail of the index
    let dead = start(&[
        ("ERI_FILES_ASK", "1"),
        ("ERI_FILES_RAG_URL", "http://127.0.0.1:9"),
    ]);
    let (st, v) = post(
        &dead,
        &dead.alice,
        "/v1/files/personal-alice/ask",
        &json!({"query": "x"}),
    );
    assert_eq!(st, 502);
    assert_eq!(v["error"]["code"], "index_unavailable");
}
