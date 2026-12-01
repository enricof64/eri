// SPDX-License-Identifier: AGPL-3.0-only
//! Finding a model server on this computer and reading the context it really runs (SPEC §789.6, the contract of §780).
//!
//! Port of `eri-pi/cli/src/local-probe.ts`: the same ports (plus 8181, the recovery kit's llama-server), the same strict read of
//! `GET /v1/models` (a web server that is not a model server is not offered), the same kind detection and the same context rules.
//! The parsers are pure and unit-tested; `detect` / `inspect` / `context_of` do the HTTP (loopback only, 500 ms probes).

use serde::Serialize;
use serde_json::Value;
use std::collections::HashMap;
use std::time::Duration;

/// llama-server and `mlx_lm.server` 8080, the recovery kit's llama-server 8181, Ollama 11434, LM Studio 1234, vLLM 8000.
pub const PORTS: [u16; 5] = [8080, 8181, 11434, 1234, 8000];
/// Under this a chat silently loses the start of a long conversation; at least this much is comfortable.
pub const CTX_MIN: u64 = 16384;
pub const CTX_COMFORT: u64 = 32768;
/// Ollama's context when nothing sets one.
pub const OLLAMA_DEFAULT_CTX: u64 = 4096;

#[derive(Serialize, Clone, Copy, Debug, PartialEq)]
#[serde(rename_all = "kebab-case")]
pub enum Kind {
    LlamaCpp,
    Ollama,
    LmStudio,
    Vllm,
    OpenaiCompatible,
}

#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct Found {
    pub base_url: String,
    pub kind: Kind,
    pub models: Vec<String>,
    #[serde(skip)]
    pub contexts: HashMap<String, u64>,
}

#[derive(Serialize, Clone, Debug, PartialEq)]
pub struct Ctx {
    pub tokens: Option<u64>,
    pub source: String,
    pub is_default: bool,
}

/// What the page says about a context figure.
#[derive(Serialize, Clone, Copy, Debug, PartialEq)]
#[serde(rename_all = "kebab-case")]
pub enum Warn {
    Ok,
    /// 16384..32767
    Soft,
    /// under 16384
    Small,
    /// the server does not say: 4096 is assumed
    Unknown,
}

pub fn warn_for(tokens: Option<u64>) -> Warn {
    match tokens {
        None => Warn::Unknown,
        Some(n) if n < CTX_MIN => Warn::Small,
        Some(n) if n < CTX_COMFORT => Warn::Soft,
        Some(_) => Warn::Ok,
    }
}

fn pos_int(v: Option<&Value>) -> Option<u64> {
    v.and_then(Value::as_u64).filter(|n| *n > 0 && *n < 100_000_000)
}

fn model_id_ok(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty() && b.len() <= 256 && b[0].is_ascii_alphanumeric() && b.iter().all(|c| c.is_ascii_alphanumeric() || b"._:/@+ -".contains(c))
}

/// `GET {base}/models` read strictly: an OpenAI list, or None (not that kind of server).
pub fn parse_models(body: &Value) -> Option<(Vec<String>, HashMap<String, u64>)> {
    let data = body.get("data")?.as_array()?;
    let mut models: Vec<String> = Vec::new();
    let mut ctx = HashMap::new();
    for e in data {
        let Some(id) = e.get("id").and_then(Value::as_str).filter(|s| model_id_ok(s)) else { continue };
        if !models.iter().any(|m| m == id) {
            models.push(id.to_string());
        }
        if let Some(c) = ["max_model_len", "context_length", "context_window", "max_context_length"].iter().find_map(|k| pos_int(e.get(*k))) {
            ctx.insert(id.to_string(), c);
        }
    }
    Some((models, ctx))
}

/// The kind, from what the four identifying endpoints answered (status, JSON), in the order of the TypeScript original.
pub fn kind_from(props: Option<(u16, Value)>, ollama: Option<(u16, Value)>, lm: Option<(u16, Value)>, vllm: Option<(u16, Value)>) -> Kind {
    if let Some((200, p)) = &props {
        if p.get("default_generation_settings").is_some() || p.get("build_info").is_some() || p.get("total_slots").is_some() {
            return Kind::LlamaCpp;
        }
    }
    if let Some((200, o)) = &ollama {
        if o.get("version").map(Value::is_string).unwrap_or(false) {
            return Kind::Ollama;
        }
    }
    if let Some((200, l)) = &lm {
        if l.get("data").map(Value::is_array).unwrap_or(false) {
            return Kind::LmStudio;
        }
    }
    if let Some((200, v)) = &vllm {
        if v.get("version").map(Value::is_string).unwrap_or(false) {
            return Kind::Vllm;
        }
    }
    Kind::OpenaiCompatible
}

/// The `num_ctx` line of an Ollama Modelfile's `parameters` text.
pub fn ollama_num_ctx(parameters: &str) -> Option<u64> {
    parameters.lines().find_map(|l| {
        let mut it = l.split_whitespace();
        (it.next() == Some("num_ctx")).then(|| it.next()).flatten().and_then(|n| n.parse::<u64>().ok()).filter(|n| *n > 0 && *n < 100_000_000)
    })
}

pub fn ctx_from_props(props: &Value) -> Option<u64> {
    pos_int(props.get("default_generation_settings").and_then(|d| d.get("n_ctx"))).or_else(|| pos_int(props.get("n_ctx")))
}

pub fn ctx_from_lm_studio(models: &Value, model: &str) -> Option<u64> {
    let e = models.get("data")?.as_array()?.iter().find(|m| m.get("id").and_then(Value::as_str) == Some(model))?;
    pos_int(e.get("loaded_context_length")).or_else(|| pos_int(e.get("max_context_length")))
}

// ── HTTP (loopback or the address the person typed) ─────────────────────────

fn agent(timeout: Duration) -> ureq::Agent {
    ureq::Agent::config_builder().timeout_global(Some(timeout)).max_redirects(0).max_redirects_will_error(false).http_status_as_error(false).build().into()
}

fn get_json(url: &str, timeout: Duration) -> Option<(u16, Value)> {
    let mut r = agent(timeout).get(url).header("accept", "application/json").header("authorization", "Bearer local").call().ok()?;
    let status = r.status().as_u16();
    let text = r.body_mut().read_to_string().ok()?;
    Some((status, serde_json::from_str(&text).unwrap_or(Value::Null)))
}

/// `http://host:port` of a `…/v1` base URL.
pub fn root_of(base: &str) -> String {
    let b = base.trim_end_matches('/');
    b.strip_suffix("/v1").unwrap_or(b).to_string()
}

fn kind_of(root: &str, t: Duration) -> Kind {
    let (a, b, c, d) = (root.to_string(), root.to_string(), root.to_string(), root.to_string());
    let h = [
        std::thread::spawn(move || get_json(&format!("{a}/props"), t)),
        std::thread::spawn(move || get_json(&format!("{b}/api/version"), t)),
        std::thread::spawn(move || get_json(&format!("{c}/api/v0/models"), t)),
        std::thread::spawn(move || get_json(&format!("{d}/version"), t)),
    ];
    let mut r: Vec<Option<(u16, Value)>> = h.into_iter().map(|j| j.join().ok().flatten()).collect();
    let (d, c, b, a) = (r.pop().unwrap(), r.pop().unwrap(), r.pop().unwrap(), r.pop().unwrap());
    kind_from(a, b, c, d)
}

/// The server behind `base_url` (`…/v1`), or None when it does not list models.
pub fn inspect(base_url: &str, timeout: Duration) -> Option<Found> {
    let base = base_url.trim_end_matches('/').to_string();
    let (status, body) = get_json(&format!("{base}/models"), timeout)?;
    if status != 200 {
        return None;
    }
    let (models, contexts) = parse_models(&body)?;
    Some(Found { kind: kind_of(&root_of(&base), timeout), base_url: base, models, contexts })
}

/// The model servers answering on 127.0.0.1, probed in parallel.
pub fn detect() -> Vec<Found> {
    let hs: Vec<_> = PORTS.iter().map(|p| std::thread::spawn(move || inspect(&format!("http://127.0.0.1:{p}/v1"), Duration::from_millis(500)))).collect();
    hs.into_iter().filter_map(|h| h.join().ok().flatten()).collect()
}

/// How much context `model` really has on this server.
pub fn context_of(found: &Found, model: &str) -> Ctx {
    let t = Duration::from_secs(4);
    let root = root_of(&found.base_url);
    match found.kind {
        Kind::LlamaCpp => {
            if let Some(n) = get_json(&format!("{root}/props"), t).and_then(|(_, p)| ctx_from_props(&p)) {
                return Ctx { tokens: Some(n), source: "llama.cpp /props (n_ctx, the -c of this server)".into(), is_default: false };
            }
        }
        Kind::Ollama => {
            let r = agent(t).post(&format!("{root}/api/show")).header("content-type", "application/json").send(serde_json::json!({ "model": model }).to_string());
            return match r.ok().and_then(|mut r| r.body_mut().read_to_string().ok()).and_then(|s| serde_json::from_str::<Value>(&s).ok()) {
                Some(j) => match j.get("parameters").and_then(Value::as_str).and_then(ollama_num_ctx) {
                    Some(n) => Ctx { tokens: Some(n), source: "Ollama Modelfile (num_ctx)".into(), is_default: false },
                    None => Ctx { tokens: Some(OLLAMA_DEFAULT_CTX), source: "Ollama default (no num_ctx set)".into(), is_default: true },
                },
                None => Ctx { tokens: None, source: "Ollama /api/show did not answer".into(), is_default: false },
            };
        }
        Kind::LmStudio => {
            if let Some(n) = get_json(&format!("{root}/api/v0/models"), t).and_then(|(_, m)| ctx_from_lm_studio(&m, model)) {
                return Ctx { tokens: Some(n), source: "LM Studio (loaded context)".into(), is_default: false };
            }
        }
        _ => {}
    }
    match found.contexts.get(model) {
        Some(n) => Ctx { tokens: Some(*n), source: if found.kind == Kind::Vllm { "vLLM max_model_len".into() } else { "the server's model list".into() }, is_default: false },
        None => Ctx { tokens: None, source: "the server does not say".into(), is_default: false },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_model_list_is_read_strictly() {
        let (m, c) = parse_models(&json!({"data":[{"id":"qwen3.8-27b","max_model_len":32768},{"id":"qwen3.8-27b"},{"id":"../x y!"},{"id":5},{"id":"llama3:8b","context_length":8192}]})).unwrap();
        assert_eq!(m, vec!["qwen3.8-27b", "llama3:8b"]);
        assert_eq!(c["qwen3.8-27b"], 32768);
        assert_eq!(c["llama3:8b"], 8192);
        assert!(parse_models(&json!({"models":[]})).is_none() && parse_models(&json!([1])).is_none() && parse_models(&Value::Null).is_none(), "a web server is not a model server");
    }

    #[test]
    fn the_kind_comes_from_the_server_not_the_port() {
        let ok = |v: Value| Some((200, v));
        assert_eq!(kind_from(ok(json!({"default_generation_settings":{}})), None, None, None), Kind::LlamaCpp);
        assert_eq!(kind_from(ok(json!({"total_slots":1})), ok(json!({"version":"0.12"})), None, None), Kind::LlamaCpp);
        assert_eq!(kind_from(Some((404, json!({}))), ok(json!({"version":"0.12.3"})), None, None), Kind::Ollama);
        assert_eq!(kind_from(None, None, ok(json!({"data":[]})), None), Kind::LmStudio);
        assert_eq!(kind_from(None, None, None, ok(json!({"version":"0.8"}))), Kind::Vllm);
        assert_eq!(kind_from(ok(json!({"hello":1})), None, None, None), Kind::OpenaiCompatible);
    }

    #[test]
    fn context_is_read_the_way_each_engine_states_it() {
        assert_eq!(ctx_from_props(&json!({"default_generation_settings":{"n_ctx":32768}})), Some(32768));
        assert_eq!(ctx_from_props(&json!({"n_ctx":8192})), Some(8192));
        assert_eq!(ctx_from_props(&json!({"default_generation_settings":{"n_ctx":0}})), None);
        assert_eq!(ollama_num_ctx("temperature 0.7\nnum_ctx                        16384\nstop \"<|im_end|>\""), Some(16384));
        assert_eq!(ollama_num_ctx("temperature 0.7"), None);
        let lm = json!({"data":[{"id":"a","max_context_length":131072,"loaded_context_length":16000},{"id":"b","max_context_length":4096}]});
        assert_eq!(ctx_from_lm_studio(&lm, "a"), Some(16000));
        assert_eq!(ctx_from_lm_studio(&lm, "b"), Some(4096));
        assert_eq!(ctx_from_lm_studio(&lm, "c"), None);
    }

    #[test]
    fn the_warning_follows_the_thresholds_and_unknown_is_not_a_guess() {
        assert_eq!(warn_for(Some(4096)), Warn::Small);
        assert_eq!(warn_for(Some(16383)), Warn::Small);
        assert_eq!(warn_for(Some(16384)), Warn::Soft);
        assert_eq!(warn_for(Some(32768)), Warn::Ok);
        assert_eq!(warn_for(None), Warn::Unknown);
    }

    #[test]
    fn root_drops_v1_and_slashes() {
        assert_eq!(root_of("http://127.0.0.1:8181/v1/"), "http://127.0.0.1:8181");
        assert_eq!(root_of("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434");
        assert_eq!(root_of("http://host:9"), "http://host:9");
    }

    #[test]
    fn the_candidate_ports_include_the_recovery_kit() {
        assert!(PORTS.contains(&8181) && PORTS.contains(&8080) && PORTS.contains(&11434));
    }

    #[test]
    fn a_llama_server_on_loopback_is_found_with_its_real_context() {
        use std::io::{Read, Write};
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            for c in l.incoming() {
                let Ok(mut c) = c else { return };
                std::thread::spawn(move || {
                    let mut b = [0u8; 2048];
                    let n = c.read(&mut b).unwrap_or(0);
                    let head = String::from_utf8_lossy(&b[..n]).to_string();
                    let body = if head.starts_with("GET /v1/models ") {
                        r#"{"data":[{"id":"qwen3.8-27b"}]}"#
                    } else if head.starts_with("GET /props ") {
                        r#"{"default_generation_settings":{"n_ctx":12288},"total_slots":1}"#
                    } else {
                        r#"{"nope":1}"#
                    };
                    let code = if body.contains("nope") { "404 Not Found" } else { "200 OK" };
                    let _ = c.write_all(format!("HTTP/1.1 {code}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}", body.len()).as_bytes());
                });
            }
        });
        let f = inspect(&format!("http://127.0.0.1:{port}/v1"), Duration::from_secs(2)).expect("found");
        assert_eq!((f.kind, f.models.clone()), (Kind::LlamaCpp, vec!["qwen3.8-27b".to_string()]));
        let c = context_of(&f, "qwen3.8-27b");
        assert_eq!((c.tokens, warn_for(c.tokens)), (Some(12288), Warn::Small));
        assert!(inspect("http://127.0.0.1:1/v1", Duration::from_millis(300)).is_none());
    }
}

// ── does the model make a tool call? (port of `probeTools`, SPEC §780.1) ────

#[derive(Serialize, Clone, Debug, PartialEq)]
#[serde(tag = "result", rename_all = "snake_case")]
pub enum ToolProbe {
    Ok { ms: u64 },
    Unreachable,
    Http { status: u16 },
    /// it answered in words
    NoToolCall,
    /// the call came out as text: the server's template is not parsed
    ToolAsText,
    BadArguments,
}

/// What a probe answer means. Pure.
pub fn read_tool_probe(status: u16, body: &Value, ms: u64) -> ToolProbe {
    if !(200..300).contains(&status) {
        return ToolProbe::Http { status };
    }
    let msg = body.get("choices").and_then(Value::as_array).and_then(|a| a.first()).and_then(|c| c.get("message")).cloned().unwrap_or(Value::Null);
    if let Some(call) = msg.get("tool_calls").and_then(Value::as_array).and_then(|a| a.first()) {
        let f = call.get("function").cloned().unwrap_or(Value::Null);
        if f.get("name").and_then(Value::as_str) == Some("ping") {
            let args_ok = match f.get("arguments") {
                Some(Value::String(s)) => serde_json::from_str::<Value>(s).map(|v| v.is_object()).unwrap_or(false),
                Some(v) => v.is_object(),
                None => false,
            };
            return if args_ok { ToolProbe::Ok { ms } } else { ToolProbe::BadArguments };
        }
    }
    let text = format!("{}{}", msg.get("content").and_then(Value::as_str).unwrap_or(""), msg.get("reasoning_content").and_then(Value::as_str).unwrap_or(""));
    if text.contains("<tool_call>") || text.contains("\"name\": \"ping\"") || text.contains("\"name\":\"ping\"") || text.contains("ping(") {
        ToolProbe::ToolAsText
    } else {
        ToolProbe::NoToolCall
    }
}

/// One tiny non-streaming request with one `ping` tool. The only step that makes the model generate (a few tokens); the prompt is fixed, no personal data.
pub fn probe_tools(base_url: &str, model: &str) -> ToolProbe {
    let body = serde_json::json!({
        "model": model,
        "messages": [{"role": "user", "content": "Call the tool \"ping\" with message \"hello\". Reply with the tool call only, no text."}],
        "tools": [{"type": "function", "function": {"name": "ping", "description": "Returns pong. Call it when asked.", "parameters": {"type": "object", "properties": {"message": {"type": "string"}}, "required": ["message"]}}}],
        "tool_choice": "auto", "max_tokens": 512, "temperature": 0, "stream": false
    });
    let t0 = std::time::Instant::now();
    let r = agent(Duration::from_secs(90)).post(&format!("{}/chat/completions", base_url.trim_end_matches('/'))).header("content-type", "application/json").header("authorization", "Bearer local").send(body.to_string());
    match r {
        Err(_) => ToolProbe::Unreachable,
        Ok(mut r) => {
            let status = r.status().as_u16();
            let text = r.body_mut().read_to_string().unwrap_or_default();
            read_tool_probe(status, &serde_json::from_str(&text).unwrap_or(Value::Null), t0.elapsed().as_millis() as u64)
        }
    }
}

#[cfg(test)]
mod tool_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn the_probe_answer_is_told_apart() {
        let call = |args: Value| json!({"choices":[{"message":{"tool_calls":[{"function":{"name":"ping","arguments":args}}]}}]});
        assert_eq!(read_tool_probe(200, &call(json!("{\"message\":\"hello\"}")), 7), ToolProbe::Ok { ms: 7 });
        assert_eq!(read_tool_probe(200, &call(json!({"message":"hello"})), 7), ToolProbe::Ok { ms: 7 });
        assert_eq!(read_tool_probe(200, &call(json!("not json")), 7), ToolProbe::BadArguments);
        assert_eq!(read_tool_probe(200, &json!({"choices":[{"message":{"content":"I would call ping"}}]}), 1), ToolProbe::NoToolCall);
        assert_eq!(read_tool_probe(200, &json!({"choices":[{"message":{"content":"<tool_call>{\"name\": \"ping\"}</tool_call>"}}]}), 1), ToolProbe::ToolAsText);
        assert_eq!(read_tool_probe(500, &json!({}), 1), ToolProbe::Http { status: 500 });
        assert_eq!(read_tool_probe(200, &Value::Null, 1), ToolProbe::NoToolCall);
    }

    #[test]
    fn nothing_listening_is_unreachable() {
        assert_eq!(probe_tools("http://127.0.0.1:1/v1", "m"), ToolProbe::Unreachable);
    }
}
