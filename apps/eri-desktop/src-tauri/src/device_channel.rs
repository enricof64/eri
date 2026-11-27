//! The native device channel (computer use, phase 2). OFF by default.
//!
//! The app opens its OWN WebSocket to the server (`/assist/v1/desktop/ws`), separate from every web page, and registers the
//! `computer.*` tools it implements. The remote pages still have no IPC: nothing here is reachable from them.
//!
//! What this file does, and does not:
//!  - connects only when `computer_use` is true in `config.json` (the person edits it; phase 3 adds the switch in a native window)
//!    AND a device grant exists (minted by the server when the app signed in, only if the server also has the feature on);
//!  - authenticates with the grant's bearer token, never with the web cookies; the token lives in `device.json` (0600), is never logged;
//!  - answers `device_action` with the ONE harmless tool of this phase, `computer.device_info` (OS, architecture, app version);
//!    every other name gets `not_supported`. Files, commands, clipboard, screen: later phases, each behind an approval.
//!
//! Pure parts (grant parsing and storage, URL, hello, message handling) are unit-tested; `serve_once` is tested against a local
//! WebSocket server. The reconnect loop and the TLS wrapper are the only parts that need a real network.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::net::TcpStream;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::Url;
use tungstenite::{client, Message};

pub const WS_PATH: &str = "/assist/v1/desktop/ws";
const DEVICE_FILE: &str = "device.json";
/// The only tool of phase 2.
pub const TOOL_DEVICE_INFO: &str = "computer.device_info";
const TOOLS: [&str; 1] = [TOOL_DEVICE_INFO];
const READ_TICK: Duration = Duration::from_millis(1000);
const MAX_FRAME: usize = 256 * 1024;

#[derive(Serialize, Deserialize, Clone, PartialEq)]
pub struct Grant {
    pub id: String,
    pub token: String,
}

impl std::fmt::Debug for Grant {
    // the token never reaches a log through `{:?}`
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Grant({}, token hidden)", self.id)
    }
}

fn id_ok(s: &str) -> bool {
    s.len() == 16 && s.starts_with("dsk_") && s[4..].bytes().all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}

fn token_ok(s: &str) -> bool {
    s.len() == 50 && s.starts_with("sbdesk_") && s[7..].bytes().all(|c| c.is_ascii_alphanumeric() || c == b'_' || c == b'-')
}

/// The `device` object of the claim answer, if the server sent one and it has the exact shape.
pub fn parse_grant(claim_body: &str) -> Option<Grant> {
    let v: Value = serde_json::from_str(claim_body).ok()?;
    let d = v.get("device")?;
    let g = Grant { id: d.get("id")?.as_str()?.to_string(), token: d.get("token")?.as_str()?.to_string() };
    (id_ok(&g.id) && token_ok(&g.token)).then_some(g)
}

#[derive(Serialize, Deserialize)]
struct Stored {
    server: String,
    #[serde(flatten)]
    grant: Grant,
}

pub fn grant_path(config_path: &Path) -> PathBuf {
    config_path.with_file_name(DEVICE_FILE)
}

/// Stores the grant for this server (0600 on Unix). A grant of another server is replaced.
pub fn save_grant(config_path: &Path, server_origin: &str, g: &Grant) -> Result<(), String> {
    let path = grant_path(config_path);
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string(&Stored { server: server_origin.to_string(), grant: g.clone() }).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        let mut f = std::fs::OpenOptions::new().write(true).create(true).truncate(true).mode(0o600).open(&path).map_err(|e| e.to_string())?;
        f.write_all(text.as_bytes()).map_err(|e| e.to_string())
    }
    #[cfg(not(unix))]
    {
        std::fs::write(&path, text).map_err(|e| e.to_string())
    }
}

/// The grant, only if it was minted by THIS server and is well formed.
pub fn load_grant(config_path: &Path, server_origin: &str) -> Option<Grant> {
    let s: Stored = serde_json::from_str(&std::fs::read_to_string(grant_path(config_path)).ok()?).ok()?;
    (s.server == server_origin && id_ok(&s.grant.id) && token_ok(&s.grant.token)).then_some(s.grant)
}

/// `https://host` -> `wss://host/assist/v1/desktop/ws`, `http` -> `ws`.
pub fn ws_url(server: &Url) -> Result<Url, String> {
    let mut u = server.join(WS_PATH).map_err(|e| e.to_string())?;
    let scheme = match server.scheme() {
        "https" => "wss",
        "http" => "ws",
        s => return Err(format!("no WebSocket for {s}")),
    };
    u.set_scheme(scheme).map_err(|_| "scheme".to_string())?;
    Ok(u)
}

pub fn hello(enabled: bool, locked: bool) -> String {
    json!({
        "type": "hello",
        "platform": std::env::consts::OS,
        "version": env!("CARGO_PKG_VERSION"),
        "enabled": enabled,
        "locked": locked,
        "tools": TOOLS,
    })
    .to_string()
}

/// What the app does with one frame from the server. Pure: returns the frames to send back.
pub fn handle(frame: &str, locked: bool) -> Vec<String> {
    let Ok(v) = serde_json::from_str::<Value>(frame) else { return vec![] };
    match v.get("type").and_then(Value::as_str) {
        Some("device_action") => {
            let id = v.get("id").and_then(Value::as_str).unwrap_or_default();
            if id.is_empty() || id.len() > 128 {
                return vec![];
            }
            let name = v.get("name").and_then(Value::as_str).unwrap_or_default();
            let reply = if locked {
                json!({"type": "action_result", "id": id, "ok": false, "error": "device_locked"})
            } else if name == TOOL_DEVICE_INFO {
                json!({"type": "action_result", "id": id, "ok": true, "result": {
                    "os": std::env::consts::OS, "arch": std::env::consts::ARCH,
                    "app_version": env!("CARGO_PKG_VERSION"), "locked": locked}})
            } else {
                json!({"type": "action_result", "id": id, "ok": false, "error": "not_supported"})
            };
            vec![reply.to_string()]
        }
        // `cancel`, `welcome`, `pong`: nothing in flight in this phase
        _ => vec![],
    }
}

// ── the connection ──────────────────────────────────────────────────────────

trait Io: Read + Write + Send {
    fn set_tick(&self, d: Duration);
}

struct Plain(TcpStream);
impl Read for Plain {
    fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(b)
    }
}
impl Write for Plain {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.write(b)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.0.flush()
    }
}
impl Io for Plain {
    fn set_tick(&self, d: Duration) {
        let _ = self.0.set_read_timeout(Some(d));
    }
}

struct Tls(rustls::StreamOwned<rustls::ClientConnection, TcpStream>);
impl Read for Tls {
    fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(b)
    }
}
impl Write for Tls {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        self.0.write(b)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.0.flush()
    }
}
impl Io for Tls {
    fn set_tick(&self, d: Duration) {
        let _ = self.0.sock.set_read_timeout(Some(d));
    }
}

fn open(url: &Url) -> Result<Box<dyn Io>, String> {
    let host = url.host_str().ok_or("no host")?;
    let port = url.port_or_known_default().ok_or("no port")?;
    let tcp = TcpStream::connect((host, port)).map_err(|e| format!("connect: {e}"))?;
    tcp.set_nodelay(true).ok();
    if url.scheme() == "ws" {
        return Ok(Box::new(Plain(tcp)));
    }
    // the operating system's trust store, like the web view and the sign-in client
    use rustls_platform_verifier::BuilderVerifierExt;
    let cfg = rustls::ClientConfig::builder_with_provider(Arc::new(rustls::crypto::ring::default_provider()))
        .with_safe_default_protocol_versions()
        .map_err(|e| e.to_string())?
        .with_platform_verifier()
        .map_err(|e| e.to_string())?
        .with_no_client_auth();
    let name = rustls::pki_types::ServerName::try_from(host.to_string()).map_err(|e| e.to_string())?;
    let conn = rustls::ClientConnection::new(Arc::new(cfg), name).map_err(|e| e.to_string())?;
    Ok(Box::new(Tls(rustls::StreamOwned::new(conn, tcp))))
}

/// Why `serve_once` returned.
#[derive(Debug, PartialEq)]
pub enum End {
    /// The person turned it off (or the app is quitting): do not reconnect.
    Stopped,
    /// The server closed or refused (revoked token, feature off): reconnect later, slowly.
    Closed,
    /// Network trouble: reconnect with backoff.
    Failed(String),
}

fn timed_out(e: &tungstenite::Error) -> bool {
    matches!(e, tungstenite::Error::Io(io) if matches!(io.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut))
}

/// One connection, from the handshake to its end. `wanted()` is asked once per tick: false = hang up.
pub fn serve_once(url: &Url, token: &str, wanted: &dyn Fn() -> bool) -> End {
    let io = match open(url) {
        Ok(io) => io,
        Err(e) => return End::Failed(e),
    };
    let request = match tungstenite::client::IntoClientRequest::into_client_request(url.as_str()) {
        Ok(mut r) => {
            match format!("Bearer {token}").parse() {
                Ok(v) => {
                    r.headers_mut().insert("Authorization", v);
                }
                Err(_) => return End::Failed("bad token".into()),
            }
            r
        }
        Err(e) => return End::Failed(e.to_string()),
    };
    // the handshake itself must not hang forever
    io.set_tick(Duration::from_secs(15));
    let (mut ws, _resp) = match client(request, io) {
        Ok(ok) => ok,
        Err(tungstenite::HandshakeError::Failure(e)) => return if matches!(e, tungstenite::Error::Http(_)) { End::Closed } else { End::Failed(e.to_string()) },
        Err(e) => return End::Failed(e.to_string()),
    };
    ws.get_mut().set_tick(READ_TICK);
    if ws.send(Message::text(hello(true, false))).is_err() {
        return End::Failed("send hello".into());
    }
    loop {
        if !wanted() {
            let _ = ws.close(None);
            return End::Stopped;
        }
        match ws.read() {
            Ok(Message::Text(t)) => {
                if t.len() > MAX_FRAME {
                    return End::Closed;
                }
                for reply in handle(t.as_str(), false) {
                    if ws.send(Message::text(reply)).is_err() {
                        return End::Failed("send".into());
                    }
                }
            }
            Ok(Message::Close(_)) => return End::Closed,
            Ok(_) => {} // ping/pong/binary: tungstenite answers pings itself
            Err(e) if timed_out(&e) => {}
            Err(tungstenite::Error::ConnectionClosed | tungstenite::Error::AlreadyClosed) => return End::Closed,
            Err(e) => return End::Failed(e.to_string()),
        }
    }
}

pub fn backoff_s(failures: u32) -> u64 {
    (1u64 << failures.min(6)).min(60)
}

static RUN: AtomicU64 = AtomicU64::new(0);

/// Starts the reconnect loop on its own thread. `ctx()` gives (config path, server origin, computer_use) afresh each round;
/// calling `start` again supersedes the previous loop. Returns at once.
pub fn start<F>(ctx: F)
where
    F: Fn() -> (PathBuf, Option<Url>, bool) + Send + Sync + 'static,
{
    let me = RUN.fetch_add(1, Ordering::SeqCst) + 1;
    std::thread::spawn(move || {
        let mut failures = 0u32;
        while RUN.load(Ordering::SeqCst) == me {
            let (cfg_path, server, on) = ctx();
            let target = server.as_ref().and_then(|s| ws_url(s).ok().map(|u| (u, s.origin().ascii_serialization())));
            let grant = target.as_ref().and_then(|(_, origin)| load_grant(&cfg_path, origin));
            if let (true, Some((url, _)), Some(g)) = (on, target, grant) {
                let wanted = || RUN.load(Ordering::SeqCst) == me && ctx().2;
                match serve_once(&url, &g.token, &wanted) {
                    End::Stopped => {}
                    End::Closed => failures = failures.max(4),
                    End::Failed(e) => {
                        failures += 1;
                        eprintln!("device channel: {e}");
                    }
                }
            }
            // off, no grant or no server: look again in a while (the person may have signed in or flipped the switch)
            let wait = if on { backoff_s(failures) } else { 5 };
            for _ in 0..wait {
                if RUN.load(Ordering::SeqCst) != me {
                    return;
                }
                std::thread::sleep(Duration::from_secs(1));
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::TcpListener;

    const ID: &str = "dsk_0123456789ab";
    fn tok() -> String {
        format!("sbdesk_{}", "A".repeat(43))
    }

    #[test]
    fn grant_shapes_are_strict() {
        let ok = format!(r#"{{"cookies":[],"device":{{"id":"{ID}","token":"{}"}}}}"#, tok());
        assert_eq!(parse_grant(&ok).unwrap().id, ID);
        assert!(parse_grant(r#"{"cookies":[]}"#).is_none());
        for bad in [
            format!(r#"{{"device":{{"id":"dsk_XYZ","token":"{}"}}}}"#, tok()),
            format!(r#"{{"device":{{"id":"{ID}","token":"sbmcp_{}"}}}}"#, "A".repeat(43)),
            format!(r#"{{"device":{{"id":"{ID}","token":"sbdesk_short"}}}}"#),
            format!(r#"{{"device":{{"id":"{ID}","token":"sbdesk_{}!"}}}}"#, "A".repeat(42)),
            r#"{"device":"x"}"#.to_string(),
        ] {
            assert!(parse_grant(&bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn grant_is_per_server_private_and_never_in_debug() {
        let dir = std::env::temp_dir().join(format!("eri-dc-{}", std::process::id()));
        let cfg = dir.join("config.json");
        let g = Grant { id: ID.into(), token: tok() };
        save_grant(&cfg, "https://a.example.org", &g).unwrap();
        assert_eq!(load_grant(&cfg, "https://a.example.org"), Some(g.clone()));
        assert_eq!(load_grant(&cfg, "https://b.example.org"), None, "another server's grant is not used");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(grant_path(&cfg)).unwrap().permissions().mode() & 0o777, 0o600);
        }
        assert!(!format!("{g:?}").contains("sbdesk_"));
        std::fs::remove_file(grant_path(&cfg)).unwrap();
        assert_eq!(load_grant(&cfg, "https://a.example.org"), None);
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn urls() {
        assert_eq!(ws_url(&Url::parse("https://brain.example.org").unwrap()).unwrap().as_str(), "wss://brain.example.org/assist/v1/desktop/ws");
        assert_eq!(ws_url(&Url::parse("http://192.0.2.5:8769").unwrap()).unwrap().as_str(), "ws://192.0.2.5:8769/assist/v1/desktop/ws");
        assert!(ws_url(&Url::parse("file:///x").unwrap()).is_err());
    }

    #[test]
    fn hello_declares_only_known_tools() {
        let v: Value = serde_json::from_str(&hello(true, false)).unwrap();
        assert_eq!(v["tools"], json!([TOOL_DEVICE_INFO]));
        assert_eq!(v["enabled"], true);
    }

    #[test]
    fn handles_actions() {
        let r: Value = serde_json::from_str(&handle(r#"{"type":"device_action","id":"c1","name":"computer.device_info","args":{}}"#, false)[0]).unwrap();
        assert_eq!((r["id"].as_str(), r["ok"].as_bool()), (Some("c1"), Some(true)));
        assert!(r["result"].get("hostname").is_none(), "no machine name, no user name");
        // anything else is refused, whoever asks
        for name in ["computer.run_command", "computer.read_file", "rm", ""] {
            let f = format!(r#"{{"type":"device_action","id":"c2","name":"{name}","args":{{"cmd":"sudo"}}}}"#);
            let r: Value = serde_json::from_str(&handle(&f, false)[0]).unwrap();
            assert_eq!((r["ok"].as_bool(), r["error"].as_str()), (Some(false), Some("not_supported")));
        }
        let r: Value = serde_json::from_str(&handle(r#"{"type":"device_action","id":"c3","name":"computer.device_info"}"#, true)[0]).unwrap();
        assert_eq!(r["error"], "device_locked");
        assert!(handle(r#"{"type":"device_action","name":"computer.device_info"}"#, false).is_empty(), "no id: no answer");
        assert!(handle("not json", false).is_empty());
        assert!(handle(r#"{"type":"cancel","id":"c1"}"#, false).is_empty());
    }

    #[test]
    fn backoff_is_capped() {
        assert_eq!((backoff_s(0), backoff_s(3), backoff_s(6), backoff_s(50)), (1, 8, 60, 60));
    }

    /// A local server that checks the Authorization header, reads the hello, sends one action and expects the answer.
    #[test]
    fn round_trip_with_a_local_server() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let t = tok();
        let t2 = t.clone();
        let server = std::thread::spawn(move || {
            let (s, _) = l.accept().unwrap();
            let seen = std::sync::Mutex::new(String::new());
            let mut ws = tungstenite::accept_hdr(s, |req: &tungstenite::handshake::server::Request, resp| {
                *seen.lock().unwrap() = req.headers().get("authorization").map(|v| v.to_str().unwrap().to_string()).unwrap_or_default();
                assert!(req.headers().get("cookie").is_none(), "the web cookies never go on this channel");
                Ok(resp)
            })
            .unwrap();
            assert_eq!(*seen.lock().unwrap(), format!("Bearer {t2}"));
            let hello: Value = serde_json::from_str(ws.read().unwrap().to_text().unwrap()).unwrap();
            assert_eq!(hello["type"], "hello");
            ws.send(Message::text(r#"{"type":"device_action","id":"a1","name":"computer.device_info","args":{}}"#)).unwrap();
            let res: Value = serde_json::from_str(ws.read().unwrap().to_text().unwrap()).unwrap();
            assert_eq!((res["id"].as_str(), res["ok"].as_bool()), (Some("a1"), Some(true)));
            ws.close(None).unwrap();
            let _ = ws.flush();
        });
        let url = Url::parse(&format!("ws://127.0.0.1:{port}/assist/v1/desktop/ws")).unwrap();
        assert_eq!(serve_once(&url, &t, &|| true), End::Closed);
        server.join().unwrap();
    }

    #[test]
    fn hangs_up_when_switched_off() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let server = std::thread::spawn(move || {
            let (s, _) = l.accept().unwrap();
            let mut ws = tungstenite::accept(s).unwrap();
            let _ = ws.read(); // hello
            let _ = ws.read(); // the client's close
        });
        let url = Url::parse(&format!("ws://127.0.0.1:{port}/x")).unwrap();
        let n = std::sync::atomic::AtomicU32::new(0);
        let wanted = || n.fetch_add(1, Ordering::SeqCst) < 1;
        assert_eq!(serve_once(&url, &tok(), &wanted), End::Stopped);
        let _ = server.join();
    }

    #[test]
    fn a_refused_handshake_is_closed_not_failed() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        std::thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            let mut b = [0u8; 2048];
            let _ = s.read(&mut b);
            let _ = s.write_all(b"HTTP/1.1 403 Forbidden\r\ncontent-length: 0\r\nconnection: close\r\n\r\n");
        });
        let url = Url::parse(&format!("ws://127.0.0.1:{port}/x")).unwrap();
        assert_eq!(serve_once(&url, &tok(), &|| true), End::Closed);
    }
}
