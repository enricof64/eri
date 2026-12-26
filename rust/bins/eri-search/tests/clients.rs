// SPDX-License-Identifier: MPL-2.0
//! Tokens, the allow-list, rate limits and monthly budgets.

mod common;
use common::*;
use eri_search::clients;

fn bearer(t: &str) -> Vec<(&'static str, String)> {
    vec![("Authorization", format!("Bearer {t}"))]
}

fn add(gw: &Gw, name: &str, rate: Option<u64>, budget: Option<u64>) -> String {
    let t = clients::generate().unwrap();
    gw.app
        .engine
        .store
        .token_add(name, &clients::hash(&t), T0, rate, budget)
        .unwrap();
    t
}

#[tokio::test]
async fn without_a_token_and_outside_the_allow_list_nothing_is_served() {
    let r = rig().await;
    let gw = gateway_with(&r.toml(""), KEYS, false).await;
    for path in ["/search?q=hello", "/v1/usage", "/metrics"] {
        let (s, v) = gw.get(path).await;
        assert_eq!(
            (s, v["error"].as_str().unwrap_or("-")),
            (401, "unauthorized"),
            "{path}"
        );
    }
    assert_eq!(gw.post("/v1/search", r#"{"query":"hello"}"#).await.0, 401);
    assert_eq!(gw.get("/health").await.0, 200, "health is open");
    assert_eq!(r.brave.count(), 0, "nothing reached a provider");
}

#[tokio::test]
async fn a_token_works_until_it_is_revoked_and_is_stored_hashed() {
    let r = rig().await;
    let gw = gateway_with(&r.toml(""), KEYS, false).await;
    let t = add(&gw, "ext-chat", None, None);
    let (s, v) = gw.get_with("/search?q=hello&format=json", bearer(&t)).await;
    assert_eq!(
        (s, v["results"][0]["engine"].as_str()),
        (200, Some("brave"))
    );
    assert_eq!(
        gw.get_with("/search?q=hello", bearer("ers_wrong")).await.0,
        401
    );
    assert_eq!(
        gw.get_with("/search?q=hello", bearer("not-a-token"))
            .await
            .0,
        401
    );
    // only the hash is stored
    let rows = gw.app.engine.store.token_list();
    assert_eq!(rows.len(), 1);
    assert_ne!(rows[0].hash, t);
    assert_eq!(rows[0].hash, clients::hash(&t));
    assert!(gw.app.engine.store.token_revoke("ext-chat", T0 + 1));
    assert_eq!(gw.get_with("/search?q=hello", bearer(&t)).await.0, 401);
    assert!(
        gw.app
            .engine
            .store
            .token_add("ext-chat", "x", T0, None, None)
            .is_err(),
        "a name is not reused"
    );
}

#[tokio::test]
async fn the_allow_list_admits_a_network_without_a_token() {
    let r = rig().await;
    let gw = gateway_with(
        &r.toml("[clients]\nallow_cidrs = [\"127.0.0.0/8\"]\ninternal_name = \"brain-assist\"\n"),
        KEYS,
        false,
    )
    .await;
    assert_eq!(gw.get("/search?q=hello").await.0, 200);
    let m = gw.get_text("/metrics").await;
    assert!(m.contains("consumer=\"brain-assist\""), "{m}");
    // a network that does not contain the peer admits nobody
    let gw = gateway_with(
        &r.toml("[clients]\nallow_cidrs = [\"192.0.2.0/24\"]\n"),
        KEYS,
        false,
    )
    .await;
    assert_eq!(gw.get("/search?q=hello").await.0, 401);
}

#[tokio::test]
async fn the_rate_limit_is_per_client() {
    let r = rig().await;
    let gw = gateway_with(&r.toml(""), KEYS, false).await;
    let slow = add(&gw, "slow-client", Some(2), None);
    let other = add(&gw, "other-client", None, None);
    assert_eq!(gw.get_with("/search?q=hello", bearer(&slow)).await.0, 200);
    assert_eq!(gw.get_with("/search?q=hello", bearer(&slow)).await.0, 200);
    let (s, v) = gw.get_with("/search?q=hello", bearer(&slow)).await;
    assert_eq!((s, v["error"].as_str()), (429, Some("rate_limited")));
    assert_eq!(
        gw.get_with("/search?q=hello", bearer(&other)).await.0,
        200,
        "another client is not affected"
    );
    let m = gw.get_text_with("/metrics", bearer(&other)).await;
    assert!(
        m.contains("eri_search_rate_limited_total{consumer=\"slow-client\"} 1"),
        "{m}"
    );
}

#[tokio::test]
async fn a_monthly_budget_stops_quota_calls_of_that_client_only() {
    let r = rig().await;
    let gw = gateway_with(&r.toml(""), KEYS, false).await;
    let small = add(&gw, "small-budget", None, Some(2));
    let free = add(&gw, "no-budget", None, None);
    let ask = |t: &str, q: &str| {
        let t = t.to_string();
        let q = format!(r#"{{"query":"{q}"}}"#);
        let gw = &gw;
        async move { gw.post_with("/v1/search", &q, bearer(&t)).await.1 }
    };
    assert_eq!(
        ask(&small, "one long question about nothing").await["provider"],
        "brave"
    );
    assert_eq!(
        ask(&small, "two long question about nothing").await["provider"],
        "brave"
    );
    // the budget is spent: no quota provider is asked for this client any more; the free fallback answers
    let v = ask(&small, "three long question about nothing").await;
    assert_eq!(v["provider"], "searxng");
    assert_eq!(r.brave.count() + r.tavily.count() + r.exa.count(), 2);
    // a cache hit costs nothing and is still served
    assert_eq!(
        ask(&small, "one long question about nothing").await["cached"],
        true
    );
    // another client still has the whole free tier
    assert_eq!(
        ask(&free, "four long question about nothing").await["provider"],
        "brave"
    );
    let (_, u) = gw.get_with("/v1/usage", bearer(&small)).await;
    assert_eq!(u["client"]["quota_calls_this_month"], 2);
    assert_eq!(u["client"]["monthly_budget"], 2);
    assert!(
        !u.to_string().contains("no-budget"),
        "a client never sees another client's name"
    );
    // a new month, a new budget
    gw.now
        .store(1_798_761_600, std::sync::atomic::Ordering::SeqCst);
    assert_eq!(
        ask(&small, "five long question about nothing").await["provider"],
        "brave"
    );
}
