// SPDX-License-Identifier: MPL-2.0
//! The shared golden cases: shared/netguard-golden/cases.jsonl.
//!
//! Generated from the Python copies (gen.py) and read by every one of them; this test makes the
//! Rust profiles `outbound`, `browser` and `mail` give the same verdicts. The `eripi` and
//! `download` columns belong to other implementations and are not read here.

use std::collections::HashMap;
use std::io;
use std::path::PathBuf;

use eri_netguard::{
    Blocked, Config, Profile, check_ip, pin_mail, resolve_browser, same_origin, vet_url,
};
use serde_json::Value;

fn cases() -> Vec<Value> {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/netguard-golden/cases.jsonl");
    let text = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{}: {e}", p.display()));
    text.lines()
        .map(|l| serde_json::from_str(l).expect("a JSON line"))
        .collect()
}

fn strings(v: &Value, key: &str) -> Vec<String> {
    v.get(key)
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .map(|x| x.as_str().map_or_else(|| x.to_string(), str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

fn refs(v: &[String]) -> Vec<&str> {
    v.iter().map(String::as_str).collect()
}

fn config(case: &Value) -> Config {
    let Some(env) = case.get("env") else {
        return Config::default();
    };
    let l = |k: &str| strings(env, k);
    let (n, h, p, pp) = (l("networks"), l("hosts"), l("ports"), l("private_ports"));
    Config::from_lists(&refs(&n), &refs(&h), &refs(&p), &refs(&pp))
}

fn dns(case: &Value) -> HashMap<String, Vec<String>> {
    case.get("dns")
        .and_then(Value::as_object)
        .map(|m| {
            m.iter()
                .map(|(k, v)| {
                    (
                        k.clone(),
                        v.as_array()
                            .unwrap()
                            .iter()
                            .map(|x| x.as_str().unwrap().to_string())
                            .collect(),
                    )
                })
                .collect()
        })
        .unwrap_or_default()
}

/// The fake resolver: the map, an IP literal as itself (like getaddrinfo), anything else fails.
fn resolver(map: HashMap<String, Vec<String>>) -> impl Fn(&str, u16) -> io::Result<Vec<String>> {
    move |h, _| {
        if let Some(v) = map.get(h) {
            return Ok(v.clone());
        }
        if eri_netguard::Ip::parse_literal(h).is_some() {
            return Ok(vec![h.to_string()]);
        }
        Err(io::Error::other("no such host"))
    }
}

fn verdict<T>(r: Result<T, Blocked>) -> &'static str {
    if r.is_ok() { "allow" } else { "block" }
}

fn host_url(host: &str, port: u64) -> String {
    let h = if host.starts_with('[') || !host.contains(':') {
        host.to_string()
    } else {
        format!("[{host}]")
    };
    format!("https://{h}:{port}/")
}

fn run(profile: &str, case: &Value) -> &'static str {
    let cfg = config(case);
    let kind = case["kind"].as_str().unwrap();
    let host = case
        .get("host")
        .and_then(Value::as_str)
        .unwrap_or("h.example.com");
    let port = case.get("port").and_then(Value::as_u64).unwrap_or(443);
    let res = resolver(dns(case));
    match (profile, kind) {
        ("outbound", "ip") => verdict(check_ip(
            Profile::Outbound,
            case["input"].as_str().unwrap(),
            host,
            443,
            &cfg,
            case.get("allowlist")
                .is_none_or(|a| a.as_bool() != Some(false)),
        )),
        ("browser", "ip") => verdict(check_ip(
            Profile::Browser,
            case["input"].as_str().unwrap(),
            host,
            port as u16,
            &cfg,
            true,
        )),
        ("mail", "ip") => {
            let ip = case["input"].as_str().unwrap().to_string();
            verdict(pin_mail(host, port as u16, &cfg, &move |_, _| {
                Ok(vec![ip.clone()])
            }))
        }
        ("outbound", "resolve") => verdict(vet_url(
            &host_url(
                case["host"].as_str().unwrap(),
                case["port"].as_u64().unwrap(),
            ),
            &cfg,
            true,
            &res,
        )),
        ("browser", "resolve") => verdict(resolve_browser(
            case["host"].as_str().unwrap(),
            case["port"].as_u64().unwrap() as u16,
            &cfg,
            &res,
        )),
        ("mail", "resolve") => verdict(pin_mail(
            case["host"].as_str().unwrap(),
            case["port"].as_u64().unwrap() as u16,
            &cfg,
            &res,
        )),
        ("outbound", "url") => verdict(vet_url(case["input"].as_str().unwrap(), &cfg, true, &res)),
        ("outbound", "redirect") => match vet_url(case["base"].as_str().unwrap(), &cfg, true, &res)
        {
            Ok(base) if same_origin(&base, case["location"].as_str().unwrap()) => "allow",
            _ => "block",
        },
        _ => panic!("profile {profile} has no case kind {kind}"),
    }
}

#[test]
fn every_profile_gives_the_recorded_verdict() {
    let all = cases();
    assert!(all.len() > 300, "the shared file is missing cases");
    let mut checked = 0;
    let mut wrong = Vec::new();
    for case in &all {
        for profile in ["outbound", "browser", "mail"] {
            let want = case["expect"][profile].as_str().unwrap();
            if want == "n/a" {
                continue;
            }
            checked += 1;
            let got = run(profile, case);
            if got != want {
                wrong.push(format!(
                    "case {} [{}] {profile}: want {want}, got {got}: {}",
                    case["id"],
                    case["group"].as_str().unwrap(),
                    case
                ));
            }
        }
    }
    assert!(
        wrong.is_empty(),
        "{} of {checked} verdicts differ:\n{}",
        wrong.len(),
        wrong.join("\n")
    );
    assert!(checked > 600, "only {checked} verdicts were checked");
}
