// SPDX-License-Identifier: MPL-2.0
//! The document-manager import against a fake document manager (invented data) and the real ERI Files server, both in this process.
//! Every invented name carries `ZQX`, so a test can look for a leaked name in everything the tool prints.

mod common;

use common::Srv;
use common::fakepl::{FakePl, md5_hex};
use eri_files_migrate::dest::Dest;
use eri_files_migrate::http::{Auth, Client};
use eri_files_migrate::paperless::{Cfg, Job, Pl, run, verify};
use eri_files_migrate::run::{Options, Report};
use eri_files_migrate::state::State;
use serde_json::{Value, json};
use std::path::PathBuf;

const TOKEN: &str = "tok-ZQX-secret";

fn bytes(n: usize, seed: u8) -> Vec<u8> {
    (0..n)
        .map(|i| (i as u8).wrapping_mul(13).wrapping_add(seed))
        .collect()
}

fn doc(id: i64, extra: Value) -> Value {
    let mut d = json!({"id": id, "title": format!("ZQX doc {id}"), "created": "2021-03-05T23:30:00+01:00", "owner": 1,
        "correspondent": 1, "document_type": 1, "tags": [], "original_file_name": format!("scan{id}.PDF"),
        "mime_type": "application/pdf", "notes": [], "custom_fields": [],
        "content": format!("  text of ZQX document {id}  ")});
    for (k, v) in extra.as_object().unwrap() {
        d[k] = v.clone();
    }
    d
}

fn named(rows: &[(i64, &str)], key: &str) -> Vec<Value> {
    rows.iter().map(|(i, n)| json!({"id": i, key: n})).collect()
}

struct Env {
    pl: FakePl,
    srv: Srv,
    work: PathBuf,
    cfg: Cfg,
}

fn config() -> Cfg {
    Cfg::parse(
        br#"{"version":1,
        "owners":[
          {"user":"*","tags":["family"],"space":"family","owner":"family"},
          {"user":"Alice","space":"personal-alice","owner":"alice"}],
        "folder":"Archive/{year}/{correspondent}","name":"{date} {title}",
        "amount_field":"Amount","skip_tags":["inbox"],"exclude_tags":["zqx-nocopy"]}"#,
    )
    .unwrap()
}

impl Env {
    fn new() -> Env {
        let pl = FakePl::start(TOKEN);
        pl.list(
            "/api/users/",
            named(&[(1, "Alice"), (2, "bob")], "username"),
        );
        pl.list(
            "/api/correspondents/",
            named(&[(1, "ZQX Energy Co"), (2, "ZQX/Bank:Branch")], "name"),
        );
        pl.list("/api/document_types/", named(&[(1, "Invoice")], "name"));
        pl.list(
            "/api/tags/",
            named(
                &[(1, "Inbox"), (2, "Tax"), (3, "ZQX-nocopy"), (4, "Family")],
                "name",
            ),
        );
        pl.list(
            "/api/custom_fields/",
            vec![
                json!({"id": 7, "name": "Amount", "data_type": "monetary"}),
                json!({"id": 8, "name": "Ref", "data_type": "string"}),
            ],
        );
        pl.doc(
            doc(1, json!({"tags": [2, 1], "notes": [{"id": 1, "note": "call back"}, {"id": 2, "note": "second note"}], "custom_fields": [{"field": 7, "value": "EUR12.50"}, {"field": 8, "value": "r-1"}]})),
            b"first original",
        );
        // same title, same date, same folder: the second gets `(2)`
        pl.doc(doc(2, json!({"title": "ZQX doc 1"})), b"second original");
        // no correspondent, no date, no title, no original name
        pl.doc(doc(3, json!({"title": "", "created": null, "correspondent": null, "original_file_name": ""})), b"third");
        // a person nobody maps, and one routed by tag to the family space
        pl.doc(doc(4, json!({"owner": 2})), b"bob private");
        pl.doc(doc(5, json!({"owner": 2, "tags": [4]})), b"family doc");
        pl.doc(doc(6, json!({"tags": [3]})), b"not copied");
        pl.doc(doc(7, json!({"correspondent": 2})), &bytes(5 << 20, 3));
        pl.doc(doc(8, json!({})), b"damaged on the way");
        pl.inner.lock().unwrap().bad_checksum.insert(8);
        let srv = Srv::start(&["personal-alice", "family"]);
        let work = srv.dir.join("work");
        std::fs::create_dir_all(&work).unwrap();
        Env {
            pl,
            srv,
            work,
            cfg: config(),
        }
    }

    fn client(&self) -> Pl {
        Pl::new(Client::new(&self.pl.url(), Auth::Header(format!("Token {TOKEN}")), &[]).unwrap())
    }

    fn dest(&self) -> Dest {
        Dest::new(Client::new(&self.srv.url, Auth::bearer(&self.srv.token), &[]).unwrap())
    }

    fn opts(&self, apply: bool) -> Options {
        Options {
            apply,
            spool: self.work.join("spool"),
            retries: 0,
            ..Options::default()
        }
    }

    fn state_path(&self) -> PathBuf {
        self.work.join("state.jsonl")
    }

    fn ids_path(&self) -> PathBuf {
        self.work.join("ids.jsonl")
    }

    fn go_with(&self, apply: bool, max: Option<u64>) -> (Report, Result<(), String>) {
        let mut st = State::open(&self.state_path(), apply).unwrap();
        let mut rep = Report::new(None).unwrap();
        let mut o = self.opts(apply);
        o.max_files = max;
        let (pl, d) = (self.client(), self.dest());
        let ids = self.ids_path();
        let j = Job {
            pl: &pl,
            cfg: &self.cfg,
            opts: &o,
            identities_out: Some(&ids),
        };
        let r = run(&j, Some(&d), &mut st, &mut rep);
        (rep, r)
    }

    fn go(&self, apply: bool) -> Report {
        let (rep, r) = self.go_with(apply, None);
        r.unwrap();
        rep
    }

    fn state(&self) -> State {
        State::open(&self.state_path(), false).unwrap()
    }

    fn item(&self, key: &str) -> Value {
        let st = self.state();
        let r = &st.recs[key];
        self.dest().item(&r.space, &r.uid).unwrap().unwrap()
    }
}

fn rendered(rep: &Report) -> String {
    let mut v = Vec::new();
    rep.print(&mut v);
    String::from_utf8(v).unwrap()
}

#[test]
fn dry_run_reads_plans_and_writes_nothing() {
    let e = Env::new();
    let rep = e.go(false);
    assert_eq!(rep.get("documents_total"), 8);
    assert_eq!(rep.get("skipped_excluded_tag"), 1);
    assert_eq!(rep.get("skipped_unmapped_owner"), 1);
    assert_eq!(rep.get("documents_planned"), 6);
    assert_eq!(rep.get("files_to_copy"), 6);
    assert_eq!(rep.get("renamed_collision"), 1);
    assert_eq!(rep.get("no_correspondent"), 1);
    assert_eq!(rep.get("no_date"), 1);
    assert_eq!(rep.get("no_amount"), 5);
    assert_eq!(rep.get("with_notes"), 1);
    assert_eq!(rep.get("custom_fields_not_carried"), 1);
    // nothing downloaded, no state, nothing in the destination, no identities file
    assert_eq!(e.pl.total_downloads(), 0);
    assert!(!e.state_path().exists() && !e.ids_path().exists());
    assert!(std::fs::read_dir(e.srv.space_dir("personal-alice")).map_or(true, |d| d.count() == 0));
    // the pages were followed through the path of `next`, and the source saw GET only
    assert!(e.pl.methods().iter().all(|m| m == "GET"));
    assert!(!rendered(&rep).contains("ZQX"));
}

#[test]
fn apply_copies_originals_and_carries_the_metadata() {
    let e = Env::new();
    let rep = e.go(true);
    assert_eq!(rep.get("copied"), 5, "{}", rendered(&rep));
    assert_eq!(rep.get("problem_checksum_mismatch"), 1);
    assert!(e.pl.methods().iter().all(|m| m == "GET"));
    assert_eq!(e.pl.downloads(6), 0);
    assert_eq!(e.pl.downloads(4), 0);
    let base = e.srv.space_dir("personal-alice");
    // the original bytes, under year / correspondent, names cleaned; the date is the first 10 characters (no time zone shift)
    let f1 = base.join("Archive/2021/ZQX Energy Co/2021-03-05 ZQX doc 1.pdf");
    assert_eq!(std::fs::read(&f1).unwrap(), b"first original");
    assert_eq!(
        std::fs::read(base.join("Archive/2021/ZQX Energy Co/2021-03-05 ZQX doc 1 (2).pdf"))
            .unwrap(),
        b"second original"
    );
    // missing correspondent, date and title, and no original name (the mime gives the extension)
    assert_eq!(
        std::fs::read(base.join("Archive/Undated/No correspondent/0000-00-00 document 3.pdf"))
            .unwrap(),
        b"third"
    );
    // reserved characters of a correspondent do not make a folder level or a bad name
    assert_eq!(
        std::fs::read(base.join("Archive/2021/ZQX-Bank_Branch/2021-03-05 ZQX doc 7.pdf"))
            .unwrap()
            .len(),
        5 << 20
    );
    // routed by tag to the family space
    assert_eq!(
        std::fs::read(
            e.srv
                .space_dir("family")
                .join("Archive/2021/ZQX Energy Co/2021-03-05 ZQX doc 5.pdf")
        )
        .unwrap(),
        b"family doc"
    );
    // the doc record
    let d = e.item("paperless:1")["doc"].clone();
    assert_eq!(d["title"], "ZQX doc 1");
    assert_eq!(d["correspondent"], "ZQX Energy Co");
    assert_eq!(d["doc_type"], "Invoice");
    assert_eq!(d["doc_date"], "2021-03-05");
    assert_eq!(d["amount"], "12.50");
    assert_eq!(d["currency"], "EUR");
    assert_eq!(
        d["tags"],
        json!(["tax"]),
        "inbox is skipped, the rest lower-cased"
    );
    assert_eq!(d["summary"], "call back\n\nsecond note");
    assert_eq!(d["status"], "done");
    assert_eq!(d["source"], "person");
    // a document with nothing to carry still has its record from what it has (no empty field was sent)
    let d3 = e.item("paperless:3")["doc"].clone();
    assert!(d3["doc_date"].is_null() && d3["correspondent"].is_null());
    // the identities, for `eri-files identity-import`
    let ids: Vec<Value> = std::fs::read_to_string(e.ids_path())
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(ids.len(), 5);
    let one = ids.iter().find(|i| i["href"] == "paperless:1").unwrap();
    assert_eq!(
        (
            one["source"].as_str(),
            one["owner"].as_str(),
            one["space"].as_str()
        ),
        (Some("paperless"), Some("alice"), Some("personal-alice"))
    );
    assert_eq!(one["content_md5"], md5_hex(b"text of ZQX document 1"));
    let fam = ids.iter().find(|i| i["href"] == "paperless:5").unwrap();
    assert_eq!(fam["owner"], "family");
    // the state and identities files are private, and nothing printed names a document
    use std::os::unix::fs::PermissionsExt;
    for p in [e.state_path(), e.ids_path()] {
        assert_eq!(
            std::fs::metadata(p).unwrap().permissions().mode() & 0o777,
            0o600
        );
    }
    assert!(!rendered(&rep).contains("ZQX") && !rendered(&rep).contains(TOKEN));
    // the file time is the document date
    assert_eq!(e.item("paperless:1")["mtime"], 1_614_902_400);
}

#[test]
fn a_second_run_does_nothing_and_a_stopped_run_continues() {
    let e = Env::new();
    let (r1, res) = e.go_with(true, Some(2));
    res.unwrap();
    assert_eq!(r1.get("copied"), 2);
    assert_eq!(r1.get("stopped_at_max_files"), 1);
    let d_after_1 = e.pl.total_downloads();
    let r2 = e.go(true);
    assert_eq!(r2.get("already_done"), 2);
    assert_eq!(r2.get("copied"), 3);
    // no document was downloaded twice
    for id in [1, 2, 3, 5, 7] {
        assert_eq!(e.pl.downloads(id), 1, "document {id}");
    }
    assert!(e.pl.total_downloads() > d_after_1);
    let r3 = e.go(true);
    assert_eq!(r3.get("already_done"), 5);
    assert_eq!(
        r3.get("copied") + r3.get("meta_sent"),
        0,
        "{}",
        rendered(&r3)
    );
    // a lost state file is safe: the same bytes are already there
    std::fs::remove_file(e.state_path()).unwrap();
    let r4 = e.go(true);
    assert_eq!(r4.get("already_there"), 5, "{}", rendered(&r4));
    assert_eq!(r4.get("copied"), 0);
}

#[test]
fn a_crash_between_the_bytes_and_the_metadata_sends_only_the_metadata() {
    let e = Env::new();
    e.go(true);
    // make document 1 look as if the run died after the commit: bytes done, metadata not
    let mut st = State::open(&e.state_path(), true).unwrap();
    let mut r = st.recs["paperless:1"].clone();
    r.st = "bytes".into();
    r.fp.clear();
    st.put(r).unwrap();
    drop(st);
    let before = e.pl.downloads(1);
    let rep = e.go(true);
    assert_eq!(rep.get("meta_updated"), 1);
    assert_eq!(rep.get("copied"), 0);
    assert_eq!(
        e.pl.downloads(1),
        before,
        "the file is not downloaded again"
    );
    assert_eq!(
        e.item("paperless:1")["doc"]["correspondent"],
        "ZQX Energy Co"
    );
}

#[test]
fn a_later_edit_in_the_source_updates_the_record_but_never_moves_the_file() {
    let e = Env::new();
    e.go(true);
    let path_before = e.state().recs["paperless:1"].dest.clone();
    e.pl.edit(1, "correspondent", json!(2));
    e.pl.edit(1, "title", json!("ZQX renamed"));
    let before = e.pl.downloads(1);
    let rep = e.go(true);
    assert_eq!(rep.get("meta_updated"), 1, "{}", rendered(&rep));
    assert_eq!(rep.get("copied"), 0);
    assert_eq!(e.pl.downloads(1), before);
    assert_eq!(e.state().recs["paperless:1"].dest, path_before);
    let d = e.item("paperless:1")["doc"].clone();
    assert_eq!(
        (d["correspondent"].as_str(), d["title"].as_str()),
        (Some("ZQX/Bank:Branch"), Some("ZQX renamed"))
    );
    assert!(
        e.srv
            .space_dir("personal-alice")
            .join(&path_before)
            .exists()
    );
}

#[test]
fn identities_attach_on_the_host_and_attaching_again_changes_nothing() {
    let e = Env::new();
    e.go(true);
    let text = std::fs::read_to_string(e.ids_path()).unwrap();
    let dry = eri_files_server::identity_import::run(&e.srv.store, &text, false);
    assert_eq!(dry.get("would_attach"), Some(&5));
    assert!(
        e.srv
            .store
            .identity_find("paperless", "alice", "paperless:1")
            .unwrap()
            .is_none()
    );
    let done = eri_files_server::identity_import::run(&e.srv.store, &text, true);
    assert_eq!(done.get("attached"), Some(&5));
    let idn = e
        .srv
        .store
        .identity_find("paperless", "alice", "paperless:1")
        .unwrap()
        .unwrap();
    assert_eq!(idn.scope, "owner");
    assert_eq!(
        e.srv
            .store
            .identity_find("paperless", "family", "paperless:5")
            .unwrap()
            .unwrap()
            .state,
        "indexed"
    );
    let again = eri_files_server::identity_import::run(&e.srv.store, &text, true);
    assert_eq!(again.get("already_attached"), Some(&5));
    assert!(!again.contains_key("attached"));
    // a line for an item that is not in the named space is refused
    let wrong = text.replace("personal-alice", "family");
    let r = eri_files_server::identity_import::run(&e.srv.store, &wrong, true);
    assert!(r.contains_key("item_missing"));
}

#[test]
fn verify_reads_back_bytes_and_records() {
    let e = Env::new();
    e.go(true);
    let mut rep = Report::new(None).unwrap();
    let (pl, d) = (e.client(), e.dest());
    let st = e.state();
    let o = Options {
        full: true,
        ..e.opts(false)
    };
    let j = Job {
        pl: &pl,
        cfg: &e.cfg,
        opts: &o,
        identities_out: None,
    };
    verify(&j, &d, &st, &mut rep).unwrap();
    assert_eq!(rep.get("imported_documents"), 5);
    assert_eq!(rep.get("check_ok"), 5);
    assert_eq!(rep.get("meta_ok"), 5);
    assert_eq!(rep.get("remaining_documents"), 1, "the damaged one");
    // the destination is damaged by hand: verify says so
    let p = e
        .srv
        .space_dir("personal-alice")
        .join("Archive/2021/ZQX Energy Co/2021-03-05 ZQX doc 1.pdf");
    let _ = p; // a changed record is enough here (the bytes check is covered by the WebDAV tests)
    e.dest()
        .doc_patch(
            "personal-alice",
            &st.recs["paperless:1"].uid,
            &json!({"correspondent": "ZQX Other"}),
        )
        .unwrap();
    let mut rep2 = Report::new(None).unwrap();
    verify(&j, &d, &st, &mut rep2).unwrap();
    assert_eq!(rep2.get("problem_meta_mismatch"), 1);
}

#[test]
fn a_refused_token_and_a_host_that_is_not_allowed_are_named_by_code() {
    let e = Env::new();
    let bad = Pl::new(Client::new(&e.pl.url(), Auth::Header("Token wrong".into()), &[]).unwrap());
    let mut st = State::open(&e.state_path(), false).unwrap();
    let mut rep = Report::new(None).unwrap();
    let o = e.opts(false);
    let j = Job {
        pl: &bad,
        cfg: &e.cfg,
        opts: &o,
        identities_out: None,
    };
    assert!(
        run(&j, None, &mut st, &mut rep)
            .unwrap_err()
            .contains("unauthorized")
    );
    e.pl.inner.lock().unwrap().html400 = true;
    let good = e.client();
    let j = Job {
        pl: &good,
        cfg: &e.cfg,
        opts: &o,
        identities_out: None,
    };
    assert!(
        run(&j, None, &mut st, &mut rep)
            .unwrap_err()
            .contains("host_not_allowed")
    );
}

#[test]
fn the_command_line_reads_secrets_from_files_and_prints_counts_only() {
    let e = Env::new();
    let tok = e.work.join("pl-token");
    std::fs::write(&tok, TOKEN).unwrap();
    let cfg = e.work.join("cfg.json");
    std::fs::write(
        &cfg,
        r#"{"version":1,"owners":[{"user":"alice","space":"personal-alice","owner":"alice"}]}"#,
    )
    .unwrap();
    let exe = env!("CARGO_BIN_EXE_eri-files-migrate");
    let run = |envs: &[(&str, String)]| {
        let mut c = std::process::Command::new(exe);
        c.args(["paperless", "run", "--config"])
            .arg(&cfg)
            .arg("--state")
            .arg(e.state_path());
        c.env_remove("ERI_MIGRATE_PAPERLESS_TOKEN")
            .env_remove("ERI_MIGRATE_PAPERLESS_TOKEN_FILE");
        for (k, v) in envs {
            c.env(k, v);
        }
        c.output().unwrap()
    };
    let ok = run(&[
        ("ERI_MIGRATE_PAPERLESS_URL", e.pl.url()),
        (
            "ERI_MIGRATE_PAPERLESS_TOKEN_FILE",
            tok.display().to_string(),
        ),
    ]);
    let out =
        String::from_utf8_lossy(&ok.stdout).into_owned() + &String::from_utf8_lossy(&ok.stderr);
    assert!(ok.status.success(), "{out}");
    assert!(out.contains("mode=dry-run") && out.contains("files_to_copy="));
    assert!(!out.contains("ZQX") && !out.contains(TOKEN));
    // no token: a code, exit 64
    let none = run(&[("ERI_MIGRATE_PAPERLESS_URL", e.pl.url())]);
    assert_eq!(none.status.code(), Some(64));
    assert!(String::from_utf8_lossy(&none.stderr).contains("error=source_token_required"));
    assert!(!e.state_path().exists());
}
