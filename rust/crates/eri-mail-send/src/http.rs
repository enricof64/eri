// SPDX-License-Identifier: MPL-2.0
//! The HTTP endpoints of the send contract,
//! under `/v1/mail/outbox` (the prefix keeps clear of the Python card routes `/v1/mail/cards/*` of SPEC 263 until cut-over):
//! `POST /mailboxes/{m}/cards`, `GET /cards/{id}`, `POST /cards/{id}/send|undo|cancel` (body `{"nonce": ...}`), `GET /status`.
//!
//! The person comes from `X-ERI-Person` and `X-ERI-Actor-Kind: person` (the same placeholder as the read side, until the signed
//! actor of `eri-authz` is wired): any other actor, an agent included, is `403 mail.person_only`. Mutating calls take an
//! `Idempotency-Key` header kept in the outbox file (it survives a restart). Errors carry stable codes only.
use crate::engine::{Engine, Later, Mode, SendReq};
use crate::error::ApiError;
use crate::message::{Attachment, Draft};
use axum::Router;
use axum::body::Bytes;
use axum::extract::{Path, State};
use axum::http::{HeaderMap, StatusCode};
use axum::response::{IntoResponse, Response};
use axum::routing::{get, post};
use base64::Engine as _;
use base64::engine::general_purpose::STANDARD as B64;
use rusqlite::{OptionalExtension, params};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::sync::Arc;
use std::time::Duration;

#[derive(Clone)]
pub struct App {
    pub engine: Arc<Engine>,
    /// Feature flag: off = every route answers `404 mail.disabled`.
    pub enabled: bool,
}

fn err(e: &ApiError) -> Response {
    let st = StatusCode::from_u16(e.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
    (
        st,
        axum::Json(json!({"error": {"code": e.code, "message": e.code}})),
    )
        .into_response()
}

fn person(app: &App, h: &HeaderMap) -> Result<String, ApiError> {
    if !app.enabled {
        return Err(ApiError::new(404, "mail.disabled"));
    }
    let hv = |k: &str| h.get(k).and_then(|v| v.to_str().ok()).unwrap_or("");
    if hv("x-eri-actor-kind") != "person" || hv("x-eri-person").is_empty() {
        return Err(ApiError::new(403, "mail.person_only"));
    }
    Ok(hv("x-eri-person").to_string())
}

fn strs(v: &Value, k: &str) -> Vec<String> {
    v.get(k)
        .and_then(Value::as_array)
        .map(|a| {
            a.iter()
                .filter_map(|x| x.as_str().map(str::to_string))
                .collect()
        })
        .unwrap_or_default()
}

fn text(v: &Value, k: &str) -> String {
    v.get(k).and_then(Value::as_str).unwrap_or("").to_string()
}

fn draft_of(v: &Value) -> Result<Draft, ApiError> {
    let mut atts = Vec::new();
    for a in v
        .get("attachments")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default()
    {
        let data = B64
            .decode(text(&a, "data_b64"))
            .map_err(|_| ApiError::new(422, "mail.attachment"))?;
        atts.push(Attachment {
            name: text(&a, "name"),
            mime: text(&a, "mime"),
            data,
        });
    }
    if atts.len() > 20 {
        return Err(ApiError::new(422, "mail.attachment"));
    }
    Ok(Draft {
        from: text(v, "from"),
        to: strs(v, "to"),
        cc: strs(v, "cc"),
        subject: text(v, "subject"),
        body: text(v, "body"),
        in_reply_to: text(v, "in_reply_to"),
        references: text(v, "references"),
        attachments: atts,
    })
}

fn parse(b: &Bytes) -> Result<Value, ApiError> {
    if b.is_empty() {
        return Ok(json!({}));
    }
    serde_json::from_slice(b).map_err(|_| ApiError::new(400, "mail.bad_json"))
}

fn hash(b: &[u8]) -> String {
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

/// What the idempotency record says about a key.
enum Idem {
    /// This request owns the key (a pending claim was written): run, then `idem_store` or `idem_release`.
    Claimed,
    /// The first answer, to replay.
    Replay(Value),
}

/// A claim nobody finished (a crash between claim and answer) can be taken over after this long.
const IDEM_PENDING_S: i64 = 120;

/// Claim the key, atomically (one `BEGIN IMMEDIATE` transaction: expired rows are pruned, then the row is read and, when absent,
/// inserted as pending with an empty answer). A second request with the same key while the first runs is `409
/// mail.in_progress`; a key reused with another body is refused.
fn idem_claim(
    e: &Engine,
    person: &str,
    scope: &str,
    key: &str,
    body: &Bytes,
) -> Result<Idem, ApiError> {
    let h = hash(body);
    let now = e.cfg_now();
    e.out
        .with_tx(|db| {
            db.execute("DELETE FROM http_idem WHERE ts<=?1", params![now - 86_400])?;
            let hit: Option<(String, String, i64)> = db
                .query_row(
                    "SELECT body_hash, answer, ts FROM http_idem WHERE person=?1 AND scope=?2 AND key=?3",
                    params![person, scope, key],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .optional()?;
            let verdict = match hit {
                Some((bh, _, _)) if bh != h => Err(ApiError::new(422, "mail.idempotency_mismatch")),
                Some((_, a, ts)) if a.is_empty() && now - ts < IDEM_PENDING_S => {
                    Err(ApiError::new(409, "mail.in_progress"))
                }
                Some((_, a, _)) if !a.is_empty() => Ok(Idem::Replay(
                    serde_json::from_str(&a).unwrap_or(Value::Null),
                )),
                _ => {
                    db.execute(
                        "INSERT OR REPLACE INTO http_idem(person, scope, key, body_hash, answer, ts) VALUES (?1,?2,?3,?4,'',?5)",
                        params![person, scope, key, h, now],
                    )?;
                    Ok(Idem::Claimed)
                }
            };
            Ok((verdict, true)) // the prune commits whatever the verdict
        })
        .map_err(|_| ApiError::new(503, "mail.outbox_unavailable"))?
}

fn idem_store(e: &Engine, person: &str, scope: &str, key: &str, body: &Bytes, answer: &Value) {
    let _ = e.out.with(|db| db.execute(
        "UPDATE http_idem SET answer=?4, ts=?5 WHERE person=?1 AND scope=?2 AND key=?3 AND body_hash=?6",
        params![person, scope, key, answer.to_string(), e.cfg_now(), hash(body)]));
}

/// The call failed: the key is free again (an error is not an answer to replay).
fn idem_release(e: &Engine, person: &str, scope: &str, key: &str) {
    let _ = e.out.with(|db| {
        db.execute(
            "DELETE FROM http_idem WHERE person=?1 AND scope=?2 AND key=?3 AND answer=''",
            params![person, scope, key],
        )
    });
}

async fn run<F>(app: &App, h: &HeaderMap, scope: String, body: Bytes, f: F) -> Response
where
    F: FnOnce(&Engine, &str, Value) -> Result<Value, ApiError> + Send + 'static,
{
    let who = match person(app, h) {
        Ok(p) => p,
        Err(e) => return err(&e),
    };
    let key = h
        .get("idempotency-key")
        .and_then(|v| v.to_str().ok())
        .map(|k| k.chars().take(80).collect::<String>());
    let eng = app.engine.clone();
    let out = tokio::task::spawn_blocking(move || {
        let v = parse(&body)?;
        if let Some(k) = &key
            && let Idem::Replay(prior) = idem_claim(&eng, &who, &scope, k, &body)?
        {
            return Ok(prior);
        }
        match f(&eng, &who, v) {
            Ok(a) => {
                if let Some(k) = &key {
                    idem_store(&eng, &who, &scope, k, &body, &a);
                }
                Ok(a)
            }
            Err(er) => {
                if let Some(k) = &key {
                    idem_release(&eng, &who, &scope, k);
                }
                Err(er)
            }
        }
    })
    .await;
    match out {
        Ok(Ok(v)) => (StatusCode::OK, axum::Json(v)).into_response(),
        Ok(Err(e)) => err(&e),
        Err(_) => err(&ApiError::new(500, "mail.internal")),
    }
}

async fn create(
    State(app): State<App>,
    h: HeaderMap,
    Path(mailbox): Path<String>,
    body: Bytes,
) -> Response {
    let scope = format!("create:{mailbox}");
    run(&app, &h, scope, body, move |e, who, v| {
        let thread = text(&v, "thread_id");
        e.create_card(who, &mailbox, draft_of(&v)?, &thread)
    })
    .await
}

async fn send(
    State(app): State<App>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Response {
    let scope = format!("send:{id}");
    run(&app, &h, scope, body, move |e, who, v| {
        e.verify_nonce(who, &id, &text(&v, "nonce"))?;
        let draft = match v.get("fields") {
            Some(f) if f.is_object() => Some(draft_of(f)?),
            _ => None,
        };
        let later = match v.get("mode").and_then(Value::as_str).unwrap_or("now") {
            "now" => None,
            "later" => Some(Later {
                due_utc: v.get("at").and_then(Value::as_i64),
                preset: v.get("preset").and_then(Value::as_str).map(str::to_string),
                tz: text(&v, "tz"),
            }),
            _ => return Err(ApiError::new(422, "mail.mode")),
        };
        e.send(who, &id, SendReq { draft, later })
    })
    .await
}

async fn undo(
    State(app): State<App>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Response {
    let scope = format!("undo:{id}");
    run(&app, &h, scope, body, move |e, who, v| {
        e.verify_nonce(who, &id, &text(&v, "nonce"))?;
        e.undo(who, &id)
    })
    .await
}

async fn cancel(
    State(app): State<App>,
    h: HeaderMap,
    Path(id): Path<String>,
    body: Bytes,
) -> Response {
    let scope = format!("cancel:{id}");
    run(&app, &h, scope, body, move |e, who, v| {
        e.verify_nonce(who, &id, &text(&v, "nonce"))?;
        e.cancel(who, &id)
    })
    .await
}

async fn card(State(app): State<App>, h: HeaderMap, Path(id): Path<String>) -> Response {
    run(
        &app,
        &h,
        format!("get:{id}"),
        Bytes::new(),
        move |e, who, _| e.get(who, &id),
    )
    .await
}

async fn status(State(app): State<App>, h: HeaderMap) -> Response {
    run(&app, &h, String::new(), Bytes::new(), |e, _, _| {
        Ok(json!({"mode": match e.mode() { Mode::Off => "off", Mode::DryRun => "dry_run", Mode::Live => "live" }}))
    }).await
}

pub fn router(app: App) -> Router {
    Router::new()
        .route("/v1/mail/outbox/mailboxes/{mailbox}/cards", post(create))
        .route("/v1/mail/outbox/cards/{id}", get(card))
        .route("/v1/mail/outbox/cards/{id}/send", post(send))
        .route("/v1/mail/outbox/cards/{id}/undo", post(undo))
        .route("/v1/mail/outbox/cards/{id}/cancel", post(cancel))
        .route("/v1/mail/outbox/status", get(status))
        .with_state(app)
}

/// The scheduler loop: one pass every `every`. A pass that fails is skipped, never fatal.
pub async fn run_ticker(engine: Arc<Engine>, every: Duration) {
    let _ = engine.recover();
    loop {
        let _ = engine.tick().await;
        tokio::time::sleep(every).await;
    }
}
