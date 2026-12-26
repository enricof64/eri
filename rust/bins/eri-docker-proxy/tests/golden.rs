// SPDX-License-Identifier: MPL-2.0
//! The shared golden cases: shared/docker-proxy-golden/cases.jsonl.
//!
//! Generated from the Python proxy (gen.py) and read here: every case must give
//! the same `out`. The harness mirrors code-docker-proxy/tests/golden_harness.py
//! (the temporary layout, the placeholders, the scripted daemon).

use std::collections::HashMap;
use std::os::unix::fs::symlink;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use eri_docker_proxy::config::{Config, parse_size};
use eri_docker_proxy::pyjson::{self, Num, Value};
use eri_docker_proxy::rules::{self, Fail};
use eri_docker_proxy::server::{Proxy, latin1};
use eri_docker_proxy::{platform, py};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{UnixListener, UnixStream};

const FS_DIRS: [&str; 8] = [
    "projects/demo/.git/worktrees/wt-code-demo-1",
    "projects/wt-code-demo-1",
    "projects/notes",
    "projects/tc",
    "projects/a-file-parent",
    "state/sessions/s1/agent",
    "state/envs/e1",
    "outside",
];
const FS_FILES: [&str; 1] = ["projects/a-file-parent/plain.txt"];
const FS_LINKS: [(&str, &str); 2] = [
    ("projects/escape", "outside"),
    ("projects/alias", "projects/notes"),
];
const FULL_ID: &str = "ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff";

fn golden_path() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../shared/docker-proxy-golden/cases.jsonl")
}

struct Places {
    base: String,
    pairs: Vec<(&'static str, String)>,
}

impl Places {
    fn new(id: i128) -> Places {
        let base = std::env::temp_dir().join(format!("dpg-rs-{}-{id}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        std::fs::create_dir_all(&base).unwrap();
        let base = eri_docker_proxy::fsx::realpath(&base.to_string_lossy());
        for d in FS_DIRS {
            std::fs::create_dir_all(format!("{base}/{d}")).unwrap();
        }
        for f in FS_FILES {
            std::fs::write(format!("{base}/{f}"), "x").unwrap();
        }
        for (link, target) in FS_LINKS {
            symlink(format!("{base}/{target}"), format!("{base}/{link}")).unwrap();
        }
        let pairs = vec![
            ("{P}", format!("{base}/projects")),
            ("{S}", format!("{base}/state")),
            ("{B}", base.clone()),
        ];
        Places { base, pairs }
    }

    fn sub(&self, s: &str) -> String {
        let mut s = s.to_string();
        for (k, v) in &self.pairs {
            s = s.replace(k, v);
        }
        s
    }

    fn unsub(&self, s: &str) -> String {
        let mut s = s.to_string();
        for (k, v) in &self.pairs {
            s = s.replace(v.as_str(), k);
        }
        s
    }
}

impl Drop for Places {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.base);
    }
}

fn s(v: &str) -> Value {
    Value::Str(v.to_string())
}

fn int(v: i128) -> Value {
    Value::Num(Num::Int(v, v.to_string()))
}

fn obj(items: Vec<(&str, Value)>) -> Value {
    Value::Dict(items.into_iter().map(|(k, v)| (k.to_string(), v)).collect())
}

fn strings(v: &[String]) -> Value {
    Value::List(v.iter().map(|x| s(x)).collect())
}

fn str_list(v: Option<&Value>) -> Vec<String> {
    v.and_then(Value::as_list)
        .map(|l| l.iter().map(|x| x.as_str().unwrap().to_string()).collect())
        .unwrap_or_default()
}

/// Same data, dict order ignored, 10 == 10.0.
fn same(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Dict(x), Value::Dict(y)) => {
            x.len() == y.len()
                && x.iter().all(|(k, v)| {
                    y.iter()
                        .find(|(k2, _)| k2 == k)
                        .is_some_and(|(_, w)| same(v, w))
                })
        }
        (Value::List(x), Value::List(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(v, w)| same(v, w))
        }
        (Value::Num(x), Value::Num(y)) => {
            let f = |n: &Num| match n {
                Num::Int(i, _) => *i as f64,
                Num::Float(f) => *f,
            };
            f(x) == f(y)
        }
        _ => a == b,
    }
}

fn build_cfg(d: &Value, places: &Places, platform_name: &str) -> Config {
    let mut c = Config::default();
    let paths = |k: &str| {
        str_list(d.get(k))
            .iter()
            .map(|x| places.sub(x))
            .collect::<Vec<_>>()
    };
    if d.get("images").is_some() {
        c.images = paths("images");
    }
    if d.get("networks").is_some() {
        c.networks = paths("networks");
    }
    if d.get("bind_roots").is_some() {
        c.bind_roots = paths("bind_roots");
    }
    if d.get("name_prefixes").is_some() {
        c.name_prefixes = paths("name_prefixes");
    }
    if d.get("pinned_argv").is_some() {
        c.pinned_argv = paths("pinned_argv");
    }
    if let Some(v) = d.get("label") {
        c.label = v.as_str().unwrap().into();
    }
    if let Some(Value::Bool(b)) = d.get("isolated") {
        c.isolated = *b;
    }
    for (k, slot) in [
        ("max_memory", &mut c.max_memory),
        ("max_pids", &mut c.max_pids),
        ("max_nano_cpus", &mut c.max_nano_cpus),
        ("max_body", &mut c.max_body),
    ] {
        if let Some(v) = d.get(k) {
            *slot = v.strict_int().unwrap();
        }
    }
    c.forbidden_paths = forbidden_of(platform_name);
    c
}

fn forbidden_of(name: &str) -> Vec<String> {
    let data = platform::load(None).unwrap();
    platform::resolve(Some(name), &data).1
}

fn fail_out(f: Fail, places: &Places) -> Value {
    match f {
        Fail::Denied { status, reason, .. } => obj(vec![(
            "denied",
            Value::List(vec![int(i128::from(status)), s(&places.unsub(&reason))]),
        )]),
        Fail::Crash(what) => obj(vec![("error", s(what))]),
    }
}

fn apply_fs_ops(ops: Option<&Value>, places: &Places) {
    for op in ops.and_then(Value::as_list).unwrap_or(&[]) {
        let args: Vec<String> = op
            .as_list()
            .unwrap()
            .iter()
            .map(|x| places.sub(x.as_str().unwrap()))
            .collect();
        match args[0].as_str() {
            "rename" => std::fs::rename(&args[1], &args[2]).unwrap(),
            "symlink" => symlink(&args[1], &args[2]).unwrap(),
            "rmdir" => std::fs::remove_dir(&args[1]).unwrap(),
            "mkdir" => std::fs::create_dir_all(&args[1]).unwrap(),
            other => panic!("unknown fs op {other}"),
        }
    }
}

fn run(case: &Value, rt: &tokio::runtime::Runtime) -> Value {
    let id = case.get("id").and_then(Value::strict_int).unwrap();
    let places = Places::new(id);
    let platform_name = case
        .get("platform")
        .and_then(Value::as_str)
        .unwrap_or("generic")
        .to_string();
    apply_fs_ops(case.get("fs_ops"), &places);
    let kind = case.get("kind").and_then(Value::as_str).unwrap();
    let text = |k: &str| case.get(k).and_then(Value::as_str).unwrap().to_string();
    match kind {
        "wire" => return rt.block_on(wire(case, &places, &platform_name)),
        "config" => {
            let env: HashMap<String, String> = case
                .get("env")
                .and_then(Value::as_dict)
                .unwrap()
                .iter()
                .map(|(k, v)| (k.clone(), places.sub(v.as_str().unwrap())))
                .collect();
            return match Config::from_env(&env, forbidden_of(&platform_name)) {
                Err(_) => obj(vec![("error", s("ValueError"))]),
                Ok(c) => {
                    let un =
                        |v: &[String]| Value::List(v.iter().map(|x| s(&places.unsub(x))).collect());
                    let parsed = obj(vec![
                        ("listen", s(&c.listen)),
                        ("upstream", s(&c.upstream)),
                        ("socket_mode", int(i128::from(c.socket_mode))),
                        (
                            "socket_gid",
                            c.socket_gid.map_or(Value::Null, |g| int(i128::from(g))),
                        ),
                        ("images", strings(&c.images)),
                        ("networks", strings(&c.networks)),
                        ("bind_roots", un(&c.bind_roots)),
                        ("dns", strings(&c.dns)),
                        ("label", s(&c.label)),
                        ("max_memory", int(c.max_memory)),
                        ("max_pids", int(c.max_pids)),
                        ("max_nano_cpus", int(c.max_nano_cpus)),
                        ("max_body", int(c.max_body)),
                        ("max_connections", int(c.max_connections)),
                        ("log_allowed", Value::Bool(c.log_allowed)),
                        ("name_prefixes", strings(&c.name_prefixes)),
                        ("isolated", Value::Bool(c.isolated)),
                        ("require_digest", Value::Bool(c.require_digest)),
                        ("pinned_argv", strings(&c.pinned_argv)),
                        ("head_timeout", Value::Num(Num::Float(c.head_timeout))),
                        ("body_timeout", Value::Num(Num::Float(c.body_timeout))),
                        ("request_timeout", Value::Num(Num::Float(c.request_timeout))),
                        ("max_headers", int(c.max_headers as i128)),
                        ("max_header_line", int(c.max_header_line as i128)),
                    ]);
                    let problems =
                        Value::List(c.problems().iter().map(|p| s(&places.unsub(p))).collect());
                    obj(vec![("parsed", parsed), ("problems", problems)])
                }
            };
        }
        "size" => {
            return match parse_size(&text("text")) {
                Some(v) => obj(vec![("value", int(v))]),
                None => obj(vec![("error", s("ValueError"))]),
            };
        }
        "forbidden" => {
            let c = Config {
                forbidden_paths: forbidden_of(&platform_name),
                ..Config::default()
            };
            return obj(vec![("value", Value::Bool(c.forbidden(&text("path"))))]);
        }
        "platform" => {
            let data = platform::load(None).unwrap();
            let v = case.get("value").and_then(Value::as_str);
            let (name, paths) = platform::resolve(v, &data);
            return obj(vec![("name", s(&name)), ("paths", strings(&paths))]);
        }
        _ => {}
    }
    let cfg = build_cfg(case.get("cfg").unwrap(), &places, &platform_name);
    let result: Result<Value, Fail> = match kind {
        "route" => rules::route(&text("method"), &places.sub(&text("target")), &cfg).map(|r| {
            obj(vec![
                ("action", s(r.action)),
                ("path", s(&places.unsub(&r.path))),
                ("query", s(&places.unsub(&r.query))),
                ("container", r.container.map_or(Value::Null, |c| s(&c))),
                ("suffix", s(&r.suffix)),
                ("upgrade", Value::Bool(r.upgrade)),
            ])
        }),
        "create" => {
            let raw = places.sub(&text("body"));
            let raw = if raw.is_empty() {
                "null".to_string()
            } else {
                raw
            };
            match pyjson::loads_bytes(raw.as_bytes()) {
                Err(pyjson::Error::Invalid) => Err(Fail::Denied {
                    status: 400,
                    reason: "create body is not JSON".into(),
                    code: "create_not_json",
                }),
                Err(pyjson::Error::TooDeep) => Err(Fail::Crash("RecursionError")),
                Ok(body) => {
                    rules::check_create(&body, &cfg).map(|()| obj(vec![("ok", Value::Bool(true))]))
                }
            }
        }
        "start" => {
            let info = pyjson::loads(&places.sub(&text("inspect"))).unwrap();
            rules::check_start(&info, &cfg).map(|()| obj(vec![("ok", Value::Bool(true))]))
        }
        "labelled" => Ok(obj(vec![(
            "value",
            Value::Bool(rules::labelled(
                &pyjson::loads(&text("inspect")).unwrap(),
                &cfg,
            )),
        )])),
        "image" => Ok(obj(vec![(
            "value",
            Value::Bool(rules::image_allowed(
                &pyjson::loads(&text("image")).unwrap(),
                &cfg,
            )),
        )])),
        other => panic!("unknown kind {other}"),
    };
    result.unwrap_or_else(|f| fail_out(f, &places))
}

// ── wire ─────────────────────────────────────────────────────────────────

fn daemon_reply(status: u16, body: &str) -> Vec<u8> {
    let mut out = format!("HTTP/1.1 {status} X\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n", body.len()).into_bytes();
    out.extend_from_slice(body.as_bytes());
    out
}

fn json_dumps_message(text: &str) -> String {
    let mut out = String::from("{\"message\": ");
    pyjson::dump_str(text, &mut out);
    out.push('}');
    out
}

async fn daemon_conn(
    mut st: UnixStream,
    inspect: Arc<HashMap<String, Option<String>>>,
    log: Arc<Mutex<Vec<Vec<u8>>>>,
) {
    let mut buf = Vec::new();
    let mut chunk = [0u8; 8192];
    let head_end = loop {
        if let Some(i) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break i + 4;
        }
        match st.read(&mut chunk).await {
            Ok(0) | Err(_) => return,
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
        }
    };
    let head = latin1(&buf[..head_end]);
    let mut n = 0usize;
    for line in head.split("\r\n").skip(1) {
        if let Some((k, v)) = line.split_once(':')
            && k.trim().eq_ignore_ascii_case("content-length")
        {
            n = v.trim().parse().unwrap();
        }
    }
    while buf.len() < head_end + n {
        match st.read(&mut chunk).await {
            Ok(0) | Err(_) => return,
            Ok(k) => buf.extend_from_slice(&chunk[..k]),
        }
    }
    let rest = buf.split_off(head_end + n);
    log.lock().unwrap().push(buf);
    let first = head.split("\r\n").next().unwrap();
    let mut words = first.splitn(3, ' ');
    let method = words.next().unwrap().to_string();
    let target = words.next().unwrap().to_string();
    if target.contains("/attach") {
        let _ = st.write_all(b"HTTP/1.1 101 UPGRADED\r\nContent-Type: application/vnd.docker.raw-stream\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n").await;
        let mut data = rest;
        let _ = st.read_to_end(&mut data).await;
        let mut out = b"echo:".to_vec();
        out.extend(data);
        let _ = st.write_all(&out).await;
        return;
    }
    let path = target.split('?').next().unwrap();
    let out = if method == "GET" && path.contains("/containers/") && path.ends_with("/json") {
        let cref = path
            .split("/containers/")
            .nth(1)
            .unwrap()
            .split('/')
            .next()
            .unwrap();
        match inspect.get(cref) {
            Some(None) => daemon_reply(
                404,
                &json_dumps_message(&format!("No such container: {cref}")),
            ),
            Some(Some(body)) => daemon_reply(200, body),
            None => daemon_reply(
                200,
                &format!(
                    "{{\"Id\": \"{FULL_ID}\", \"Config\": {{\"Labels\": {{\"other\": \"x\"}}}}}}"
                ),
            ),
        }
    } else if method == "POST" && path.ends_with("/containers/create") {
        daemon_reply(201, &format!("{{\"Id\": \"{FULL_ID}\", \"Warnings\": []}}"))
    } else if method == "GET" {
        daemon_reply(200, "{}")
    } else {
        daemon_reply(204, "")
    };
    let _ = st.write_all(&out).await;
}

fn normalise(data: &[u8], places: &Places) -> String {
    let text = places.unsub(&latin1(data));
    // `\r\nContent-Length: <digits>` -> `\r\nContent-Length: *`, and the real
    // length checked first: path lengths vary per run.
    let mut out = String::with_capacity(text.len());
    let mut rest = text.as_str();
    while let Some(i) = rest.find("\r\nContent-Length: ") {
        let after = &rest[i + 18..];
        let digits = after.bytes().take_while(u8::is_ascii_digit).count();
        out.push_str(&rest[..i + 18]);
        if digits > 0 {
            out.push('*');
        }
        rest = &after[digits..];
    }
    out.push_str(rest);
    out
}

fn wire_bytes(raw: &str, places: &Places) -> Vec<u8> {
    let data: Vec<u8> = places
        .sub(raw)
        .chars()
        .map(|c| u8::try_from(u32::from(c)).unwrap())
        .collect();
    if let Some(i) = data.windows(4).position(|w| w == b"\r\n\r\n") {
        let (head, rest) = data.split_at(i);
        let rest = &rest[4..];
        let head = latin1(head);
        if head.contains("{LEN}") {
            let mut out = head.replace("{LEN}", &rest.len().to_string()).into_bytes();
            out.extend_from_slice(b"\r\n\r\n");
            out.extend_from_slice(rest);
            return out;
        }
    }
    data
}

async fn wire(case: &Value, places: &Places, platform_name: &str) -> Value {
    let d = case.get("daemon").cloned().unwrap_or(Value::Dict(vec![]));
    let labelled = format!(
        "{{\"Id\": \"{FULL_ID}\", \"Config\": {{\"Labels\": {{\"eri.code.session\": \"s1\"}}}}}}"
    );
    let mut inspect: HashMap<String, Option<String>> = [
        ("abc123".to_string(), Some(labelled.clone())),
        ("eri-code-abc-1".into(), Some(labelled)),
        ("missing".into(), None),
    ]
    .into();
    for (k, v) in d.get("inspect").and_then(Value::as_dict).unwrap_or(&[]) {
        inspect.insert(k.clone(), v.as_str().map(|x| places.sub(x)));
    }
    let up = format!("{}/up.sock", places.base);
    let front = format!("{}/front.sock", places.base);
    let log: Arc<Mutex<Vec<Vec<u8>>>> = Arc::default();
    if d.get("down") != Some(&Value::Bool(true)) {
        let l = UnixListener::bind(&up).unwrap();
        let (inspect, log) = (Arc::new(inspect), log.clone());
        tokio::spawn(async move {
            while let Ok((st, _)) = l.accept().await {
                tokio::spawn(daemon_conn(st, inspect.clone(), log.clone()));
            }
        });
    }
    let mut cfg = build_cfg(case.get("cfg").unwrap(), places, platform_name);
    cfg.upstream = up;
    let proxy = Proxy::new(cfg);
    let l = UnixListener::bind(&front).unwrap();
    let server = tokio::spawn(async move {
        while let Ok((st, _)) = l.accept().await {
            tokio::spawn(proxy.clone().handle(st));
        }
    });
    let mut c = UnixStream::connect(&front).await.unwrap();
    let raw = wire_bytes(case.get("raw").and_then(Value::as_str).unwrap(), places);
    let _ = c.write_all(&raw).await;
    let _ = c.shutdown().await;
    let mut resp = Vec::new();
    let _ = tokio::time::timeout(Duration::from_secs(10), c.read_to_end(&mut resp))
        .await
        .expect("the proxy answered in time");
    server.abort();
    // let a daemon handler that is still writing its log finish
    tokio::time::sleep(Duration::from_millis(5)).await;
    let ups: Vec<Value> = log
        .lock()
        .unwrap()
        .iter()
        .map(|u| s(&normalise(u, places)))
        .collect();
    obj(vec![
        (
            "response",
            if resp.is_empty() {
                Value::Null
            } else {
                s(&normalise(&resp, places))
            },
        ),
        ("upstream", Value::List(ups)),
    ])
}

#[test]
fn golden_cases() {
    let text =
        std::fs::read_to_string(golden_path()).expect("shared/docker-proxy-golden/cases.jsonl");
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let mut failures = Vec::new();
    let mut n = 0;
    for line in text.lines().filter(|l| !l.trim().is_empty()) {
        let case = pyjson::loads(line).unwrap();
        let mut want = case.get("out").unwrap().clone();
        if case
            .get("deviation")
            .is_some_and(|d| d.is_str("lone_surrogate"))
        {
            // DEVIATIONS.md: a lone surrogate is read as U+FFFD
            let text = pyjson::dumps_compact(&want)
                .replace("\\\\ud800", "\\ufffd")
                .replace("%5Cud800", "%5Cufffd");
            want = pyjson::loads(&text).unwrap();
        }
        let got = run(&case, &rt);
        n += 1;
        if !same(&got, &want) {
            failures.push(format!(
                "case {} ({}):\n  want {}\n  got  {}",
                case.get("id").unwrap().py_repr(),
                case.get("kind").unwrap().py_str(),
                py::head(&pyjson::dumps_compact(&want), 600),
                py::head(&pyjson::dumps_compact(&got), 600)
            ));
        }
    }
    assert!(n > 800, "only {n} cases read");
    assert!(
        failures.is_empty(),
        "{} of {n} golden cases differ:\n{}",
        failures.len(),
        failures
            .iter()
            .take(40)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}
