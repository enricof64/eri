// SPDX-License-Identifier: MPL-2.0
//! `eri-actorsig` against `shared/authz-golden/actorsig.jsonl`, written by the Python reference
//! (`brain_core.auth.actorsig`, generator `shared/authz-golden/actorsig_gen.py`, invented data).
//! Every line must give the same bytes, digests, signatures and verdicts.

use std::collections::BTreeSet;
use std::path::PathBuf;

use eri_actorsig::digest::{self, Resolved};
use eri_actorsig::sig::{self, SigError, Verdict};
use eri_actorsig::{actor_bytes, b64, canon};
use eri_authz::actor::Actor;
use eri_authz::spaces::SpaceContext;
use serde_json::Value;

/// A floor: the file may shrink only by a deliberate edit here.
const MIN_CASES: usize = 250;

fn lines() -> Vec<Value> {
    let p = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("../../../shared/authz-golden/actorsig.jsonl");
    std::fs::read_to_string(p)
        .expect("actorsig.jsonl")
        .lines()
        .filter(|l| !l.is_empty())
        .map(|l| serde_json::from_str(l).expect("json"))
        .collect()
}

fn s(v: &Value, k: &str) -> String {
    v[k].as_str()
        .unwrap_or_else(|| panic!("{k} is a string in {v}"))
        .to_string()
}

fn set(v: &Value) -> BTreeSet<String> {
    v.as_array()
        .expect("list")
        .iter()
        .map(|x| x.as_str().expect("str").to_string())
        .collect()
}

fn set_opt(v: &Value) -> Option<BTreeSet<String>> {
    (!v.is_null()).then(|| set(v))
}

fn list(v: &Value) -> Vec<String> {
    v.as_array()
        .expect("list")
        .iter()
        .map(|x| x.as_str().expect("str").to_string())
        .collect()
}

/// The Rust Actor of an input dict (the one the Python generator built its own from).
fn actor_of(d: &Value) -> Actor {
    let space = (!d["space"].is_null()).then(|| {
        let sp = &d["space"];
        SpaceContext {
            id: s(sp, "id"),
            kind: s(sp, "kind"),
            scope_id: s(sp, "scope_id"),
            role: s(sp, "role"),
            bound: sp["bound"].as_bool().unwrap(),
            project_filter: set_opt(&sp["project_filter"]),
            project_slugs: set_opt(&sp["project_slugs"]),
        }
    });
    Actor {
        user_id: s(d, "user_id"),
        is_admin: d["is_admin"].as_bool().unwrap(),
        via: s(d, "via"),
        email: s(d, "email"),
        scopes: list(&d["scopes"]),
        write_scopes: (!d["write_scopes"].is_null()).then(|| list(&d["write_scopes"])),
        space,
        deny: set(&d["deny"]),
        bound_space: s(d, "bound_space"),
        bound_project: s(d, "bound_project"),
        capabilities: set_opt(&d["capabilities"]),
        service: d["service"].as_bool().unwrap(),
        read_only: d["read_only"].as_bool().unwrap(),
        impersonator: s(d, "impersonator"),
        imp_session: s(d, "imp_session"),
    }
}

fn unhex(h: &str) -> Vec<u8> {
    (0..h.len() / 2)
        .map(|i| u8::from_str_radix(&h[2 * i..2 * i + 2], 16).unwrap())
        .collect()
}

fn check(c: &Value) -> Result<(), String> {
    let name = s(c, "name");
    let eq = |what: &str, got: String, want: String| {
        (got == want)
            .then_some(())
            .ok_or_else(|| format!("{what}: want {want:?} got {got:?}"))
    };
    match c["kind"].as_str().unwrap() {
        "canonical" => {
            let raw = actor_bytes(&actor_of(&c["actor"])).map_err(|e| e.to_string())?;
            eq(
                "canonical",
                String::from_utf8(raw.clone()).unwrap(),
                s(c, "canonical"),
            )?;
            eq("b64", b64::encode(&raw), s(c, "b64"))?;
            eq(
                "digest",
                digest::actor(&raw).header().unwrap(),
                s(c, "digest"),
            )
        }
        "refusal" => {
            let code = c["code"].as_str();
            let r = digest::refusal(c["status"].as_u64().unwrap() as u16, code)
                .map_err(|e| e.to_string())?;
            eq("refusal digest", r.header().unwrap(), s(c, "digest"))
        }
        "digest" => {
            let want = &c["parsed"];
            let got = Resolved::parse(&s(c, "value"));
            match (got, want.as_array()) {
                (None, None) => Ok(()),
                (Some(r), Some(w)) => {
                    let h = r.header().unwrap();
                    eq(
                        "digest",
                        h,
                        format!("{}:{}", w[0].as_str().unwrap(), w[1].as_str().unwrap()),
                    )
                }
                (g, w) => Err(format!("parse: want {w:?} got {g:?}")),
            }
        }
        "b64" => {
            let b = unhex(&s(c, "hex"));
            eq("encode", b64::encode(&b), s(c, "text"))?;
            (b64::decode(&s(c, "text")) == Some(b))
                .then_some(())
                .ok_or_else(|| "decode".to_string())
        }
        "b64_bad" => {
            let got = b64::decode(&s(c, "text"))
                .map(|b| b.iter().map(|x| format!("{x:02x}")).collect::<String>());
            (got.as_deref() == c["decoded"].as_str())
                .then_some(())
                .ok_or_else(|| format!("decoded {got:?}"))
        }
        "canon_bad" => {
            let v: Value = serde_json::from_str(&s(c, "json")).map_err(|e| e.to_string())?;
            canon::canonical_bytes(&v)
                .err()
                .map(|_| ())
                .ok_or_else(|| "was accepted".to_string())
        }
        "sign" => {
            let (secret, m, p) = (s(c, "secret"), s(c, "method"), s(c, "raw_path"));
            let (ts, rid, ab) = (
                c["ts"].as_i64().unwrap(),
                s(c, "request_id"),
                s(c, "actor_b64"),
            );
            let got = sig::sign(&secret, &m, &p, ts, &rid, &ab);
            if let Some(f) = c["error"].as_str() {
                return match got {
                    Err(e) if e.field() == f => Ok(()),
                    other => Err(format!("want refusal of {f}, got {other:?}")),
                };
            }
            let input =
                sig::signing_input(&m, &p, ts, &rid, &ab).map_err(|e: SigError| e.to_string())?;
            eq("input", String::from_utf8(input).unwrap(), s(c, "input"))?;
            eq("sig", got.map_err(|e| e.to_string())?, s(c, "sig"))
        }
        "verify" => {
            let v = sig::verify(
                &s(c, "secret"),
                &s(c, "method"),
                &s(c, "raw_path"),
                &s(c, "request_id"),
                &s(c, "actor_b64"),
                &s(c, "ts"),
                &s(c, "sig"),
                c["now"].as_i64().unwrap(),
            );
            eq("code", v.code().to_string(), s(c, "code"))?;
            match (&v, c["actor"].as_str()) {
                (Verdict::Ok(raw), Some(w)) => eq(
                    "actor",
                    String::from_utf8(raw.clone()).unwrap(),
                    w.to_string(),
                ),
                (Verdict::Ok(_), None) => Err("ok without an actor".into()),
                (_, None) => Ok(()),
                (_, Some(_)) => Err("actor on a refusal".into()),
            }
        }
        "strip" => (digest::must_strip(&s(c, "header")) == c["strip"].as_bool().unwrap())
            .then_some(())
            .ok_or_else(|| "strip".to_string()),
        k => Err(format!("unknown kind {k}")),
    }
    .map_err(|e| format!("{name}: {e}"))
}

#[test]
fn every_line_gives_the_python_answer() {
    let all = lines();
    let bad: Vec<String> = all.iter().filter_map(|c| check(c).err()).collect();
    assert!(
        bad.is_empty(),
        "{} of {} differ, first ones:\n{}",
        bad.len(),
        all.len(),
        bad.iter().take(10).cloned().collect::<Vec<_>>().join("\n")
    );
    assert!(all.len() >= MIN_CASES, "{} cases", all.len());
    for k in [
        "canonical",
        "refusal",
        "digest",
        "b64",
        "b64_bad",
        "canon_bad",
        "sign",
        "verify",
        "strip",
    ] {
        assert!(all.iter().any(|c| c["kind"] == k), "no {k} case");
    }
    let codes: BTreeSet<&str> = all
        .iter()
        .filter(|c| c["kind"] == "verify")
        .filter_map(|c| c["code"].as_str())
        .collect();
    for k in [
        "ok",
        "disabled",
        "secret_too_short",
        "malformed",
        "bad_signature",
        "expired",
        "bad_actor",
    ] {
        assert!(codes.contains(k), "no verify case answers {k}");
    }
    println!("actorsig: {} cases, 0 differences", all.len());
}

/// The set-like fields are sorted in the bytes even though the input lists them shuffled, and the
/// two that keep their order (`scopes`, `write_scopes`) do keep it.
#[test]
fn shuffled_sets_give_the_same_bytes_and_scope_order_is_kept() {
    let mut a = Actor {
        user_id: "alice".into(),
        scopes: vec!["z".into(), "a".into()],
        ..Actor::default()
    };
    a.deny = ["q", "p"].map(String::from).into();
    let t = String::from_utf8(actor_bytes(&a).unwrap()).unwrap();
    assert!(
        t.contains(r#""deny":["p","q"]"#) && t.contains(r#""scopes":["z","a"]"#),
        "{t}"
    );
}

#[test]
fn a_signed_actor_travels_and_verifies() {
    let a = Actor {
        user_id: "alice".into(),
        email: "\u{e9}@example.org".into(),
        ..Actor::default()
    };
    let raw = actor_bytes(&a).unwrap();
    let ab = b64::encode(&raw);
    let secret = "example-secret-example-secret-example-secret";
    let sg = sig::sign(secret, "GET", "/v1/search", 1_796_083_200, "req-1", &ab).unwrap();
    assert!(ab.is_ascii());
    assert_eq!(
        sig::verify(
            secret,
            "GET",
            "/v1/search",
            "req-1",
            &ab,
            "1796083200",
            &sg,
            1_796_083_210
        ),
        Verdict::Ok(raw)
    );
}
