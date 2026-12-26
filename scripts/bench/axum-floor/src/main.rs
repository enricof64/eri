// SPDX-License-Identifier: MPL-2.0
//! Floor of the Rust web stack, to set beside `framework_floor.py` (empty FastAPI route under uvicorn).
//! Same routes: `/x` and `/xa` answer `{}`, `/big` a ~30 KB JSON list (120 objects, serialised per request, like
//! FastAPI does). Single-threaded runtime, one process, like the uvicorn side. Port from `FLOOR_PORT` (default 8766).
use axum::{Json, Router, routing::get};
use serde_json::{Value, json};

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let big: &'static Value = Box::leak(Box::new(Value::Array(
        (0..120)
            .map(|i| json!({"id": i, "name": format!("agent {i}"), "desc": "x".repeat(200), "tags": ["a", "b"]}))
            .collect(),
    )));
    let app = Router::new()
        .route("/x", get(|| async { Json(json!({})) }))
        .route("/xa", get(|| async { Json(json!({})) }))
        .route("/big", get(move || async move { Json(big) }));
    let port = std::env::var("FLOOR_PORT").unwrap_or_else(|_| "8766".into());
    let listener = tokio::net::TcpListener::bind(format!("127.0.0.1:{port}"))
        .await
        .expect("bind");
    axum::serve(listener, app).await.expect("serve");
}
