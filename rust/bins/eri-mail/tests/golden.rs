// SPDX-License-Identifier: MPL-2.0
//! The golden harness of the contract (`docs/dev/eri-mail-core-contract.md` §7): replays `shared/mail-golden/expected.json` over HTTP
//! against this service, the stores being the ones the Python ORACLE wrote (`eri-mail-core/tests/materialise.py`), opened read-only.
//!
//! `ERI_MAIL_GOLDEN_STORE=<dir>` points at the materialised directory (`store/`, `key`, `mailboxes.json`). Without it the test
//! SKIPS and says so on stderr (CI sets it once the image step exists). Steps of slices not yet implemented (search, pins) are
//! counted and listed, never silently passed. `cid` and cursors are compared through a bijection, as the contract's normalisation.

use eri_mail_core::crypto::MasterKey;
use eri_mail_core::unified::Service;
use eri_mail_server::{App, router};
use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
use serde_json::Value;
use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::sync::Arc;

const NOW: i64 = 1_796_169_600;
/// Steps of slices not implemented yet: reported, never counted as passed. Empty since search and the pins landed.
const NOT_YET: [&str; 0] = [];

fn serve(dir: &std::path::Path, enabled: bool) -> SocketAddr {
    let key = std::fs::read_to_string(dir.join("key")).unwrap();
    let master = MasterKey::from_key_text(&key).unwrap();
    let boxes = std::fs::read_to_string(dir.join("mailboxes.json")).unwrap();
    let svc = Service::new(dir.join("store"), master, &boxes, Box::new(|| NOW)).unwrap();
    let app = App {
        service: Arc::new(svc),
        enabled,
        pin_writes: true,
    };
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.set_nonblocking(true).unwrap();
    let addr = l.local_addr().unwrap();
    std::thread::spawn(move || {
        let rt = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(2)
            .enable_all()
            .build()
            .unwrap();
        rt.block_on(async {
            let l = tokio::net::TcpListener::from_std(l).unwrap();
            axum::serve(l, router(app)).await.unwrap();
        });
    });
    addr
}

fn http(
    addr: SocketAddr,
    method: &str,
    path_q: &str,
    person: &str,
    kind: &str,
    body: &str,
) -> (u16, Value) {
    let mut s = TcpStream::connect(addr).unwrap();
    write!(s, "{method} {path_q} HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\nX-ERI-Person: {person}\r\nX-ERI-Actor-Kind: {kind}\r\n\r\n{body}", body.len()).unwrap();
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).unwrap();
    let text = String::from_utf8_lossy(&raw).into_owned();
    let (head, body) = text.split_once("\r\n\r\n").unwrap();
    let status: u16 = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    (
        status,
        serde_json::from_str(body.trim()).unwrap_or(Value::Null),
    )
}

fn copy_tree(from: &std::path::Path) -> PathBuf {
    static N: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let to = std::env::temp_dir().join(format!(
        "eri-mail-golden-{}-{}",
        std::process::id(),
        N.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    ));
    fn walk(a: &std::path::Path, b: &std::path::Path) {
        std::fs::create_dir_all(b).unwrap();
        for e in std::fs::read_dir(a).unwrap() {
            let e = e.unwrap();
            let t = b.join(e.file_name());
            if e.file_type().unwrap().is_dir() {
                walk(&e.path(), &t);
            } else {
                std::fs::copy(e.path(), &t).unwrap();
            }
        }
    }
    walk(from, &to);
    to
}

fn enc(s: &str) -> String {
    utf8_percent_encode(s, NON_ALPHANUMERIC).to_string()
}

/// expected (normalised: `$cid:n`, `$cursor`) against actual: cids through a bijection, cursors by presence.
fn same(
    e: &Value,
    a: &Value,
    cids: &mut HashMap<String, String>,
    back: &mut HashMap<String, String>,
    at: &str,
    diffs: &mut Vec<String>,
) {
    match (e, a) {
        (Value::Object(eo), Value::Object(ao)) => {
            for (k, ev) in eo {
                let p = format!("{at}.{k}");
                match ao.get(k) {
                    None => diffs.push(format!("{p}: missing")),
                    Some(av) if k == "cid" => {
                        let (es, as_) = (
                            ev.as_str().unwrap_or(""),
                            av.as_str().unwrap_or("").to_string(),
                        );
                        if cids.get(es).is_some_and(|x| *x != as_)
                            || back.get(&as_).is_some_and(|x| x != es)
                        {
                            diffs.push(format!("{p}: cid mapping is not a bijection"));
                        }
                        cids.insert(es.to_string(), as_.clone());
                        back.insert(as_, es.to_string());
                    }
                    Some(av) if k == "next_cursor" => {
                        if ev.is_null() != av.is_null() {
                            diffs.push(format!("{p}: expected {ev}, got a different presence"));
                        }
                    }
                    Some(av) if k == "score" => {
                        // the contract rounds scores to 6 significant digits
                        let r = |v: &Value| {
                            v.as_f64()
                                .and_then(|x| format!("{x:.5e}").parse::<f64>().ok())
                        };
                        if r(ev) != r(av) {
                            diffs.push(format!("{p}: expected {ev}, got {av}"));
                        }
                    }
                    Some(av) => same(ev, av, cids, back, &p, diffs),
                }
            }
            for k in ao.keys().filter(|k| !eo.contains_key(*k)) {
                diffs.push(format!("{at}.{k}: unexpected"));
            }
        }
        (Value::Array(ea), Value::Array(aa)) => {
            if ea.len() != aa.len() {
                diffs.push(format!("{at}: length {} != {}", ea.len(), aa.len()));
            }
            for (i, (x, y)) in ea.iter().zip(aa).enumerate() {
                same(x, y, cids, back, &format!("{at}[{i}]"), diffs);
            }
        }
        _ if e == a => {}
        _ => diffs.push(format!("{at}: expected {e}, got {a}")),
    }
}

fn golden_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../shared/mail-golden")
}

/// The fixtures are in the tree: a missing file is a failure, never a skip.
#[test]
fn replays_every_golden_step_on_stores_written_by_the_rust_writer() {
    let out = std::env::temp_dir().join(format!("eri-mail-rs-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&out);
    let ds = std::fs::read_to_string(golden_dir().join("dataset.json"))
        .expect("shared/mail-golden/dataset.json");
    eri_mail_core::fixture::build_golden_stores(&ds, &out)
        .expect("the Rust writer builds the golden stores");
    replay(&out);
}

/// Optional cross-check: the same steps on stores written by the Python oracle (`materialise.sh`). Skips without the variable.
#[test]
fn replays_every_golden_step_on_stores_written_by_the_python_oracle() {
    let Some(dir) = std::env::var("ERI_MAIL_GOLDEN_STORE")
        .ok()
        .filter(|d| !d.is_empty())
    else {
        eprintln!(
            "SKIPPED: ERI_MAIL_GOLDEN_STORE is not set (cross-check against the Python oracle, docs/dev/eri-mail.md)"
        );
        return;
    };
    replay(&PathBuf::from(dir));
}

fn replay(dir: &std::path::Path) {
    // the pin steps write: work on a copy, never on the fixture
    let dir = copy_tree(dir);
    let text = std::fs::read_to_string(golden_dir().join("expected.json"))
        .expect("shared/mail-golden/expected.json");
    let expected: Value = serde_json::from_str(&text).unwrap();
    let on = serve(&dir, true);
    let off = serve(&dir, false);
    let mut ran: HashMap<String, Value> = HashMap::new();
    let (mut cids, mut back) = (HashMap::new(), HashMap::new());
    let (mut passed, mut failed, mut skipped) = (0, vec![], vec![]);
    for st in expected["steps"].as_array().unwrap() {
        let name = st["name"].as_str().unwrap();
        let req = &st["request"];
        let path = req["path"].as_str().unwrap();
        if NOT_YET.contains(&name) {
            skipped.push(name.to_string());
            continue;
        }
        let mut path = path.to_string();
        if let Some(i) = path.find("$cid:") {
            let rest = &path[i + 5..];
            let (step, subj) = rest.split_once(':').unwrap();
            let items = ran
                .get(step)
                .and_then(|b| b["items"].as_array())
                .unwrap_or_else(|| panic!("{name}: step {step} did not run"));
            let cid = items.iter().find(|x| x["subject"] == subj).unwrap()["cid"]
                .as_str()
                .unwrap();
            path = format!("{}{}", &path[..i], enc(cid));
        }
        let mut qs = vec![];
        if let Some(q) = req["query"].as_object() {
            for (k, v) in q {
                let vals: Vec<String> = match v {
                    Value::Array(a) => a.iter().map(|x| x.as_str().unwrap().to_string()).collect(),
                    other => vec![other.as_str().unwrap().to_string()],
                };
                for mut val in vals {
                    if k == "cursor" && val.starts_with('$') {
                        // a cursor reference to a step without a next page is a broken fixture (gen.py refuses it too)
                        match ran[&val[1..]]["next_cursor"].as_str() {
                            Some(c) => val = c.to_string(),
                            None => panic!("{name}: step {} has no next_cursor", &val[1..]),
                        }
                    }
                    qs.push(format!("{}={}", enc(k), enc(&val)));
                }
            }
        }
        let url = if qs.is_empty() {
            path
        } else {
            format!("{path}?{}", qs.join("&"))
        };
        let kind = if st["as"] == "service_token" {
            "service"
        } else {
            "person"
        };
        let sent = req.get("body").map(Value::to_string).unwrap_or_default();
        let (status, body) = http(
            if st["as"] == "flag_off" { off } else { on },
            req["method"].as_str().unwrap(),
            &url,
            st["person"].as_str().unwrap(),
            kind,
            &sent,
        );
        let mut diffs = vec![];
        let want = &st["response"];
        if status != want["status"].as_u64().unwrap() as u16 {
            diffs.push(format!("status {status} != {}", want["status"]));
        } else if let Some(code) = want.get("error_code") {
            if body["error"]["code"] != *code {
                diffs.push(format!("error code {} != {code}", body["error"]["code"]));
            }
        } else {
            same(&want["body"], &body, &mut cids, &mut back, "", &mut diffs);
        }
        if diffs.is_empty() {
            passed += 1;
        } else {
            failed.push(format!(
                "{name}: {}",
                diffs
                    .iter()
                    .take(4)
                    .cloned()
                    .collect::<Vec<_>>()
                    .join(" | ")
            ));
        }
        ran.insert(name.to_string(), body);
    }
    eprintln!(
        "mail golden: {passed} passed, {} failed, {} not yet implemented ({})",
        failed.len(),
        skipped.len(),
        skipped.join(", ")
    );
    assert!(
        failed.is_empty(),
        "golden mismatches:\n{}",
        failed.join("\n")
    );
    assert!(passed >= 54, "too few steps ran");
}
