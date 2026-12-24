// SPDX-License-Identifier: MPL-2.0
//! The chain over real HTTP with fake providers: order and policy, skips, classified errors, the SearXNG health rule, routing by
//! query type, the key reaching only its provider.

mod common;
use common::*;
use serde_json::Value;

#[tokio::test]
async fn free_first_uses_searxng_and_leaves_the_apis_alone() {
    let r = rig().await;
    let gw = gateway(&r.toml("[routing]\npolicy = \"free_first\"\n"), KEYS).await;
    let (s, v) = gw.get("/search?q=hello&format=json").await;
    assert_eq!(s, 200);
    assert_eq!(v["results"][0]["engine"], "bing");
    assert_eq!(
        (
            r.searx.count(),
            r.brave.count(),
            r.tavily.count(),
            r.exa.count()
        ),
        (1, 0, 0, 0)
    );
}

#[tokio::test]
async fn api_first_is_the_default_and_free_first_flips_it() {
    let r = rig().await;
    let gw = gateway(&r.toml(""), KEYS).await;
    let (s, v) = gw.post("/v1/search", r#"{"query":"hello"}"#).await;
    assert_eq!(s, 200);
    assert_eq!(v["provider"], "brave");
    assert_eq!(r.searx.count(), 0);
    let gw = gateway(&r.toml("[routing]\npolicy = \"free_first\"\n"), KEYS).await;
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello two"}"#).await;
    assert_eq!(v["provider"], "searxng");
}

#[tokio::test]
async fn a_missing_key_is_skipped_and_the_next_provider_answers() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[routing]\npolicy = \"api_first\"\n"),
        &[("TAVILY_API_KEY", "t")],
    )
    .await;
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello"}"#).await;
    assert_eq!(v["provider"], "tavily");
    assert_eq!(r.brave.count(), 0);
}

#[tokio::test]
async fn errors_are_classified_and_named_when_everything_fails() {
    let r = rig().await;
    r.searx.set(500, "oops");
    r.brave.set(429, "{}");
    r.tavily.set(402, "{}");
    r.exa.set(401, "{}");
    let gw = gateway(&r.toml(""), KEYS).await;
    let (s, v) = gw.get("/search?q=hello&format=json").await;
    assert_eq!(s, 503);
    assert_eq!(v["error"], "no_provider_available");
    let rows = v["providers"].as_array().unwrap();
    let why = |n: &str| {
        rows.iter().find(|x| x["provider"] == n).unwrap()["reason"]
            .as_str()
            .unwrap()
            .to_string()
    };
    assert_eq!(why("searxng"), "unavailable");
    assert_eq!(why("brave"), "rate_limited");
    assert_eq!(why("tavily"), "quota");
    assert_eq!(why("exa"), "auth");
    let msg = v["message"].as_str().unwrap();
    assert!(
        msg.contains("brave (rate_limited)") && msg.contains("exa (auth)"),
        "{msg}"
    );
}

#[tokio::test]
async fn all_skipped_for_no_key_says_so() {
    let r = rig().await;
    let toml = format!(
        "[providers.brave]\nbase_url = \"{}\"\n[providers.tavily]\nbase_url = \"{}\"\n",
        r.brave.url(),
        r.tavily.url()
    );
    let gw = gateway(&toml, &[]).await;
    let (s, v) = gw.get("/search?q=x").await;
    assert_eq!(s, 503);
    assert!(
        v["message"]
            .as_str()
            .unwrap()
            .contains("brave (no_key), tavily (no_key)")
    );
}

#[tokio::test]
async fn a_thin_searxng_pool_jumps_to_the_apis_and_comes_back_as_last_resort() {
    let r = rig().await;
    r.searx.set(
        200,
        &searxng_body(
            &["bing"],
            &[
                ("duckduckgo", "CAPTCHA"),
                ("brave", "Suspended: too many requests"),
            ],
        ),
    );
    let gw = gateway(&r.toml(""), KEYS).await;
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello"}"#).await;
    assert_eq!(
        v["provider"], "brave",
        "fewer than 2 engines answered: the API is asked"
    );
    // the APIs are down too: the thin SearXNG answer is better than nothing
    r.brave.set(500, "");
    r.tavily.set(500, "");
    r.exa.set(500, "");
    let (s, v) = gw.post("/v1/search", r#"{"query":"hello again"}"#).await;
    assert_eq!(s, 200);
    assert_eq!(v["provider"], "searxng");
    assert_eq!(v["degraded"], true);
    // the threshold is configurable
    let gw = gateway(
        &r.toml("[routing]\npolicy = \"free_first\"\nmin_engines = 1\n"),
        KEYS,
    )
    .await;
    r.brave.set(200, &brave_body());
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello"}"#).await;
    assert_eq!(v["provider"], "searxng");
}

#[tokio::test]
async fn routing_by_query_type() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[routing.types.news]\norder = [\"tavily\", \"searxng\"]\n"),
        KEYS,
    )
    .await;
    let (_, v) = gw
        .post("/v1/search", r#"{"query":"ultime notizie sul clima"}"#)
        .await;
    assert_eq!(v["provider"], "tavily");
    let (_, v) = gw
        .post(
            "/v1/search",
            r#"{"query":"migliori itinerari per un viaggio lungo in Sicilia in primavera"}"#,
        )
        .await;
    assert_eq!(v["provider"], "brave", "api first by default");
    // the categories parameter of the SearXNG API counts as a news query too
    let (_, v) = gw
        .get("/search?q=venezia&categories=news&format=json")
        .await;
    assert_eq!(v["results"][0]["engine"], "tavily");
}

#[tokio::test]
async fn pages_beyond_a_provider_skip_it() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[routing]\npolicy = \"api_first\"\norder = [\"tavily\", \"brave\"]\n"),
        KEYS,
    )
    .await;
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello","page":2}"#).await;
    assert_eq!(v["provider"], "brave");
    assert_eq!(r.tavily.count(), 0);
    assert!(r.brave.last().1.contains("offset=1"));
}

#[tokio::test]
async fn each_key_goes_to_its_provider_only_and_never_comes_back() {
    let r = rig().await;
    let gw = gateway(&r.toml("[routing]\npolicy = \"api_first\"\n"), KEYS).await;
    let (_, v) = gw.post("/v1/search", r#"{"query":"hello"}"#).await;
    assert!(
        r.brave
            .last()
            .2
            .contains("x-subscription-token: brave-secret-xyz")
    );
    assert!(!r.brave.last().2.contains("tavily-secret"));
    assert!(!v.to_string().contains("secret"));
    r.brave.set(500, "");
    let (_, v) = gw.post("/v1/search", r#"{"query":"other"}"#).await;
    assert_eq!(v["provider"], "tavily");
    assert!(
        r.tavily
            .last()
            .2
            .contains("authorization: Bearer tavily-secret-xyz")
    );
    assert!(!r.tavily.last().2.contains("brave-secret"));
    r.tavily.set(500, "");
    let (_, v) = gw.post("/v1/search", r#"{"query":"third"}"#).await;
    assert_eq!(v["provider"], "exa");
    assert!(r.exa.last().2.contains("x-api-key: exa-secret-xyz"));
    assert!(r.exa.last().3.contains("highlights"));
}

#[tokio::test]
async fn searxng_compat_shape_matches_the_golden_file() {
    let r = rig().await;
    let gw = gateway(&r.toml("[routing]\npolicy = \"free_first\"\n"), KEYS).await;
    let (s, v) = gw
        .get("/search?q=ERI%20test&format=json&language=it-IT&pageno=1")
        .await;
    assert_eq!(s, 200);
    let want: Value = serde_json::from_str(include_str!("golden/searxng_compat.json")).unwrap();
    assert_eq!(v, want);
    assert!(r.searx.last().1.contains("language=it"));
}

#[tokio::test]
async fn request_validation() {
    let r = rig().await;
    let gw = gateway(&r.toml(""), KEYS).await;
    assert_eq!(gw.get("/search?format=json").await.0, 400);
    assert_eq!(gw.get("/search?q=x&format=html").await.0, 400);
    assert_eq!(gw.post("/v1/search", "not json").await.0, 400);
    assert_eq!(
        gw.post("/v1/search", r#"{"query":"x","freshness":"decade"}"#)
            .await
            .0,
        400
    );
    assert_eq!(
        gw.post("/v1/search", r#"{"query":"x","url":"http://evil"}"#)
            .await
            .0,
        400,
        "unknown fields are refused"
    );
    assert_eq!(gw.get("/nope").await.0, 404);
    // a query is clipped to max_query_chars before it leaves
    let long = "a".repeat(5000);
    let (s, v) = gw
        .post("/v1/search", &format!(r#"{{"query":"{long}"}}"#))
        .await;
    assert_eq!(s, 200);
    assert_eq!(v["query"].as_str().unwrap().len(), 400);
}

#[tokio::test]
async fn kill_switch_file_stops_and_resumes() {
    let r = rig().await;
    let f = std::env::temp_dir().join(format!("erisearch-kill-{}", std::process::id()));
    let gw = gateway(
        &r.toml(&format!(
            "[server]\nkill_switch_file = \"{}\"\n",
            f.display()
        )),
        KEYS,
    )
    .await;
    assert_eq!(gw.get("/search?q=x").await.0, 200);
    std::fs::write(&f, "").unwrap();
    let (s, v) = gw.get("/search?q=x").await;
    assert_eq!((s, v["error"].as_str().unwrap()), (503, "disabled"));
    assert_eq!(gw.get("/health").await.1["kill_switch"], true);
    std::fs::remove_file(&f).unwrap();
    assert_eq!(gw.get("/search?q=x").await.0, 200);
}

#[tokio::test]
async fn config_rejects_unsafe_or_unknown_settings() {
    let e =
        |t: &str, env: &[(&str, &str)]| eri_search::config::Config::from_toml(t, env).unwrap_err();
    assert!(e("[providers.nope]\n", &[]).contains("unknown provider"));
    assert!(
        e(
            "[providers.brave]\nbase_url = \"http://api.example.org\"\n",
            &[]
        )
        .contains("must use https")
    );
    assert!(e("[providers.searxng]\n", &[]).contains("base_url"));
    assert!(e("[routing]\npolicy = \"x\"\n", &[]).contains("policy"));
    assert!(e("[server]\nlisten = \"nope\"\n", &[]).contains("listen"));
    assert!(e("[bogus]\n", &[]).starts_with("config:"));
    let c = eri_search::config::Config::from_toml("", &[]).unwrap();
    assert_eq!(c.listen, "127.0.0.1:8811", "loopback by default");
    assert_eq!(c.policy, eri_search::config::Policy::ApiFirst);
    // the key never shows in a debug print
    let c = eri_search::config::Config::from_toml("", &[("BRAVE_API_KEY", "hush-hush")]).unwrap();
    assert!(!format!("{c:?}").contains("hush-hush"));
}
