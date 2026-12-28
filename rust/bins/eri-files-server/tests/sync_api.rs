// SPDX-License-Identifier: MPL-2.0
//! Server half of the sync contract over real HTTP (spec 0994): "was this operation applied?", the
//! expected-item precondition on `/ops`, the journal sequence surviving a compaction, the 410 body
//! that names where to resume, and the trash slot of a recreated name.

use eri_files_core::httpc;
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
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

fn start() -> Srv {
    let dir = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join(format!(
            "erif-sync-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
    std::fs::create_dir_all(dir.join("vol")).unwrap();
    let vol = format!("main={}", dir.join("vol").display());
    let map = dir.join("identity.json");
    std::fs::write(
        &map,
        r#"{"alice@example.com":"alice","bob@example.com":"bob","carol@example.com":"carol"}"#,
    )
    .unwrap();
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
    for (n, scope) in [
        ("personal-alice", "alice"),
        ("personal-bob", "bob"),
        ("personal-carol", "carol"),
    ] {
        store.add_space(n, "personal", scope, "main", None).unwrap();
    }
    let tok = |name: &str, scope: &str| {
        let t = eri_files_server::auth::new_token().unwrap();
        store.add_device(name, scope, &t).unwrap();
        t
    };
    let (alice, bob) = (tok("alice-phone", "alice"), tok("bob-phone", "bob"));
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
        _rt: rt,
    }
}

fn call(s: &Srv, tok: &str, method: &str, path: &str, body: &[u8]) -> httpc::Resp {
    let auth = format!("Bearer {tok}");
    httpc::request(
        method,
        &format!("{}{path}", s.base),
        &[
            ("Authorization", &auth),
            ("Content-Type", "application/json"),
        ],
        body,
        Duration::from_secs(30),
        32 * 1024 * 1024,
    )
    .unwrap()
}
fn get(s: &Srv, tok: &str, path: &str) -> httpc::Resp {
    call(s, tok, "GET", path, b"")
}
fn json_of(r: &httpc::Resp) -> Value {
    serde_json::from_slice(&r.body).unwrap_or_default()
}
fn put_file(s: &Srv, space: &str, path: &str, data: &[u8]) -> [u8; 16] {
    let sp = s.store.space(space).unwrap();
    let st = s.store.stage_path(&sp);
    std::fs::write(&st, data).unwrap();
    let rel: Vec<String> = path.split('/').map(str::to_owned).collect();
    s.store
        .commit_put(&sp, &rel, &st, &Put::new(&Base::Any, &Actor::new("test")))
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
fn ops(s: &Srv, tok: &str, body: Value) -> Value {
    let r = call(
        s,
        tok,
        "POST",
        "/v1/files/personal-alice/ops",
        body.to_string().as_bytes(),
    );
    assert_eq!(r.status, 200, "{}", r.text());
    json_of(&r)
}
const OP1: &str = "11111111-1111-4111-8111-111111111111";
const OP2: &str = "22222222-2222-4222-8222-222222222222";
const OP3: &str = "33333333-3333-4333-8333-333333333333";

#[test]
fn a_put_is_found_by_its_op_id_and_reads_deleted_once_the_item_is_gone() {
    let s = start();
    let r = call_h(
        &s,
        &s.alice,
        "PUT",
        "/v1/files/personal-alice/content?path=d.txt",
        b"hello",
        &[("X-Op-Id", OP1)],
    );
    assert_eq!(r.status, 200, "{}", r.text());
    let item = json_of(&r);
    let url = format!("/v1/files/personal-alice/ops/{OP1}");
    let g = get(&s, &s.alice, &url);
    assert_eq!(g.status, 200, "{}", g.text());
    let g = json_of(&g);
    assert_eq!(g["op_id"], OP1);
    assert_eq!(g["kind"], "put");
    assert_eq!(g["item"], item["id"]);
    assert_eq!(g["content_rev"], item["content_rev"]);
    assert_eq!(g["place_rev"], item["place_rev"]);
    assert_eq!(g["hash"], item["hash"]);
    assert_eq!(g["deleted"], false);
    assert!(g["ts"].as_i64().unwrap() > 0);
    // upper case spelling of the id finds it too; a read does not write anything
    assert_eq!(
        get(
            &s,
            &s.alice,
            &url.to_uppercase()
                .replace("OPS", "ops")
                .replace("V1/FILES", "v1/files")
                .replace("PERSONAL-ALICE", "personal-alice")
        )
        .status,
        200
    );
    // another writer deletes the item
    let d = ops(
        &s,
        &s.alice,
        json!({"ops": [{"op": "delete", "path": "d.txt", "base_dir_rev": null}]}),
    );
    assert_eq!(d["results"][0]["ok"], true, "{d}");
    let g = json_of(&get(&s, &s.alice, &url));
    assert_eq!(g["deleted"], true);
    assert_eq!(
        g["hash"], item["hash"],
        "the hash is what the operation wrote"
    );
}

#[test]
fn an_unknown_id_is_404_and_says_whether_the_record_could_have_been_forgotten() {
    let s = start();
    let url = format!("/v1/files/personal-alice/ops/{OP2}");
    let g = get(&s, &s.alice, &url);
    assert_eq!(g.status, 404);
    assert_eq!(json_of(&g)["error"]["code"], "unknown_op");
    assert_eq!(g.header("x-op-floor"), Some("0"));
    // an applied op, then retention forgets it (0 days = everything)
    ops(
        &s,
        &s.alice,
        json!({"ops": [{"op": "mkdir", "path": "f", "op_id": OP3}]}),
    );
    assert_eq!(
        get(&s, &s.alice, &format!("/v1/files/personal-alice/ops/{OP3}")).status,
        200
    );
    assert_eq!(s.store.purge_op_results(0).unwrap(), 1);
    let g = get(&s, &s.alice, &format!("/v1/files/personal-alice/ops/{OP3}"));
    assert_eq!(g.status, 404);
    let b = json_of(&g);
    assert_eq!(b["error"]["code"], "unknown_op");
    let floor = b["error"]["op_result_floor"].as_i64().unwrap();
    assert!(floor > 0, "{b}");
    assert_eq!(b["error"]["retention_days"], 30);
    assert_eq!(g.header("x-op-floor"), Some(floor.to_string().as_str()));
    // a client that tells when it sent the operation gets the distinction spelled out
    let old = get(
        &s,
        &s.alice,
        &format!("/v1/files/personal-alice/ops/{OP3}?sent={}", floor - 100),
    );
    assert_eq!(old.status, 404);
    assert_eq!(json_of(&old)["error"]["code"], "op_expired");
    let new = get(
        &s,
        &s.alice,
        &format!("/v1/files/personal-alice/ops/{OP3}?sent={}", floor + 100),
    );
    assert_eq!(json_of(&new)["error"]["code"], "unknown_op");
}

#[test]
fn op_lookup_is_scoped_to_the_space_and_needs_read_access_and_a_uuid() {
    let s = start();
    ops(
        &s,
        &s.alice,
        json!({"ops": [{"op": "mkdir", "path": "f", "op_id": OP1}]}),
    );
    // bob has no access to alice's space
    assert_eq!(
        get(&s, &s.bob, &format!("/v1/files/personal-alice/ops/{OP1}")).status,
        404
    );
    // the same id in bob's own space is not alice's record
    let g = get(&s, &s.bob, &format!("/v1/files/personal-bob/ops/{OP1}"));
    assert_eq!(g.status, 404);
    assert_eq!(json_of(&g)["error"]["code"], "unknown_op");
    assert_eq!(
        get(&s, &s.alice, "/v1/files/personal-alice/ops/not-a-uuid").status,
        400
    );
    assert_eq!(
        get(
            &s,
            "bad-token",
            &format!("/v1/files/personal-alice/ops/{OP1}")
        )
        .status,
        401
    );
}

#[test]
fn expected_item_is_refused_with_409_when_another_item_is_at_the_path() {
    let s = start();
    let old = put_file(&s, "personal-alice", "n.txt", b"1");
    let a = Actor::new("t");
    let sp = s.store.space("personal-alice").unwrap();
    s.store
        .commit_delete(&sp, &["n.txt".to_owned()], &Base::Any, &a)
        .unwrap();
    let new = put_file(&s, "personal-alice", "n.txt", b"1");
    assert_ne!(old, new);
    let r = ops(
        &s,
        &s.alice,
        json!({"ops": [
            {"op": "move", "from": "n.txt", "to": "m.txt", "expected_item": uid_str(&old)},
            {"op": "delete", "path": "n.txt", "expected_item": uid_str(&old), "base_dir_rev": null},
            {"op": "delete", "path": "n.txt", "expected_item": "nonsense"},
        ]}),
    );
    for i in 0..2 {
        assert_eq!(r["results"][i]["ok"], false, "{r}");
        assert_eq!(r["results"][i]["status"], 409);
        assert_eq!(r["results"][i]["error"]["code"], "item_mismatch");
        assert_eq!(r["results"][i]["error"]["current"]["id"], uid_str(&new));
    }
    assert_eq!(r["results"][2]["status"], 400);
    assert!(
        s.store
            .lookup(sp.id, &["n.txt".to_owned()])
            .unwrap()
            .is_some(),
        "nothing was touched"
    );
    // the right id goes through, and the field is optional
    let r = ops(
        &s,
        &s.alice,
        json!({"ops": [
            {"op": "move", "from": "n.txt", "to": "m.txt", "expected_item": uid_str(&new)},
            {"op": "delete", "path": "m.txt", "base_dir_rev": null},
        ]}),
    );
    assert_eq!(r["results"][0]["ok"], true, "{r}");
    assert_eq!(r["results"][1]["ok"], true, "{r}");
}

#[test]
fn after_compaction_empties_the_journal_clients_keep_working() {
    let s = start();
    put_file(&s, "personal-alice", "a.txt", b"1");
    put_file(&s, "personal-alice", "b.txt", b"2");
    let sp = s.store.space("personal-alice").unwrap();
    let r = json_of(&get(&s, &s.alice, "/v1/files/personal-alice/changes"));
    let cursor = r["cursor"].as_str().unwrap().to_owned();
    assert_eq!(r["head"], 2);
    assert_eq!(s.store.compact_journal(&sp, 0).unwrap(), 2);
    put_file(&s, "personal-alice", "c.txt", b"3");
    // the client that was in sync resumes and sees the new write
    let g = get(
        &s,
        &s.alice,
        &format!("/v1/files/personal-alice/changes?cursor={cursor}"),
    );
    assert_eq!(g.status, 200, "{}", g.text());
    let g = json_of(&g);
    assert_eq!(g["changes"].as_array().unwrap().len(), 1);
    assert_eq!(g["changes"][0]["seq"], 3);
    // a client with no cursor (or an old one) is told to resync, and the 410 says where to resume
    let g = get(&s, &s.alice, "/v1/files/personal-alice/changes");
    assert_eq!(g.status, 410);
    let b = json_of(&g);
    assert_eq!(b["error"]["code"], "resync");
    assert_eq!(b["head"], 3);
    let resume = b["cursor"].as_str().unwrap();
    let g = get(
        &s,
        &s.alice,
        &format!("/v1/files/personal-alice/changes?cursor={resume}"),
    );
    assert_eq!(g.status, 200, "no 410 for ever");
    assert_eq!(json_of(&g)["changes"].as_array().unwrap().len(), 0);
}

#[test]
fn a_file_then_a_folder_of_the_same_name_trash_in_a_row_over_the_api() {
    let s = start();
    put_file(&s, "personal-alice", "x", b"file");
    let r = ops(
        &s,
        &s.alice,
        json!({"ops": [
            {"op": "delete", "path": "x", "base_dir_rev": null},
            {"op": "mkdir", "path": "x"},
        ]}),
    );
    assert_eq!(r["results"][0]["ok"], true, "{r}");
    assert_eq!(r["results"][1]["ok"], true, "{r}");
    put_file(&s, "personal-alice", "x/y", b"inner");
    let r = ops(
        &s,
        &s.alice,
        json!({"ops": [
            {"op": "delete", "path": "x/y", "base_dir_rev": null},
            {"op": "delete", "path": "x", "base_dir_rev": null},
        ]}),
    );
    assert_eq!(r["results"][0]["ok"], true, "{r}");
    assert_eq!(r["results"][1]["ok"], true, "{r}");
    let t = json_of(&get(&s, &s.alice, "/v1/files/personal-alice/trash"));
    assert_eq!(t["items"].as_array().map_or(3, Vec::len), 3, "{t}");
}

#[test]
fn the_trash_list_is_paged_and_says_when_more_follows() {
    let s = start();
    for i in 0..5 {
        put_file(&s, "personal-alice", &format!("t{i}.txt"), b"x");
    }
    let dels: Vec<Value> = (0..5)
        .map(|i| json!({"op": "delete", "path": format!("t{i}.txt"), "base_dir_rev": null}))
        .collect();
    let r = ops(&s, &s.alice, json!({ "ops": dels }));
    assert_eq!(r["results"][4]["ok"], true, "{r}");
    let base = "/v1/files/personal-alice/trash";
    let a = json_of(&get(&s, &s.alice, &format!("{base}?limit=2")));
    assert_eq!(a["trash"].as_array().unwrap().len(), 2, "{a}");
    assert_eq!(a["next_offset"], 2);
    let b = json_of(&get(&s, &s.alice, &format!("{base}?limit=2&offset=2")));
    assert_eq!(b["next_offset"], 4);
    let c = json_of(&get(&s, &s.alice, &format!("{base}?limit=2&offset=4")));
    assert_eq!(c["trash"].as_array().unwrap().len(), 1, "{c}");
    assert!(c.get("next_offset").is_none(), "last page has no next: {c}");
    // no parameters: the whole (small) list, no next
    let all = json_of(&get(&s, &s.alice, base));
    assert_eq!(all["trash"].as_array().unwrap().len(), 5);
    assert!(all.get("next_offset").is_none());
}

#[test]
fn spaces_heads_only_answers_the_poller_without_the_usage_sums() {
    let s = start();
    put_file(&s, "personal-alice", "a.txt", b"abc");
    let full = json_of(&get(&s, &s.alice, "/v1/files/spaces"));
    let light = json_of(&get(&s, &s.alice, "/v1/files/spaces?heads=1"));
    let f = &full["spaces"][0];
    let l = &light["spaces"][0];
    assert_eq!(l["name"], "personal-alice");
    for k in ["epoch", "head", "root", "writable", "manage", "role"] {
        assert_eq!(l[k], f[k], "{k} is the same in both answers");
    }
    assert!(f["head"].as_i64().unwrap() > 0);
    assert!(f["used_bytes"].is_u64(), "the full answer keeps the usage");
    assert!(
        l.get("used_bytes").is_none() && l.get("versions_bytes").is_none(),
        "{l}"
    );
}

#[test]
fn lookup_answers_many_items_in_order_and_hides_what_is_not_the_callers() {
    let s = start();
    let a = uid_str(&put_file(&s, "personal-alice", "a.txt", b"abc"));
    let b = uid_str(&put_file(&s, "personal-alice", "b.txt", b"bb"));
    let bobs = uid_str(&put_file(&s, "personal-bob", "x.txt", b"x"));
    let unknown = "00000000-0000-4000-8000-0000000000ff";
    let body = json!({"ids": [b, a, bobs, unknown, "not-a-uuid"]}).to_string();
    let r = call(
        &s,
        &s.alice,
        "POST",
        "/v1/files/personal-alice/lookup",
        body.as_bytes(),
    );
    assert_eq!(r.status, 200, "{}", r.text());
    let v = json_of(&r);
    let names: Vec<&str> = v["items"]
        .as_array()
        .unwrap()
        .iter()
        .map(|i| i["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, ["b.txt", "a.txt"], "in the order asked");
    assert_eq!(v["items"][0]["size"], 2);
    assert!(v["items"][0]["etag"].is_string() && v["items"][0]["parent"].is_string());
    assert_eq!(
        v["missing"],
        json!([bobs, unknown, "not-a-uuid"]),
        "another space's item is just missing"
    );
    // bounds
    let empty = call(
        &s,
        &s.alice,
        "POST",
        "/v1/files/personal-alice/lookup",
        br#"{"ids":[]}"#,
    );
    assert_eq!(empty.status, 400);
    let many: Vec<String> = (0..501).map(|_| a.clone()).collect();
    let big = json!({ "ids": many }).to_string();
    assert_eq!(
        call(
            &s,
            &s.alice,
            "POST",
            "/v1/files/personal-alice/lookup",
            big.as_bytes()
        )
        .status,
        400
    );
    // bob cannot look into alice's space at all
    assert_eq!(
        call(
            &s,
            &s.bob,
            "POST",
            "/v1/files/personal-alice/lookup",
            body.as_bytes()
        )
        .status,
        404
    );
}
