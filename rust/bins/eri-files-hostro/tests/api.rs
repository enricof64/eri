// SPDX-License-Identifier: MPL-2.0
//! The helper over real HTTP: the gates (network, owner token, TOTP session), the policy (metadata by default, content
//! only where a rule says so, `deny` invisible), the merged share view, sizes, spin-down, the audit log, and a run as an
//! unprivileged user. The server is the real router on a loopback socket.

use eri_files_hostro::api::{Hostro, router};
use eri_files_hostro::authn::{self, Gate};
use eri_files_hostro::policy::Policy;
use serde_json::Value;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::os::unix::fs::symlink;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

const OWNER: &str = "owner-token-for-tests";
const SECRET: &[u8] = b"0123456789abcdef0123456789abcdef";

fn tmp(tag: &str) -> PathBuf {
    static N: AtomicU64 = AtomicU64::new(0);
    let d = std::env::temp_dir().join(format!(
        "hostro-api-{tag}-{}-{}",
        std::process::id(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&d).unwrap();
    d
}

struct Resp {
    status: u16,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}

impl Resp {
    fn json(&self) -> Value {
        serde_json::from_slice(&self.body).unwrap_or(Value::Null)
    }
    fn header(&self, k: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(n, _)| n.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.as_str())
    }
    fn code(&self) -> String {
        self.json()["error"]["code"]
            .as_str()
            .unwrap_or("")
            .to_owned()
    }
}

fn http(
    addr: SocketAddr,
    method: &str,
    target: &str,
    headers: &[(&str, &str)],
    body: &[u8],
) -> Resp {
    let mut s = TcpStream::connect(addr).unwrap();
    s.set_read_timeout(Some(Duration::from_secs(10))).unwrap();
    let mut req = format!(
        "{method} {target} HTTP/1.1\r\nHost: test\r\nConnection: close\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (k, v) in headers {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    req.push_str("\r\n");
    s.write_all(req.as_bytes()).unwrap();
    s.write_all(body).unwrap();
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).unwrap();
    let split = raw.windows(4).position(|w| w == b"\r\n\r\n").unwrap();
    let head = String::from_utf8_lossy(&raw[..split]).into_owned();
    let mut lines = head.lines();
    let status: u16 = lines
        .next()
        .unwrap()
        .split_whitespace()
        .nth(1)
        .unwrap()
        .parse()
        .unwrap();
    let headers: Vec<(String, String)> = lines
        .filter_map(|l| {
            l.split_once(':')
                .map(|(k, v)| (k.trim().to_owned(), v.trim().to_owned()))
        })
        .collect();
    let mut body = raw[split + 4..].to_vec();
    if headers
        .iter()
        .any(|(k, v)| k.eq_ignore_ascii_case("transfer-encoding") && v.contains("chunked"))
    {
        let (mut out, mut rest) = (Vec::new(), &body[..]);
        loop {
            let nl = rest.windows(2).position(|w| w == b"\r\n").unwrap();
            let n = usize::from_str_radix(std::str::from_utf8(&rest[..nl]).unwrap().trim(), 16)
                .unwrap();
            if n == 0 {
                break;
            }
            out.extend_from_slice(&rest[nl + 2..nl + 2 + n]);
            rest = &rest[nl + 2 + n + 2..];
        }
        body = out;
    }
    Resp {
        status,
        headers,
        body,
    }
}

struct Srv {
    addr: SocketAddr,
    app: Arc<Hostro>,
    base: PathBuf,
    audit: PathBuf,
    session: String,
    _rt: tokio::runtime::Runtime,
}

fn code_now() -> String {
    let c = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs()
        / 30;
    format!("{:06}", authn::totp_at(SECRET, c))
}

fn tree(base: &std::path::Path) {
    for d in [
        "cache/Docs",
        "cache/appdata/app",
        "cache/appdata/eri-files/.eri",
        "cache/media",
        "disk1/media",
        "disk1/Docs",
        "cache/big",
    ] {
        std::fs::create_dir_all(base.join(d)).unwrap();
    }
    std::fs::write(base.join("cache/Docs/readme.txt"), "hello docs").unwrap();
    std::fs::write(base.join("cache/Docs/blob.bin"), [0_u8, 1, 2, 3, 0xff]).unwrap();
    std::fs::write(
        base.join("cache/appdata/app/.env"),
        "API_KEY=super-secret-value",
    )
    .unwrap();
    std::fs::write(
        base.join("cache/appdata/eri-files/.eri/meta.sqlite"),
        "SQLITE-INTERNALS",
    )
    .unwrap();
    std::fs::write(base.join("cache/media/movie.bin"), vec![1_u8; 2000]).unwrap();
    std::fs::write(base.join("disk1/media/movie.bin"), vec![1_u8; 1999]).unwrap();
    std::fs::write(base.join("disk1/media/only1.bin"), vec![2_u8; 10]).unwrap();
    std::fs::write(base.join("cache/big/a"), vec![3_u8; 100]).unwrap();
    symlink("/etc/passwd", base.join("cache/Docs/link")).unwrap();
}

fn policy_json(base: &std::path::Path, extra: &str) -> String {
    format!(
        r#"{{"version":1,"require_readonly":false,"allow_root":true,{extra}
        "roots":[{{"name":"cache","path":"{c}","kind":"cache","disk":"cache"}},{{"name":"disk1","path":"{d}","kind":"array","disk":"disk1"}}],
        "rules":[{{"root":"*","path":"Docs","mode":"content"}},{{"root":"cache","path":"appdata/eri-files","mode":"deny"}}]}}"#,
        c = base.join("cache").display(),
        d = base.join("disk1").display()
    )
}

fn start(extra: &str, with_session: bool) -> Srv {
    let base = tmp("srv");
    tree(&base);
    // unless a test brings its own state, the disks are known to be awake (an unknown spin state counts as asleep)
    let extra = if extra.contains("unraid_state_dir") {
        extra.to_owned()
    } else {
        let st = base.join("emhttp");
        std::fs::create_dir_all(&st).unwrap();
        std::fs::write(
            st.join("disks.ini"),
            "[\"disk1\"]\nspundown=\"0\"\n[\"cache\"]\nspundown=\"0\"\n",
        )
        .unwrap();
        format!("{extra}\"unraid_state_dir\":\"{}\",", st.display())
    };
    let pol = Policy::parse(&policy_json(&base, &extra)).unwrap();
    let gate = Gate::new(
        authn::sha256(OWNER.as_bytes()),
        SECRET.to_vec(),
        Duration::from_secs(900),
    );
    let audit = base.join("audit.jsonl");
    let app = Arc::new(Hostro::new(pol, gate, audit.clone()).unwrap());
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let router = router(app.clone());
    rt.spawn(async move {
        axum::serve(
            l,
            router.into_make_service_with_connect_info::<SocketAddr>(),
        )
        .await
        .ok();
    });
    let mut s = Srv {
        addr,
        app,
        base,
        audit,
        session: String::new(),
        _rt: rt,
    };
    if with_session {
        s.session = s.login();
    }
    s
}

impl Srv {
    fn login(&self) -> String {
        let r = http(
            self.addr,
            "POST",
            "/v1/ro/session",
            &[("Authorization", &format!("Bearer {OWNER}"))],
            format!(r#"{{"code":"{}"}}"#, code_now()).as_bytes(),
        );
        assert_eq!(r.status, 200, "{}", String::from_utf8_lossy(&r.body));
        r.json()["session"].as_str().unwrap().to_owned()
    }
    fn get(&self, target: &str) -> Resp {
        self.get_with(target, &[])
    }
    fn get_with(&self, target: &str, extra: &[(&str, &str)]) -> Resp {
        let bearer = format!("Bearer {OWNER}");
        let mut h = vec![
            ("Authorization", bearer.as_str()),
            ("X-Ro-Session", self.session.as_str()),
        ];
        h.extend_from_slice(extra);
        http(self.addr, "GET", target, &h, b"")
    }
    fn names(r: &Resp) -> Vec<String> {
        r.json()["entries"]
            .as_array()
            .unwrap()
            .iter()
            .map(|e| e["name"].as_str().unwrap().to_owned())
            .collect()
    }
}

#[test]
fn only_the_owner_token_plus_a_totp_session_gets_in() {
    let s = start("", false);
    let bearer = format!("Bearer {OWNER}");
    // nothing, a wrong token, a Second-Brain-style token, an `all` token, the dashboard's identity header alone
    for h in [
        vec![],
        vec![("Authorization", "Bearer nope")],
        vec![("Authorization", "Bearer sbmcp_0123456789abcdef")],
        vec![("Authorization", "Bearer all")],
        vec![("X-Eri-User", "owner@example.com")],
        vec![
            ("X-Eri-User", "owner@example.com"),
            ("X-Forwarded-Email", "owner@example.com"),
        ],
    ] {
        let r = http(s.addr, "GET", "/v1/ro/roots", &h, b"");
        assert_eq!(r.status, 401, "{h:?}");
    }
    // the owner token without a session is still not enough
    let r = http(
        s.addr,
        "GET",
        "/v1/ro/list?root=cache&path=",
        &[("Authorization", &bearer)],
        b"",
    );
    assert_eq!(r.status, 401);
    let r = http(
        s.addr,
        "GET",
        "/v1/ro/list?root=cache&path=",
        &[("Authorization", &bearer), ("X-Ro-Session", "forged")],
        b"",
    );
    assert_eq!(r.status, 401);
    // a wrong code
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/session",
        &[("Authorization", &bearer)],
        br#"{"code":"123456"}"#,
    );
    assert_eq!(r.status, 401);
    // the owner token is required to ask for a session at all
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/session",
        &[],
        format!(r#"{{"code":"{}"}}"#, code_now()).as_bytes(),
    );
    assert_eq!(r.status, 401);
    // the right code opens it, and logging out closes it
    let sess = s.login();
    let r = http(
        s.addr,
        "GET",
        "/v1/ro/roots",
        &[("Authorization", &bearer), ("X-Ro-Session", &sess)],
        b"",
    );
    assert_eq!(r.status, 200);
    assert_eq!(r.json()["roots"].as_array().unwrap().len(), 2);
    let r = http(
        s.addr,
        "DELETE",
        "/v1/ro/session",
        &[("Authorization", &bearer), ("X-Ro-Session", &sess)],
        b"",
    );
    assert_eq!(r.status, 200);
    let r = http(
        s.addr,
        "GET",
        "/v1/ro/roots",
        &[("Authorization", &bearer), ("X-Ro-Session", &sess)],
        b"",
    );
    assert_eq!(r.status, 401);
    // /health says nothing and needs nothing
    assert_eq!(http(s.addr, "GET", "/health", &[], b"").body, b"ok");
}

#[test]
fn wrong_codes_lock_the_door_for_everyone() {
    let s = start("", false);
    let bearer = format!("Bearer {OWNER}");
    for _ in 0..5 {
        assert_eq!(
            http(
                s.addr,
                "POST",
                "/v1/ro/session",
                &[("Authorization", &bearer)],
                br#"{"code":"000000"}"#
            )
            .status,
            401
        );
    }
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/session",
        &[("Authorization", &bearer)],
        format!(r#"{{"code":"{}"}}"#, code_now()).as_bytes(),
    );
    assert_eq!(r.status, 429);
    assert_eq!(r.code(), "locked");
}

#[test]
fn a_request_that_comes_from_or_through_a_public_address_is_refused() {
    let s = start("", true);
    for (k, v) in [
        ("X-Forwarded-For", "203.0.113.9"),
        ("X-Forwarded-For", "192.168.50.2, 198.51.100.7"), // privacy-guard: allow
        ("CF-Connecting-IP", "198.51.100.7"),
        ("Forwarded", "for=203.0.113.9;proto=https"),
        ("X-Real-IP", "not-an-ip"),
    ] {
        let r = s.get_with("/v1/ro/roots", &[(k, v)]);
        assert_eq!(r.status, 403, "{k}: {v}");
        assert_eq!(r.code(), "forbidden");
    }
    // the same call with a private forwarded client works, and the session is bound to the client it was made for
    let r = s.get_with("/v1/ro/roots", &[("X-Forwarded-For", "192.168.50.2")]); // privacy-guard: allow
    assert_eq!(
        r.status, 401,
        "a session minted for 127.0.0.1 is not valid for another client"
    );
    // refusals are in the audit log
    let log = std::fs::read_to_string(&s.audit).unwrap();
    assert!(log.contains("\"result\":\"forbidden\""));
}

#[test]
fn metadata_by_default_content_only_where_a_rule_says_so() {
    let s = start("", true);
    // appdata: names and sizes, never content
    let r = s.get("/v1/ro/list?root=cache&path=appdata/app");
    assert_eq!(r.status, 200);
    let e = &r.json()["entries"][0];
    assert_eq!(e["name"], ".env");
    assert_eq!(e["policy"], "metadata");
    assert_eq!(e["readable"], false);
    assert_eq!(e["size"], 26);
    let r = s.get("/v1/ro/read?root=cache&path=appdata/app/.env");
    assert_eq!(r.status, 403);
    assert_eq!(r.code(), "not_content");
    assert!(!String::from_utf8_lossy(&r.body).contains("super-secret"));
    // Docs is a content directory (rule `*`/Docs)
    let r = s.get("/v1/ro/read?root=cache&path=Docs/readme.txt");
    assert_eq!(r.status, 200);
    assert_eq!(r.body, b"hello docs");
    assert!(r.header("content-type").unwrap().starts_with("text/plain"));
    assert_eq!(r.header("x-content-type-options"), Some("nosniff"));
    assert!(
        r.header("content-security-policy")
            .unwrap()
            .contains("sandbox")
    );
    // a binary is an attachment, never rendered
    let r = s.get("/v1/ro/read?root=cache&path=Docs/blob.bin");
    assert_eq!(r.header("content-type"), Some("application/octet-stream"));
    assert_eq!(r.header("content-disposition"), Some("attachment"));
    // max bytes: the first 5 of the text, and the response says it was cut
    let r = s.get("/v1/ro/read?root=cache&path=Docs/readme.txt&max=5");
    assert_eq!(r.body, b"hello");
    assert_eq!(r.header("x-ro-truncated"), Some("1"));
    assert_eq!(r.header("x-ro-size"), Some("10"));
    // a directory is not readable, the root of the share neither
    assert_eq!(
        s.get("/v1/ro/read?root=cache&path=Docs").code(),
        "not_regular"
    );
    assert_eq!(s.get("/v1/ro/read?root=cache&path=").code(), "not_content");
}

#[test]
fn a_denied_directory_is_invisible_and_answers_like_a_missing_one() {
    let s = start("", true);
    let names = Srv::names(&s.get("/v1/ro/list?root=cache&path=appdata"));
    assert_eq!(names, vec!["app"], "eri-files is denied and not listed");
    let gone = s.get("/v1/ro/list?root=cache&path=appdata/nothing-here");
    for p in [
        "appdata/eri-files",
        "appdata/eri-files/.eri",
        "appdata/eri-files/.eri/meta.sqlite",
    ] {
        for route in ["list", "stat", "read"] {
            let r = s.get(&format!("/v1/ro/{route}?root=cache&path={p}"));
            assert_eq!(r.status, gone.status, "{route} {p}");
            assert_eq!(r.code(), gone.code(), "{route} {p}: no oracle");
        }
    }
    assert!(
        !String::from_utf8_lossy(
            &s.get("/v1/ro/read?root=cache&path=appdata/eri-files/.eri/meta.sqlite")
                .body
        )
        .contains("SQLITE")
    );
    // sizes skip it as well
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/size?root=cache&path=appdata",
        &[
            ("Authorization", &format!("Bearer {OWNER}")),
            ("X-Ro-Session", &s.session),
        ],
        b"",
    );
    assert_eq!(r.status, 202);
    let id = r.json()["job"].as_str().unwrap().to_owned();
    let done = wait_job(&s, &id);
    assert_eq!(done["bytes"], 26, "only app/.env counts: {done}");
    assert_eq!(done["skipped"], 1);
}

fn wait_job(s: &Srv, id: &str) -> Value {
    for _ in 0..500 {
        let j = s.get(&format!("/v1/ro/size/{id}")).json();
        if j["state"] != "running" {
            return j;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    panic!("size job did not finish");
}

#[test]
fn symlinks_dotdot_and_unknown_roots_never_serve_anything() {
    let s = start("", true);
    for t in [
        "/v1/ro/read?root=cache&path=Docs/link",
        "/v1/ro/stat?root=cache&path=Docs/link/x",
        "/v1/ro/list?root=cache&path=Docs/link",
    ] {
        let r = s.get(t);
        assert_eq!(r.status, 404, "{t}");
        assert!(!String::from_utf8_lossy(&r.body).contains("root:"));
    }
    assert_eq!(
        s.get("/v1/ro/stat?root=cache&path=Docs/link").json()["type"],
        "symlink"
    );
    for t in [
        "/v1/ro/read?root=cache&path=../../etc/passwd",
        "/v1/ro/list?root=cache&path=Docs/..",
        "/v1/ro/read?root=cache&path=Docs%2F..%2F..%2Fetc%2Fpasswd",
    ] {
        assert_eq!(s.get(t).status, 400, "{t}");
    }
    assert_eq!(s.get("/v1/ro/list?root=nope&path=").status, 404);
    assert_eq!(
        s.get("/v1/ro/list?root=cache&path=%2Fetc").status,
        404,
        "an absolute path is relative to the root"
    );
    assert_eq!(s.get("/v1/ro/size/zzzz").status, 404);
}

#[test]
fn the_logical_share_view_lists_every_location_and_flags_duplicates() {
    let s = start("", true);
    let r = s.get("/v1/ro/shares");
    assert_eq!(r.status, 200);
    let shares = r.json()["shares"].as_array().unwrap().clone();
    let media = shares.iter().find(|x| x["name"] == "media").unwrap();
    let locs: Vec<&str> = media["locations"]
        .as_array()
        .unwrap()
        .iter()
        .map(|l| l["root"].as_str().unwrap())
        .collect();
    assert_eq!(locs, vec!["cache", "disk1"]);
    assert!(shares.iter().all(|x| x["name"] != "eri-files"));
    let r = s.get("/v1/ro/share/list?share=media&path=");
    assert_eq!(r.status, 200);
    let ents = r.json()["entries"].as_array().unwrap().clone();
    let movie = ents.iter().find(|e| e["name"] == "movie.bin").unwrap();
    assert_eq!(
        movie["duplicate"], true,
        "the same file on the cache and on disk1"
    );
    assert_eq!(movie["locations"].as_array().unwrap().len(), 2);
    let only = ents.iter().find(|e| e["name"] == "only1.bin").unwrap();
    assert_eq!(only["duplicate"], false);
    // a share with a denied directory in one location
    assert_eq!(s.get("/v1/ro/share/list?share=..&path=").status, 400);
    assert_eq!(s.get("/v1/ro/share/list?share=a/b&path=").status, 400);
}

#[test]
fn sizes_are_jobs_that_can_be_asked_cancelled_and_read_back() {
    let s = start("", true);
    let bearer = format!("Bearer {OWNER}");
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/size?root=cache&path=media",
        &[("Authorization", &bearer), ("X-Ro-Session", &s.session)],
        b"",
    );
    assert_eq!(r.status, 202);
    let id = r.json()["job"].as_str().unwrap().to_owned();
    let j = wait_job(&s, &id);
    assert_eq!(
        (
            j["state"].as_str(),
            j["bytes"].as_u64(),
            j["files"].as_u64()
        ),
        (Some("done"), Some(2000), Some(1))
    );
    // a file is not a directory
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/size?root=cache&path=media/movie.bin",
        &[("Authorization", &bearer), ("X-Ro-Session", &s.session)],
        b"",
    );
    assert_eq!(r.code(), "not_dir");
    // cancel of an unknown job
    let r = http(
        s.addr,
        "DELETE",
        "/v1/ro/size/0123456789abcdef",
        &[("Authorization", &bearer), ("X-Ro-Session", &s.session)],
        b"",
    );
    assert_eq!(r.status, 404);
    // listing never carries a directory size: sizes come only from jobs
    let r = s.get("/v1/ro/list?root=cache&path=");
    assert!(
        r.json()["entries"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|e| e["type"] == "dir")
            .all(|e| e.get("size").is_none())
    );
}

#[test]
fn a_spun_down_disk_is_not_touched_unless_the_owner_says_wake() {
    let st = tmp("emhttp");
    std::fs::write(
        st.join("disks.ini"),
        "[\"disk1\"]\nspundown=\"1\"\ndevice=\"sdc\"\n[\"cache\"]\nspundown=\"0\"\ndevice=\"nvme0n1\"\n",
    )
    .unwrap();
    std::fs::write(
        st.join("shares.ini"),
        "[\"media\"]\nuseCache=\"yes\"\ncachePool=\"cache\"\n",
    )
    .unwrap();
    let s = start(&format!(r#""unraid_state_dir":"{}","#, st.display()), true);
    let roots = s.get("/v1/ro/roots").json();
    let d1 = roots["roots"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["name"] == "disk1")
        .unwrap()
        .clone();
    assert_eq!(d1["spundown"], true);
    let r = s.get("/v1/ro/list?root=disk1&path=media");
    assert_eq!((r.status, r.code().as_str()), (409, "spun_down"));
    assert_eq!(s.get("/v1/ro/list?root=cache&path=media").status, 200);
    let bearer = format!("Bearer {OWNER}");
    let r = http(
        s.addr,
        "POST",
        "/v1/ro/size?root=disk1&path=media",
        &[("Authorization", &bearer), ("X-Ro-Session", &s.session)],
        b"",
    );
    assert_eq!(r.code(), "spun_down");
    // the share view skips that disk and says so; the share's own settings come from shares.ini without any disk I/O
    let r = s.get("/v1/ro/shares").json();
    assert_eq!(r["unknown_roots"], serde_json::json!(["disk1"]));
    let media = r["shares"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["name"] == "media")
        .unwrap()
        .clone();
    assert_eq!(media["config"]["use_cache"], "yes");
    assert_eq!(media["locations"].as_array().unwrap().len(), 1);
    let merged = s.get("/v1/ro/share/list?share=media&path=").json();
    assert_eq!(merged["locations_skipped"], serde_json::json!(["disk1"]));
    // wake=1 reads it
    assert_eq!(
        s.get("/v1/ro/list?root=disk1&path=media&wake=1").status,
        200
    );
}

#[test]
fn an_unknown_spin_state_is_treated_as_asleep_so_a_missing_state_file_never_wakes_the_array() {
    let base = tmp("nostate");
    tree(&base);
    // no unraid_state_dir at all; cache is a pool (flash), disk1 is an array disk
    let pol = Policy::parse(&policy_json(&base, "")).unwrap();
    let gate = Gate::new(
        authn::sha256(OWNER.as_bytes()),
        SECRET.to_vec(),
        Duration::from_secs(900),
    );
    let app = Arc::new(Hostro::new(pol, gate, base.join("audit.jsonl")).unwrap());
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(2)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let r = router(app.clone());
    rt.spawn(async move {
        axum::serve(l, r.into_make_service_with_connect_info::<SocketAddr>())
            .await
            .ok();
    });
    let s = Srv {
        addr,
        app,
        base,
        audit: PathBuf::new(),
        session: String::new(),
        _rt: rt,
    };
    let s = Srv {
        session: s.login(),
        ..s
    };
    let r = s.get("/v1/ro/list?root=disk1&path=media");
    assert_eq!((r.status, r.code().as_str()), (409, "spun_down"));
    assert!(
        r.json()["error"]["message"]
            .as_str()
            .unwrap()
            .contains("unknown")
    );
    assert_eq!(
        s.get("/v1/ro/list?root=cache&path=media").status,
        200,
        "a cache pool is flash"
    );
    // the Shares view reads only what it may: disk1 is reported as not read, not opened
    let sh = s.get("/v1/ro/shares").json();
    assert_eq!(sh["unknown_roots"], serde_json::json!(["disk1"]));
    let roots = s.get("/v1/ro/roots").json();
    let d1 = roots["roots"]
        .as_array()
        .unwrap()
        .iter()
        .find(|r| r["name"] == "disk1")
        .unwrap()
        .clone();
    assert_eq!(
        (d1["spundown"].is_null(), d1["state_known"].as_bool()),
        (true, Some(false))
    );
    assert_eq!(
        s.get("/v1/ro/list?root=disk1&path=media&wake=1").status,
        200
    );
}

#[test]
fn a_flood_of_wrong_tokens_does_not_lock_the_owner_out() {
    let s = start("", false);
    for _ in 0..30 {
        let r = http(
            s.addr,
            "POST",
            "/v1/ro/session",
            &[("Authorization", "Bearer guess")],
            br#"{"code":"123456"}"#,
        );
        assert_eq!(r.status, 401);
    }
    // the owner still gets in
    assert!(!s.login().is_empty());
}

#[test]
fn every_call_is_audited_before_it_is_answered_and_a_broken_log_serves_nothing() {
    let s = start("", true);
    assert_eq!(
        s.get("/v1/ro/read?root=cache&path=Docs/readme.txt").status,
        200
    );
    assert_eq!(
        s.get("/v1/ro/read?root=cache&path=appdata/app/.env").status,
        403
    );
    assert_eq!(
        s.get("/v1/ro/list?root=cache&path=appdata/eri-files")
            .status,
        404
    );
    let log = std::fs::read_to_string(&s.audit).unwrap();
    let lines: Vec<Value> = log
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    let has = |action: &str, path: &str, result: &str| {
        lines
            .iter()
            .any(|l| l["action"] == action && l["path"] == path && l["result"] == result)
    };
    assert!(has("read", "Docs/readme.txt", "ok"));
    assert!(has("read", "appdata/app/.env", "not_content"));
    assert!(has("list", "appdata/eri-files", "not_found"));
    assert!(has("session-open", "", "ok"));
    let read = lines
        .iter()
        .find(|l| l["action"] == "read" && l["result"] == "ok")
        .unwrap();
    assert_eq!(read["bytes"], 10);
    // the session id is never written whole
    assert!(!log.contains(&s.session));
    assert!(lines.iter().all(|l| l["sid"].as_str().unwrap().len() <= 8));
    assert!(eri_files_hostro::audit::verify_file(&s.audit).unwrap() >= 5);
    // the audit endpoint answers from the same file (and is audited itself)
    let r = s.get("/v1/ro/audit?limit=3");
    assert_eq!(r.json()["lines"].as_array().unwrap().len(), 3);
    // the disk fills up: nothing is served
    s.app.audit.break_for_test();
    let r = s.get("/v1/ro/read?root=cache&path=Docs/readme.txt");
    assert_eq!(r.status, 503);
    assert_eq!(r.code(), "audit_failed");
    assert!(!String::from_utf8_lossy(&r.body).contains("hello docs"));
}

#[test]
fn a_directory_listing_with_a_cursor_and_the_router_has_nothing_else() {
    let s = start("", true);
    let r = s.get("/v1/ro/list?root=cache&path=Docs&limit=1");
    assert_eq!(r.json()["entries"].as_array().unwrap().len(), 1);
    let next = r.json()["next"].as_str().unwrap().to_owned();
    let r2 = s.get(&format!(
        "/v1/ro/list?root=cache&path=Docs&limit=5&after={next}"
    ));
    let n1 = Srv::names(&r);
    let n2 = Srv::names(&r2);
    assert!(n1.iter().all(|a| !n2.contains(a)));
    // no DAV, no files API, no static files, no write verbs
    for (m, t) in [
        ("PROPFIND", "/"),
        ("GET", "/dav/"),
        ("GET", "/v1/files/spaces"),
        ("GET", "/remote.php/dav/files/alice/"),
        ("PUT", "/v1/ro/read?root=cache&path=Docs/new"),
        ("DELETE", "/v1/ro/read?root=cache&path=Docs/readme.txt"),
        ("POST", "/v1/ro/list?root=cache&path="),
        ("GET", "/index.html"),
    ] {
        let bearer = format!("Bearer {OWNER}");
        let r = http(
            s.addr,
            m,
            t,
            &[("Authorization", &bearer), ("X-Ro-Session", &s.session)],
            b"x",
        );
        assert!(matches!(r.status, 404 | 405), "{m} {t} -> {}", r.status);
    }
    assert!(
        s.base.join("cache/Docs/readme.txt").exists(),
        "nothing was deleted"
    );
    assert!(!s.base.join("cache/Docs/new").exists());
}

// ---- the binary, as an unprivileged user ---------------------------------------------------------------

fn my_uid() -> u32 {
    std::fs::read_to_string("/proc/self/status")
        .unwrap()
        .lines()
        .find_map(|l| l.strip_prefix("Uid:"))
        .and_then(|r| r.split_whitespace().next().and_then(|x| x.parse().ok()))
        .unwrap()
}

fn spawn_bin(base: &std::path::Path, policy: &str, unprivileged: bool) -> std::process::Child {
    use std::os::unix::process::CommandExt;
    let pol = base.join("policy.json");
    std::fs::write(&pol, policy).unwrap();
    let auditdir = base.join("audit");
    std::fs::create_dir_all(&auditdir).unwrap();
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&auditdir, std::fs::Permissions::from_mode(0o777)).unwrap();
    }
    let mut c = std::process::Command::new(env!("CARGO_BIN_EXE_eri-files-hostro"));
    c.arg("serve")
        .env_clear()
        .env("ERI_FILES_HOSTRO_POLICY", &pol)
        .env(
            "ERI_FILES_HOSTRO_OWNER_SHA256",
            authn::hex(&authn::sha256(OWNER.as_bytes())),
        )
        .env("ERI_FILES_HOSTRO_TOTP_SECRET", authn::hex(SECRET))
        .env("ERI_FILES_HOSTRO_AUDIT_FILE", auditdir.join("audit.jsonl"))
        .env("ERI_FILES_HOSTRO_LISTEN", "127.0.0.1:0")
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::piped());
    if unprivileged && my_uid() == 0 {
        c.uid(65534).gid(65534);
    }
    c.spawn().unwrap()
}

fn listening(child: &mut std::process::Child) -> Option<SocketAddr> {
    use std::io::BufRead;
    let out = child.stdout.take().unwrap();
    let mut line = String::new();
    std::io::BufReader::new(out).read_line(&mut line).ok()?;
    line.trim().strip_prefix("listening ")?.parse().ok()
}

fn open_to_all(p: &std::path::Path) {
    use std::os::unix::fs::PermissionsExt;
    let mut cur = Some(p);
    while let Some(d) = cur {
        if d == std::path::Path::new("/tmp") || d == std::path::Path::new("/") {
            break;
        }
        let _ = std::fs::set_permissions(d, std::fs::Permissions::from_mode(0o755));
        cur = d.parent();
    }
}

#[test]
fn the_binary_runs_unprivileged_sees_denied_as_denied_and_refuses_root_and_writable_roots() {
    use std::os::unix::fs::PermissionsExt;
    let base = tmp("bin");
    open_to_all(&base);
    tree(&base);
    std::fs::create_dir_all(base.join("cache/locked")).unwrap();
    std::fs::write(base.join("cache/locked/x"), "x").unwrap();
    std::fs::set_permissions(
        base.join("cache/locked"),
        std::fs::Permissions::from_mode(0o700),
    )
    .unwrap();
    // owned by root, mode 0700: an unprivileged helper cannot read it, and must not find a way to
    let mut pol: Value = serde_json::from_str(&policy_json(&base, "")).unwrap();
    pol.as_object_mut().unwrap().remove("allow_root");
    let pol = pol.to_string();

    // 1. as root without allow_root: refuses to start
    if my_uid() == 0 {
        let mut c = spawn_bin(&base, &pol, false);
        let out = c.wait_with_output_for_test();
        assert!(!out.0.success());
        assert!(out.1.contains("refusing to run as root"), "{}", out.1);
    }
    // 2. a writable root is refused while require_readonly is on (the default)
    let strict = pol.replace("\"require_readonly\":false", "\"require_readonly\":true");
    let mut c = spawn_bin(&base, &strict, true);
    let out = c.wait_with_output_for_test();
    assert!(!out.0.success());
    assert!(out.1.contains("not mounted read-only"), "{}", out.1);

    // 3. unprivileged: starts, serves, and EACCES is `denied`
    let mut c = spawn_bin(&base, &pol, true);
    let addr = listening(&mut c).expect("the helper did not start");
    let bearer = format!("Bearer {OWNER}");
    let r = http(
        addr,
        "POST",
        "/v1/ro/session",
        &[("Authorization", &bearer)],
        format!(r#"{{"code":"{}"}}"#, code_now()).as_bytes(),
    );
    assert_eq!(r.status, 200);
    let sess = r.json()["session"].as_str().unwrap().to_owned();
    let get = |t: &str| {
        http(
            addr,
            "GET",
            t,
            &[("Authorization", &bearer), ("X-Ro-Session", &sess)],
            b"",
        )
    };
    let r = get("/v1/ro/list?root=cache&path=locked");
    let denied = (r.status, r.code());
    let top = get("/v1/ro/list?root=cache&path=").status;
    c.kill().unwrap();
    c.wait().unwrap();
    assert_eq!(top, 200);
    if my_uid() == 0 {
        assert_eq!(
            denied,
            (403, "denied".to_owned()),
            "a root-owned 0700 directory must be denied to uid 65534"
        );
    }
}

trait WaitOut {
    fn wait_with_output_for_test(&mut self) -> (std::process::ExitStatus, String);
}
impl WaitOut for std::process::Child {
    fn wait_with_output_for_test(&mut self) -> (std::process::ExitStatus, String) {
        let mut err = String::new();
        if let Some(mut e) = self.stderr.take() {
            e.read_to_string(&mut err).ok();
        }
        let st = self.wait().unwrap();
        (st, err)
    }
}
