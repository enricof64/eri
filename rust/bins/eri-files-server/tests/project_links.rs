// SPDX-License-Identifier: MPL-2.0
//! SPEC 1012 over real HTTP, invented data: the Projects space, links that grant nothing, favourites, the move preview.

use eri_files_core::httpc;
use eri_files_core::members::Role;
use eri_files_core::{Actor, Base, Store, StoreConfig};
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

fn start(links: bool) -> Srv {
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
    env.push(("ERI_FILES_FOLDER_SHARING", "1"));
    if links {
        env.push(("ERI_FILES_FOLDER_LINKS", "1"));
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
fn mk(s: &Srv, space: &str, path: &str) -> [u8; 16] {
    let sp = s.store.space(space).unwrap();
    let parts = rel(path);
    for i in 1..parts.len() {
        let _ = s.store.commit_mkdir(&sp, &parts[..i], &Actor::new("test"));
    }
    s.store
        .commit_mkdir(&sp, &rel(path), &Actor::new("test"))
        .unwrap()
        .uid
}
fn ensure(s: &Srv, tok: &str, scope: &str, pid: &str, name: &str) -> httpc::Resp {
    call(
        s,
        tok,
        "POST",
        "/v1/files/service/projects/ensure",
        json!({"scope": scope, "project_id": pid, "name": name})
            .to_string()
            .as_bytes(),
    )
}
fn add_link(
    s: &Srv,
    tok: &str,
    proj: &str,
    folder: &str,
    tspace: &str,
    target: &[u8; 16],
    extra: Value,
) -> httpc::Resp {
    let mut b = json!({"target_space": tspace, "target": uid_str(target)});
    for (k, v) in extra.as_object().cloned().unwrap_or_default() {
        b[k] = v;
    }
    call(
        s,
        tok,
        "POST",
        &format!("/v1/files/{proj}/items/{folder}/links"),
        b.to_string().as_bytes(),
    )
}
fn links_of(s: &Srv, tok: &str, proj: &str, folder: &str) -> httpc::Resp {
    call(
        s,
        tok,
        "GET",
        &format!("/v1/files/{proj}/items/{folder}/links"),
        b"",
    )
}

#[test]
fn flag_off_means_404_everywhere() {
    let s = start(false);
    assert_eq!(ensure(&s, &s.owner, "alice", "pr_1", "Acme").status, 404);
    assert_eq!(
        call(&s, &s.alice, "GET", "/v1/files/favourites", b"").status,
        404
    );
}

#[test]
fn ensure_is_service_only_idempotent_and_makes_the_space() {
    let s = start(true);
    assert_eq!(
        ensure(&s, &s.alice, "alice", "pr_1", "Acme").status,
        403,
        "a person never creates a space"
    );
    let a = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme / launch"));
    assert_eq!(a["space"], "projects-alice");
    assert_eq!(a["created"], true);
    assert_eq!(a["name"], "Acme launch");
    let b = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme renamed"));
    assert_eq!(
        (b["id"].clone(), b["created"].clone()),
        (a["id"].clone(), json!(false))
    );
    assert_eq!(ensure(&s, &s.owner, "all", "pr_1", "x").status, 400);
    // the space is alice's and is listed with its kind
    let sp = json_of(&call(&s, &s.alice, "GET", "/v1/files/spaces", b""));
    assert!(
        sp["spaces"]
            .as_array()
            .unwrap()
            .iter()
            .any(|x| x["name"] == "projects-alice" && x["kind"] == "projects")
    );
    assert!(!sp.to_string().contains("projects-bob"));
    // bob does not see it
    let sp = json_of(&call(&s, &s.bob, "GET", "/v1/files/spaces", b""));
    assert!(!sp.to_string().contains("projects-alice"));
}

#[test]
fn a_link_grants_nothing_and_unavailable_looks_the_same_for_every_cause() {
    let s = start(true);
    let a = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"));
    let proj = a["id"].as_str().unwrap().to_owned();
    let tax = mk(&s, "personal-alice", "Taxes");
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &proj,
        "personal-alice",
        &tax,
        json!({"label": "Taxes 2025"}),
    );
    assert_eq!(r.status, 201, "{}", String::from_utf8_lossy(&r.body));
    let l = json_of(&links_of(&s, &s.alice, "projects-alice", &proj));
    assert_eq!(l["writable"], true);
    assert_eq!(l["links"][0]["state"], "ok");
    assert_eq!(l["links"][0]["label"], "Taxes 2025");
    assert_eq!(l["links"][0]["target"]["name"], "Taxes");
    assert_eq!(l["links"][0]["created_by"], "alice");
    // bob: no access to the project folder at all
    assert_eq!(links_of(&s, &s.bob, "projects-alice", &proj).status, 404);
    // bob is given the PROJECT folder: he sees the link, not the target
    let psp = s.store.space("projects-alice").unwrap();
    let puid = eri_files_server::api::uid_of(&proj).unwrap();
    s.store
        .set_folder_member(psp.id, "alice", &puid, "bob", Role::Read, "alice")
        .unwrap();
    let b = json_of(&links_of(&s, &s.bob, "projects-alice", &proj));
    let unavailable = b["links"][0].clone();
    assert_eq!(unavailable["state"], "unavailable");
    assert_eq!(unavailable["target"], Value::Null);
    assert!(
        unavailable.get("created_by").is_none(),
        "who linked it is for people who may write the folder"
    );
    assert_eq!(
        unavailable["label"], "Link",
        "the label of a link nobody here can resolve is neutral"
    );
    assert!(!unavailable.to_string().contains("Taxes"));
    // ... and the link opened nothing: bob still cannot read the target
    assert_eq!(
        call(
            &s,
            &s.bob,
            "GET",
            &format!("/v1/files/personal-alice/tree?parent={}", uid_str(&tax)),
            b""
        )
        .status,
        404
    );
    // a grant on the TARGET makes it resolve for bob, and removing it hides it again at once
    let asp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(asp.id, "alice", &tax, "bob", Role::Read, "alice")
        .unwrap();
    assert_eq!(
        json_of(&links_of(&s, &s.bob, "projects-alice", &proj))["links"][0]["state"],
        "ok"
    );
    s.store.remove_folder_member(asp.id, &tax, "bob").unwrap();
    assert_eq!(
        json_of(&links_of(&s, &s.bob, "projects-alice", &proj))["links"][0],
        unavailable
    );
    // the target is deleted: exactly the same answer as "no permission"
    s.store
        .commit_delete(&asp, &["Taxes".into()], &Base::Any, &Actor::new("t"))
        .unwrap();
    let gone = json_of(&links_of(&s, &s.alice, "projects-alice", &proj));
    assert_eq!(gone["links"][0]["state"], "unavailable");
    assert_eq!(gone["links"][0]["target"], Value::Null);
    // it can be removed by someone who writes the folder, never by bob (read only)
    let id = gone["links"][0]["id"].as_i64().unwrap();
    let del = |tok: &str| {
        call(
            &s,
            tok,
            "DELETE",
            &format!("/v1/files/projects-alice/items/{proj}/links/{id}"),
            b"",
        )
        .status
    };
    assert_eq!(del(&s.bob), 403);
    assert_eq!(del(&s.alice), 204);
    assert_eq!(del(&s.alice), 404);
}

#[test]
fn refusals_loop_inside_duplicate_shared_and_unreadable() {
    let s = start(true);
    let proj = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let puid = eri_files_server::api::uid_of(&proj).unwrap();
    let inner = mk(&s, "projects-alice", "Acme/inner");
    let tax = mk(&s, "personal-alice", "Taxes");
    // the container itself, and a folder already inside it
    assert_eq!(
        add_link(
            &s,
            &s.alice,
            "projects-alice",
            &proj,
            "projects-alice",
            &puid,
            json!({})
        )
        .status,
        409
    );
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &proj,
        "projects-alice",
        &inner,
        json!({}),
    );
    assert_eq!(
        (r.status, json_of(&r)["error"]["code"].clone()),
        (409, json!("already_inside"))
    );
    // from a folder inside the project to the project: a loop
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &uid_str(&inner),
        "projects-alice",
        &puid,
        json!({}),
    );
    assert_eq!(
        (r.status, json_of(&r)["error"]["code"].clone()),
        (409, json!("would_loop"))
    );
    // duplicates
    assert_eq!(
        add_link(
            &s,
            &s.alice,
            "projects-alice",
            &proj,
            "personal-alice",
            &tax,
            json!({})
        )
        .status,
        201
    );
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &proj,
        "personal-alice",
        &tax,
        json!({}),
    );
    assert_eq!(
        (r.status, json_of(&r)["error"]["code"].clone()),
        (409, json!("exists"))
    );
    // a link can only live in a Projects space
    let r = add_link(
        &s,
        &s.alice,
        "personal-alice",
        &uid_str(&tax),
        "personal-alice",
        &tax,
        json!({}),
    );
    assert!(r.status == 422 || r.status == 409, "{}", r.status);
    // bob's folder: not readable by alice -> 404 (no probe); shared with her -> asks first
    let bob_f = mk(&s, "personal-bob", "Shared stuff");
    assert_eq!(
        add_link(
            &s,
            &s.alice,
            "projects-alice",
            &proj,
            "personal-bob",
            &bob_f,
            json!({})
        )
        .status,
        404
    );
    let bsp = s.store.space("personal-bob").unwrap();
    s.store
        .set_folder_member(bsp.id, "bob", &bob_f, "alice", Role::Read, "bob")
        .unwrap();
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &proj,
        "personal-bob",
        &bob_f,
        json!({}),
    );
    assert_eq!(
        (r.status, json_of(&r)["error"]["code"].clone()),
        (403, json!("shared_target"))
    );
    assert_eq!(
        add_link(
            &s,
            &s.alice,
            "projects-alice",
            &proj,
            "personal-bob",
            &bob_f,
            json!({"allow_shared": true})
        )
        .status,
        201
    );
    // a stranger cannot add at all
    assert_eq!(
        add_link(
            &s,
            &s.carol,
            "projects-alice",
            &proj,
            "personal-alice",
            &tax,
            json!({})
        )
        .status,
        404
    );
    // a reader of the project folder cannot add (403), and cannot add what she cannot read
    let psp = s.store.space("projects-alice").unwrap();
    s.store
        .set_folder_member(psp.id, "alice", &puid, "bob", Role::Read, "alice")
        .unwrap();
    let t2 = mk(&s, "personal-bob", "Mine");
    assert_eq!(
        add_link(
            &s,
            &s.bob,
            "projects-alice",
            &proj,
            "personal-bob",
            &t2,
            json!({})
        )
        .status,
        403
    );
}

#[test]
fn links_are_not_tree_entries_and_favourites_are_private() {
    let s = start(true);
    let proj = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let tax = mk(&s, "personal-alice", "Taxes Special");
    assert_eq!(
        add_link(
            &s,
            &s.alice,
            "projects-alice",
            &proj,
            "personal-alice",
            &tax,
            json!({})
        )
        .status,
        201
    );
    let tree = call(
        &s,
        &s.alice,
        "GET",
        &format!("/v1/files/projects-alice/tree?parent={proj}"),
        b"",
    );
    assert_eq!(tree.status, 200);
    assert!(!String::from_utf8_lossy(&tree.body).contains("Taxes Special"));
    let ch = call(
        &s,
        &s.alice,
        "GET",
        "/v1/files/projects-alice/changes?since=0",
        b"",
    );
    assert!(!String::from_utf8_lossy(&ch.body).contains("Taxes Special"));
    // favourites
    let put = |tok: &str, sp: &str, id: &[u8; 16]| {
        call(
            &s,
            tok,
            "PUT",
            "/v1/files/favourites",
            json!({"space": sp, "id": uid_str(id)})
                .to_string()
                .as_bytes(),
        )
    };
    let r = put(&s.alice, "personal-alice", &tax);
    assert_eq!(r.status, 201);
    assert_eq!(put(&s.alice, "personal-alice", &tax).status, 409);
    assert_eq!(
        put(&s.bob, "personal-alice", &tax).status,
        404,
        "bob cannot favourite what he cannot see"
    );
    let id = json_of(&r)["id"].as_i64().unwrap();
    assert_eq!(
        json_of(&call(&s, &s.alice, "GET", "/v1/files/favourites", b""))["favourites"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(
        json_of(&call(&s, &s.bob, "GET", "/v1/files/favourites", b""))["favourites"]
            .as_array()
            .unwrap()
            .len(),
        0
    );
    assert_eq!(
        call(
            &s,
            &s.bob,
            "DELETE",
            &format!("/v1/files/favourites/{id}"),
            b""
        )
        .status,
        404
    );
    assert_eq!(
        call(
            &s,
            &s.alice,
            "DELETE",
            &format!("/v1/files/favourites/{id}"),
            b""
        )
        .status,
        204
    );
}

#[test]
fn move_preview_counts_and_says_why_not() {
    let s = start(true);
    let a = mk(&s, "personal-alice", "A");
    let sub = mk(&s, "personal-alice", "A/sub");
    let dst = mk(&s, "personal-alice", "Dst");
    let prev = |from: &[u8; 16], to: &[u8; 16]| {
        json_of(&call(
            &s,
            &s.alice,
            "GET",
            &format!(
                "/v1/files/personal-alice/items/{}/move-preview?to={}",
                uid_str(from),
                uid_str(to)
            ),
            b"",
        ))
    };
    let p = prev(&a, &dst);
    assert_eq!(
        (
            p["can_move"].clone(),
            p["folders"].clone(),
            p["files"].clone()
        ),
        (json!(true), json!(1), json!(0))
    );
    assert_eq!(prev(&a, &sub)["reason"], "would_loop");
    assert_eq!(prev(&a, &a)["reason"], "would_loop");
    // another space: not available, said plainly
    let proj = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let puid = eri_files_server::api::uid_of(&proj).unwrap();
    assert_eq!(prev(&a, &puid)["reason"], "other_space");
    // bob cannot even ask about alice's folder
    assert_eq!(
        call(
            &s,
            &s.bob,
            "GET",
            &format!(
                "/v1/files/personal-alice/items/{}/move-preview?to={}",
                uid_str(&a),
                uid_str(&dst)
            ),
            b""
        )
        .status,
        404
    );
}

#[test]
fn the_owner_credential_can_act_as_a_person_on_a_few_routes_only() {
    let s = start(true);
    let proj = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let tax = mk(&s, "personal-alice", "Taxes");
    let bob_f = mk(&s, "personal-bob", "Private");
    let act =
        |tok: &str, who: &str, read: &str, write: &str, method: &str, path: &str, body: &[u8]| {
            let auth = format!("Bearer {tok}");
            let h = [
                ("Authorization", auth.as_str()),
                ("Content-Type", "application/json"),
                ("X-Eri-Act-As", who),
                ("X-Eri-Act-Read", read),
                ("X-Eri-Act-Write", write),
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
        };
    let link = format!("/v1/files/projects-alice/items/{proj}/links");
    let body = json!({"target_space": "personal-alice", "target": uid_str(&tax)}).to_string();
    // as alice: the same rules as alice's own token
    assert_eq!(
        act(
            &s.owner,
            "alice",
            "alice",
            "alice",
            "POST",
            &link,
            body.as_bytes()
        )
        .status,
        201
    );
    let bad = json!({"target_space": "personal-bob", "target": uid_str(&bob_f)}).to_string();
    assert_eq!(
        act(
            &s.owner,
            "alice",
            "alice",
            "alice",
            "POST",
            &link,
            bad.as_bytes()
        )
        .status,
        404,
        "acting as alice never reaches bob's folder"
    );
    // a person's token cannot use the header; the owner cannot use it anywhere else; a bad scope list is refused
    assert_eq!(
        act(&s.alice, "alice", "alice", "alice", "GET", &link, b"").status,
        403
    );
    assert_eq!(
        act(
            &s.owner,
            "alice",
            "alice",
            "alice",
            "GET",
            "/v1/files/stats",
            b""
        )
        .status,
        403
    );
    let sp = json_of(&act(
        &s.owner,
        "alice",
        "alice",
        "alice",
        "GET",
        "/v1/files/spaces",
        b"",
    ));
    assert!(
        sp.to_string().contains("projects-alice") && !sp.to_string().contains("personal-bob"),
        "only alice's spaces"
    );
    assert_eq!(
        act(&s.owner, "alice", "bob", "bob", "GET", &link, b"").status,
        403
    );
    assert_eq!(
        act(&s.owner, "alice", "alice", "bob", "GET", &link, b"").status,
        403
    );
    assert_eq!(
        act(&s.owner, "all", "all", "all", "GET", &link, b"").status,
        403
    );
    // read-only acting: no writing
    assert_eq!(
        act(
            &s.owner,
            "alice",
            "alice",
            "",
            "POST",
            &link,
            body.as_bytes()
        )
        .status,
        403
    );
}

/// Two people, a personal and a work space: what a project member who cannot read the target learns about it.
#[test]
fn an_unreadable_target_reveals_nothing_in_a_link_a_parent_or_an_error() {
    let s = start(true);
    s.store
        .add_space("work-bob", "work", "bob", "main", None)
        .unwrap();
    let proj = json_of(&ensure(&s, &s.owner, "alice", "pr_1", "Acme"))["id"]
        .as_str()
        .unwrap()
        .to_owned();
    let psp = s.store.space("projects-alice").unwrap();
    let puid = eri_files_server::api::uid_of(&proj).unwrap();
    // alice's own folder, with no label typed: the default label is the folder's name
    let tgt = mk(&s, "personal-alice", "Orchard budget/Pears");
    let r = add_link(
        &s,
        &s.alice,
        "projects-alice",
        &proj,
        "personal-alice",
        &tgt,
        json!({}),
    );
    assert_eq!(r.status, 201);
    let own = json_of(&links_of(&s, &s.alice, "projects-alice", &proj));
    assert_eq!(own["links"][0]["label"], "Pears");
    assert_eq!(own["links"][0]["target"]["parent_name"], "Orchard budget");
    // bob is a reader of the project folder only
    s.store
        .set_folder_member(psp.id, "alice", &puid, "bob", Role::Read, "alice")
        .unwrap();
    let b = json_of(&links_of(&s, &s.bob, "projects-alice", &proj));
    let l = &b["links"][0];
    assert_eq!(l["state"], "unavailable");
    assert_eq!(l["target"], Value::Null);
    assert!(!b.to_string().contains("Pears") && !b.to_string().contains("Orchard"));
    // identical to a link whose target never existed (same keys, same neutral label)
    let mut keys: Vec<_> = l.as_object().unwrap().keys().cloned().collect();
    keys.sort();
    assert_eq!(keys, ["id", "label", "state", "target", "ts"]);
    // a grant on the sub-folder only: the target resolves, the parent's name does not
    let asp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(asp.id, "alice", &tgt, "bob", Role::Read, "alice")
        .unwrap();
    let g = json_of(&links_of(&s, &s.bob, "projects-alice", &proj));
    assert_eq!(g["links"][0]["state"], "ok");
    assert_eq!(g["links"][0]["target"]["name"], "Pears");
    assert_eq!(g["links"][0]["target"]["parent_name"], Value::Null);
    // adding a link: a folder bob cannot read and a folder that does not exist get the same status and message
    let bpsp = s.store.space("projects-alice").unwrap();
    assert_eq!(bpsp.id, psp.id);
    s.store
        .set_folder_member(psp.id, "alice", &puid, "bob", Role::Write, "alice")
        .unwrap();
    let secret = mk(&s, "personal-alice", "Quiet");
    let missing = [7_u8; 16];
    let a = add_link(
        &s,
        &s.bob,
        "projects-alice",
        &proj,
        "personal-alice",
        &secret,
        json!({}),
    );
    let m = add_link(
        &s,
        &s.bob,
        "projects-alice",
        &proj,
        "personal-alice",
        &missing,
        json!({}),
    );
    let o = add_link(
        &s,
        &s.bob,
        "projects-alice",
        &proj,
        "no-such-space",
        &missing,
        json!({}),
    );
    assert_eq!((a.status, m.status, o.status), (404, 404, 404));
    assert_eq!(json_of(&a), json_of(&m));
    assert_eq!(json_of(&a), json_of(&o));
    // a work-space folder linked by its owner into a shared personal project is also hidden from the other member
    let work = mk(&s, "work-bob", "Quarterly pears");
    let w = add_link(
        &s,
        &s.bob,
        "projects-alice",
        &proj,
        "work-bob",
        &work,
        json!({}),
    );
    assert_eq!(w.status, 201, "{}", String::from_utf8_lossy(&w.body));
    let seen = json_of(&links_of(&s, &s.alice, "projects-alice", &proj)).to_string();
    assert!(!seen.contains("Quarterly"), "{seen}");
}

#[test]
fn move_preview_hides_counts_from_a_reader_and_one_answer_for_an_unreadable_destination() {
    let s = start(true);
    let a = mk(&s, "personal-alice", "A");
    let dst = mk(&s, "personal-alice", "Dst");
    let asp = s.store.space("personal-alice").unwrap();
    s.store
        .set_folder_member(asp.id, "alice", &a, "bob", Role::Read, "alice")
        .unwrap();
    let url = |from: &[u8; 16], to: &[u8; 16]| {
        format!(
            "/v1/files/personal-alice/items/{}/move-preview?to={}",
            uid_str(from),
            uid_str(to)
        )
    };
    // the writer sees the counts, the reader does not
    let w = json_of(&call(&s, &s.alice, "GET", &url(&a, &dst), b""));
    assert_eq!(w["shares"], 1);
    let r = call(&s, &s.bob, "GET", &url(&a, &dst), b"");
    // bob cannot write the destination: unreadable, so the answer is the one of a missing destination
    let missing = call(&s, &s.bob, "GET", &url(&a, &[9_u8; 16]), b"");
    assert_eq!((r.status, json_of(&r)), (missing.status, json_of(&missing)));
    assert_eq!(r.status, 404);
    // a destination bob may read and write, but a source he only reads: no counts
    s.store
        .set_folder_member(asp.id, "alice", &dst, "bob", Role::Write, "alice")
        .unwrap();
    let r = json_of(&call(&s, &s.bob, "GET", &url(&a, &dst), b""));
    assert_eq!(r["shares"], Value::Null);
    assert_eq!(r["linked_from"], Value::Null);
}

/// The narrow service credential of the Projects space (SPEC 1012.8): scope `projects-service`, minted on the host.
#[test]
fn the_projects_service_credential_reaches_the_projects_space_and_nothing_else() {
    let s = start(true);
    let svc = eri_files_server::auth::new_token().unwrap();
    s.store
        .add_device("projects-svc", "projects-service", &svc)
        .unwrap();
    // it does what the assistant needs: ensure (idempotent) ...
    let e1 = ensure(&s, &svc, "alice", "pr_1", "Acme");
    assert_eq!(e1.status, 200);
    let proj = json_of(&e1)["id"].as_str().unwrap().to_owned();
    assert_eq!(ensure(&s, &svc, "alice", "pr_1", "Acme").status, 200);
    // ... and sees the Projects spaces only
    let l = json_of(&call(&s, &svc, "GET", "/v1/files/spaces", b""));
    let names: Vec<&str> = l["spaces"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["name"].as_str().unwrap())
        .collect();
    assert_eq!(names, vec!["projects-alice"]);
    // the grants of a project folder: only inside a Projects space
    let grant = format!("/v1/files/projects-alice/items/{proj}/service-members/bob");
    let put = call(
        &s,
        &svc,
        "PUT",
        &grant,
        br#"{"role":"read","granted_by":"project:pr_1"}"#,
    );
    assert_eq!(put.status, 200);
    assert_eq!(
        call(
            &s,
            &svc,
            "GET",
            "/v1/files/projects-alice/service-members?granted_by=project:pr_1",
            b""
        )
        .status,
        200
    );
    assert_eq!(
        call(
            &s,
            &svc,
            "PUT",
            "/v1/files/personal-alice/items/00000000-0000-0000-0000-000000000000/service-members/bob",
            br#"{"role":"read","granted_by":"project:pr_1"}"#
        )
        .status,
        403
    );
    // everything else is refused: other spaces, content, delete, devices, WebDAV, the admin routes
    let tax = mk(&s, "personal-alice", "Taxes");
    for (m, p) in [
        ("GET", "/v1/files/personal-alice/tree".to_owned()),
        (
            "GET",
            format!("/v1/files/personal-alice/items/{}", uid_str(&tax)),
        ),
        (
            "GET",
            format!("/v1/files/projects-alice/items/{proj}/content"),
        ),
        (
            "GET",
            format!("/v1/files/projects-alice/items/{proj}/links"),
        ),
        ("DELETE", format!("/v1/files/projects-alice/items/{proj}")),
        ("GET", "/v1/files/devices".to_owned()),
        ("POST", "/v1/files/devices".to_owned()),
        ("GET", "/dav/projects-alice/".to_owned()),
    ] {
        assert_eq!(call(&s, &svc, m, &p, b"{}").status, 403, "{m} {p}");
    }
    // a person's credential and the narrow one are not the same thing: alice may not use the service route
    assert_eq!(ensure(&s, &s.alice, "alice", "pr_2", "X").status, 403);
    // acting as a person: the read and link routes only, with the person's own scopes
    let act = |m: &str, p: &str, body: &[u8]| {
        let auth = format!("Bearer {svc}");
        let h = [
            ("Authorization", auth.as_str()),
            ("Content-Type", "application/json"),
            ("X-Eri-Act-As", "alice"),
            ("X-Eri-Act-Read", "alice"),
            ("X-Eri-Act-Write", "alice"),
        ];
        httpc::request(
            m,
            &format!("{}{p}", s.base),
            &h,
            body,
            Duration::from_secs(30),
            1 << 24,
        )
        .unwrap()
    };
    assert_eq!(act("GET", "/v1/files/spaces", b"").status, 200);
    assert_eq!(act("GET", "/v1/files/personal-alice/tree", b"").status, 200);
    assert_eq!(
        act(
            "GET",
            &format!("/v1/files/projects-alice/items/{proj}/links"),
            b""
        )
        .status,
        200
    );
    let body = json!({"target_space": "personal-alice", "target": uid_str(&tax)}).to_string();
    assert_eq!(
        act(
            "POST",
            &format!("/v1/files/projects-alice/items/{proj}/links"),
            body.as_bytes()
        )
        .status,
        201
    );
    // the owner credential could read an item and its content as a person; the narrow one cannot, and cannot unlink
    for (m, p) in [
        (
            "GET",
            format!("/v1/files/personal-alice/items/{}", uid_str(&tax)),
        ),
        (
            "GET",
            format!("/v1/files/personal-alice/items/{}/content", uid_str(&tax)),
        ),
        (
            "DELETE",
            format!("/v1/files/projects-alice/items/{proj}/links/1"),
        ),
    ] {
        assert_eq!(act(m, &p, b"").status, 403, "{m} {p}");
    }
    // and it cannot be minted through the API, not even by the owner
    let mint = call(
        &s,
        &s.owner,
        "POST",
        "/v1/files/devices",
        br#"{"name":"x","scope":"projects-service"}"#,
    );
    assert_eq!(mint.status, 403);
}
