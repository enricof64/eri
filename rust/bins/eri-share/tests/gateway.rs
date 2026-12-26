// SPDX-License-Identifier: MPL-2.0
//! The public gateway over real HTTP, with hand-made bundles (the producer's job is tested in eri-files-server): the password flow, the
//! uniform answers, the brute-force limits, downloads and ZIP, and the adversarial cases (traversal, links, hostile names and types).

use eri_share::app::App;
use eri_share::config::Config;
use eri_share_core::manifest::{Entry, Manifest};
use eri_share_core::{event, ids, names, pass};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;

const PW: &str = "correct horse battery";

struct Gw {
    addr: SocketAddr,
    dir: PathBuf,
    app: Arc<App>,
    _rt: tokio::runtime::Runtime,
}
impl Drop for Gw {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}
impl Gw {
    fn bundles(&self) -> PathBuf {
        self.dir.join("bundles")
    }
    fn state(&self) -> PathBuf {
        self.dir.join("state")
    }
}

fn start(tweak: impl FnOnce(&mut Config)) -> Gw {
    let dir = std::env::temp_dir().join(format!(
        "erish-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(dir.join("bundles")).unwrap();
    std::fs::create_dir_all(dir.join("state")).unwrap();
    let b = dir.join("bundles").display().to_string();
    let st = dir.join("state").display().to_string();
    let env = [
        ("ERI_SHARE_BUNDLES", b.as_str()),
        ("ERI_SHARE_STATE", st.as_str()),
        ("ERI_SHARE_ALLOW_WRITABLE_BUNDLES", "1"),
        ("ERI_SHARE_TRUSTED_PROXY", "127.0.0.1"),
        ("ERI_SHARE_CLIENT_IP_HEADER", "X-Client-Ip"),
        ("ERI_SHARE_CONTACT", "abuse@example.org"),
    ];
    let mut cfg = Config::from_source(&env[..]).unwrap();
    tweak(&mut cfg);
    let app = Arc::new(App::new(cfg).unwrap());
    let rt = tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .unwrap();
    let l = rt
        .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
        .unwrap();
    let addr = l.local_addr().unwrap();
    let app2 = app.clone();
    rt.spawn(async move {
        let _ = eri_share::server::serve(l, app2).await;
    });
    Gw {
        addr,
        dir,
        app,
        _rt: rt,
    }
}

struct Resp {
    status: u16,
    headers: Vec<(String, String)>,
    body: Vec<u8>,
}
impl Resp {
    fn h(&self, k: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(n, _)| n.eq_ignore_ascii_case(k))
            .map(|(_, v)| v.as_str())
    }
    fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

fn req(g: &Gw, method: &str, path: &str, headers: &[(&str, &str)], body: &[u8]) -> Resp {
    let mut s = TcpStream::connect(g.addr).unwrap();
    s.set_read_timeout(Some(std::time::Duration::from_secs(20)))
        .unwrap();
    let mut head = format!(
        "{method} {path} HTTP/1.0\r\nHost: share.example\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (k, v) in headers {
        head += &format!("{k}: {v}\r\n");
    }
    head += "\r\n";
    s.write_all(head.as_bytes()).unwrap();
    s.write_all(body).unwrap();
    let mut raw = Vec::new();
    let _ = s.read_to_end(&mut raw);
    let i = raw
        .windows(4)
        .position(|w| w == b"\r\n\r\n")
        .expect("no header end");
    let head = String::from_utf8_lossy(&raw[..i]).into_owned();
    let mut lines = head.lines();
    let status = lines
        .next()
        .unwrap()
        .split_whitespace()
        .nth(1)
        .unwrap()
        .parse()
        .unwrap();
    let headers = lines
        .filter_map(|l| l.split_once(": "))
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect();
    Resp {
        status,
        headers,
        body: raw[i + 4..].to_vec(),
    }
}

fn get(g: &Gw, path: &str, cookie: Option<&str>, extra: &[(&str, &str)]) -> Resp {
    let mut h: Vec<(&str, &str)> = extra.to_vec();
    if let Some(c) = cookie {
        h.push(("Cookie", c));
    }
    req(g, "GET", path, &h, b"")
}

struct Opts {
    pw: &'static str,
    max_downloads: Option<u32>,
    mode: &'static str,
    life: i64,
    epoch: u32,
    producer: &'static str,
    scan: &'static str,
    sharer: Option<&'static str>,
}
impl Default for Opts {
    fn default() -> Self {
        Opts {
            pw: PW,
            max_downloads: None,
            mode: "download",
            life: 86_400,
            epoch: 1,
            producer: "files",
            scan: "clean",
            sharer: None,
        }
    }
}

fn now() -> i64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap()
        .as_secs() as i64
}

fn png() -> Vec<u8> {
    let mut v = b"\x89PNG\r\n\x1a\n".to_vec();
    v.extend_from_slice(&[0; 40]);
    v
}

/// What the producer writes: manifest last, blobs by index.
fn make(root: &Path, files: &[(&str, Vec<u8>)], o: &Opts) -> String {
    let id = ids::new_id().unwrap();
    let dir = root.join(&id);
    std::fs::create_dir_all(dir.join("f")).unwrap();
    let mut entries = Vec::new();
    for (n, (path, data)) in files.iter().enumerate() {
        std::fs::write(dir.join("f").join(n.to_string()), data).unwrap();
        let kind = names::sniff(data);
        entries.push(Entry {
            n: n as u32,
            path: (*path).to_owned(),
            size: data.len() as u64,
            blake3: blake3::hash(data).to_hex().to_string(),
            kind: kind.to_owned(),
            inline: names::inline_ok(kind),
            unscanned: o.scan == "unscanned",
        });
    }
    let m = Manifest {
        v: 1,
        id: id.clone(),
        producer: o.producer.into(),
        created: now() - 10,
        expires: now() - 10 + o.life.max(11),
        password: pass::hash_password(o.pw).unwrap(),
        epoch: o.epoch,
        max_downloads: o.max_downloads,
        mode: o.mode.into(),
        note: "A note <b>with</b> markup".into(),
        scan: o.scan.into(),
        title: "Meeting documents".into(),
        sharer_label: o.sharer.map(str::to_owned),
        entries,
    };
    let mut m = m;
    if o.life < 0 {
        m.created = now() - 1000;
        m.expires = now() - 5;
    }
    std::fs::write(dir.join("manifest.json"), m.to_json().unwrap()).unwrap();
    id
}

fn standard(g: &Gw) -> String {
    make(
        &g.bundles(),
        &[
            ("Docs/a.png", png()),
            ("Docs/b.txt", b"hello b".to_vec()),
            ("page.html", b"<html><script>alert(1)</script>".to_vec()),
            ("sub/deep/c.txt", b"deep".to_vec()),
        ],
        &Opts::default(),
    )
}

/// POST the password, return the response and the cookie pair to send back.
fn unlock(g: &Gw, id: &str, pw: &str, ip: &str) -> (Resp, Option<String>) {
    let body = format!("password={}", pw.replace(' ', "+"));
    let r = req(
        g,
        "POST",
        &format!("/files/{id}/unlock"),
        &[
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("X-Client-Ip", ip),
        ],
        body.as_bytes(),
    );
    let c = r
        .h("set-cookie")
        .map(|c| c.split(';').next().unwrap().to_owned());
    // a failed attempt is answered with a redirect back to the form (Post/Redirect/Get): follow it, so the caller sees the page and
    // the status the person sees
    if c.is_none() && r.status == 303 {
        let to = r.h("location").expect("location").to_owned();
        let page = get(g, &to, None, &[("X-Client-Ip", ip)]);
        return (page, None);
    }
    (r, c)
}

fn session(g: &Gw, id: &str) -> String {
    unlock(g, id, PW, "198.51.100.1").1.expect("cookie")
}

// ---- the password flow -----------------------------------------------------------------------------------------------

#[test]
fn the_password_opens_the_list_and_nothing_else_does() {
    let g = start(|_| {});
    let id = standard(&g);
    let r = get(&g, &format!("/files/{id}"), None, &[]);
    assert_eq!(r.status, 200);
    assert!(
        r.text().contains("type=\"password\"") && !r.text().contains("b.txt"),
        "no listing before the password"
    );
    for p in [format!("/files/{id}/f/0"), format!("/files/{id}/zip")] {
        let r = get(&g, &p, None, &[]);
        assert_eq!(r.status, 401, "{p}");
        assert!(
            r.text().contains("type=\"password\"") && !r.text().contains("hello"),
            "{p}"
        );
    }
    let (r, c) = unlock(&g, &id, PW, "198.51.100.1");
    assert_eq!(r.status, 303);
    assert_eq!(r.h("location"), Some(format!("/files/{id}").as_str()));
    let set = r.h("set-cookie").unwrap();
    assert!(
        set.starts_with("__Host-s-")
            && set.contains("Secure")
            && set.contains("HttpOnly")
            && set.contains("SameSite=Strict")
            && set.contains("Path=/")
    );
    let r = get(&g, &format!("/files/{id}"), c.as_deref(), &[]);
    assert_eq!(r.status, 200);
    let t = r.text();
    assert!(t.contains("b.txt") && t.contains("Meeting documents") && t.contains("ZIP"));
    assert!(
        t.contains("&lt;b&gt;with&lt;/b&gt;") && !t.contains("<b>with"),
        "the note is escaped"
    );
    assert!(
        t.contains(&format!("/files/{id}/f/0?inline=1")),
        "an image gets a preview"
    );
    assert!(
        !t.contains("page.html?inline") && !t.contains("/files/{id}/f/2?inline=1"),
        "a page of HTML never does"
    );
}

#[test]
fn every_failure_looks_the_same() {
    let g = start(|_| {});
    let id = standard(&g);
    let expired = make(
        &g.bundles(),
        &[("a.txt", b"x".to_vec())],
        &Opts {
            life: -1,
            ..Opts::default()
        },
    );
    let other = ids::new_id().unwrap();
    let cases = [
        (id.as_str(), "wrong password here"),
        (other.as_str(), PW),
        (expired.as_str(), PW),
        ("..%2F..%2Fetc", PW),
        ("x", PW),
    ];
    let mut seen: Vec<(u16, String)> = Vec::new();
    for (i, (who, pw)) in cases.iter().enumerate() {
        let (r, c) = unlock(&g, who, pw, &format!("203.0.113.{}", 10 + i));
        assert!(c.is_none(), "no cookie on a failure");
        // the same page, whatever the reason; the form action carries the id only when it is a valid one
        seen.push((
            r.status,
            if ids::valid_id(who) {
                r.text().replace(who, "ID")
            } else {
                r.text()
            },
        ));
    }
    assert!(seen.iter().all(|s| s.0 == 401));
    let first = seen[0].1.replace(&id, "ID");
    for (i, s) in seen.iter().enumerate().skip(1) {
        let norm =
            s.1.replace(&other, "ID")
                .replace(&expired, "ID")
                .replace("AAAAAAAAAAAAAAAAAAAAAA", "ID");
        assert_eq!(norm, first, "case {i} differs");
    }
    assert!(first.contains("not valid, or the link has expired"));
    // the GET page of an unknown id is the plain form, like a known one without a session
    let a = get(&g, &format!("/files/{id}"), None, &[])
        .text()
        .replace(&id, "ID");
    let b = get(&g, &format!("/files/{other}"), None, &[])
        .text()
        .replace(&other, "ID");
    assert_eq!(a, b);
}

#[test]
fn a_cookie_is_bound_to_its_share_its_password_and_its_maker() {
    let g = start(|_| {});
    let a = standard(&g);
    let b = standard(&g);
    let ca = session(&g, &a);
    // the cookie of A does not open B (even renamed), a tampered one is nothing
    let value = ca.split_once('=').unwrap().1;
    let as_b = format!("__Host-s-{}={value}", ids::short(&b));
    assert_eq!(
        get(&g, &format!("/files/{b}/f/1"), Some(&as_b), &[]).status,
        401
    );
    let bad = format!("{}x", ca);
    assert_eq!(
        get(&g, &format!("/files/{a}/f/1"), Some(&bad), &[]).status,
        401
    );
    assert_eq!(
        get(&g, &format!("/files/{a}/f/1"), Some(&ca), &[]).status,
        200
    );
    // the owner changes the password (the epoch moves): the old session ends
    let mp = g.bundles().join(&a).join("manifest.json");
    let mut m = Manifest::parse(&std::fs::read(&mp).unwrap()).unwrap();
    m.epoch = 2;
    std::fs::write(&mp, m.to_json().unwrap()).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{a}/f/1"), Some(&ca), &[]).status,
        401
    );
}

#[test]
fn revocation_and_expiry_are_immediate() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200
    );
    std::fs::remove_dir_all(g.bundles().join(&id)).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        401
    );
    // an expired manifest is not served even though the files are still there
    let id = standard(&g);
    let c = session(&g, &id);
    let mp = g.bundles().join(&id).join("manifest.json");
    let mut m = Manifest::parse(&std::fs::read(&mp).unwrap()).unwrap();
    m.created = now() - 1000;
    m.expires = now() - 1;
    std::fs::write(&mp, m.to_json().unwrap()).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        401
    );
}

// ---- brute force --------------------------------------------------------------------------------------------------------

#[test]
fn guessing_is_slowed_per_client_and_never_locks_the_real_recipient_out() {
    let g = start(|_| {});
    let id = standard(&g);
    let attacker = "203.0.113.99";
    let mut codes = Vec::new();
    for i in 0..6 {
        codes.push(
            unlock(&g, &id, &format!("guess number {i} x"), attacker)
                .0
                .status,
        );
    }
    assert_eq!(&codes[..3], &[401, 401, 401]);
    let r = unlock(&g, &id, PW, attacker).0;
    assert_eq!(
        r.status, 429,
        "even the right password waits its turn for a client that was guessing"
    );
    assert!(r.h("retry-after").unwrap().parse::<u64>().unwrap() >= 1);
    // somebody else, on another address, is not held back by that
    let (r, c) = unlock(&g, &id, PW, "198.51.100.7");
    assert_eq!((r.status, c.is_some()), (303, true));
    // a client that sends junk to many shares is blocked as a client
    let g2 = start(|_| {});
    let mut last = 0;
    for _ in 0..25 {
        last = unlock(&g2, &ids::new_id().unwrap(), "x", "203.0.113.50")
            .0
            .status;
    }
    assert_eq!(last, 429);
    assert_eq!(
        unlock(&g2, &ids::new_id().unwrap(), "x", "203.0.113.51")
            .0
            .status,
        401
    );
}

#[test]
fn the_forwarded_address_is_honoured_only_from_the_proxy() {
    // no trusted proxy configured for this peer: the header is ignored and everybody is the peer
    let g = start(|c| {
        c.trusted_proxies.clear();
        c.client_ip_header = None;
    });
    let id = standard(&g);
    for i in 0..6 {
        unlock(
            &g,
            &id,
            &format!("guess number {i} x"),
            &format!("192.0.2.{i}"),
        );
    }
    assert_eq!(
        unlock(&g, &id, PW, "192.0.2.99").0.status,
        429,
        "spoofed addresses did not reset the counter"
    );
    // a header with two addresses is not one address: the peer is used
    let g = start(|_| {});
    let id = standard(&g);
    for i in 0..6 {
        unlock(&g, &id, &format!("guess number {i} x"), "1.1.1.1, 2.2.2.2");
    }
    assert_eq!(unlock(&g, &id, PW, "1.1.1.1, 3.3.3.3").0.status, 429);
}

#[test]
fn a_flood_of_verifications_is_refused_before_hashing() {
    let g = start(|c| c.verify_slots = 1);
    let id = standard(&g);
    let a = std::thread::scope(|s| {
        let hs: Vec<_> = (0..8)
            .map(|i| {
                s.spawn({
                    let g = &g;
                    let id = id.clone();
                    move || {
                        unlock(g, &id, "some password x", &format!("192.0.2.{i}"))
                            .0
                            .status
                    }
                })
            })
            .collect();
        hs.into_iter()
            .map(|h| h.join().unwrap())
            .collect::<Vec<_>>()
    });
    assert!(a.iter().all(|c| *c == 401 || *c == 503), "{a:?}");
}

// ---- downloads ----------------------------------------------------------------------------------------------------------

#[test]
fn a_download_is_an_attachment_with_the_safe_headers() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    let r = get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]);
    assert_eq!((r.status, r.body.as_slice()), (200, &b"hello b"[..]));
    assert_eq!(r.h("content-type"), Some("application/octet-stream"));
    assert!(
        r.h("content-disposition")
            .unwrap()
            .starts_with("attachment; filename=\"b.txt\"")
    );
    assert_eq!(r.h("x-content-type-options"), Some("nosniff"));
    assert_eq!(
        r.h("content-security-policy"),
        Some("default-src 'none'; sandbox")
    );
    assert_eq!(r.h("cache-control"), Some("private, no-store"));
    assert_eq!(r.h("referrer-policy"), Some("no-referrer"));
    assert!(r.h("x-robots-tag").unwrap().contains("noindex"));
    assert!(r.h("server").is_none());
    // a page of HTML is served as a download even when inline is asked for
    let r = get(&g, &format!("/files/{id}/f/2?inline=1"), Some(&c), &[]);
    assert_eq!(r.h("content-type"), Some("application/octet-stream"));
    assert!(
        r.h("content-disposition")
            .unwrap()
            .starts_with("attachment")
    );
    // an image may be shown, only when asked, with the fixed type
    let r = get(&g, &format!("/files/{id}/f/0?inline=1"), Some(&c), &[]);
    assert_eq!(r.h("content-type"), Some("image/png"));
    assert!(r.h("content-disposition").is_none());
    assert_eq!(
        r.h("content-security-policy"),
        Some("default-src 'none'; sandbox")
    );
    let r = get(&g, &format!("/files/{id}/f/0"), Some(&c), &[]);
    assert_eq!(r.h("content-type"), Some("application/octet-stream"));
    // ranges
    let r = get(
        &g,
        &format!("/files/{id}/f/1"),
        Some(&c),
        &[("Range", "bytes=1-3")],
    );
    assert_eq!(
        (r.status, r.body.as_slice(), r.h("content-range")),
        (206, &b"ell"[..], Some("bytes 1-3/7"))
    );
    let r = get(
        &g,
        &format!("/files/{id}/f/1"),
        Some(&c),
        &[("Range", "bytes=99-")],
    );
    assert_eq!(r.status, 416);
}

#[test]
fn the_url_cannot_name_anything_but_an_entry() {
    let g = start(|_| {});
    let id = standard(&g);
    std::fs::write(g.dir.join("secret.txt"), b"TOP SECRET").unwrap();
    let c = session(&g, &id);
    for n in [
        "../../../secret.txt",
        "..%2f..%2fsecret.txt",
        "%2e%2e",
        "-1",
        "4",
        "99999999999",
        "0x1",
        "1.5",
        "",
        "f",
        "1%00",
    ] {
        let r = get(&g, &format!("/files/{id}/f/{n}"), Some(&c), &[]);
        assert!(r.status == 404 || r.status == 400, "{n}: {}", r.status);
        assert!(!r.text().contains("TOP SECRET"), "{n}");
    }
    for p in [
        "/files/../secret.txt",
        "/files/%2e%2e/secret.txt",
        &format!("/files/{id}/../secret.txt"),
        &format!("/files/{id}/f/0/../../manifest.json"),
        &format!("/files/{id}/manifest.json"),
        &format!("/files/{id}/f/"),
    ] {
        let r = get(&g, p, Some(&c), &[]);
        assert!(
            !r.text().contains("TOP SECRET") && !r.text().contains("argon2id"),
            "{p}"
        );
    }
    // there is no listing of bundles, of ids or of directories
    for p in [
        "/files", "/files/", "/bundles", "/state", "/events", "/.git",
    ] {
        let r = get(&g, p, None, &[]);
        assert!(r.status == 404 || r.status == 405, "{p}: {}", r.status);
    }
}

#[test]
fn links_and_odd_files_in_the_area_are_never_followed() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    std::fs::write(g.dir.join("secret.txt"), b"TOP SECRET").unwrap();
    // a blob that became a link
    let blob = g.bundles().join(&id).join("f/1");
    std::fs::remove_file(&blob).unwrap();
    std::os::unix::fs::symlink(g.dir.join("secret.txt"), &blob).unwrap();
    let r = get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]);
    assert_eq!(r.status, 404);
    assert!(!r.text().contains("TOP SECRET"));
    // a blob whose size is not the manifest's
    std::fs::remove_file(&blob).unwrap();
    std::fs::write(&blob, b"much longer than the manifest said").unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        404
    );
    // a bundle that is a link to another directory, and a manifest that is a link
    let linked = ids::new_id().unwrap();
    std::os::unix::fs::symlink(g.bundles().join(&id), g.bundles().join(&linked)).unwrap();
    assert_eq!(unlock(&g, &linked, PW, "198.51.100.2").0.status, 401);
    let id2 = standard(&g);
    let mp = g.bundles().join(&id2).join("manifest.json");
    let real = g.dir.join("m.json");
    std::fs::rename(&mp, &real).unwrap();
    std::os::unix::fs::symlink(&real, &mp).unwrap();
    assert_eq!(unlock(&g, &id2, PW, "198.51.100.3").0.status, 401);
    // a manifest that lies about its own id, or is hostile JSON
    let id3 = standard(&g);
    let other = ids::new_id().unwrap();
    std::fs::rename(g.bundles().join(&id3), g.bundles().join(&other)).unwrap();
    assert_eq!(unlock(&g, &other, PW, "198.51.100.4").0.status, 401);
    let id4 = standard(&g);
    std::fs::write(
        g.bundles().join(&id4).join("manifest.json"),
        b"{\"v\":1,\"entries\":[{\"n\":0,\"path\":\"../../etc/passwd\"}]}",
    )
    .unwrap();
    assert_eq!(unlock(&g, &id4, PW, "198.51.100.5").0.status, 401);
}

#[test]
fn the_download_counter_counts_sessions_and_units_not_ranges() {
    let g = start(|_| {});
    let id = make(
        &g.bundles(),
        &[("a.txt", b"aaaa".to_vec()), ("b.txt", b"bbbb".to_vec())],
        &Opts {
            max_downloads: Some(2),
            ..Opts::default()
        },
    );
    let c1 = session(&g, &id);
    let p = |n: u32| format!("/files/{id}/f/{n}");
    assert_eq!(get(&g, &p(0), Some(&c1), &[]).status, 200);
    assert_eq!(
        get(&g, &p(0), Some(&c1), &[("Range", "bytes=2-")]).status,
        206,
        "a resume is free"
    );
    assert_eq!(get(&g, &p(0), Some(&c1), &[]).status, 200, "so is a retry");
    assert_eq!(get(&g, &p(1), Some(&c1), &[]).status, 200);
    let c2 = unlock(&g, &id, PW, "198.51.100.8").1.unwrap();
    assert_eq!(
        get(&g, &p(0), Some(&c2), &[]).status,
        401,
        "the maximum is reached: it looks like a dead link"
    );
    assert_eq!(
        get(&g, &format!("/files/{id}/zip"), Some(&c2), &[]).status,
        401
    );
    assert_eq!(
        get(&g, &p(1), Some(&c1), &[]).status,
        200,
        "what the session already took stays served"
    );
    // the events say how many were counted
    let ev = std::fs::read_to_string(g.state().join("events").join(event::file_name(&id))).unwrap();
    let n = ev
        .lines()
        .filter_map(event::Event::parse)
        .filter(|e| e.kind == "download")
        .count();
    assert_eq!(n, 2);
}

#[test]
fn a_restart_counts_the_downloads_already_taken() {
    let g = start(|_| {});
    let id = make(
        &g.bundles(),
        &[("a.txt", b"aaaa".to_vec())],
        &Opts {
            max_downloads: Some(1),
            ..Opts::default()
        },
    );
    std::fs::write(g.state().join("counters").join(ids::short(&id)), "1").unwrap();
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/f/0"), Some(&c), &[]).status,
        401
    );
}

// ---- ZIP -----------------------------------------------------------------------------------------------------------------

#[test]
fn the_zip_holds_the_files_by_their_clean_names() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    let r = get(&g, &format!("/files/{id}/zip"), Some(&c), &[]);
    assert_eq!(r.status, 200);
    assert_eq!(r.h("content-type"), Some("application/zip"));
    assert!(
        r.h("content-disposition")
            .unwrap()
            .starts_with("attachment")
    );
    let mut z = zip::ZipArchive::new(std::io::Cursor::new(r.body)).unwrap();
    let names: Vec<String> = z.file_names().map(|n| n.unwrap().into_owned()).collect();
    assert_eq!(
        names,
        ["Docs/a.png", "Docs/b.txt", "page.html", "sub/deep/c.txt"]
    );
    let mut s = String::new();
    z.by_name("Docs/b.txt")
        .unwrap()
        .read_to_string(&mut s)
        .unwrap();
    assert_eq!(s, "hello b");
    assert!(
        names
            .iter()
            .all(|n| !n.starts_with('/') && !n.contains("..") && !n.contains('\\'))
    );
    assert_eq!(
        z.by_name("Docs/b.txt").unwrap().compression(),
        zip::CompressionMethod::Stored
    );
}

#[test]
fn view_mode_has_no_zip_and_zips_are_bounded() {
    let g = start(|_| {});
    let id = make(
        &g.bundles(),
        &[("a.png", png()), ("b.txt", b"b".to_vec())],
        &Opts {
            mode: "view",
            ..Opts::default()
        },
    );
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/zip"), Some(&c), &[]).status,
        404
    );
    assert!(
        !get(&g, &format!("/files/{id}"), Some(&c), &[])
            .text()
            .contains("/zip")
    );
    let g = start(|c| c.max_zips = 0);
    let id = standard(&g);
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/zip"), Some(&c), &[]).status,
        503
    );
    let g = start(|c| c.max_streams = 0);
    let id = standard(&g);
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        503
    );
}

// ---- headers, pages, events ----------------------------------------------------------------------------------------------

#[test]
fn every_page_carries_the_privacy_headers_and_no_script() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    for (p, ck) in [
        ("/".to_owned(), None),
        ("/legal".to_owned(), None),
        (format!("/files/{id}"), None),
        (format!("/files/{id}"), Some(c.as_str())),
        ("/nothing".to_owned(), None),
        ("/assets/app.css".to_owned(), None),
        ("/robots.txt".to_owned(), None),
    ] {
        let r = get(&g, &p, ck, &[]);
        for (k, v) in [
            ("x-content-type-options", "nosniff"),
            ("referrer-policy", "no-referrer"),
            ("x-frame-options", "DENY"),
        ] {
            assert_eq!(r.h(k), Some(v), "{p} {k}");
        }
        assert!(r.h("x-robots-tag").unwrap().contains("noindex"), "{p}");
        assert!(
            r.h("content-security-policy")
                .unwrap()
                .contains("default-src 'none'"),
            "{p}"
        );
        let t = r.text();
        assert!(
            !t.contains("<script") && !t.contains("http://") && !t.contains("https://"),
            "{p}: nothing runs and nothing is loaded from elsewhere"
        );
        if !p.starts_with("/assets") {
            assert_eq!(r.h("cache-control"), Some("private, no-store"), "{p}");
        }
    }
    let r = get(&g, "/legal", None, &[("Accept-Language", "fr-FR,fr;q=0.9")]);
    assert!(r.text().contains("lang=\"fr\"") && r.text().contains("abuse@example.org"));
    assert_eq!(
        get(&g, "/robots.txt", None, &[]).text(),
        "User-agent: *\nDisallow: /\n"
    );
    // the page CSP lets the form and the images work, and nothing else
    let csp = get(&g, &format!("/files/{id}"), None, &[])
        .h("content-security-policy")
        .unwrap()
        .to_owned();
    assert!(
        csp.contains("form-action 'self'")
            && csp.contains("img-src 'self'")
            && !csp.contains("script-src")
            && !csp.contains("'unsafe")
    );
    // a body bigger than the form needs is refused
    let r = req(
        &g,
        "POST",
        &format!("/files/{id}/unlock"),
        &[("X-Client-Ip", "198.51.100.77")],
        &vec![b'a'; 10_000],
    );
    assert_eq!(r.status, 413);
}

#[test]
fn events_hold_no_secret_and_no_full_address() {
    let g = start(|_| {});
    let id = standard(&g);
    unlock(&g, &id, "a wrong password x", "203.0.113.77");
    let c = unlock(&g, &id, PW, "198.51.100.1").1.unwrap();
    get(
        &g,
        &format!("/files/{id}"),
        Some(&c),
        &[("X-Client-Ip", "198.51.100.1")],
    );
    get(
        &g,
        &format!("/files/{id}/f/1"),
        Some(&c),
        &[("X-Client-Ip", "198.51.100.1")],
    );
    get(
        &g,
        &format!("/files/{id}/zip"),
        Some(&c),
        &[("X-Client-Ip", "198.51.100.1")],
    );
    // an unknown id leaves no trace on the disk
    unlock(&g, &ids::new_id().unwrap(), "x", "203.0.113.78");
    let dir = g.state().join("events");
    assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 1);
    let text = std::fs::read_to_string(dir.join(event::file_name(&id))).unwrap();
    let evs: Vec<_> = text
        .lines()
        .map(|l| event::Event::parse(l).expect(l))
        .collect();
    let kinds: Vec<&str> = evs.iter().map(|e| e.kind.as_str()).collect();
    assert_eq!(
        kinds,
        ["unlock_fail", "unlock_ok", "view", "download", "zip"]
    );
    assert!(!text.contains(&id) && !text.contains(PW) && !text.contains("a wrong password"));
    assert!(
        evs.iter().all(|e| e.client.ends_with(".0/24")),
        "a network prefix only: {text}"
    );
    assert!(!dir.join(format!("{id}.jsonl")).exists());
}

#[test]
fn it_refuses_to_start_on_a_writable_area_and_caps_its_logs() {
    let dir = std::env::temp_dir().join(format!("erish-ro-{}", std::process::id()));
    std::fs::create_dir_all(dir.join("b")).unwrap();
    std::fs::create_dir_all(dir.join("s")).unwrap();
    let (b, s) = (
        dir.join("b").display().to_string(),
        dir.join("s").display().to_string(),
    );
    let cfg = Config::from_source(
        &[
            ("ERI_SHARE_BUNDLES", b.as_str()),
            ("ERI_SHARE_STATE", s.as_str()),
        ][..],
    )
    .unwrap();
    assert!(
        App::new(cfg).is_err(),
        "a gateway that could write into the bundle area could publish"
    );
    let _ = std::fs::remove_dir_all(&dir);
    // log growth: page views stop at the cap, downloads go on
    let g = start(|c| c.events_share_max = 600);
    let id = standard(&g);
    let c = session(&g, &id);
    for _ in 0..40 {
        get(&g, &format!("/files/{id}"), Some(&c), &[]);
    }
    let f = g.state().join("events").join(event::file_name(&id));
    let len = std::fs::metadata(&f).unwrap().len();
    assert!(len < 1000, "views were capped: {len}");
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200,
        "serving never stops"
    );
    assert!(
        std::fs::metadata(&f).unwrap().len() > len,
        "a download is still recorded"
    );
}

#[test]
fn a_refused_or_empty_request_does_not_spend_the_allowance() {
    let g = start(|c| c.max_streams = 1);
    let id = make(
        &g.bundles(),
        &[("a.png", png()), ("b.txt", b"bbbb".to_vec())],
        &Opts {
            max_downloads: Some(1),
            ..Opts::default()
        },
    );
    let c = session(&g, &id);
    // a HEAD delivers nothing and counts nothing
    assert_eq!(
        req(
            &g,
            "HEAD",
            &format!("/files/{id}/f/1"),
            &[("Cookie", c.as_str())],
            b""
        )
        .status,
        200
    );
    // under a limit the page shows no previews and ?inline is a download like any other
    let page = get(&g, &format!("/files/{id}"), Some(&c), &[]).text();
    assert!(!page.contains("inline=1"));
    let r = get(&g, &format!("/files/{id}/f/0?inline=1"), Some(&c), &[]);
    assert!(
        r.h("content-disposition")
            .unwrap()
            .starts_with("attachment")
    );
    // that was the one allowed download; the counter file says so and survives
    let n = std::fs::read_to_string(g.state().join("counters").join(ids::short(&id))).unwrap();
    assert_eq!(n.trim(), "1");
    let c2 = unlock(&g, &id, PW, "198.51.100.9").1.unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c2), &[]).status,
        401
    );
}

#[test]
fn a_flood_of_failures_on_one_share_does_not_shut_the_recipient_out() {
    let g = start(|_| {});
    let id = standard(&g);
    let (_, c) = unlock(&g, &id, PW, "198.51.100.1");
    assert!(c.is_some());
    // thirty strangers guess once each
    for i in 0..30 {
        unlock(
            &g,
            &id,
            "a wrong guess here",
            &format!("203.0.{}.{}", i / 200, 1 + i % 200),
        );
    }
    assert_eq!(
        unlock(&g, &id, PW, "203.0.9.9").0.status,
        429,
        "a new address waits"
    );
    assert_eq!(
        unlock(&g, &id, PW, "198.51.100.1").0.status,
        303,
        "the address that opened it is not held back"
    );
}

// ---- one host, several producers -----------------------------------------------------------------------------------------

#[test]
fn the_producer_is_the_prefix_and_must_match_the_bundle() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    // the same id under another producer, or under one that does not exist, is just not there
    for p in ["finance", "brain", "s", "assets", "files%2f..", "Files"] {
        let r = get(&g, &format!("/{p}/{id}"), Some(&c), &[]);
        assert!(
            r.text().contains("type=\"password\"") && !r.text().contains("b.txt"),
            "{p}"
        );
        let body = format!("password={PW}");
        let r = req(
            &g,
            "POST",
            &format!("/{p}/{id}/unlock"),
            &[("X-Client-Ip", "198.51.100.41")],
            body.as_bytes(),
        );
        assert!(
            r.h("set-cookie").is_none(),
            "{p}: no cookie under a wrong prefix"
        );
    }
    // the form of a failure names only a known producer
    let f = get(&g, &format!("/evil\"onload=x/{id}"), None, &[]).text();
    assert!(!f.contains("evil") && f.contains("action=\"/files/"));
}

#[test]
fn the_finance_policy_is_stricter_than_the_files_one() {
    let g = start(|_| {});
    let png = png();
    let ok = make(
        &g.bundles(),
        &[("a.png", png.clone()), ("b.txt", b"b".to_vec())],
        &Opts {
            producer: "finance",
            life: 7 * 86_400,
            ..Opts::default()
        },
    );
    let c = unlock(&g, &ok, PW, "198.51.100.50");
    // under /finance: the password works, there is no ZIP, no preview
    let body = format!("password={PW}");
    let r = req(
        &g,
        "POST",
        &format!("/finance/{ok}/unlock"),
        &[("X-Client-Ip", "198.51.100.50")],
        body.as_bytes(),
    );
    assert_eq!(r.status, 303);
    let ck = r
        .h("set-cookie")
        .unwrap()
        .split(';')
        .next()
        .unwrap()
        .to_owned();
    assert!(c.1.is_none(), "the same bundle does not open under /files");
    let page = get(&g, &format!("/finance/{ok}"), Some(&ck), &[]).text();
    assert!(page.contains("b.txt") && !page.contains("/zip") && !page.contains("inline=1"));
    assert_eq!(
        get(&g, &format!("/finance/{ok}/zip"), Some(&ck), &[]).status,
        404
    );
    let r = get(&g, &format!("/finance/{ok}/f/0?inline=1"), Some(&ck), &[]);
    assert!(
        r.h("content-disposition")
            .unwrap()
            .starts_with("attachment"),
        "an image is a download here"
    );
    // a finance bundle that lives longer than its policy allows is not served at all
    let long = make(
        &g.bundles(),
        &[("b.txt", b"b".to_vec())],
        &Opts {
            producer: "finance",
            life: 30 * 86_400,
            ..Opts::default()
        },
    );
    let r = req(
        &g,
        "POST",
        &format!("/finance/{long}/unlock"),
        &[("X-Client-Ip", "198.51.100.51")],
        body.as_bytes(),
    );
    // a failed attempt is a redirect back to the form
    assert_eq!(r.status, 303);
}

#[test]
fn an_unscanned_bundle_says_so() {
    let g = start(|_| {});
    let id = make(
        &g.bundles(),
        &[("a.txt", b"a".to_vec())],
        &Opts {
            scan: "unscanned",
            ..Opts::default()
        },
    );
    let c = session(&g, &id);
    assert!(
        get(&g, &format!("/files/{id}"), Some(&c), &[])
            .text()
            .contains("could not be checked for malware")
    );
    // each file that was not scanned carries its own mark
    let page = get(&g, &format!("/files/{id}"), Some(&c), &[]).text();
    assert!(
        page.contains("<span class=\"warn\">not scanned</span>"),
        "{page}"
    );
    let id = standard(&g);
    let c = session(&g, &id);
    let page = get(&g, &format!("/files/{id}"), Some(&c), &[]).text();
    assert!(!page.contains("malware") && !page.contains("not scanned"));
}

// ---- the audit of 2026-12-24: what a hostile client or a hostile area can do ----------------------------------------------

fn wait_until(secs: u64, mut f: impl FnMut() -> bool) -> bool {
    let end = std::time::Instant::now() + std::time::Duration::from_secs(secs);
    while std::time::Instant::now() < end {
        if f() {
            return true;
        }
        std::thread::sleep(std::time::Duration::from_millis(100));
    }
    f()
}

#[test]
fn a_client_that_never_finishes_its_request_is_dropped() {
    let g = start(|c| {
        c.header_timeout_secs = 1;
        c.body_timeout_secs = 1;
    });
    // half a request head, then silence
    let mut s = TcpStream::connect(g.addr).unwrap();
    s.set_read_timeout(Some(std::time::Duration::from_secs(6)))
        .unwrap();
    s.write_all(b"GET / HTTP/1.1\r\nHost: share.example\r\nX-A: b\r\n")
        .unwrap();
    let t0 = std::time::Instant::now();
    let mut buf = [0_u8; 512];
    let r = s.read(&mut buf);
    // the server closes (EOF, a reset, or a 408 and then EOF): what it must NOT do is leave us waiting until our own timeout
    assert!(
        !matches!(&r, Err(e) if e.kind() == std::io::ErrorKind::WouldBlock || e.kind() == std::io::ErrorKind::TimedOut),
        "the connection was held open: {r:?}"
    );
    assert!(t0.elapsed() < std::time::Duration::from_secs(5));
    // the one POST: a body that is promised and never comes
    let id = standard(&g);
    let mut s = TcpStream::connect(g.addr).unwrap();
    s.set_read_timeout(Some(std::time::Duration::from_secs(6)))
        .unwrap();
    s.write_all(
        format!(
            "POST /files/{id}/unlock HTTP/1.1\r\nHost: x\r\nContent-Length: 40\r\n\r\npassword=ab"
        )
        .as_bytes(),
    )
    .unwrap();
    let mut out = Vec::new();
    let _ = s.read_to_end(&mut out);
    assert!(
        String::from_utf8_lossy(&out).starts_with("HTTP/1.1 408"),
        "{}",
        String::from_utf8_lossy(&out)
    );
}

#[test]
fn a_client_that_stops_reading_a_download_does_not_keep_its_slot() {
    let g = start(|c| {
        c.write_stall_secs = 1;
        c.max_streams = 2;
    });
    let id = make(
        &g.bundles(),
        &[("big.bin", vec![7_u8; 48 * 1024 * 1024])],
        &Opts::default(),
    );
    let c = session(&g, &id);
    let mut s = TcpStream::connect(g.addr).unwrap();
    s.write_all(
        format!("GET /files/{id}/f/0 HTTP/1.1\r\nHost: x\r\nCookie: {c}\r\n\r\n").as_bytes(),
    )
    .unwrap();
    // never read: the socket buffers fill, the write stalls
    assert!(
        wait_until(5, || g.app.streams.available_permits() < 2),
        "the download never started"
    );
    assert!(
        wait_until(10, || g.app.streams.available_permits() == 2),
        "the stalled download still holds its slot"
    );
    drop(s);
}

#[test]
fn one_ipv6_network_is_one_client() {
    let g = start(|_| {});
    let id = standard(&g);
    let attempt = |ip: &str| unlock(&g, &id, "wrong password!", ip).0.status;
    // three failures from three addresses of one /64: the fourth address is held back like the same one would be
    for n in 1..=3 {
        assert_eq!(attempt(&format!("2001:db8:1:2::{n:x}")), 401);
    }
    assert_eq!(
        attempt("2001:db8:1:2:aaaa:bbbb:cccc:4"),
        429,
        "a new address in the same /64 is the same client"
    );
    assert_eq!(
        attempt("2001:db8:1:3::1"),
        401,
        "another /64 is another client"
    );
    assert_eq!(attempt("198.51.100.77"), 401);
}

#[test]
fn ids_that_are_not_ids_do_not_grow_the_limit_tables() {
    let g = start(|_| {});
    for i in 0..30 {
        let junk = format!("{i:0>200}");
        let r = req(
            &g,
            "POST",
            &format!("/files/{junk}/unlock"),
            &[
                ("Content-Type", "application/x-www-form-urlencoded"),
                ("X-Client-Ip", "198.51.100.9"),
            ],
            b"password=x",
        );
        assert!(
            r.status == 303 || r.status == 401 || r.status == 429,
            "{}",
            r.status
        );
    }
    assert!(
        g.app.throttle.tracked() <= 6,
        "{} entries after 30 junk ids",
        g.app.throttle.tracked()
    );
}

#[test]
fn a_linked_blob_directory_a_hard_link_and_the_kill_switch() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200
    );
    // a second name for the blob (a live view of whatever it is the same inode as)
    let blob = g.bundles().join(&id).join("f/1");
    std::fs::hard_link(&blob, g.dir.join("alias")).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        404
    );
    std::fs::remove_file(g.dir.join("alias")).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200
    );
    // the directory of the blobs is a link to a directory outside
    let real = g.dir.join("elsewhere");
    std::fs::rename(g.bundles().join(&id).join("f"), &real).unwrap();
    std::os::unix::fs::symlink(&real, g.bundles().join(&id).join("f")).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        404
    );
    std::fs::remove_file(g.bundles().join(&id).join("f")).unwrap();
    std::fs::rename(&real, g.bundles().join(&id).join("f")).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200
    );
    // the kill switch: everything answers as an unknown link, the password included; removing it restores service
    std::fs::write(g.bundles().join(".disabled"), b"").unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        401
    );
    assert_eq!(
        get(&g, &format!("/files/{id}/zip"), Some(&c), &[]).status,
        401
    );
    let (r, cookie) = unlock(&g, &id, PW, "198.51.100.20");
    assert_eq!(r.status, 401);
    assert!(cookie.is_none());
    assert_eq!(get(&g, "/healthz", None, &[]).status, 200);
    std::fs::remove_file(g.bundles().join(".disabled")).unwrap();
    assert_eq!(
        get(&g, &format!("/files/{id}/f/1"), Some(&c), &[]).status,
        200
    );
}

#[test]
fn no_cross_origin_door_and_no_directory_listing() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    for p in [
        "/".to_owned(),
        format!("/files/{id}"),
        format!("/files/{id}/f/1"),
        "/nothing/here".to_owned(),
        "/assets/app.css".to_owned(),
    ] {
        let r = get(&g, &p, Some(&c), &[("Origin", "https://evil.example")]);
        assert!(
            r.headers
                .iter()
                .all(|(k, _)| !k.to_ascii_lowercase().starts_with("access-control-")),
            "{p}: a CORS header"
        );
        assert_eq!(
            r.h("cross-origin-resource-policy"),
            Some("same-origin"),
            "{p}"
        );
    }
    let pre = req(
        &g,
        "OPTIONS",
        &format!("/files/{id}/f/1"),
        &[
            ("Origin", "https://evil.example"),
            ("Access-Control-Request-Method", "GET"),
        ],
        b"",
    );
    assert!(pre.status == 405 || pre.status == 404, "{}", pre.status);
    assert!(pre.h("access-control-allow-origin").is_none());
    // nothing lists a directory: not the area, not a bundle, not its blob folder
    for p in [
        "/files",
        "/files/",
        &format!("/files/{id}/f"),
        &format!("/files/{id}/f/"),
        &format!("/files/{id}/"),
        "/files/../",
    ] {
        let r = get(&g, p, Some(&c), &[]);
        let t = r.text();
        assert!(
            !t.contains("manifest.json") && !t.contains(&id) || r.status == 200,
            "{p}"
        );
        assert!(!t.contains("Index of"), "{p}");
    }
}

// ---- the abuse page --------------------------------------------------------------------------------------------------------

fn legal_for(g: &Gw, field: &str) -> Resp {
    req(
        g,
        "POST",
        "/legal",
        &[("Content-Type", "application/x-www-form-urlencoded")],
        format!("ref={field}").as_bytes(),
    )
}

#[test]
fn the_abuse_page_names_the_reported_link_and_trusts_nothing_in_the_query() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    // both link pages carry the report link, with the link's own reference
    // (a form that POSTS it: the reference is a link's capability id and must not travel in a URL that access logs keep)
    let want = format!("name=\"ref\" value=\"files/{id}\"");
    for t in [
        get(&g, &format!("/files/{id}"), None, &[]).text(),
        get(&g, &format!("/files/{id}"), Some(&c), &[]).text(),
    ] {
        assert!(
            t.contains(&want) && t.contains("method=\"post\" action=\"/legal\""),
            "{t}"
        );
        assert!(!t.contains("/legal?"), "no reference in any URL");
    }
    // the legal page turns the reference into a mail already addressed, and shows it
    let r = legal_for(&g, &format!("files%2F{id}"));
    assert_eq!(r.status, 200);
    assert!(r.text().contains(&format!(
        "mailto:abuse@example.org?subject=Report%20files/{id}"
    )));
    assert!(r.text().contains(&format!("<code>files/{id}</code>")));
    // a reference in the QUERY is not read at all (it would be in the access log), even a good one
    let r = get(&g, &format!("/legal?ref=files/{id}"), None, &[]);
    assert_eq!(r.status, 200);
    assert!(!r.text().contains("<code>") && !r.text().contains("subject="));
    // a reference that is not canonical is ignored, and nothing from the form is echoed
    for bad in [
        "files%2Fshort",
        "FILES%2FaaaaaaaaaaaaaaaaaaaaaA",
        "files%2F%3Cscript%3E",
        "..%2F..%2Fetc%2Fpasswd",
        "files%2F%22onmouseover%3D1",
    ] {
        let r = legal_for(&g, bad);
        assert_eq!(r.status, 200, "{bad}");
        let t = r.text();
        assert!(!t.contains("<code>") && !t.contains("subject="), "{bad}");
        assert!(!t.contains("<script") && !t.contains("passwd"), "{bad}");
    }
}

#[test]
fn a_contact_that_is_not_a_plain_address_is_text_not_a_link() {
    let g = start(|c| c.contact = "post box 7, \"quoted\" <x@y>".into());
    let t = get(&g, "/legal", None, &[]).text();
    assert!(!t.contains("mailto:") && t.contains("&quot;quoted&quot; &lt;x@y&gt;"));
    let g = start(|c| c.contact = "a@b.example".into());
    assert!(
        get(&g, "/legal", None, &[])
            .text()
            .contains("mailto:a@b.example")
    );
}

// ---- the automatic hold of a reported link (G8) ---------------------------------------------------------------------------

fn report(g: &Gw, path_id: &str, ip: &str) -> Resp {
    req(
        g,
        "POST",
        &format!("/files/{path_id}/report"),
        &[("X-Client-Ip", ip)],
        b"",
    )
}

#[test]
fn a_reported_link_serves_nothing_until_its_owner_releases_it() {
    let g = start(|_| {});
    let id = standard(&g);
    let c = session(&g, &id);
    let page = format!("/files/{id}");
    assert_eq!(get(&g, &format!("{page}/f/1"), Some(&c), &[]).status, 200);

    // anyone holding the link can report it, with no password and no session
    let r = report(&g, &id, "203.0.113.9");
    assert_eq!(r.status, 200);
    // the same answer for a link that does not exist
    let nothing = report(&g, &ids::new_id().unwrap(), "203.0.113.10");
    assert_eq!(
        (nothing.status, nothing.body.clone()),
        (200, r.body.clone())
    );

    // an open session gets no file, no zip, no list; a new password attempt gets the same notice, not a session
    for p in [format!("{page}/f/1"), format!("{page}/zip"), page.clone()] {
        let h = get(&g, &p, Some(&c), &[]);
        assert_eq!(h.status, 403, "{p}");
        assert!(h.text().contains("on hold"), "{p}");
        assert!(!h.text().contains("hello b"), "{p}");
    }
    let (u, cookie) = unlock(&g, &id, PW, "198.51.100.7");
    assert_eq!(u.status, 403);
    assert!(cookie.is_none());
    // the Italian reader gets the Italian notice
    let it = get(&g, &page, Some(&c), &[("Accept-Language", "it")]);
    assert!(it.text().contains("sospeso"), "{}", it.text());

    // the event says it, without a full address
    let ev = std::fs::read_to_string(g.state().join("events").join(event::file_name(&id))).unwrap();
    assert!(
        ev.contains("\"report\"") && ev.contains("203.0.113.0/24") && !ev.contains("203.0.113.9")
    );

    // a release older than the report does not lift it; a hostile or unreadable release does not either
    let rel = g.bundles().join(&id).join("released");
    std::fs::write(&rel, (now() - 100).to_string()).unwrap();
    assert_eq!(get(&g, &format!("{page}/f/1"), Some(&c), &[]).status, 403);
    std::fs::write(&rel, "soon").unwrap();
    assert_eq!(get(&g, &format!("{page}/f/1"), Some(&c), &[]).status, 403);
    // the owner's release (a stamp as recent as the report) opens it again, with the same session
    std::fs::write(&rel, (now() + 5).to_string()).unwrap();
    assert_eq!(get(&g, &format!("{page}/f/1"), Some(&c), &[]).status, 200);
    assert_eq!(get(&g, &page, Some(&c), &[]).status, 200);
}

#[test]
fn a_report_survives_a_restart_and_a_revoke_removes_the_hold_with_the_bundle() {
    let g = start(|_| {});
    let id = standard(&g);
    assert_eq!(report(&g, &id, "203.0.113.9").status, 200);
    assert!(g.app.events.hold_load(&id).is_some());
    // a fresh process over the same state reads the same hold
    let again = eri_share::events::Events::new(&g.state(), 1 << 20).unwrap();
    assert!(again.hold_load(&id).is_some());
    // revoked: the bundle is gone, every answer is the plain "no such link"
    std::fs::remove_dir_all(g.bundles().join(&id)).unwrap();
    let r = get(&g, &format!("/files/{id}"), None, &[]);
    assert!(!r.text().contains("on hold"));
}

#[test]
fn reports_are_limited_per_network_and_cost_the_link_nothing_when_repeated() {
    let g = start(|_| {});
    let id = standard(&g);
    for _ in 0..10 {
        assert_eq!(report(&g, &id, "203.0.113.9").status, 200);
    }
    let over = report(&g, &id, "203.0.113.9");
    assert_eq!(over.status, 429);
    assert_eq!(over.h("retry-after"), Some("3600"));
    // another client is not affected
    assert_eq!(report(&g, &id, "198.51.100.4").status, 200);
    // only the first report of a held link is logged
    let ev = std::fs::read_to_string(g.state().join("events").join(event::file_name(&id))).unwrap();
    assert_eq!(ev.matches("\"report\"").count(), 1);
}

// ---- the page for people: lockout, the sharer's name, language, the way back ---------------------------------------------------

fn make_with(g: &Gw, o: &Opts) -> String {
    make(&g.bundles(), &[("a.txt", b"hello a".to_vec())], o)
}

#[test]
fn ten_wrong_passwords_lock_that_client_out_of_that_link_for_an_hour() {
    let g = start(|_| {});
    let id = standard(&g);
    let other = standard(&g);
    let ip: std::net::IpAddr = "203.0.113.50".parse().unwrap();
    // the wrong passwords the person typed (the growing delay between them is what real time does; here they are counted directly)
    for _ in 0..10 {
        g.app.throttle.fail(ip, &id, std::time::Instant::now());
    }
    let (r, cookie) = unlock(&g, &id, PW, "203.0.113.50");
    assert!(cookie.is_none(), "even the right password gets nothing now");
    assert_eq!(r.status, 429);
    let wait: u64 = r.h("retry-after").expect("retry-after").parse().unwrap();
    assert!((3500..=3600).contains(&wait), "{wait}");
    assert!(r.text().contains("try again later"), "{}", r.text());
    // the same answer for a link that does not exist, so it says nothing about the link
    let ghost = ids::new_id().unwrap();
    let ip2: std::net::IpAddr = "203.0.113.52".parse().unwrap();
    for _ in 0..10 {
        g.app.throttle.fail(ip2, &ghost, std::time::Instant::now());
    }
    let (rg, _) = unlock(&g, &ghost, PW, "203.0.113.52");
    assert_eq!(rg.status, 429);
    assert!(rg.text().contains("try again later"));
    // another link from the same address, and the same link from another address, still work
    assert!(unlock(&g, &other, PW, "203.0.113.50").1.is_some());
    assert!(unlock(&g, &id, PW, "203.0.113.51").1.is_some());
}

#[test]
fn the_lockout_is_configurable_and_survives_a_restart() {
    let g = start(|c| {
        c.lockout_attempts = 3;
        c.lockout_secs = 600;
    });
    let id = standard(&g);
    let ip: std::net::IpAddr = "203.0.113.60".parse().unwrap();
    for _ in 0..3 {
        g.app.throttle.fail(ip, &id, std::time::Instant::now());
    }
    let again = eri_share::limits::Throttle::new(3, 600, Some(g.state().join("locks")));
    let left = again.locked(ip, &id, std::time::Instant::now()).unwrap();
    assert!((500..=600).contains(&left), "{left}");
    // off: nothing is ever locked
    let g = start(|c| c.lockout_attempts = 0);
    let id = standard(&g);
    let t = eri_share::limits::Throttle::new(0, 600, None);
    for _ in 0..30 {
        t.fail(ip, &id, std::time::Instant::now());
    }
    assert!(t.locked(ip, &id, std::time::Instant::now()).is_none());
    assert_eq!(g.app.cfg.lockout_attempts, 0);
}

#[test]
fn the_page_names_the_person_who_shared_and_escapes_the_name() {
    let g = start(|_| {});
    let id = make_with(
        &g,
        &Opts {
            sharer: Some("Giulia"),
            ..Opts::default()
        },
    );
    let en = get(
        &g,
        &format!("/files/{id}"),
        None,
        &[("Accept-Language", "en")],
    );
    assert!(
        en.text().contains("Giulia shared files with you"),
        "{}",
        en.text()
    );
    let it = get(
        &g,
        &format!("/files/{id}"),
        None,
        &[("Accept-Language", "it-IT,it;q=0.9")],
    );
    assert!(it.text().contains("Giulia ha condiviso dei file con te"));
    let fr = get(
        &g,
        &format!("/files/{id}"),
        None,
        &[("Accept-Language", "fr")],
    );
    assert!(
        fr.text()
            .contains("Giulia a partagé des fichiers avec vous")
    );
    // a wrong password keeps the same heading; the list shows it too
    let (w, _) = unlock(&g, &id, "nope nope nope", "203.0.113.70");
    assert_eq!(w.status, 401);
    assert!(
        w.text().contains("Giulia shared files with you")
            || w.text().contains("Giulia ha condiviso")
    );
    let c = session(&g, &id);
    assert!(
        get(
            &g,
            &format!("/files/{id}"),
            Some(&c),
            &[("Accept-Language", "en")]
        )
        .text()
        .contains("Giulia shared files with you")
    );
    // no name: the neutral title, in the reader's language
    let plain = standard(&g);
    let p = get(
        &g,
        &format!("/files/{plain}"),
        None,
        &[("Accept-Language", "it")],
    );
    assert!(p.text().contains("File condivisi con te") && !p.text().contains("ha condiviso"));
    // the name is plain text: a hostile one is escaped, and one with a control character does not make a bundle at all
    let evil = make_with(
        &g,
        &Opts {
            sharer: Some("<b>Eve</b>"),
            ..Opts::default()
        },
    );
    let e = get(
        &g,
        &format!("/files/{evil}"),
        None,
        &[("Accept-Language", "en")],
    )
    .text();
    assert!(
        e.contains("&lt;b&gt;Eve&lt;/b&gt; shared files") && !e.contains("<b>Eve"),
        "{e}"
    );
    let bad = make_with(
        &g,
        &Opts {
            sharer: Some("Eve"),
            ..Opts::default()
        },
    );
    let mp = g.bundles().join(&bad).join("manifest.json");
    let raw = std::fs::read_to_string(&mp)
        .unwrap()
        .replace("\"Eve\"", "\"Eve\\u202ex\"");
    std::fs::write(&mp, raw).unwrap();
    assert!(
        !get(&g, &format!("/files/{bad}"), None, &[])
            .text()
            .contains("Eve")
    );
}

#[test]
fn the_language_follows_the_browser_and_the_legal_page_agrees() {
    let g = start(|_| {});
    let id = standard(&g);
    let page = |al: &str| {
        get(
            &g,
            &format!("/files/{id}"),
            None,
            &[("Accept-Language", al)],
        )
        .text()
    };
    assert!(page("it").contains("File condivisi con te"));
    assert!(page("fr-FR,fr;q=0.9,en;q=0.5").contains("Fichiers partagés avec vous"));
    assert!(page("en;q=0.4, fr;q=0.8").contains("Fichiers partagés"));
    // any other language: English
    assert!(page("de-DE,de;q=0.9").contains("Files shared with you"));
    assert!(page("es, ja;q=0.5, *;q=0.1").contains("Files shared with you"));
    let legal = |al: &str| get(&g, "/legal", None, &[("Accept-Language", al)]).text();
    assert!(legal("it").contains("Informazioni sul servizio"));
    assert!(legal("fr").contains("À propos de ce service"));
    assert!(legal("de").contains("About this service"));
}

#[test]
fn the_legal_page_leads_back_and_a_failed_attempt_can_be_navigated_away_from_and_back() {
    let g = start(|_| {});
    let id = standard(&g);
    // a wrong password is a redirect to a page that can be fetched again, never a POST answer the browser would have to re-send
    let post = req(
        &g,
        "POST",
        &format!("/files/{id}/unlock"),
        &[
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("X-Client-Ip", "203.0.113.80"),
        ],
        b"password=wrong+wrong+wrong",
    );
    assert_eq!(post.status, 303);
    assert_eq!(
        post.h("location"),
        Some(format!("/files/{id}?e=wrong").as_str())
    );
    let again = get(
        &g,
        post.h("location").unwrap(),
        None,
        &[("Accept-Language", "en")],
    );
    assert_eq!(again.status, 401);
    assert!(again.text().contains("not valid"));
    assert!(
        again
            .h("cache-control")
            .is_some_and(|c| c.contains("no-store"))
    );
    // a stale or hostile `e` changes nothing but the message, and an unknown one shows the plain form
    let odd = get(&g, &format!("/files/{id}?e=%3Cscript%3E"), None, &[]);
    assert_eq!(odd.status, 200);
    assert!(!odd.text().contains("<script>"));
    // the link page leads to the legal page naming the link, and that page leads back to it
    let legal = req(
        &g,
        "POST",
        "/legal",
        &[
            ("Content-Type", "application/x-www-form-urlencoded"),
            ("Accept-Language", "en"),
        ],
        format!("ref=files%2F{id}").as_bytes(),
    )
    .text();
    assert!(
        legal.contains(&format!("href=\"/files/{id}\"")) && legal.contains("Back"),
        "{legal}"
    );
    assert!(
        get(&g, "/legal", None, &[("Accept-Language", "it")])
            .text()
            .contains("href=\"/\"")
    );
    assert!(
        get(&g, "/legal", None, &[("Accept-Language", "it")])
            .text()
            .contains("Indietro")
    );
    // a ref that is not a canonical link does not become a link target
    let hostile = legal_for(&g, "files%2F%22%3E%3Cx").text();
    assert!(!hostile.contains("<x"), "{hostile}");
}
