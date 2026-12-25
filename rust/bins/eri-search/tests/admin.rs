// SPDX-License-Identifier: MPL-2.0
//! The admin API: who may use it, what it can change, what it refuses, and that no key value ever shows.

mod common;
use common::*;
use eri_search::admin::{self, Admin};
use eri_search::app::App;
use eri_search::config::Config;
use eri_search::engine::Engine;
use eri_search::time::Clock;
use std::sync::Arc;
use std::time::Duration;

const ADMIN: &str = "adm-invented-token-0001";

fn bearer(t: &str) -> Vec<(&'static str, String)> {
    vec![("Authorization", format!("Bearer {t}"))]
}

fn put(body: &str) -> HttpReq {
    HttpReq {
        method: "PUT",
        path: "/v1/admin/settings".into(),
        headers: vec![
            ("Authorization", format!("Bearer {ADMIN}")),
            ("Content-Type", "application/json".into()),
        ],
        body: Some(body.as_bytes().to_vec()),
    }
}

use eri_search::providers::HttpReq;

struct Rigged {
    gw: Gw,
    base: String,
    dir: std::path::PathBuf,
}

/// A gateway with a real data directory (so settings can be saved) and an admin token (or none).
async fn admin_gw(name: &str, token: Option<&str>) -> (Rigged, Rig) {
    let r = rig().await;
    let dir = std::path::PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(format!("admin-{name}"));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let base = format!(
        "[server]\ndata_dir = \"{}\"\n[clients]\nallow_cidrs = [\"127.0.0.0/8\"]\n{}",
        dir.display(),
        r.toml("")
    );
    let cfg = Config::from_toml(&base, KEYS).expect("config");
    let (clock, now) = Clock::fixed(T0);
    let adm = Admin::new(token, base.clone(), &cfg.data_dir);
    let app: Arc<App> = App::with_admin(Engine::new(cfg, clock).expect("engine"), adm);
    let l = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = l.local_addr().unwrap();
    let a2 = app.clone();
    tokio::spawn(async move {
        let _ =
            eri_search::server::serve(l, a2, std::future::pending(), Duration::from_secs(1)).await;
    });
    (
        Rigged {
            gw: Gw::new(addr, app, now),
            base,
            dir,
        },
        r,
    )
}

#[tokio::test]
async fn without_an_admin_token_there_is_no_admin_api() {
    let (g, _r) = admin_gw("none", None).await;
    for p in ["/v1/admin/settings", "/v1/admin/tokens", "/v1/admin/usage"] {
        assert_eq!(g.gw.get_with(p, bearer(ADMIN)).await.0, 404, "{p}");
    }
}

#[tokio::test]
async fn only_the_admin_token_opens_it_not_a_client_token_or_the_allow_list() {
    let (g, _r) = admin_gw("auth", Some(ADMIN)).await;
    // loopback is in the allow-list for searches, and still is no admin
    assert_eq!(g.gw.get("/v1/admin/settings").await.0, 401);
    assert_eq!(
        g.gw.get_with("/v1/admin/settings", bearer("wrong")).await.0,
        401
    );
    let (s, v) =
        g.gw.post_with("/v1/admin/tokens", r#"{"name":"ext-chat"}"#, bearer(ADMIN))
            .await;
    assert_eq!(s, 201);
    let client = v["token"].as_str().unwrap().to_string();
    assert_eq!(
        g.gw.get_with("/v1/admin/settings", bearer(&client)).await.0,
        401,
        "a client token is not an admin"
    );
    assert_eq!(
        g.gw.get_with("/v1/admin/settings", bearer(ADMIN)).await.0,
        200
    );
}

#[tokio::test]
async fn the_settings_view_names_the_secret_and_never_shows_it() {
    let (g, _r) = admin_gw("view", Some(ADMIN)).await;
    let text =
        g.gw.get_text_with("/v1/admin/settings", bearer(ADMIN))
            .await;
    for secret in [
        "brave-secret-xyz",
        "tavily-secret-xyz",
        "exa-secret-xyz",
        ADMIN,
    ] {
        assert!(!text.contains(secret), "{secret} leaked");
    }
    let v: serde_json::Value = serde_json::from_str(&text).unwrap();
    let brave = v["effective"]["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["name"] == "brave")
        .unwrap();
    assert_eq!(brave["key_env"], "BRAVE_API_KEY");
    assert_eq!(brave["key_present"], true);
    assert_eq!(v["effective"]["policy"], "api_first");
    assert_eq!(v["restart_required"], false);
}

#[tokio::test]
async fn a_valid_change_is_saved_and_applies_at_the_next_start() {
    let (g, _r) = admin_gw("save", Some(ADMIN)).await;
    let (s, v) =
        g.gw.raw(put(
            r#"{"routing":{"policy":"free_first","types":{"news":{"order":["tavily","brave"]}}},
                "providers":{"brave":{"daily_cap":7,"monthly_cap":70,"cost_per_call":0.01}},
                "cache":{"max_entries":50},"profiles":{"news":{"ttl_secs":600}}}"#,
        ))
        .await;
    assert_eq!(
        (s, v["saved"].as_bool(), v["restart_required"].as_bool()),
        (200, Some(true), Some(true))
    );
    // the running config did not change; the view says a restart is due
    let (_, view) = g.gw.get_with("/v1/admin/settings", bearer(ADMIN)).await;
    assert_eq!(view["effective"]["policy"], "api_first");
    assert_eq!(view["restart_required"], true);
    assert_eq!(view["saved"]["routing"]["policy"], "free_first");
    // the next start reads the operator's file with the saved settings over it
    let saved = std::fs::read_to_string(g.dir.join("settings.json")).unwrap();
    let t = admin::effective_table(&g.base, &saved).unwrap();
    let cfg = Config::from_table(t, KEYS).unwrap();
    assert_eq!(cfg.provider("brave").unwrap().daily_cap, 7);
    assert_eq!(cfg.provider("brave").unwrap().monthly_cap, 70);
    assert_eq!(cfg.cache.max_entries, 50);
    assert_eq!(cfg.profiles["news"].ttl_secs, 600);
    assert_eq!(
        cfg.chain_for(eri_search::routing::QType::News),
        vec!["tavily", "brave"]
    );
    // the base_url of the operator's file is untouched
    assert_eq!(
        cfg.provider("brave").unwrap().public_url,
        g.gw.app.engine.cfg.provider("brave").unwrap().public_url
    );
    // and a reset removes it
    let (s, _) =
        g.gw.raw(HttpReq {
            method: "DELETE",
            path: "/v1/admin/settings".into(),
            headers: bearer(ADMIN),
            body: None,
        })
        .await;
    assert_eq!(s, 200);
    assert!(!g.dir.join("settings.json").exists());
}

#[tokio::test]
async fn what_is_not_settable_or_not_valid_is_refused_and_nothing_is_written() {
    let (g, _r) = admin_gw("refuse", Some(ADMIN)).await;
    let cases = [
        // a URL is the operator's, never the API's
        (
            r#"{"providers":{"brave":{"base_url":"https://evil.example"}}}"#,
            400,
        ),
        // a value instead of a name, or a name that is not a key name
        (r#"{"providers":{"brave":{"key_env":"sk-live-123"}}}"#, 400),
        (
            r#"{"providers":{"brave":{"key_env":"DATABASE_PASSWORD"}}}"#,
            400,
        ),
        (
            r#"{"providers":{"brave":{"key_env":"ERI_SEARCH_ADMIN_TOKEN"}}}"#,
            400,
        ),
        (r#"{"server":{"listen":"0.0.0.0:80"}}"#, 400),
        (r#"{"providers":{"nope":{"daily_cap":1}}}"#, 400),
        (r#"{"routing":{"policy":"sideways"}}"#, 400),
        (r#"{"routing":{"order":["brave","nope"]}}"#, 400),
        (r#"{"budget":{"monthly_ceiling":-3.0}}"#, 200), // clamped to 0 by the config, as at start
    ];
    for (body, want) in cases {
        let (s, _) = g.gw.raw(put(body)).await;
        assert_eq!(s, want, "{body}");
        if want == 400 {
            assert!(!g.dir.join("settings.json").exists(), "written for {body}");
        }
    }
}

#[tokio::test]
async fn a_key_may_be_referenced_by_a_valid_secret_name() {
    let (g, _r) = admin_gw("keyname", Some(ADMIN)).await;
    let (s, _) =
        g.gw.raw(put(
            r#"{"providers":{"brave":{"key_env":"BRAVE_API_KEY_SECOND_KEY"}}}"#,
        ))
        .await;
    assert_eq!(s, 200);
    let saved = std::fs::read_to_string(g.dir.join("settings.json")).unwrap();
    assert!(saved.contains("BRAVE_API_KEY_SECOND_KEY"));
}

#[tokio::test]
async fn tokens_are_created_listed_and_revoked_from_the_api() {
    let (g, r) = admin_gw("tokens", Some(ADMIN)).await;
    let (s, v) =
        g.gw.post_with(
            "/v1/admin/tokens",
            r#"{"name":"ext-chat","rate_per_min":5}"#,
            bearer(ADMIN),
        )
        .await;
    assert_eq!(s, 201);
    let tok = v["token"].as_str().unwrap().to_string();
    assert!(tok.starts_with("ers_"));
    assert_eq!(
        g.gw.post_with("/v1/admin/tokens", r#"{"name":"ext-chat"}"#, bearer(ADMIN))
            .await
            .0,
        409
    );
    assert_eq!(
        g.gw.post_with("/v1/admin/tokens", r#"{"name":"Bad Name"}"#, bearer(ADMIN))
            .await
            .0,
        400
    );
    let listed = g.gw.get_text_with("/v1/admin/tokens", bearer(ADMIN)).await;
    assert!(
        listed.contains("ext-chat") && !listed.contains(&tok),
        "the value is shown once only"
    );
    let (s, v) =
        g.gw.get_with("/search?q=hello&format=json", bearer(&tok))
            .await;
    assert_eq!(
        (s, v["results"][0]["engine"].as_str()),
        (200, Some("brave"))
    );
    assert_eq!(r.brave.count(), 1);
    let del = |n: &str| HttpReq {
        method: "DELETE",
        path: format!("/v1/admin/tokens/{n}"),
        headers: bearer(ADMIN),
        body: None,
    };
    assert_eq!(g.gw.raw(del("ext-chat")).await.0, 200);
    assert_eq!(g.gw.raw(del("ext-chat")).await.0, 404);
}

#[tokio::test]
async fn the_cache_can_be_cleared_and_the_service_can_be_asked_to_restart() {
    let (g, r) = admin_gw("ops", Some(ADMIN)).await;
    for _ in 0..2 {
        g.gw.get("/search?q=ocean%20depth%20facts").await;
    }
    assert_eq!(r.brave.count(), 1, "the second was a cache hit");
    assert_eq!(
        g.gw.post_with("/v1/admin/cache/clear", "{}", bearer(ADMIN))
            .await
            .0,
        200
    );
    g.gw.get("/search?q=ocean%20depth%20facts").await;
    assert_eq!(r.brave.count(), 2);
    let waiter = {
        let app = g.gw.app.clone();
        tokio::spawn(async move { app.restart.notified().await })
    };
    tokio::task::yield_now().await;
    assert_eq!(
        g.gw.post_with("/v1/admin/restart", "{}", bearer(ADMIN))
            .await
            .0,
        202
    );
    tokio::time::timeout(Duration::from_secs(2), waiter)
        .await
        .expect("restart signalled")
        .unwrap();
}
