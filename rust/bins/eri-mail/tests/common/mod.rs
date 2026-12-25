// SPDX-License-Identifier: MPL-2.0
//! Shared by the integration tests: a signed request over a loopback socket. Invented data only.
#![allow(dead_code)]

use eri_actorsig::{H_ACTOR, H_REQUEST_ID, H_SIG, H_TS, b64, sig};
use serde_json::{Value, json};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};

pub const SECRET: &str = "an-invented-secret-of-at-least-32-bytes!";
pub const NOW: i64 = 1_796_169_600;

pub fn actor(person: &str, via: &str) -> Value {
    json!({"user_id": person, "service": false, "space": null, "is_admin": false, "via": via, "impersonator": ""})
}

pub fn signed(
    secret: &str,
    method: &str,
    path: &str,
    ts: i64,
    rid: &str,
    a: &Value,
) -> Vec<(String, String)> {
    let enc = b64::encode(serde_json::to_string(a).unwrap().as_bytes());
    let sg = sig::sign(secret, method, path, ts, rid, &enc).unwrap();
    vec![
        (H_ACTOR.into(), enc),
        (H_TS.into(), ts.to_string()),
        (H_SIG.into(), sg),
        (H_REQUEST_ID.into(), rid.into()),
    ]
}

pub fn request(
    addr: SocketAddr,
    method: &str,
    target: &str,
    headers: &[(String, String)],
    body: &str,
) -> (u16, Value) {
    let mut s = TcpStream::connect(addr).unwrap();
    let mut req = format!(
        "{method} {target} HTTP/1.1\r\nHost: x\r\nConnection: close\r\nContent-Type: application/json\r\nContent-Length: {}\r\n",
        body.len()
    );
    for (k, v) in headers {
        req.push_str(&format!("{k}: {v}\r\n"));
    }
    req.push_str("\r\n");
    req.push_str(body);
    s.write_all(req.as_bytes()).unwrap();
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).unwrap();
    let text = String::from_utf8_lossy(&raw).into_owned();
    let (head, body) = text.split_once("\r\n\r\n").unwrap();
    let status = head.split_whitespace().nth(1).unwrap().parse().unwrap();
    let j = body
        .find('{')
        .and_then(|i| body.rfind('}').map(|e| &body[i..=e]))
        .unwrap_or("null");
    (status, serde_json::from_str(j).unwrap_or(Value::Null))
}
