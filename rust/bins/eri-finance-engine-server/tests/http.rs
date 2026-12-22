// SPDX-License-Identifier: MPL-2.0
//! The wrapper end to end: the stdio mode of the real binary and the loopback
//! HTTP listener on an ephemeral port.
use std::io::{Read, Write};
use std::net::TcpStream;
use std::process::{Command, Stdio};
use std::time::Duration;

use eri_finance_engine_server::{Settings, parse_listen, router};
use serde_json::{Value, json};

fn req() -> String {
    json!({"schema":"eri.finance.engine/1","op":"fire","params":{"portfolio":50000,"annual_savings":12000,"annual_spend":30000,"real_return":0.04}}).to_string()
}

#[test]
fn stdio_mode_answers_and_sets_the_exit_code() {
    let bin = env!("CARGO_BIN_EXE_eri-finance-engine");
    let run = |input: &str| {
        let mut c = Command::new(bin)
            .arg("run")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        c.stdin.take().unwrap().write_all(input.as_bytes()).unwrap();
        let o = c.wait_with_output().unwrap();
        (
            o.status.code().unwrap(),
            serde_json::from_slice::<Value>(&o.stdout).unwrap(),
        )
    };
    let (code, v) = run(&req());
    assert_eq!(code, 0);
    assert_eq!(v["ok"], true);
    assert!(v["result"]["deterministic"]["years"].is_number());
    let (code, v) = run("not json");
    assert_eq!(code, 1);
    assert_eq!(v["error"]["code"], "bad_request");
}

#[test]
fn only_loopback_may_be_bound() {
    assert!(parse_listen("127.0.0.1:8799").is_ok());
    assert!(parse_listen("[::1]:8799").is_ok());
    assert!(parse_listen("0.0.0.0:8799").is_err());
    assert!(parse_listen("192.0.2.10:8799").is_err());
    assert!(parse_listen("localhost:8799").is_err());
}

fn http(addr: std::net::SocketAddr, method: &str, path: &str, body: &str) -> (u16, String) {
    let mut s = TcpStream::connect(addr).unwrap();
    s.set_read_timeout(Some(Duration::from_secs(20))).unwrap();
    // the server may answer 413 and close before reading the whole body: ignore a broken pipe
    let _ = write!(
        s,
        "{method} {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    );
    let mut out = String::new();
    let _ = s.read_to_string(&mut out);
    let status = out.get(9..12).and_then(|c| c.parse().ok()).unwrap_or(0);
    (
        status,
        out.split("\r\n\r\n").nth(1).unwrap_or("").to_string(),
    )
}

#[test]
fn http_listener_statuses() {
    let rt = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .unwrap();
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    listener.set_nonblocking(true).unwrap();
    let addr = listener.local_addr().unwrap();
    let app = router(Settings {
        timeout: Duration::from_secs(20),
        concurrency: 2,
    });
    std::thread::spawn(move || {
        rt.block_on(async move {
            axum::serve(tokio::net::TcpListener::from_std(listener).unwrap(), app)
                .await
                .unwrap();
        });
    });
    assert_eq!(http(addr, "GET", "/health", "").0, 200);
    let (st, body) = http(addr, "POST", "/v1/run", &req());
    assert_eq!(st, 200);
    assert_eq!(serde_json::from_str::<Value>(&body).unwrap()["ok"], true);
    assert_eq!(http(addr, "POST", "/v1/run", "{").0, 400);
    let invalid = json!({"schema":"eri.finance.engine/1","op":"forecast","params":{"paths":200,"horizon_months":0,"assets":[]}}).to_string();
    assert_eq!(http(addr, "POST", "/v1/run", &invalid).0, 422);
    let big = json!({"schema":"eri.finance.engine/1","op":"forecast","params":{"paths":100000000,"horizon_months":12,"assets":[]}}).to_string();
    assert_eq!(http(addr, "POST", "/v1/run", &big).0, 413);
    assert_eq!(http(addr, "GET", "/v1/run", "").0, 405);
    assert_eq!(http(addr, "GET", "/elsewhere", "").0, 404);
    // a body over the limit is refused by the transport
    let huge = " ".repeat(9 * 1024 * 1024);
    let st = http(addr, "POST", "/v1/run", &huge).0;
    assert!(st == 413 || st == 0, "refused or reset, got {st}");
}
