// SPDX-License-Identifier: MPL-2.0
//! Caps, month rollover, spend ceiling, cache, breaker, single flight, throttle, usage and metrics, over real HTTP with fake providers.

mod common;
use common::*;
use std::sync::atomic::Ordering;

async fn q(gw: &Gw, text: &str) -> (u16, serde_json::Value) {
    gw.post("/v1/search", &format!(r#"{{"query":"{text}"}}"#))
        .await
}

fn state(v: &serde_json::Value, p: &str) -> String {
    v["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["provider"] == p)
        .unwrap()["state"]
        .as_str()
        .unwrap()
        .to_string()
}

#[tokio::test]
async fn daily_cap_stops_a_provider_and_the_next_one_answers() {
    let r = rig().await;
    let gw = gateway(&r.toml_p(["", "daily_cap = 2", "", ""], ""), KEYS).await;
    assert_eq!(
        q(&gw, "one two three four five").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "six seven eight nine ten").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "alpha beta gamma delta epsilon").await.1["provider"],
        "tavily"
    );
    assert_eq!(r.brave.count(), 2, "the cap holds: no third call");
    let (_, u) = gw.get("/v1/usage").await;
    assert_eq!(state(&u, "brave"), "capped");
    let b = u["providers"]
        .as_array()
        .unwrap()
        .iter()
        .find(|x| x["provider"] == "brave")
        .unwrap();
    assert_eq!(
        (b["day"]["used"].as_u64(), b["day"]["cap"].as_u64()),
        (Some(2), Some(2))
    );
}

#[tokio::test]
async fn caps_roll_over_at_the_utc_day_and_month() {
    let r = rig().await;
    let gw = gateway(&r.toml_p(["", "monthly_cap = 1", "", ""], ""), KEYS).await;
    assert_eq!(
        q(&gw, "first long question about nothing").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "second long question about nothing").await.1["provider"],
        "tavily"
    );
    // the next day of the same month: still capped
    gw.now.store(T0 + 86_400, Ordering::SeqCst);
    assert_eq!(
        q(&gw, "third long question about nothing").await.1["provider"],
        "tavily"
    );
    // the first second of the next month: a new count
    gw.now.store(1_798_761_600, Ordering::SeqCst);
    assert_eq!(
        q(&gw, "fourth long question about nothing").await.1["provider"],
        "brave"
    );
    // the daily cap resets at midnight UTC
    let gw = gateway(&r.toml_p(["", "daily_cap = 1", "", ""], ""), KEYS).await;
    assert_eq!(
        q(&gw, "day one question about something").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "day one question about another").await.1["provider"],
        "tavily"
    );
    gw.now.store(1_798_070_400 + 86_400, Ordering::SeqCst);
    assert_eq!(
        q(&gw, "day two question about something").await.1["provider"],
        "brave"
    );
}

#[tokio::test]
async fn a_cap_can_be_lifted_only_by_an_explicit_flag() {
    let r = rig().await;
    let gw = gateway(
        &r.toml_p(["", "daily_cap = 1\nallow_over_cap = true", "", ""], ""),
        KEYS,
    )
    .await;
    assert_eq!(
        q(&gw, "one long question about nothing").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "two long question about nothing").await.1["provider"],
        "brave"
    );
}

#[tokio::test]
async fn the_alert_state_shows_at_eighty_percent() {
    let r = rig().await;
    let gw = gateway(&r.toml_p(["", "monthly_cap = 5", "", ""], ""), KEYS).await;
    for i in 0..3 {
        q(&gw, &format!("question number {i} about stuff")).await;
    }
    assert_eq!(state(&gw.get("/v1/usage").await.1, "brave"), "ok");
    q(&gw, "question number 3 about stuff").await;
    assert_eq!(state(&gw.get("/v1/usage").await.1, "brave"), "alert");
}

#[tokio::test]
async fn the_spend_ceiling_stops_the_quota_providers_but_not_the_free_one() {
    let r = rig().await;
    let px = [
        "",
        "cost_per_call = 1.0",
        "cost_per_call = 1.0",
        "cost_per_call = 1.0",
    ];
    let gw = gateway(&r.toml_p(px, "[budget]\nmonthly_ceiling = 2.0\n"), KEYS).await;
    assert_eq!(
        q(&gw, "alpha long question about stuff").await.1["provider"],
        "brave"
    );
    assert_eq!(
        q(&gw, "beta long question about stuff").await.1["provider"],
        "brave"
    );
    // the ceiling is reached: no API is asked any more, SearXNG (free) answers
    assert_eq!(
        q(&gw, "gamma long question about stuff").await.1["provider"],
        "searxng"
    );
    assert_eq!(r.brave.count() + r.tavily.count() + r.exa.count(), 2);
    r.searx.set(500, "");
    let (s, v) = q(&gw, "delta long question about stuff").await;
    assert_eq!(s, 503);
    assert!(
        v["message"]
            .as_str()
            .unwrap()
            .contains("brave (budget_reached)"),
        "{v}"
    );
    assert_eq!(gw.get("/v1/usage").await.1["budget"]["spent"], 2.0);
    // a new month starts a new budget
    gw.now.store(1_798_761_600, Ordering::SeqCst);
    assert_eq!(
        q(&gw, "epsilon long question about stuff").await.1["provider"],
        "brave"
    );
}

#[tokio::test]
async fn identical_queries_come_from_the_cache_and_cost_nothing() {
    let r = rig().await;
    let gw = gateway(&r.toml_p(["", "daily_cap = 1", "", ""], ""), KEYS).await;
    let (_, a) = q(&gw, "Alpha   long question about stuff").await;
    assert_eq!(
        (a["provider"].as_str(), a["cached"].as_bool()),
        (Some("brave"), Some(false))
    );
    let (_, b) = q(&gw, "alpha long question ABOUT stuff").await;
    assert_eq!(
        (b["provider"].as_str(), b["cached"].as_bool()),
        (Some("brave"), Some(true))
    );
    assert_eq!(r.brave.count(), 1, "the cap is not touched by a cache hit");
    // the SearXNG-compatible route shares the cache
    let (s, _) = gw
        .get("/search?q=alpha%20long%20question%20about%20stuff")
        .await;
    assert_eq!(s, 200);
    assert_eq!(r.brave.count(), 1);
    let (_, u) = gw.get("/v1/usage").await;
    assert_eq!(u["cache"]["hits"], 2.0);
    assert!(u["cache"]["hit_rate"].as_f64().unwrap() > 0.5);
}

#[tokio::test]
async fn errors_and_empty_answers_are_never_cached() {
    let r = rig().await;
    let gw = gateway(&r.toml(""), KEYS).await;
    r.brave.set(500, "");
    r.tavily.set(500, "");
    r.exa.set(500, "");
    r.searx.set(500, "");
    assert_eq!(q(&gw, "one long question about things").await.0, 503);
    r.brave.set(200, &brave_body());
    r.tavily.set(200, &tavily_body());
    let (s, v) = q(&gw, "one long question about things").await;
    assert_eq!((s, v["cached"].as_bool()), (200, Some(false)));
    // empty
    r.brave.set(200, r#"{"web":{"results":[]}}"#);
    r.tavily.set(200, r#"{"results":[]}"#);
    r.exa.set(200, r#"{"results":[]}"#);
    r.searx.set(200, &searxng_body(&[], &[]));
    let (_, v) = q(&gw, "an empty long question about things").await;
    assert_eq!(v["count"], 0);
    r.brave.set(200, &brave_body());
    let (_, v) = q(&gw, "an empty long question about things").await;
    assert_eq!(
        (v["count"].as_u64(), v["cached"].as_bool()),
        (Some(2), Some(false))
    );
}

#[tokio::test]
async fn the_ttl_is_shorter_for_recent_topics_than_for_static_ones() {
    let r = rig().await;
    let gw = gateway(
        &r.toml("[profiles.news]\nttl_secs = 600\n[profiles.general]\nttl_secs = 7200\n"),
        KEYS,
    )
    .await;
    q(&gw, "migliori itinerari per un viaggio lungo in Sicilia").await;
    q(&gw, "ultime notizie sul clima in Europa oggi").await;
    assert_eq!(r.brave.count(), 2);
    gw.now.store(T0 + 700, Ordering::SeqCst);
    q(&gw, "migliori itinerari per un viaggio lungo in Sicilia").await;
    q(&gw, "ultime notizie sul clima in Europa oggi").await;
    assert_eq!(
        r.brave.count(),
        3,
        "the static answer is still cached, the news one is not"
    );
    gw.now.store(T0 + 8000, Ordering::SeqCst);
    q(&gw, "migliori itinerari per un viaggio lungo in Sicilia").await;
    assert_eq!(r.brave.count(), 4);
}

#[tokio::test]
async fn the_breaker_stops_asking_a_failing_provider_and_probes_again_later() {
    let r = rig().await;
    r.brave.set(500, "");
    let gw = gateway(&r.toml(""), KEYS).await;
    q(&gw, "one long question about things").await;
    q(&gw, "two long question about things").await;
    assert_eq!(r.brave.count(), 2, "two failures open the breaker");
    let (_, v) = q(&gw, "three long question about things").await;
    assert_eq!(r.brave.count(), 2, "an open breaker is not asked");
    assert_eq!(v["provider"], "tavily");
    assert_eq!(state(&gw.get("/v1/usage").await.1, "brave"), "open");
    // after the back-off one request goes through as the probe, and a success closes it
    gw.now.store(T0 + 31, Ordering::SeqCst);
    r.brave.set(200, &brave_body());
    assert_eq!(
        q(&gw, "four long question about things").await.1["provider"],
        "brave"
    );
    assert_eq!(state(&gw.get("/v1/usage").await.1, "brave"), "ok");
}

#[tokio::test]
async fn a_rate_limited_provider_is_set_aside_at_once() {
    let r = rig().await;
    r.brave.set(429, "{}");
    let gw = gateway(&r.toml(""), KEYS).await;
    assert_eq!(
        q(&gw, "one long question about things").await.1["provider"],
        "tavily"
    );
    q(&gw, "two long question about things").await;
    assert_eq!(r.brave.count(), 1);
}

#[tokio::test]
async fn concurrent_identical_queries_share_one_provider_call() {
    let r = rig().await;
    r.brave.delay_ms.store(300, Ordering::SeqCst);
    let gw = std::sync::Arc::new(gateway(&r.toml("[loop_guard]\nmax_repeats = 0\n"), KEYS).await);
    let mut tasks = vec![];
    for _ in 0..6 {
        let g = gw.clone();
        tasks.push(tokio::spawn(async move {
            q(&g, "the same long question about things").await
        }));
    }
    for t in tasks {
        let (s, v) = t.await.unwrap();
        assert_eq!((s, v["provider"].as_str()), (200, Some("brave")));
    }
    assert_eq!(r.brave.count(), 1);
}

#[tokio::test]
async fn bursts_towards_searxng_are_throttled() {
    let r = rig().await;
    let gw = gateway(
        &r.toml_p(
            [
                "rate_per_sec = 0.01\nburst = 1\nthrottle_wait_ms = 0",
                "",
                "",
                "",
            ],
            "[routing]\npolicy = \"free_first\"\n",
        ),
        KEYS,
    )
    .await;
    assert_eq!(
        q(&gw, "one long question about things").await.1["provider"],
        "searxng"
    );
    assert_eq!(
        q(&gw, "two long question about things").await.1["provider"],
        "brave",
        "the bucket is empty: the next provider"
    );
    assert_eq!(r.searx.count(), 1);
}

#[tokio::test]
async fn the_probe_reads_the_pool_and_a_thin_pool_moves_to_the_end() {
    let r = rig().await;
    r.searx.set(
        200,
        &searxng_body(
            &["bing"],
            &[
                ("duckduckgo", "CAPTCHA"),
                ("startpage", "Suspended: too many requests"),
            ],
        ),
    );
    let gw = gateway(&r.toml("[routing]\npolicy = \"free_first\"\n"), KEYS).await;
    let seen = gw.app.engine.probe().await;
    assert_eq!(seen, vec![("searxng", 1, 2)]);
    assert_eq!(state(&gw.get("/v1/usage").await.1, "searxng"), "thin");
    // free_first would ask searxng first, but its pool was seen thin: the APIs go first without waiting
    assert_eq!(
        q(&gw, "one long question about things").await.1["provider"],
        "brave"
    );
    assert_eq!(r.searx.count(), 1, "only the probe");
    let m = gw.get_text("/metrics").await;
    assert!(
        m.contains("eri_search_pool_engines_unresponsive{provider=\"searxng\"} 2"),
        "{m}"
    );
}

#[tokio::test]
async fn metrics_carry_providers_and_consumers_but_never_a_query() {
    let r = rig().await;
    let gw = gateway(
        &r.toml_p(["", "monthly_cap = 10\ncost_per_call = 0.5", "", ""], ""),
        KEYS,
    )
    .await;
    q(&gw, "the secret topic of the day for nobody").await;
    q(&gw, "the secret topic of the day for nobody").await;
    r.brave.set(401, "{}");
    q(&gw, "another long question about things").await;
    let m = gw.get_text("/metrics").await;
    assert!(
        m.contains(
            "eri_search_requests_total{consumer=\"internal\",provider=\"brave\",cached=\"true\"} 1"
        ),
        "{m}"
    );
    assert!(
        m.contains("eri_search_cache_total{result=\"hit\"} 1"),
        "{m}"
    );
    assert!(
        m.contains("eri_search_errors_total{provider=\"brave\",kind=\"auth\"} 1"),
        "{m}"
    );
    assert!(
        m.contains("eri_search_estimated_cost_total{provider=\"brave\"} 1"),
        "{m}"
    );
    assert!(
        m.contains("eri_search_cap_used_ratio{provider=\"brave\",period=\"month\"} 0.2"),
        "{m}"
    );
    assert!(
        m.contains("eri_search_routing_total{type=\"general\""),
        "{m}"
    );
    assert!(
        !m.contains("secret") && !m.contains("nobody"),
        "no query text in metrics"
    );
    assert!(!m.contains("brave-secret"));
}

fn kiwix_rss(title: &str) -> String {
    format!(
        "<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><item><title>{title}</title>\
         <link>/content/wiki_book/{title}</link><description>...a <b>bold</b> &amp; plain text...</description></item></channel></rss>"
    )
}

#[tokio::test]
async fn lookups_go_to_the_local_library_first_and_the_apis_only_without_a_good_hit() {
    let r = rig().await;
    let kiwix = fake(200, &kiwix_rss("Napoleon")).await;
    let extra = format!(
        "[providers.kiwix]\nbase_url = \"{}\"\npublic_url = \"https://library.example.org\"\ncontent = \"wiki_book\"\n",
        kiwix.url()
    );
    let gw = gateway(&r.toml(&extra), KEYS).await;
    // a lookup: the library answers, no API quota is spent
    let (_, v) = q(&gw, "who was Napoleon").await;
    assert_eq!(v["provider"], "kiwix");
    assert_eq!(
        v["results"][0]["url"],
        "https://library.example.org/content/wiki_book/Napoleon"
    );
    assert_eq!(v["results"][0]["content"], "...a bold & plain text...");
    assert!(
        kiwix.last().1.contains("content=wiki%5Fbook") && kiwix.last().1.contains("format=xml")
    );
    assert_eq!(r.brave.count(), 0);
    // a library with no good hit (the top title is about something else): the API is asked first
    kiwix.set(200, &kiwix_rss("Unrelated page"));
    let (_, v) = q(&gw, "who was Garibaldi").await;
    assert_eq!(v["provider"], "brave");
    // news and code never go to the library
    let before = kiwix.count();
    q(&gw, "ultime notizie sul clima oggi").await;
    q(&gw, "rust tokio spawn error").await;
    assert_eq!(kiwix.count(), before);
    // the decision is counted, without the query
    let m = gw.get_text("/metrics").await;
    assert!(m.contains("eri_search_routing_total{type=\"encyclopedic\",rule=\"lookup_phrase\",provider=\"kiwix\"} 1"), "{m}");
    assert!(
        m.contains("eri_search_routing_total{type=\"news\",rule=\"news_word\",provider=\"brave\"}"),
        "{m}"
    );
}

#[tokio::test]
async fn the_persisted_cache_survives_a_restart() {
    use eri_search::config::Config;
    use eri_search::engine::Engine;
    use eri_search::providers::Query;
    use eri_search::time::Clock;
    let r = rig().await;
    let dir = std::env::temp_dir().join(format!("erisearch-cache-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let toml = r.toml(&format!(
        "[server]\ndata_dir = \"{}\"\n[cache]\npersist = true\n",
        dir.display()
    ));
    let mk = || Engine::new(Config::from_toml(&toml, KEYS).unwrap(), Clock::fixed(T0).0).unwrap();
    let query = Query {
        text: "a persisted long question".into(),
        language: None,
        count: 10,
        page: 1,
        freshness: None,
        categories: None,
        profile: None,
        refresh: false,
        now: T0,
    };
    let who = eri_search::clients::Caller {
        name: "t".into(),
        rate_per_min: 0,
        budget: 0,
    };
    let e1 = mk();
    assert!(!e1.search(&query, &who).await.unwrap().cached);
    drop(e1);
    let e2 = mk();
    assert!(e2.search(&query, &who).await.unwrap().cached);
    assert_eq!(r.brave.count(), 1);
    // the usage counters were persisted too
    assert_eq!(e2.store.used("brave", T0).month, 1);
    let _ = std::fs::remove_dir_all(&dir);
}

#[tokio::test]
async fn refresh_bypasses_the_cache_and_volatile_queries_expire_early() {
    use eri_search::config::Config;
    use eri_search::engine::Engine;
    use eri_search::providers::Query;
    use eri_search::time::Clock;
    let r = rig().await;
    let toml = r.toml("[server]\ndata_dir = \":memory:\"\n");
    let (clock, now) = Clock::fixed(T0);
    let e = Engine::new(Config::from_toml(&toml, KEYS).unwrap(), clock).unwrap();
    let mk = |text: &str, refresh: bool| Query {
        text: text.into(),
        language: None,
        count: 10,
        page: 1,
        freshness: None,
        categories: None,
        profile: None,
        refresh,
        now: T0,
    };
    let who = eri_search::clients::Caller {
        name: "t".into(),
        rate_per_min: 0,
        budget: 0,
    };
    // an evergreen question: cached, equivalent spellings share the entry, and a refresh asks the provider again
    let a = e
        .search(&mk("how a heat pump works", false), &who)
        .await
        .unwrap();
    assert!(!a.cached);
    let b = e
        .search(&mk("How a Heat-Pump works?", false), &who)
        .await
        .unwrap();
    assert!(b.cached);
    assert_eq!(b.fetched_at, T0);
    assert_eq!(r.brave.count(), 1);
    now.store(T0 + 3 * 3600, Ordering::SeqCst);
    assert!(
        e.search(&mk("how a heat pump works", false), &who)
            .await
            .unwrap()
            .cached,
        "a general answer lives a day"
    );
    let c = e
        .search(&mk("how a heat pump works", true), &who)
        .await
        .unwrap();
    assert!(!c.cached);
    assert_eq!(c.fetched_at, T0 + 3 * 3600);
    assert_eq!(r.brave.count(), 2);
    // the refreshed answer is stored: the next plain call is a hit
    assert!(
        e.search(&mk("how a heat pump works", false), &who)
            .await
            .unwrap()
            .cached
    );
    // a time-sensitive question lives at most volatile_ttl_secs (30 minutes)
    now.store(T0, Ordering::SeqCst);
    let before = r.brave.count();
    e.search(&mk("bitcoin price today", false), &who)
        .await
        .unwrap();
    assert!(
        e.search(&mk("bitcoin price today", false), &who)
            .await
            .unwrap()
            .cached
    );
    now.store(T0 + 1801, Ordering::SeqCst);
    assert!(
        !e.search(&mk("bitcoin price today", false), &who)
            .await
            .unwrap()
            .cached
    );
    assert_eq!(r.brave.count(), before + 2);
}

#[tokio::test]
async fn routing_decisions_match_the_golden_file() {
    use eri_search::config::Config;
    use eri_search::providers::Freshness;
    use eri_search::routing::QType;
    let cfg = Config::from_toml(
        "[server]\ndata_dir = \":memory:\"\n\
         [providers.kiwix]\nbase_url = \"http://kiwix:8080\"\ncontent = \"book\"\n\
         [providers.searxng]\nbase_url = \"http://searxng:8080\"\n",
        &[
            ("BRAVE_API_KEY", "x"),
            ("TAVILY_API_KEY", "x"),
            ("EXA_API_KEY", "x"),
        ],
    )
    .unwrap();
    let golden: serde_json::Value =
        serde_json::from_str(include_str!("golden/routing.json")).unwrap();
    for c in golden["cases"].as_array().unwrap() {
        let fresh = c["freshness"].as_str().and_then(Freshness::parse);
        let (t, rule) = cfg.classifier.classify(
            c["query"].as_str().unwrap(),
            c["categories"].as_str(),
            fresh,
        );
        assert_eq!(
            (t.as_str(), rule),
            (c["type"].as_str().unwrap(), c["rule"].as_str().unwrap()),
            "{}",
            c["query"]
        );
    }
    for (t, want) in golden["default_order"].as_object().unwrap() {
        let want: Vec<&str> = want
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x.as_str().unwrap())
            .collect();
        assert_eq!(
            cfg.chain_for(QType::parse(t).unwrap()),
            want,
            "order for {t}"
        );
    }
}

#[tokio::test]
async fn a_quota_provider_with_no_cap_is_not_asked_unless_the_operator_says_so() {
    let r = rig().await;
    // the rig's tables carry no cap here: write them by hand
    let t = |brave_extra: &str| {
        format!(
            "[providers.searxng]\nbase_url = \"{}\"\n[providers.brave]\nbase_url = \"{}\"\n{brave_extra}\n",
            r.searx.url(),
            r.brave.url()
        )
    };
    let gw = gateway(&t(""), KEYS).await;
    let (_, v) = q(&gw, "an uncapped long question about things").await;
    assert_eq!(v["provider"], "searxng", "no cap, no call to the API");
    assert_eq!(r.brave.count(), 0);
    assert_eq!(state(&gw.get("/v1/usage").await.1, "brave"), "no_cap");
    // a cap, or an explicit flag, lets it work
    let gw = gateway(&t("monthly_cap = 10"), KEYS).await;
    assert_eq!(
        q(&gw, "a capped long question about things").await.1["provider"],
        "brave"
    );
    let gw = gateway(&t("allow_over_cap = true"), KEYS).await;
    assert_eq!(
        q(&gw, "an open long question about things").await.1["provider"],
        "brave"
    );
}
