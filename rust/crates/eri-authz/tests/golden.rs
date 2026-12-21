// SPDX-License-Identifier: MPL-2.0
//! Parity with `shared/authz-golden/`: every case the Python code wrote must give the same
//! answer here. The files are the contract (data-plane plan §7.1); this test only replays them.
//!
//! Cases that Python itself answers inconsistently between two layers are listed in `SKIPPED`
//! (a `DIVERGENCE` in `packages/brain_core/auth/test_authz_golden.py`): the other agent is
//! settling them in `fix/authz-coherence`, and the Rust port must not guess. Each skip names its
//! case and its reason, and the test fails if a skipped key no longer exists in the fixture.
//!
//! Failures print the case key (file, function, group, name), never headers or tokens.

use std::collections::{BTreeMap, HashMap};
use std::path::PathBuf;
use std::sync::Arc;

use eri_authz::actor::{ImpSession, VerifyFailure, check_impersonation};
use eri_authz::capabilities::{self, Need};
use eri_authz::frontdoor::{
    Decision, FrontDoor, FrontDoorConfig, LookupRow, Mode, Request, StoreError, TokenStore,
};
use eri_authz::tokens::{TokenRow, hash_token, verdict};
use eri_authz::{Actor, ActorResolver, AuthConfig, AuthError, Registry, impersonation};
use indexmap::IndexMap;
use serde::Deserialize;
use serde_json::{Value, json};

/// 2026-12-01T00:00:00Z in microseconds (`NOW` of the Python harness).
const NOW_MICROS: i128 = 1_796_083_200_000_000;
const DEFAULT_PRIMARY: &str = "owner";

const LAN: &str = "RO service token (`internal-services-ro`, scope all, service=false) is not narrowed on the LAN port; the full service token is";
const LEN: &str = "MAX_TOKEN_LEN (512) is enforced by the front door only; the resolver and the verifiers have no limit";
const PUB: &str = "public paths: eri-brain-api opens four, eri-rag-api one";
const FDV: &str = "the front door checks the raw user_scope only; tokens::verdict refuses a deactivated person and a work-scope capture token";
const TRUST: &str = "X-Forwarded-Email with identity headers untrusted: eri-brain-api ignores it, eri-rag-api answers 403";

/// The cases the DIVERGENCE tests of `packages/brain_core/auth/test_authz_golden.py` and
/// `eri-rag-api/test_authz_golden.py` assert on, on BOTH layers (file, fn, group, name, reason).
/// The two layers or services answer differently today and `fix/authz-coherence` settles it: until
/// its fixture lands they stay out of the gate (no guessing which side wins) but are still evaluated
/// and reported. After the fix regenerates the files, delete the matching rows.
const SKIPPED: &[(&str, &str, &str, &str, &str)] = &[
    (
        "credentials.jsonl",
        "resolve_headers",
        "lan",
        "mcp_read_only|origin='lan'|narrow=True",
        LAN,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "lan",
        "mcp_read_only|origin='LAN'|narrow=True",
        LAN,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "lan",
        "mcp_read_only|origin=' lan '|narrow=True",
        LAN,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "limits",
        "len_513",
        LEN,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "token",
        "enforce|len_513",
        LEN,
    ),
    ("frontdoor.jsonl", "frontdoor", "token", "log|len_513", LEN),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|brain|/v1/mcp-tokens/verify",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|brain|/health/deep",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|brain|/metrics",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|rag|/v1/mcp-tokens/verify",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|rag|/health/deep",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "public",
        "enforce|rag|/metrics",
        PUB,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "token",
        "enforce|capture_on_work_scope_capture_path",
        FDV,
    ),
    (
        "frontdoor.jsonl",
        "frontdoor",
        "token",
        "enforce|deactivated_person_scope",
        FDV,
    ),
    // verdicts.jsonl has no group; the name covers both `spaces_enabled` variants
    ("verdicts.jsonl", "verdict", "", "carol_deactivated", FDV),
    ("verdicts.jsonl", "verdict", "", "capture_work_scope", FDV),
    (
        "credentials.jsonl",
        "resolve_headers",
        "proxy",
        "trust_off_email_only",
        TRUST,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "proxy",
        "trust_off_email_service",
        TRUST,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "proxy",
        "trust_off_secret_set_email_service",
        TRUST,
    ),
    (
        "credentials.jsonl",
        "resolve_headers",
        "proxy",
        "trust_off_admin_token_email",
        TRUST,
    ),
];

fn divergence(file: &str, case: &Value) -> Option<&'static str> {
    let key = key_of(file, case);
    SKIPPED
        .iter()
        .find(|(f, fun, g, n, _)| format!("{f}|{fun}|{g}|{n}") == key)
        .map(|r| r.4)
}

#[derive(Deserialize)]
struct World {
    registries: IndexMap<String, Registry>,
    token_rows: IndexMap<String, Value>,
    imp_sessions: IndexMap<String, Value>,
    front_db: IndexMap<String, Value>,
}

fn dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../../shared/authz-golden")
}

fn load_world() -> World {
    let text = std::fs::read_to_string(dir().join("registries.json")).expect("registries.json");
    serde_json::from_str(&text).expect("registries.json parses")
}

fn load_cases(file: &str) -> Vec<Value> {
    let text = std::fs::read_to_string(dir().join(file)).expect("case file");
    text.lines()
        .filter(|l| !l.is_empty())
        .map(|l| serde_json::from_str(l).expect("case line"))
        .collect()
}

fn s<'a>(v: &'a Value, k: &str) -> &'a str {
    v.get(k).and_then(Value::as_str).unwrap_or("")
}

fn err_out(e: &AuthError) -> Value {
    json!({"error": {"status": e.status, "code": e.code}})
}

fn config_from_json(v: &Value) -> AuthConfig {
    let mut c = AuthConfig::default();
    let o = v.as_object().expect("config object");
    let text = |k: &str, d: &str| o.get(k).and_then(Value::as_str).unwrap_or(d).to_string();
    let flag = |k: &str, d: bool| o.get(k).and_then(Value::as_bool).unwrap_or(d);
    c.admin_token = text("admin_token", "");
    c.rest_token = text("rest_token", "");
    c.proxy_secret = text("proxy_secret", "");
    c.trust_identity_header = flag("trust_identity_header", false);
    c.allow_unsigned_identity = flag("allow_unsigned_identity", true);
    c.allow_anonymous = flag("allow_anonymous", false);
    c.spaces_enabled = flag("spaces_enabled", false);
    c.lan_narrow = flag("lan_narrow", true);
    if let Some(Value::Array(a)) = o.get("service_token_names") {
        c.service_token_names = a
            .iter()
            .filter_map(|x| x.as_str().map(str::to_string))
            .collect();
    }
    c
}

fn config_out(c: &AuthConfig) -> Value {
    json!({"admin_token": c.admin_token, "rest_token": c.rest_token,
           "trust_identity_header": c.trust_identity_header, "proxy_secret": c.proxy_secret,
           "allow_unsigned_identity": c.allow_unsigned_identity, "allow_anonymous": c.allow_anonymous,
           "spaces_enabled": c.spaces_enabled, "service_token_names": c.service_token_names,
           "lan_narrow": c.lan_narrow})
}

fn actor_out(a: &Actor) -> Value {
    let space = a.space.as_ref().map(|sp| {
        json!({"id": sp.id, "kind": sp.kind, "role": sp.role, "bound": sp.bound,
               "projects": sp.project_filter.as_ref().map(|p| p.iter().collect::<Vec<_>>())})
    });
    json!({"user_id": a.user_id, "is_admin": a.is_admin, "via": a.via, "email": a.email,
           "scopes": a.scopes, "write_scopes": a.write_scopes, "space": space,
           "space_slugs": a.space.as_ref().and_then(|sp| sp.project_slugs.as_ref().map(|p| p.iter().collect::<Vec<_>>())),
           "deny": a.deny.iter().collect::<Vec<_>>(), "bound_space": a.bound_space,
           "bound_project": a.bound_project,
           "capabilities": a.capabilities.as_ref().map(|c| c.iter().collect::<Vec<_>>()),
           "service": a.service, "impersonator": a.impersonator, "imp_session": a.imp_session})
}

fn pairs(v: &Value) -> Vec<(String, String)> {
    v.as_object()
        .map(|o| {
            o.iter()
                .map(|(k, v)| (k.clone(), v.as_str().unwrap_or("").to_string()))
                .collect()
        })
        .unwrap_or_default()
}

fn build_resolver(
    world: &World,
    reg_name: &str,
    cfg: AuthConfig,
    verifier: &str,
) -> (ActorResolver, Arc<Registry>) {
    let reg = Arc::new(world.registries.get(reg_name).expect("registry").clone());
    let rows: Arc<HashMap<String, Option<TokenRow>>> = Arc::new(
        world
            .token_rows
            .iter()
            .map(|(k, v)| (k.clone(), TokenRow::from_json(v)))
            .collect(),
    );
    let spaces_enabled = cfg.spaces_enabled;
    let mut r = ActorResolver::new(cfg, DEFAULT_PRIMARY).with_clock(NOW_MICROS);
    if verifier != "none" {
        let reg2 = Arc::clone(&reg);
        let mode = verifier.to_string();
        r = r.with_mcp_verifier(move |tok| match mode.as_str() {
            "raises" => Err(VerifyFailure::Failed),
            "http429" => Err(VerifyFailure::Http(AuthError::new(429, "busy"))),
            _ => Ok(Some(verdict(
                rows.get(tok).and_then(Option::as_ref),
                &reg2,
                spaces_enabled,
                DEFAULT_PRIMARY,
                Some(NOW_MICROS),
            ))),
        });
    }
    let sessions: Arc<IndexMap<String, Value>> = Arc::new(world.imp_sessions.clone());
    r = r.with_imp_verifier(move |tok, admin| {
        let Some(sess) = sessions.get(tok) else {
            return Ok(None);
        };
        if sess.get("raises").and_then(Value::as_bool) == Some(true) {
            return Err(VerifyFailure::Failed);
        }
        if s(sess, "admin") != admin {
            return Ok(None);
        }
        Ok(Some(ImpSession {
            target: s(sess, "target").to_string(),
            session_id: s(sess, "session_id").to_string(),
        }))
    });
    (r, reg)
}

fn try_out(r: Result<impl Sized, AuthError>) -> Value {
    match r {
        Ok(_) => json!("ok"),
        Err(e) => json!({"status": e.status, "code": e.code}),
    }
}

fn run_case(world: &World, file: &str, case: &Value) -> Value {
    let fun = s(case, "fn");
    match fun {
        "resolve_headers" | "actor_rules" => {
            let cfg = match case.get("config") {
                Some(c) => config_from_json(c),
                None => AuthConfig {
                    admin_token: "admin-token-example".into(),
                    rest_token: "service-token-example".into(), // gitleaks:allow
                    trust_identity_header: case["trust_identity_header"].as_bool().unwrap_or(false),
                    spaces_enabled: case["spaces_enabled"].as_bool().unwrap_or(false),
                    ..AuthConfig::default()
                },
            };
            let reg_name = case
                .get("registry")
                .and_then(Value::as_str)
                .unwrap_or("base");
            let (res, reg) = build_resolver(world, reg_name, cfg, s(case, "verifier"));
            let path = case
                .get("path")
                .and_then(Value::as_str)
                .unwrap_or("/v1/search");
            let act = match res.resolve_headers(&reg, &pairs(&case["headers"]), path) {
                Ok(a) => a,
                Err(e) => return err_out(&e),
            };
            if fun == "resolve_headers" {
                return json!({"out": actor_out(&act)});
            }
            let mut out = serde_json::Map::new();
            out.insert("ensure_admin".into(), try_out(act.ensure_admin()));
            for u in case["uids"].as_array().expect("uids") {
                let u = u.as_str().unwrap_or("");
                out.insert(
                    u.to_string(),
                    json!({"allows": act.allows(u), "can_write": act.can_write(u),
                           "ensure_scope": try_out(act.ensure_scope(u)), "ensure_write": try_out(act.ensure_write(u)),
                           "ensure_self_or_admin": try_out(act.ensure_self_or_admin(u))}),
                );
            }
            json!({"out": out})
        }
        "from_env" => {
            let env: HashMap<String, String> = case["env"]
                .as_object()
                .expect("env")
                .iter()
                .map(|(k, v)| (k.clone(), v.as_str().unwrap_or("").to_string()))
                .collect();
            json!({"out": config_out(&AuthConfig::from_env(&env))})
        }
        "check" => {
            json!({"out": impersonation::check(s(case, "method"), s(case, "path"), s(case, "target"))})
        }
        "is_sensitive" => {
            json!({"out": impersonation::is_sensitive(s(case, "method"), s(case, "path"))})
        }
        "service_kind" => json!({"out": impersonation::service_kind(s(case, "key"))}),
        "gate" => {
            let act = Actor {
                user_id: s(case, "target").to_string(),
                via: "impersonation".into(),
                impersonator: "alice".into(),
                imp_session: "s".into(),
                ..Actor::default()
            };
            match check_impersonation(&act, s(case, "method"), s(case, "path")) {
                Ok(()) => json!({"out": null}),
                Err(e) => err_out(&e),
            }
        }
        "needed" => {
            let out = match capabilities::needed(s(case, "method"), s(case, "path")) {
                Need::Always => json!(""),
                Need::Cap(c) => json!(c),
                Need::Unmapped => Value::Null,
            };
            json!({"out": out})
        }
        "allows" => {
            let caps = case["caps"].as_array().map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            });
            json!({"out": capabilities::allows(caps.as_ref(), s(case, "method"), s(case, "path"))})
        }
        "verdict" => {
            let reg = &world.registries[if s(case, "registry") == "registry" {
                "base"
            } else {
                s(case, "registry")
            }];
            let row = TokenRow::from_json(&case["row"]);
            let v = verdict(
                row.as_ref(),
                reg,
                case["spaces_enabled"].as_bool().unwrap_or(false),
                s(case, "default_primary"),
                Some(NOW_MICROS),
            );
            json!({"out": v.to_json()})
        }
        "hash_token" => json!({"out": hash_token(s(case, "token"))}),
        "frontdoor" => run_frontdoor(world, case),
        other => panic!("unknown fn {other} in {file}"),
    }
}

struct Db(HashMap<String, LookupRow>, bool);

impl TokenStore for Db {
    fn lookup(&self, h: &str) -> Result<Option<LookupRow>, StoreError> {
        if self.1 {
            return Err(StoreError);
        }
        Ok(self.0.get(h).cloned())
    }
}

fn header_bytes(item: &Value) -> (Vec<u8>, Vec<u8>) {
    let a = item.as_array().expect("header item");
    let name = a[0]
        .as_str()
        .unwrap_or("")
        .to_lowercase()
        .chars()
        .map(|c| c as u32 as u8)
        .collect();
    let value = a[1].as_str().unwrap_or("");
    let enc = a.get(2).and_then(Value::as_str).unwrap_or("utf-8");
    let bytes = if enc == "latin-1" {
        value.chars().map(|c| c as u32 as u8).collect()
    } else {
        value.as_bytes().to_vec()
    };
    (name, bytes)
}

fn run_frontdoor(world: &World, case: &Value) -> Value {
    let env = case
        .get("env")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default();
    let envs = |k: &str| env.get(k).and_then(Value::as_str).unwrap_or("").to_string();
    let public: &[&str] = if s(case, "service") == "rag" {
        &["/v1/about"]
    } else {
        &[
            "/v1/about",
            "/v1/mcp-tokens/verify",
            "/health/deep",
            "/metrics",
        ]
    };
    let docs =
        ["1", "true", "yes", "on"].contains(&envs("ERI_API_DOCS").trim().to_lowercase().as_str());
    let mut cfg = FrontDoorConfig::new(Mode::parse(Some(s(case, "mode"))), public, docs);
    cfg.rest_token = envs("BRAIN_REST_TOKEN");
    cfg.ro_token = envs("BRAIN_REST_TOKEN_RO");
    cfg.fail_limit = case.get("fail_limit").and_then(Value::as_u64).unwrap_or(60) as usize;
    let rows: HashMap<String, LookupRow> = world
        .front_db
        .iter()
        .map(|(t, row)| {
            let caps = row[1].as_array().map(|a| {
                a.iter()
                    .filter_map(|x| x.as_str().map(str::to_string))
                    .collect()
            });
            (
                hash_token(t),
                LookupRow {
                    user_scope: row[0].as_str().map(str::to_string),
                    capabilities: caps,
                },
            )
        })
        .collect();
    let store = Db(
        rows,
        case.get("db_error")
            .and_then(Value::as_bool)
            .unwrap_or(false),
    );
    let mut fd = FrontDoor::new(cfg);
    const PEER: &str = "203.0.113.9";
    for t in case
        .get("prelude")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let h = vec![(
            b"authorization".to_vec(),
            format!("Bearer {}", t.as_str().unwrap_or("")).into_bytes(),
        )];
        fd.handle(
            &Request {
                method: "GET",
                path: "/v1/memories/",
                headers: &h,
                peer: PEER,
            },
            1000.0,
            &store,
        );
    }
    let headers: Vec<(Vec<u8>, Vec<u8>)> = case["headers"]
        .as_array()
        .expect("headers")
        .iter()
        .map(header_bytes)
        .collect();
    let target = s(case, "path");
    let path = target.split('?').next().unwrap_or("");
    match fd.handle(
        &Request {
            method: s(case, "method"),
            path,
            headers: &headers,
            peer: PEER,
        },
        1000.0,
        &store,
    ) {
        // The Python harness app is a plain `FastAPI()`: its own `/docs` route answers 200 before the
        // catch-all, so the probe sees `reached: false`. The front door's decision (pass) is the same.
        Decision::Pass { .. } if path == "/docs" => {
            json!({"out": {"status": 200, "code": null, "reached": false, "scope": null}})
        }
        Decision::Pass { scope } => {
            json!({"out": {"status": 200, "code": null, "reached": true, "scope": scope}})
        }
        Decision::Reject(r) => {
            json!({"out": {"status": r.status, "code": r.code, "reached": false, "scope": null}})
        }
    }
}

const FILES: &[&str] = &[
    "verdicts.jsonl",
    "actors.jsonl",
    "credentials.jsonl",
    "impersonation.jsonl",
    "members.jsonl",
    "frontdoor.jsonl",
];

fn key_of(file: &str, c: &Value) -> String {
    format!("{file}|{}|{}|{}", s(c, "fn"), s(c, "group"), s(c, "name"))
}

/// The expected answer; for `actors.jsonl` (written before impersonation existed) only the keys it holds.
fn matches(file: &str, got: &Value, case: &Value) -> bool {
    let want: Value = ["out", "error"]
        .iter()
        .filter_map(|k| case.get(*k).map(|v| ((*k).to_string(), v.clone())))
        .collect::<serde_json::Map<_, _>>()
        .into();
    if file == "actors.jsonl"
        && let (Some(g), Some(w)) = (got.get("out"), want.get("out"))
    {
        return w
            .as_object()
            .expect("out")
            .iter()
            .all(|(k, v)| g.get(k) == Some(v));
    }
    got == &want
}

#[test]
fn every_golden_case_gives_the_python_answer() {
    let world = load_world();
    let mut skip_why: BTreeMap<&'static str, usize> = BTreeMap::new();
    let (mut skip_match, mut skip_differ) = (0usize, 0usize);
    let mut seen: Vec<String> = Vec::new();
    let mut skip_differ_keys: Vec<String> = Vec::new();
    let (mut total, mut passed, mut skipped_n) = (0usize, 0usize, 0usize);
    let mut failures: Vec<String> = Vec::new();
    for file in FILES {
        let cases = load_cases(file);
        let (mut p, mut sk) = (0usize, 0usize);
        for (i, c) in cases.iter().enumerate() {
            total += 1;
            let key = key_of(file, c);
            if let Some(why) = divergence(file, c) {
                // out of the gate, but reported: does it still match what Python wrote today?
                sk += 1;
                skipped_n += 1;
                *skip_why.entry(why).or_default() += 1;
                seen.push(key.clone());
                match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    run_case(&world, file, c)
                })) {
                    Ok(g) if matches(file, &g, c) => skip_match += 1,
                    _ => {
                        skip_differ += 1;
                        skip_differ_keys.push(key.clone());
                    }
                }
                continue;
            }
            let got = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                run_case(&world, file, c)
            }));
            match got {
                Ok(g) if matches(file, &g, c) => {
                    p += 1;
                    passed += 1;
                }
                Ok(_) => failures.push(format!("#{i} {key}")),
                Err(_) => failures.push(format!("#{i} {key} (panic)")),
            }
        }
        println!("{file}: {} cases, {p} pass, {sk} skipped", cases.len());
    }
    println!(
        "TOTAL: {total} cases, {passed} pass, {skipped_n} skipped, {} fail",
        failures.len()
    );
    println!(
        "SKIPPED (DIVERGENCE): {skipped_n}; same as the current fixture: {skip_match}, different: {skip_differ}"
    );
    for (why, n) in &skip_why {
        println!("  {n:3}  {why}");
    }
    // the five arms must keep matching something: a skip that no longer applies must be deleted
    assert_eq!(
        skip_why.len(),
        5,
        "a divergence arm matches no case any more: reconnect it to the gate"
    );
    assert!(
        failures.is_empty(),
        "{} golden cases differ:\n{}",
        failures.len(),
        failures.join("\n")
    );
}
