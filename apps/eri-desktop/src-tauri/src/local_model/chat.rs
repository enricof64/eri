// SPDX-License-Identifier: AGPL-3.0-only
//! The plain chat with a model of this computer or the person's own API account (SPEC §789.4, §789.7).
//!
//! OpenAI-compatible `POST {base}/chat/completions` with `stream: true`. The text goes to exactly the chosen URL, over the address's own
//! scheme, with no redirect followed, no second request and nothing else. The parsers, the trimming, the cost and the caps are pure and
//! unit-tested; `stream_turn` is the HTTP loop.

use crate::local_model::sources::{Source, Where, DEFAULT_CAP_TURNS};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::BufRead;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

pub const MAX_MESSAGES: usize = 400;
pub const MAX_CONTENT: usize = 200_000;
/// A conservative characters-per-token for mixed Latin text: overestimating tokens only trims earlier.
const CHARS_PER_TOKEN: f64 = 3.2;
/// Room kept for the answer, and the share of the context a conversation may fill (SPEC §789.6).
const FILL: f64 = 0.75;
pub const ASSUMED_CTX: u64 = 4096;

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Msg {
    pub role: String,
    pub content: String,
}

/// What a page may send: roles `system`, `user`, `assistant` and text, bounded.
pub fn sanitize(msgs: &[Msg]) -> Result<Vec<Msg>, &'static str> {
    if msgs.is_empty() || msgs.len() > MAX_MESSAGES {
        return Err("messages: 1..400");
    }
    let mut total = 0usize;
    for m in msgs {
        if !matches!(m.role.as_str(), "system" | "user" | "assistant") {
            return Err("role");
        }
        total += m.content.len();
        if m.content.len() > MAX_CONTENT || total > MAX_CONTENT * 2 {
            return Err("too long");
        }
    }
    if msgs.last().map(|m| m.role.as_str()) != Some("user") {
        return Err("the last message must be the person's");
    }
    Ok(msgs.to_vec())
}

pub fn est_tokens(s: &str) -> u64 {
    (s.chars().count() as f64 / CHARS_PER_TOKEN).ceil() as u64 + 4
}

/// Drops the OLDEST turns until the rest fits `FILL` of the context; the system message and the last message always stay.
/// Returns what to send and how many messages were left out. A context of None is treated as `ASSUMED_CTX`.
pub fn trim_to_context(msgs: &[Msg], ctx: Option<u64>) -> (Vec<Msg>, usize) {
    let budget = (ctx.unwrap_or(ASSUMED_CTX) as f64 * FILL) as u64;
    let (sys, rest): (Vec<&Msg>, Vec<&Msg>) = msgs.iter().partition(|m| m.role == "system");
    let fixed: u64 = sys.iter().map(|m| est_tokens(&m.content)).sum();
    let mut keep: Vec<&Msg> = Vec::new();
    let mut used = fixed;
    for (i, m) in rest.iter().enumerate().rev() {
        let t = est_tokens(&m.content);
        if i + 1 != rest.len() && used + t > budget {
            break;
        }
        used += t;
        keep.push(m);
    }
    keep.reverse();
    let dropped = rest.len() - keep.len();
    (sys.into_iter().chain(keep).cloned().collect(), dropped)
}

pub fn build_body(model: &str, msgs: &[Msg]) -> Value {
    json!({ "model": model, "messages": msgs, "stream": true, "stream_options": { "include_usage": true } })
}

#[derive(Debug, PartialEq, Clone)]
pub enum Piece {
    Delta(String),
    Usage { prompt: u64, completion: u64 },
    Done,
    /// an error object inside the stream: its kind only, never its text (a provider may echo part of a key)
    Failed,
}

/// One line of the event stream. `data: [DONE]` ends it; keep-alive comments and other fields give nothing.
pub fn parse_line(line: &str) -> Vec<Piece> {
    let Some(d) = line.trim_end().strip_prefix("data:") else { return vec![] };
    let d = d.trim();
    if d == "[DONE]" {
        return vec![Piece::Done];
    }
    let Ok(j) = serde_json::from_str::<Value>(d) else { return vec![] };
    let mut out = Vec::new();
    if j.get("error").is_some() {
        return vec![Piece::Failed];
    }
    if let Some(c) = j.get("choices").and_then(Value::as_array).and_then(|a| a.first()) {
        if let Some(t) = c.get("delta").and_then(|d| d.get("content")).and_then(Value::as_str).filter(|t| !t.is_empty()) {
            out.push(Piece::Delta(t.to_string()));
        }
    }
    if let Some(u) = j.get("usage").filter(|u| u.is_object()) {
        let n = |k: &str| u.get(k).and_then(Value::as_u64).unwrap_or(0);
        out.push(Piece::Usage { prompt: n("prompt_tokens"), completion: n("completion_tokens") });
    }
    out
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub struct Cost {
    pub usd: f64,
    /// from the characters, not from the provider's usage
    pub estimated: bool,
}

/// Dollars of one turn: usage × the person's price. None = price unknown (never «free»). A `local` source costs nothing and says so elsewhere.
pub fn cost_of(src: &Source, usage: Option<(u64, u64)>, sent: &[Msg], answer: &str) -> Option<Cost> {
    let (pi, po) = (src.price_in?, src.price_out?);
    let (prompt, completion, estimated) = match usage {
        Some((p, c)) if p + c > 0 => (p, c, false),
        _ => (sent.iter().map(|m| est_tokens(&m.content)).sum(), est_tokens(answer), true),
    };
    Some(Cost { usd: (prompt as f64 * pi + completion as f64 * po) / 1_000_000.0, estimated })
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Gate {
    Go,
    /// 80% of a cap used
    Warn,
    ConversationCap,
    MonthCap,
}

/// Before a turn on an `api` source. With a known price the dollars count; with an unknown one the turns do. `local` is never gated.
/// `caps` = (per conversation, per month) from the shared budget file (budget.rs); 0 = that cap is off.
pub fn gate(src: &Source, caps: (f64, f64), conv_usd: f64, month_usd: f64, conv_turns: u32) -> Gate {
    let (cap_conv, cap_month) = caps;
    if src.kind != Where::Api {
        return Gate::Go;
    }
    if src.price_in.is_none() {
        return if conv_turns >= DEFAULT_CAP_TURNS { Gate::ConversationCap } else if conv_turns * 5 >= DEFAULT_CAP_TURNS * 4 { Gate::Warn } else { Gate::Go };
    }
    if cap_conv > 0.0 && conv_usd >= cap_conv {
        return Gate::ConversationCap;
    }
    if cap_month > 0.0 && month_usd >= cap_month {
        return Gate::MonthCap;
    }
    let near = (cap_conv > 0.0 && conv_usd >= cap_conv * 0.8) || (cap_month > 0.0 && month_usd >= cap_month * 0.8);
    if near { Gate::Warn } else { Gate::Go }
}

#[derive(Serialize, Debug, PartialEq, Clone, Copy)]
#[serde(rename_all = "snake_case")]
pub enum ErrKind {
    Unreachable,
    Unauthorized,
    RateLimited,
    ContextTooSmall,
    Refused,
    ServerError,
    Cancelled,
}

pub fn kind_of_status(status: u16, body: &str) -> ErrKind {
    match status {
        401 | 403 => ErrKind::Unauthorized,
        429 => ErrKind::RateLimited,
        413 => ErrKind::ContextTooSmall,
        400 | 422 if { let b = body.to_ascii_lowercase(); b.contains("context") || b.contains("too long") || b.contains("maximum") || b.contains("exceed") } => ErrKind::ContextTooSmall,
        500..=599 => ErrKind::ServerError,
        _ => ErrKind::Refused,
    }
}

pub struct Outcome {
    pub text: String,
    pub usage: Option<(u64, u64)>,
}

pub struct Failure {
    pub kind: ErrKind,
    pub status: Option<u16>,
}

/// One turn. `on_delta` gets each piece of text as it arrives; `cancel` is checked between lines. The key goes in the `Authorization` header
/// of this one request, to this one URL; a redirect is not followed (a provider cannot send the key elsewhere).
pub fn stream_turn(src: &Source, key: Option<&str>, msgs: &[Msg], cancel: &AtomicBool, on_delta: &mut dyn FnMut(&str)) -> Result<Outcome, Failure> {
    let url = format!("{}/chat/completions", src.base_url.trim_end_matches('/'));
    let agent: ureq::Agent = ureq::Agent::config_builder()
        .timeout_connect(Some(Duration::from_secs(8)))
        .timeout_global(Some(Duration::from_secs(900)))
        .max_redirects(0)
        .max_redirects_will_error(false)
        .http_status_as_error(false)
        .tls_config(ureq::tls::TlsConfig::builder().root_certs(ureq::tls::RootCerts::PlatformVerifier).build())
        .build()
        .into();
    let mut req = agent.post(&url).header("content-type", "application/json").header("accept", "text/event-stream");
    req = req.header("authorization", &format!("Bearer {}", key.unwrap_or("local")));
    let resp = req.send(build_body(&src.model, msgs).to_string()).map_err(|_| Failure { kind: ErrKind::Unreachable, status: None })?;
    let status = resp.status().as_u16();
    if !(200..300).contains(&status) {
        let mut resp = resp;
        let body = resp.body_mut().read_to_string().unwrap_or_default();
        return Err(Failure { kind: kind_of_status(status, &body), status: Some(status) });
    }
    let mut text = String::new();
    let mut usage = None;
    let mut reader = std::io::BufReader::new(resp.into_body().into_reader());
    let mut line = String::new();
    loop {
        if cancel.load(Ordering::Relaxed) {
            return Err(Failure { kind: ErrKind::Cancelled, status: None });
        }
        line.clear();
        match reader.read_line(&mut line) {
            Ok(0) => break,
            Ok(_) => {}
            Err(_) => return Err(Failure { kind: ErrKind::Unreachable, status: None }),
        }
        for p in parse_line(&line) {
            match p {
                Piece::Delta(t) => {
                    text.push_str(&t);
                    on_delta(&t);
                }
                Piece::Usage { prompt, completion } => usage = Some((prompt, completion)),
                Piece::Done => return Ok(Outcome { text, usage }),
                Piece::Failed => return Err(Failure { kind: ErrKind::ServerError, status: Some(status) }),
            }
        }
    }
    Ok(Outcome { text, usage })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn m(role: &str, c: &str) -> Msg {
        Msg { role: role.into(), content: c.into() }
    }
    fn api(pi: Option<f64>) -> Source {
        Source { id: "or".into(), kind: Where::Api, label: "x".into(), base_url: "https://h/v1".into(), model: "m".into(), context_window: None, price_in: pi, price_out: pi.map(|p| p * 5.0), consent: true }
    }

    #[test]
    fn stream_lines_become_text_usage_and_done() {
        assert_eq!(parse_line(r#"data: {"choices":[{"delta":{"content":"Ciao"}}]}"#), vec![Piece::Delta("Ciao".into())]);
        assert_eq!(parse_line("data:{\"choices\":[{\"delta\":{\"content\":\"é\"}}]}\r\n"), vec![Piece::Delta("é".into())]);
        assert_eq!(parse_line(r#"data: {"choices":[{"delta":{"role":"assistant","content":""}}]}"#), vec![]);
        assert_eq!(parse_line(r#"data: {"choices":[{"delta":{"reasoning_content":"thinking"}}]}"#), vec![], "reasoning is not shown in phase 1");
        assert_eq!(parse_line(r#"data: {"choices":[],"usage":{"prompt_tokens":120,"completion_tokens":30}}"#), vec![Piece::Usage { prompt: 120, completion: 30 }]);
        assert_eq!(parse_line("data: [DONE]"), vec![Piece::Done]);
        assert_eq!(parse_line(": keep-alive"), vec![]);
        assert_eq!(parse_line("event: ping"), vec![]);
        assert_eq!(parse_line("data: {not json"), vec![]);
        assert_eq!(parse_line(r#"data: {"error":{"message":"bad key sk-or-v1-abc"}}"#), vec![Piece::Failed], "the error text is dropped");
    }

    #[test]
    fn what_a_page_sends_is_checked() {
        assert!(sanitize(&[m("user", "hi")]).is_ok());
        assert!(sanitize(&[m("system", "s"), m("user", "a"), m("assistant", "b"), m("user", "c")]).is_ok());
        assert!(sanitize(&[]).is_err());
        assert!(sanitize(&[m("tool", "x"), m("user", "a")]).is_err());
        assert!(sanitize(&[m("user", "a"), m("assistant", "b")]).is_err(), "ends on the person's turn");
        assert!(sanitize(&[m("user", &"x".repeat(MAX_CONTENT + 1))]).is_err());
    }

    #[test]
    fn old_turns_are_dropped_first_and_the_last_one_always_stays() {
        let big = "x".repeat(3200); // ~1000 tokens
        let conv = vec![m("system", "be brief"), m("user", &big), m("assistant", &big), m("user", &big), m("assistant", &big), m("user", "last question")];
        let (kept, dropped) = trim_to_context(&conv, Some(2048)); // budget 1536
        assert_eq!(kept.first().unwrap().role, "system");
        assert_eq!(kept.last().unwrap().content, "last question");
        assert!(dropped >= 2 && kept.len() == conv.len() - dropped);
        let (all, none) = trim_to_context(&conv, Some(32768));
        assert_eq!((all.len(), none), (conv.len(), 0));
        let (only, d) = trim_to_context(&[m("user", &big)], Some(100));
        assert_eq!((only.len(), d), (1, 0), "the last message is sent even when it alone is too long: the server says so");
        let (_, unk) = trim_to_context(&conv, None);
        assert!(unk >= 1, "unknown context assumes 4096");
    }

    #[test]
    fn the_request_asks_for_a_stream_with_usage_and_nothing_else() {
        let b = build_body("qwen", &[m("user", "hi")]);
        assert_eq!(b["stream"], true);
        assert_eq!(b["stream_options"]["include_usage"], true);
        assert_eq!(b["messages"][0]["content"], "hi");
        let keys: Vec<&String> = b.as_object().unwrap().keys().collect();
        assert_eq!(keys.len(), 4, "model, messages, stream, stream_options: no tools, no hidden context");
    }

    #[test]
    fn cost_is_usage_times_the_price_estimated_otherwise_and_unknown_is_not_free() {
        let s = api(Some(3.0)); // 3 in, 15 out per million
        let c = cost_of(&s, Some((1_000_000, 100_000)), &[], "").unwrap();
        assert!((c.usd - 4.5).abs() < 1e-9 && !c.estimated);
        let e = cost_of(&s, None, &[m("user", &"x".repeat(3200))], &"y".repeat(320)).unwrap();
        assert!(e.estimated && e.usd > 0.0);
        let zero = cost_of(&s, Some((0, 0)), &[m("user", "hi")], "ok").unwrap();
        assert!(zero.estimated, "a provider that reports zero is estimated, not free");
        assert_eq!(cost_of(&api(None), Some((10, 10)), &[], ""), None);
    }

    #[test]
    fn caps_stop_api_turns_and_never_local_ones() {
        let s = api(Some(3.0));
        assert_eq!(gate(&s, (2.0, 20.0), 0.0, 0.0, 0), Gate::Go);
        assert_eq!(gate(&s, (2.0, 20.0), 1.7, 0.0, 3), Gate::Warn);
        assert_eq!(gate(&s, (2.0, 20.0), 2.0, 0.0, 3), Gate::ConversationCap);
        assert_eq!(gate(&s, (2.0, 20.0), 0.1, 20.0, 3), Gate::MonthCap);
        assert_eq!(gate(&s, (2.0, 20.0), 0.1, 16.0, 3), Gate::Warn);
        let u = api(None);
        assert_eq!(gate(&u, (2.0, 20.0), 99.0, 99.0, 10), Gate::Go, "price unknown: turns count, not dollars");
        assert_eq!(gate(&u, (2.0, 20.0), 0.0, 0.0, 32), Gate::Warn);
        assert_eq!(gate(&u, (2.0, 20.0), 0.0, 0.0, 40), Gate::ConversationCap);
        let mut l = api(Some(3.0));
        l.kind = Where::Local;
        assert_eq!(gate(&l, (2.0, 20.0), 99.0, 99.0, 99), Gate::Go);
        let off = api(Some(3.0));
        assert_eq!(gate(&off, (0.0, 0.0), 99.0, 99.0, 3), Gate::Go, "a cap of 0 is the person turning it off");
    }

    #[test]
    fn http_answers_become_kinds_without_the_providers_text() {
        assert_eq!(kind_of_status(401, ""), ErrKind::Unauthorized);
        assert_eq!(kind_of_status(403, ""), ErrKind::Unauthorized);
        assert_eq!(kind_of_status(429, ""), ErrKind::RateLimited);
        assert_eq!(kind_of_status(400, "This model's maximum context length is 4096 tokens"), ErrKind::ContextTooSmall);
        assert_eq!(kind_of_status(400, "bad json"), ErrKind::Refused);
        assert_eq!(kind_of_status(503, ""), ErrKind::ServerError);
        assert_eq!(kind_of_status(404, ""), ErrKind::Refused);
    }

    /// A one-shot HTTP server on loopback: answers the first request with `reply` and gives back what it received.
    fn serve_once(reply: &'static str) -> (String, std::thread::JoinHandle<String>) {
        use std::io::{Read, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}/v1", l.local_addr().unwrap());
        let h = std::thread::spawn(move || {
            let (mut c, _) = l.accept().unwrap();
            let mut got = Vec::new();
            let mut buf = [0u8; 4096];
            loop {
                let n = c.read(&mut buf).unwrap();
                got.extend_from_slice(&buf[..n]);
                let t = String::from_utf8_lossy(&got).to_string();
                if let Some(i) = t.find("\r\n\r\n") {
                    let len = t.to_ascii_lowercase().split("content-length:").nth(1).and_then(|r| r.trim_start().split("\r\n").next().and_then(|n| n.trim().parse::<usize>().ok())).unwrap_or(0);
                    if got.len() >= i + 4 + len {
                        break;
                    }
                }
            }
            c.write_all(reply.as_bytes()).unwrap();
            String::from_utf8_lossy(&got).to_string()
        });
        (url, h)
    }

    #[test]
    fn a_real_stream_over_loopback_gives_text_usage_and_sends_only_the_chosen_request() {
        let (url, h) = serve_once("HTTP/1.1 200 OK\r\ncontent-type: text/event-stream\r\nconnection: close\r\n\r\ndata: {\"choices\":[{\"delta\":{\"content\":\"Hel\"}}]}\n\ndata: {\"choices\":[{\"delta\":{\"content\":\"lo\"}}]}\n\ndata: {\"choices\":[],\"usage\":{\"prompt_tokens\":7,\"completion_tokens\":2}}\n\ndata: [DONE]\n\n");
        let mut s = api(None);
        s.kind = Where::Local;
        s.base_url = url;
        let mut seen = String::new();
        let out = stream_turn(&s, Some("sk-test-123456"), &[m("user", "hi")], &AtomicBool::new(false), &mut |t| seen.push_str(t)).ok().unwrap();
        assert_eq!((out.text.as_str(), seen.as_str(), out.usage), ("Hello", "Hello", Some((7, 2))));
        let req = h.join().unwrap();
        assert!(req.starts_with("POST /v1/chat/completions "));
        assert!(req.to_ascii_lowercase().contains("authorization: bearer sk-test-123456"));
        assert!(req.contains("\"stream\":true") && req.contains("\"content\":\"hi\""));
    }

    #[test]
    fn a_refusal_a_redirect_and_a_closed_port_are_kinds_not_texts() {
        let (url, h) = serve_once("HTTP/1.1 401 Unauthorized\r\ncontent-length: 40\r\nconnection: close\r\n\r\n{\"error\":{\"message\":\"bad key sk-or-v1-abc\"}}");
        let mut s = api(None);
        s.base_url = url;
        let f = stream_turn(&s, Some("k1234567"), &[m("user", "x")], &AtomicBool::new(false), &mut |_| {}).err().unwrap();
        assert_eq!((f.kind, f.status), (ErrKind::Unauthorized, Some(401)));
        h.join().unwrap();
        let (url, h) = serve_once("HTTP/1.1 307 Temporary Redirect\r\nlocation: http://127.0.0.1:1/steal\r\ncontent-length: 0\r\nconnection: close\r\n\r\n");
        s.base_url = url;
        let f = stream_turn(&s, Some("k1234567"), &[m("user", "x")], &AtomicBool::new(false), &mut |_| {}).err().unwrap();
        assert_eq!(f.kind, ErrKind::Refused, "a redirect is not followed");
        h.join().unwrap();
        s.base_url = "http://127.0.0.1:1/v1".into();
        assert_eq!(stream_turn(&s, None, &[m("user", "x")], &AtomicBool::new(false), &mut |_| {}).err().unwrap().kind, ErrKind::Unreachable);
    }

    #[test]
    fn stop_ends_the_turn() {
        let (url, h) = serve_once("HTTP/1.1 200 OK\r\nconnection: close\r\n\r\ndata: {\"choices\":[{\"delta\":{\"content\":\"a\"}}]}\n\n");
        let mut s = api(None);
        s.base_url = url;
        let f = stream_turn(&s, None, &[m("user", "x")], &AtomicBool::new(true), &mut |_| {}).err().unwrap();
        assert_eq!(f.kind, ErrKind::Cancelled);
        let _ = h.join();
    }
}
