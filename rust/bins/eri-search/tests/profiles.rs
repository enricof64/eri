// SPDX-License-Identifier: MPL-2.0
//! Caller profiles, query normalisation, escalation and the loop guard.

mod common;
use common::*;
use std::sync::atomic::Ordering;

async fn ask(gw: &Gw, body: &str) -> (u16, serde_json::Value) {
    gw.post("/v1/search", body).await
}

#[tokio::test]
async fn a_profile_picks_the_order_and_the_result_count() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[profiles.academic]\norder = [\"exa\", \"tavily\"]\n"),
        KEYS,
    )
    .await;
    let (_, v) = ask(
        &gw,
        r#"{"query":"transformers attention survey","profile":"academic"}"#,
    )
    .await;
    assert_eq!(v["provider"], "exa");
    let (_, v) = ask(
        &gw,
        r#"{"query":"a long open ended question about things","profile":"deep"}"#,
    )
    .await;
    assert_eq!(v["provider"], "brave");
    assert!(
        r.brave.last().1.contains("count=20"),
        "deep asks for more results: {}",
        r.brave.last().1
    );
    // the SearXNG-compatible route takes the same parameter
    let (s, _) = gw
        .get("/search?q=anything%20long%20here&profile=news")
        .await;
    assert_eq!(s, 200);
    assert_eq!(ask(&gw, r#"{"query":"x","profile":"nope"}"#).await.0, 400);
}

#[tokio::test]
async fn the_ttl_follows_the_profile() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[profiles.news]\nttl_secs = 1200\n[profiles.reference]\nttl_secs = 172800\n"),
        KEYS,
    )
    .await;
    ask(
        &gw,
        r#"{"query":"a news topic of the day","profile":"news"}"#,
    )
    .await;
    ask(
        &gw,
        r#"{"query":"a stable fact about things","profile":"reference"}"#,
    )
    .await;
    gw.now.store(T0 + 1300, Ordering::SeqCst);
    assert_eq!(
        ask(
            &gw,
            r#"{"query":"a news topic of the day","profile":"news"}"#
        )
        .await
        .1["cached"],
        false
    );
    assert_eq!(
        ask(
            &gw,
            r#"{"query":"a stable fact about things","profile":"reference"}"#
        )
        .await
        .1["cached"],
        true
    );
    gw.now.store(T0 + 172_900, Ordering::SeqCst);
    assert_eq!(
        ask(
            &gw,
            r#"{"query":"a stable fact about things","profile":"reference"}"#
        )
        .await
        .1["cached"],
        false
    );
}

#[tokio::test]
async fn near_identical_variants_fired_seconds_apart_hit_the_cache() {
    let r = rig().await;
    let gw = gateway(&r.toml("[loop_guard]\nmax_repeats = 0\n"), KEYS).await;
    ask(&gw, r#"{"query":"Best laptops for programming 2026?"}"#).await;
    let (_, v) = ask(&gw, r#"{"query":"  best  laptops for programming 2026 "}"#).await;
    assert_eq!(v["cached"], true);
    assert_eq!(r.brave.count(), 1);
}

#[tokio::test]
async fn zero_useful_results_escalate_to_the_next_provider() {
    let r = rig().await;
    r.brave.set(200, r#"{"web":{"results":[]}}"#);
    let gw = gateway(&r.toml(""), KEYS).await;
    let (_, v) = ask(&gw, r#"{"query":"an obscure long question about things"}"#).await;
    assert_eq!(v["provider"], "tavily");
}

#[tokio::test]
async fn the_loop_guard_flags_then_refuses_a_query_repeated_by_one_consumer() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[loop_guard]\nmax_repeats = 3\nwindow_secs = 60\n"),
        KEYS,
    )
    .await;
    let body = r#"{"query":"the same long question about things"}"#;
    let (_, a) = ask(&gw, body).await;
    assert_eq!(
        (a["repeated"].as_bool(), a["cached"].as_bool()),
        (Some(false), Some(false))
    );
    let (_, b) = ask(&gw, body).await;
    assert_eq!(
        (b["repeated"].as_bool(), b["cached"].as_bool()),
        (Some(true), Some(true)),
        "flagged, answered from the cache"
    );
    assert_eq!(ask(&gw, body).await.0, 200);
    let (s, v) = ask(&gw, body).await;
    assert_eq!((s, v["error"].as_str()), (429, Some("repeated_query")));
    assert!(v["message"].as_str().unwrap().contains("stop"));
    assert_eq!(
        r.brave.count(),
        1,
        "the loop never reached a provider again"
    );
    // a different query is fine, and so is the same query after the window
    assert_eq!(
        ask(&gw, r#"{"query":"a different long question about things"}"#)
            .await
            .0,
        200
    );
    gw.now.store(T0 + 61, Ordering::SeqCst);
    assert_eq!(ask(&gw, body).await.0, 200);
    let m = gw.get_text("/metrics").await;
    assert!(
        m.contains("eri_search_loop_refused_total{consumer=\"internal\"} 1"),
        "{m}"
    );
}
