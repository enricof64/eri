// SPDX-License-Identifier: MPL-2.0
//! Behaviour that is about time and processes, not about a single answer:
//! slow clients (the slow-loris tests of test_sandbox_boundary.py), the
//! connection cap, SIGTERM, `--health`, and a configuration that must not start.

use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

use eri_docker_proxy::config::Config;
use eri_docker_proxy::server::Proxy;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{UnixListener, UnixStream};

const BIN: &str = env!("CARGO_BIN_EXE_eri-docker-proxy");

fn tempdir(name: &str) -> String {
    let d = std::env::temp_dir().join(format!("eri-dp-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(&d).unwrap();
    d.to_string_lossy().into_owned()
}

/// A daemon that answers every request with 200 `{}`.
async fn ok_daemon(path: &str) {
    let l = UnixListener::bind(path).unwrap();
    tokio::spawn(async move {
        while let Ok((mut s, _)) = l.accept().await {
            tokio::spawn(async move {
                let mut buf = vec![0u8; 4096];
                let mut got = Vec::new();
                while !got.windows(4).any(|w| w == b"\r\n\r\n") {
                    match s.read(&mut buf).await {
                        Ok(0) | Err(_) => return,
                        Ok(n) => got.extend_from_slice(&buf[..n]),
                    }
                }
                let _ = s
                    .write_all(
                        b"HTTP/1.1 200 X\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}",
                    )
                    .await;
            });
        }
    });
}

async fn serve(cfg: Config, front: &str) {
    let proxy = Proxy::new(cfg);
    let l = UnixListener::bind(front).unwrap();
    tokio::spawn(async move {
        while let Ok((s, _)) = l.accept().await {
            tokio::spawn(proxy.clone().handle(s));
        }
    });
}

async fn request(front: &str, raw: &[u8]) -> Vec<u8> {
    let mut c = UnixStream::connect(front).await.unwrap();
    c.write_all(raw).await.unwrap();
    let mut out = Vec::new();
    let _ = c.read_to_end(&mut out).await;
    out
}

fn status(resp: &[u8]) -> u16 {
    std::str::from_utf8(&resp[9..12]).unwrap().parse().unwrap()
}

fn cfg(dir: &str) -> Config {
    Config {
        images: vec!["code-sandbox:latest".into()],
        bind_roots: vec![dir.into()],
        upstream: format!("{dir}/up.sock"),
        ..Config::default()
    }
}

#[tokio::test(flavor = "current_thread")]
async fn slowloris_connections_are_evicted_and_the_slots_free_up() {
    let dir = tempdir("loris");
    ok_daemon(&format!("{dir}/up.sock")).await;
    let front = format!("{dir}/front.sock");
    let c = Config {
        max_connections: 4,
        head_timeout: 0.3,
        body_timeout: 0.3,
        request_timeout: 1.0,
        ..cfg(&dir)
    };
    serve(c, &front).await;
    let mut loris = Vec::new();
    for _ in 0..4 {
        let mut s = UnixStream::connect(&front).await.unwrap();
        s.write_all(b"GET /v1.47/_ping HTTP/1.1\r\nHost: dock")
            .await
            .unwrap(); // head never completed
        loris.push(s);
    }
    tokio::time::sleep(Duration::from_millis(50)).await;
    let front2 = front.clone();
    let legit = tokio::spawn(async move {
        request(
            &front2,
            b"GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\n\r\n",
        )
        .await
    });
    tokio::time::sleep(Duration::from_millis(50)).await;
    assert!(
        !legit.is_finished(),
        "a slot was free while four clients held them"
    );
    let resp = tokio::time::timeout(Duration::from_secs(3), legit)
        .await
        .unwrap()
        .unwrap();
    assert_eq!(status(&resp), 200);
    for mut s in loris {
        let mut out = Vec::new();
        tokio::time::timeout(Duration::from_secs(3), s.read_to_end(&mut out))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(status(&out), 408);
        assert!(out.ends_with(b"request head not received in time\"}"));
    }
}

#[tokio::test(flavor = "current_thread")]
async fn slow_body_gets_408() {
    let dir = tempdir("slowbody");
    let front = format!("{dir}/front.sock");
    serve(
        Config {
            body_timeout: 0.3,
            request_timeout: 2.0,
            ..cfg(&dir)
        },
        &front,
    )
    .await;
    let mut s = UnixStream::connect(&front).await.unwrap();
    s.write_all(b"POST /v1.47/containers/create?name=eri-code-x-1 HTTP/1.1\r\nHost: docker\r\nContent-Length: 5000\r\n\r\n{").await.unwrap();
    let mut out = Vec::new();
    tokio::time::timeout(Duration::from_secs(3), s.read_to_end(&mut out))
        .await
        .unwrap()
        .unwrap();
    assert_eq!(status(&out), 408);
    assert!(out.ends_with(b"request body not received in time\"}"));
}

#[tokio::test(flavor = "current_thread")]
async fn drip_feed_is_bounded_by_the_total_deadline() {
    let dir = tempdir("drip");
    let front = format!("{dir}/front.sock");
    serve(
        Config {
            head_timeout: 5.0,
            body_timeout: 5.0,
            request_timeout: 1.0,
            ..cfg(&dir)
        },
        &front,
    )
    .await;
    let mut s = UnixStream::connect(&front).await.unwrap();
    let raw = b"GET /v1.47/_ping HTTP/1.1\r\nHost: docker\r\n";
    let start = Instant::now();
    for b in raw {
        if start.elapsed() > Duration::from_millis(700) {
            break;
        }
        if s.write_all(&[*b]).await.is_err() {
            break;
        }
        tokio::time::sleep(Duration::from_millis(30)).await;
    }
    let mut out = Vec::new();
    tokio::time::timeout(Duration::from_secs(3), s.read_to_end(&mut out))
        .await
        .unwrap()
        .unwrap();
    assert_eq!(status(&out), 408);
    assert!(out.ends_with(b"request not completed in time\"}"));
}

fn isolated_env(dir: &str) -> Vec<(&'static str, String)> {
    vec![
        ("DOCKER_PROXY_ISOLATED", "1".into()),
        (
            "DOCKER_PROXY_IMAGES",
            format!("registry.example/x@sha256:{}", "a".repeat(64)),
        ),
        ("DOCKER_PROXY_PINNED_ARGV", "python -m worker".into()),
        ("DOCKER_PROXY_LISTEN", format!("unix://{dir}/front.sock")),
        ("DOCKER_PROXY_UPSTREAM", format!("{dir}/up.sock")),
        ("DOCKER_PROXY_SOCKET_MODE", "600".into()),
    ]
}

fn wait_for(path: &str) {
    let t = Instant::now();
    while !std::path::Path::new(path).exists() {
        assert!(
            t.elapsed() < Duration::from_secs(5),
            "the socket never appeared"
        );
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A failed assertion must not leave a proxy running (it would hold the test's pipes).
struct KillOnDrop(std::process::Child);

impl Drop for KillOnDrop {
    fn drop(&mut self) {
        let _ = self.0.kill();
        let _ = self.0.wait();
    }
}

#[test]
fn sigterm_stops_the_proxy_quickly_and_cleanly() {
    let dir = tempdir("sigterm");
    let mut guard = KillOnDrop(
        Command::new(BIN)
            .envs(isolated_env(&dir))
            .stdout(Stdio::piped())
            .spawn()
            .unwrap(),
    );
    let child = &mut guard.0;
    let sock = format!("{dir}/front.sock");
    wait_for(&sock);
    use std::os::unix::fs::PermissionsExt;
    assert_eq!(
        std::fs::metadata(&sock).unwrap().permissions().mode() & 0o777,
        0o600
    );
    let health = Command::new(BIN)
        .arg("--health")
        .env("DOCKER_PROXY_LISTEN", format!("unix://{sock}"))
        .status()
        .unwrap();
    assert!(health.success(), "--health while serving");
    let t = Instant::now();
    // the shell's own `kill`: no extra package, no unsafe signal call here
    let kill = format!("kill -TERM {}", child.id());
    assert!(
        Command::new("sh")
            .args(["-c", &kill])
            .status()
            .unwrap()
            .success()
    );
    let code = loop {
        if let Some(st) = child.try_wait().unwrap() {
            break st;
        }
        assert!(
            t.elapsed() < Duration::from_secs(3),
            "still running 3 s after SIGTERM"
        );
        std::thread::sleep(Duration::from_millis(20));
    };
    assert!(code.success(), "exit status {code:?}");
    let mut out = String::new();
    std::io::Read::read_to_string(child.stdout.as_mut().unwrap(), &mut out).unwrap();
    assert!(
        out.contains("\"msg\":\"docker-proxy listening\"")
            && out.contains("\"msg\":\"docker-proxy stopped\""),
        "{out}"
    );
    let health = Command::new(BIN)
        .arg("--health")
        .env("DOCKER_PROXY_LISTEN", format!("unix://{sock}"))
        .status()
        .unwrap();
    assert!(!health.success(), "--health after the stop");
}

#[test]
fn an_unsafe_configuration_does_not_start() {
    let dir = tempdir("unsafe");
    let mut env = isolated_env(&dir);
    env.retain(|(k, _)| *k != "DOCKER_PROXY_PINNED_ARGV");
    let out = Command::new(BIN).envs(env).output().unwrap();
    assert_eq!(out.status.code(), Some(2));
    let text = String::from_utf8_lossy(&out.stdout);
    assert!(
        text.contains("isolated mode needs DOCKER_PROXY_PINNED_ARGV"),
        "{text}"
    );
    assert!(!std::path::Path::new(&format!("{dir}/front.sock")).exists());
}
