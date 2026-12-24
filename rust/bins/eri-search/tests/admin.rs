// SPDX-License-Identifier: MPL-2.0
//! The admin API: authentication, validated and versioned configuration with rollback, the live effect of a change, tokens, usage,
//! and what it never returns.

mod common;
use common::*;
use serde_json::json;

async fn adm() -> (Adm, Rig) {
    let r = rig().await;
    let a = gateway_admin(&r.toml(""), KEYS).await;
    (a, r)
}

#[tokio::test]
async fn it_needs_the_admin_token_and_slows_down_guessing() {
    let (a, _) = adm().await;
    assert_eq!(a.call("GET", "/admin/v1/state", None, None).await.0, 401);
    assert_eq!(
        a.call("GET", "/admin/v1/state", None, Some("wrong"))
            .await
            .0,
        401
    );
    // a client token is not an admin token
    assert_eq!(
        a.call("GET", "/admin/v1/state", None, Some("ers_00"))
            .await
            .0,
        401
    );
    assert_eq!(a.get("/admin/v1/state").await.0, 200);
    // the same admin routes do not exist on the public listener
    assert_eq!(a.gw.get("/admin/v1/state").await.0, 404);
    // many failures in a row are slowed down, and a valid token still works
    let mut limited = false;
    for _ in 0..30 {
        limited |= a.call("GET", "/admin/v1/state", None, Some("nope")).await.0 == 429;
    }
    assert!(limited);
    assert_eq!(a.get("/admin/v1/state").await.0, 200);
}

#[tokio::test]
async fn the_state_never_carries_a_key_a_url_or_a_hash() {
    let (a, r) = adm().await;
    let (_, v) = a.get("/admin/v1/state").await;
    let text = v.to_string();
    for secret in [
        "brave-secret-xyz",
        "tavily-secret-xyz",
        "exa-secret-xyz",
        "127.0.0.1",
        &r.brave.url(),
    ] {
        assert!(!text.contains(secret), "{secret} must not appear");
    }
    let brave = v["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["name"] == "brave")
        .unwrap();
    assert_eq!(
        brave["key"],
        json!({"env": "BRAVE_API_KEY", "configured": true})
    );
    assert!(
        v["allowed_keys"]
            .as_array()
            .unwrap()
            .iter()
            .any(|k| k == "providers.*.monthly_cap")
    );
    assert!(!v["allowed_keys"].to_string().contains("base_url"));
    // a missing key says "not configured", not an error
    let r2 = rig().await;
    let a2 = gateway_admin(&r2.toml(""), &[]).await;
    let (_, v) = a2.get("/admin/v1/state").await;
    let brave = v["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["name"] == "brave")
        .unwrap();
    assert_eq!(brave["key"]["configured"], false);
}

#[tokio::test]
async fn a_change_is_validated_stored_versioned_and_live_at_once() {
    let (a, r) = adm().await;
    let ask = || async {
        let body = json!({"query": format!("question {}", rand_id())}).to_string();
        a.gw.post("/v1/search", &body).await
    };
    assert_eq!(ask().await.1["provider"], "brave");
    // policy, a cap and a profile TTL, from the page
    let (s, v) = a
        .put(
            "/admin/v1/config",
            &json!({"overlay": {"routing": {"policy": "free_first"}, "providers": {"brave": {"monthly_cap": 1}},
                "profiles": {"general": {"ttl_secs": 60}}}, "note": "free first"})
            .to_string(),
        )
        .await;
    assert_eq!((s, v["version"].as_i64()), (200, Some(1)), "{v}");
    assert_eq!(
        ask().await.1["provider"],
        "searxng",
        "the policy changed without a restart"
    );
    let (_, st) = a.get("/admin/v1/state").await;
    assert_eq!(
        (
            st["config_version"].as_i64(),
            st["routing"]["policy"].as_str()
        ),
        (Some(1), Some("free_first"))
    );
    assert_eq!(st["profiles"]["general"]["ttl_secs"], 60);
    // a second change; then rollback to the first
    a.put(
        "/admin/v1/config",
        &json!({"overlay": {"routing": {"policy": "api_first"}}, "note": "back"}).to_string(),
    )
    .await;
    assert_eq!(ask().await.1["provider"], "brave");
    let (s, v) = a.post("/admin/v1/config/rollback", r#"{"id":1}"#).await;
    assert_eq!(
        (s, v["version"].as_i64()),
        (200, Some(3)),
        "a rollback is a new version"
    );
    assert_eq!(ask().await.1["provider"], "searxng");
    let (_, vs) = a.get("/admin/v1/config/versions").await;
    assert_eq!(vs["active"], 3);
    let notes: Vec<&str> = vs["versions"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["note"].as_str().unwrap())
        .collect();
    assert_eq!(notes, vec!["rollback to version 1", "back", "free first"]);
    assert_eq!(
        a.post("/admin/v1/config/rollback", r#"{"id":99}"#).await.0,
        404
    );
    assert_eq!(r.brave.count(), 2);
}

fn rand_id() -> u64 {
    use std::sync::atomic::{AtomicU64, Ordering};
    static N: AtomicU64 = AtomicU64::new(0);
    N.fetch_add(1, Ordering::SeqCst)
}

#[tokio::test]
async fn an_invalid_or_forbidden_change_is_refused_and_changes_nothing() {
    let (a, _) = adm().await;
    for bad in [
        json!({"routing": {"policy": "sideways"}}),
        json!({"providers": {"brave": {"base_url": "http://127.0.0.1:1/"}}}),
        json!({"server": {"listen": "0.0.0.0:1"}}),
        json!({"clients": {"allow_cidrs": ["0.0.0.0/0"]}}),
        json!({"fetch": {"enabled": true}}),
        json!({"providers": {"brave": {"key_env": "/etc/passwd"}}}),
        json!({"routing": {"order": ["nobody"]}}),
        json!({"providers": {"nobody": {"enabled": true}}}),
    ] {
        let (s, v) = a
            .put("/admin/v1/config", &json!({"overlay": bad}).to_string())
            .await;
        assert_eq!(s, 422, "{bad}: {v}");
        assert_eq!(v["error"], "invalid_config");
    }
    assert_eq!(a.put("/admin/v1/config", "garbage").await.0, 400);
    let (_, vs) = a.get("/admin/v1/config/versions").await;
    assert_eq!(
        vs["versions"].as_array().unwrap().len(),
        0,
        "nothing was stored"
    );
}

#[tokio::test]
async fn a_provider_can_be_disabled_and_its_key_name_picked() {
    let (a, r) = adm().await;
    a.put(
        "/admin/v1/config",
        &json!({"overlay": {"providers": {"brave": {"enabled": false}}}}).to_string(),
    )
    .await;
    assert_eq!(
        a.gw.post("/v1/search", r#"{"query":"hello there"}"#)
            .await
            .1["provider"],
        "tavily"
    );
    assert_eq!(r.brave.count(), 0);
    a.put("/admin/v1/config", &json!({"overlay": {"providers": {"brave": {"enabled": true, "key_env": "BRAVE_API_KEY_2"}}}}).to_string()).await;
    let (_, st) = a.get("/admin/v1/state").await;
    let brave = st["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["name"] == "brave")
        .unwrap();
    assert_eq!(
        brave["key"],
        json!({"env": "BRAVE_API_KEY_2", "configured": false}),
        "that secret is not in the environment"
    );
    assert_eq!(
        a.gw.post("/v1/search", r#"{"query":"another thing"}"#)
            .await
            .1["provider"],
        "tavily",
        "no key: skipped"
    );
}

#[tokio::test]
async fn tokens_are_managed_from_the_api_and_shown_once() {
    let (a, _) = adm().await;
    let (s, v) = a
        .post(
            "/admin/v1/tokens",
            r#"{"name":"partner-chat","rate_per_min":30,"monthly_budget":50}"#,
        )
        .await;
    assert_eq!(s, 201);
    let tok = v["token"].as_str().unwrap().to_string();
    assert!(tok.starts_with("ers_"));
    assert_eq!(
        a.post("/admin/v1/tokens", r#"{"name":"partner-chat"}"#)
            .await
            .0,
        409
    );
    assert_eq!(
        a.post("/admin/v1/tokens", r#"{"name":"Bad Name"}"#).await.0,
        400
    );
    let (_, l) = a.get("/admin/v1/tokens").await;
    assert!(
        !l.to_string().contains(&tok) && !l.to_string().contains(&eri_search::clients::hash(&tok)),
        "neither the token nor its hash is listed"
    );
    assert_eq!(l["tokens"][0]["monthly_budget"], 50);
    assert_eq!(
        a.put(
            "/admin/v1/tokens/partner-chat",
            r#"{"rate_per_min":5,"monthly_budget":9}"#
        )
        .await
        .0,
        200
    );
    assert_eq!(
        a.get("/admin/v1/tokens").await.1["tokens"][0]["rate_per_min"],
        5
    );
    let (_, u) = a.get("/admin/v1/usage").await;
    assert_eq!(u["clients"][0]["name"], "partner-chat");
    assert_eq!(
        a.call("DELETE", "/admin/v1/tokens/partner-chat", None, Some(ADMIN))
            .await
            .0,
        200
    );
    assert_eq!(
        a.call("DELETE", "/admin/v1/tokens/partner-chat", None, Some(ADMIN))
            .await
            .0,
        404
    );
    assert_eq!(
        a.get("/admin/v1/tokens").await.1["tokens"][0]["revoked"],
        true
    );
}

#[tokio::test]
async fn purge_and_reload_work() {
    let (a, r) = adm().await;
    let q = r#"{"query":"cached question about things"}"#;
    a.gw.post("/v1/search", q).await;
    assert_eq!(a.gw.post("/v1/search", q).await.1["cached"], true);
    assert_eq!(a.post("/admin/v1/cache/purge", "{}").await.0, 200);
    assert_eq!(a.gw.post("/v1/search", q).await.1["cached"], false);
    assert_eq!(r.brave.count(), 2);
    assert_eq!(a.post("/admin/v1/reload", "{}").await.1["version"], 0);
}

#[tokio::test]
async fn stored_overrides_are_applied_at_boot() {
    use eri_search::engine::Engine;
    use eri_search::liveconfig::Base;
    use eri_search::time::Clock;
    let r = rig().await;
    let dir = std::env::temp_dir().join(format!("erisearch-boot-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let toml = r.toml(&format!("[server]\ndata_dir = \"{}\"\n", dir.display()));
    let env: std::collections::BTreeMap<String, String> = KEYS
        .iter()
        .map(|(k, v)| (k.to_string(), v.to_string()))
        .collect();
    let boot = || {
        Engine::boot(
            Base::new(toml.clone(), std::sync::Arc::new(env.clone())),
            Clock::fixed(T0).0,
        )
        .unwrap()
    };
    let e1 = boot();
    let o = json!({"routing": {"policy": "free_first"}});
    e1.store.config_put(T0, "x", &o.to_string()).unwrap();
    drop(e1);
    let e2 = boot();
    assert_eq!(e2.cfg().policy, eri_search::config::Policy::FreeFirst);
    // overrides that no longer validate: the file alone is used, and the error is shown
    e2.store
        .config_put(
            T0,
            "bad",
            &json!({"routing": {"policy": "sideways"}}).to_string(),
        )
        .unwrap();
    drop(e2);
    let e3 = boot();
    assert_eq!(e3.cfg().policy, eri_search::config::Policy::ApiFirst);
    assert!(e3.config_error().unwrap().contains("policy"));
    let _ = std::fs::remove_dir_all(&dir);
}
