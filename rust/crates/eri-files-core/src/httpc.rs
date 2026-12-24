// SPDX-License-Identifier: MPL-2.0
//! A small blocking HTTP/1.1 client for the SERVICES OF THE SAME INSTALLATION that the pipeline
//! talks to (`ocr-proxy`, the LiteLLM proxy, `eri-brain-api`).
//!
//! Deliberately tiny and `std` only: plain `http://` on an internal network, `Connection: close`,
//! `Content-Length` or chunked bodies, a body cap, timeouts. No TLS and no redirects: the URLs come
//! from the operator's configuration (never from a user), and a service that needs TLS sits behind
//! the installation's reverse proxy. `https://` is refused with a clear message instead of silently
//! downgraded.

use std::io::{Read, Write};
use std::net::{TcpStream, ToSocketAddrs};
use std::time::Duration;

#[derive(Debug)]
pub struct Resp {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

impl Resp {
    pub fn header(&self, name: &str) -> Option<&str> {
        self.headers
            .iter()
            .find(|(k, _)| k.eq_ignore_ascii_case(name))
            .map(|(_, v)| v.as_str())
    }

    pub fn text(&self) -> String {
        String::from_utf8_lossy(&self.body).into_owned()
    }
}

struct Url {
    host: String,
    port: u16,
    target: String,
}

fn parse_url(url: &str) -> Result<Url, String> {
    if url.starts_with("https://") {
        return Err("https is not supported by the internal client (use http inside the installation network)".into());
    }
    let rest = url
        .strip_prefix("http://")
        .ok_or("only http:// URLs are supported")?;
    let (hostport, path) = match rest.find('/') {
        Some(i) => (&rest[..i], &rest[i..]),
        None => (rest, "/"),
    };
    if hostport.is_empty() || hostport.contains('@') {
        return Err("malformed URL".into());
    }
    let (host, port) = match hostport.rsplit_once(':') {
        Some((h, p)) => (h.to_owned(), p.parse::<u16>().map_err(|_| "bad port")?),
        None => (hostport.to_owned(), 80),
    };
    Ok(Url {
        host,
        port,
        target: path.to_owned(),
    })
}

/// One request. `headers` must not contain Host, Content-Length or Connection (set here).
pub fn request(
    method: &str,
    url: &str,
    headers: &[(&str, &str)],
    body: &[u8],
    timeout: Duration,
    max_body: usize,
) -> Result<Resp, String> {
    let mut r = body;
    request_reader(
        method,
        url,
        headers,
        (&mut r, body.len() as u64),
        (timeout, timeout),
        max_body,
    )
}

/// Like [`request`], with the body read from `body.0` (exactly `body.1` bytes) in pieces: a big file goes from disk to the socket
/// without being held in memory. `timeouts` = (connect and each write, each read): a service that takes minutes to scan the body
/// gets a long read timeout, while a hung one is still dropped after the short write timeout. A service that answers and closes
/// before the whole body went out (a size limit, for instance) still has its answer read.
pub fn request_reader(
    method: &str,
    url: &str,
    headers: &[(&str, &str)],
    (body, body_len): (&mut dyn Read, u64),
    (timeout, read_timeout): (Duration, Duration),
    max_body: usize,
) -> Result<Resp, String> {
    let u = parse_url(url)?;
    let addr = (u.host.as_str(), u.port)
        .to_socket_addrs()
        .map_err(|e| format!("resolve: {e}"))?
        .next()
        .ok_or("no address")?;
    let mut s = TcpStream::connect_timeout(&addr, timeout).map_err(|e| format!("connect: {e}"))?;
    s.set_read_timeout(Some(read_timeout)).ok();
    s.set_write_timeout(Some(timeout)).ok();
    let mut head = format!(
        "{method} {} HTTP/1.1\r\nHost: {}:{}\r\nConnection: close\r\nContent-Length: {body_len}\r\nUser-Agent: eri-files\r\n",
        u.target, u.host, u.port,
    );
    for (k, v) in headers {
        if k.contains(['\r', '\n']) || v.contains(['\r', '\n']) {
            return Err("bad header".into());
        }
        head.push_str(&format!("{k}: {v}\r\n"));
    }
    head.push_str("\r\n");
    s.write_all(head.as_bytes())
        .map_err(|e| format!("send: {e}"))?;
    let mut sent = 0_u64;
    let mut piece = vec![0_u8; 64 * 1024];
    let mut send_err = None;
    while sent < body_len {
        let want = piece.len().min((body_len - sent) as usize);
        let n = match body.read(&mut piece[..want]) {
            Ok(0) => return Err("send: the body ended early".into()),
            Ok(n) => n,
            Err(e) => return Err(format!("send: {e}")),
        };
        if let Err(e) = s.write_all(&piece[..n]) {
            // the peer may have answered and closed already: read that answer below instead of reporting a broken pipe
            send_err = Some(format!("send: {e}"));
            break;
        }
        sent += n as u64;
    }
    let mut raw = Vec::new();
    let mut buf = [0_u8; 16 * 1024];
    let (mut status, mut hdrs, mut body_start) = (0_u16, Vec::new(), 0_usize);
    loop {
        let n = match s.read(&mut buf) {
            Ok(n) => n,
            // a peer that answered before the whole body went out may reset the connection after its answer: keep the answer
            Err(_) if body_start > 0 && send_err.is_some() => break,
            Err(e) => return Err(send_err.unwrap_or_else(|| format!("read: {e}"))),
        };
        if n == 0 {
            break;
        }
        raw.extend_from_slice(&buf[..n]);
        if raw.len() > max_body + 64 * 1024 {
            return Err("response too large".into());
        }
        if body_start == 0
            && let Some(i) = find(&raw, b"\r\n\r\n")
        {
            let text = String::from_utf8_lossy(&raw[..i]).into_owned();
            let mut lines = text.split("\r\n");
            let first = lines.next().unwrap_or("");
            status = first
                .split_whitespace()
                .nth(1)
                .and_then(|c| c.parse().ok())
                .ok_or("bad status line")?;
            for l in lines {
                if let Some((k, v)) = l.split_once(':') {
                    hdrs.push((k.trim().to_owned(), v.trim().to_owned()));
                }
            }
            body_start = i + 4;
        }
    }
    if body_start == 0 {
        return Err(send_err.unwrap_or_else(|| "no response".into()));
    }
    let rest = &raw[body_start..];
    let chunked = hdrs.iter().any(|(k, v)| {
        k.eq_ignore_ascii_case("transfer-encoding") && v.to_ascii_lowercase().contains("chunked")
    });
    let body = if chunked {
        dechunk(rest)?
    } else {
        rest.to_vec()
    };
    if body.len() > max_body {
        return Err("response too large".into());
    }
    Ok(Resp {
        status,
        headers: hdrs,
        body,
    })
}

fn find(h: &[u8], n: &[u8]) -> Option<usize> {
    h.windows(n.len()).position(|w| w == n)
}

fn dechunk(mut b: &[u8]) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    loop {
        let i = find(b, b"\r\n").ok_or("bad chunk")?;
        let size = usize::from_str_radix(
            String::from_utf8_lossy(&b[..i])
                .split(';')
                .next()
                .unwrap_or("")
                .trim(),
            16,
        )
        .map_err(|_| "bad chunk size")?;
        b = &b[i + 2..];
        if size == 0 {
            return Ok(out);
        }
        if b.len() < size + 2 {
            return Err("truncated chunk".into());
        }
        out.extend_from_slice(&b[..size]);
        b = &b[size + 2..];
    }
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    use std::net::TcpListener;

    /// A loopback server that answers every request with `reply` (raw bytes) and records the request.
    pub(crate) fn serve_once(reply: Vec<u8>) -> (String, std::thread::JoinHandle<Vec<u8>>) {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", l.local_addr().unwrap());
        let h = std::thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            let mut req = Vec::new();
            let mut buf = [0_u8; 4096];
            loop {
                let n = s.read(&mut buf).unwrap();
                req.extend_from_slice(&buf[..n]);
                if let Some(i) = find(&req, b"\r\n\r\n") {
                    let head = String::from_utf8_lossy(&req[..i]).to_ascii_lowercase();
                    let cl = head
                        .lines()
                        .find_map(|l| l.strip_prefix("content-length:"))
                        .and_then(|v| v.trim().parse::<usize>().ok())
                        .unwrap_or(0);
                    if req.len() >= i + 4 + cl {
                        break;
                    }
                }
                if n == 0 {
                    break;
                }
            }
            s.write_all(&reply).unwrap();
            req
        });
        (url, h)
    }

    #[test]
    fn a_body_is_sent_from_a_reader_in_pieces() {
        let data: Vec<u8> = (0..300_000_u32).map(|i| (i % 251) as u8).collect();
        let (url, h) = serve_once(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok".to_vec());
        let mut r = std::io::Cursor::new(data.clone());
        let resp = request_reader(
            "POST",
            &url,
            &[("X-A", "b")],
            (&mut r, data.len() as u64),
            (Duration::from_secs(5), Duration::from_secs(5)),
            1 << 20,
        )
        .unwrap();
        assert_eq!((resp.status, resp.text().as_str()), (200, "ok"));
        let req = h.join().unwrap();
        let i = find(&req, b"\r\n\r\n").unwrap();
        assert!(String::from_utf8_lossy(&req[..i]).contains("Content-Length: 300000"));
        assert_eq!(&req[i + 4..], &data[..]);
        // a reader that ends before its announced length is an error, not a short request
        let (url, _h) = serve_once(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n".to_vec());
        let mut short = std::io::Cursor::new(vec![0_u8; 10]);
        assert!(
            request_reader(
                "POST",
                &url,
                &[],
                (&mut short, 20),
                (Duration::from_secs(2), Duration::from_secs(2)),
                10
            )
            .is_err()
        );
    }

    #[test]
    fn an_answer_that_comes_before_the_end_of_a_big_body_is_still_read() {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        let url = format!("http://{}", l.local_addr().unwrap());
        let h = std::thread::spawn(move || {
            let (mut s, _) = l.accept().unwrap();
            let mut buf = [0_u8; 4096];
            let _ = s.read(&mut buf);
            s.write_all(b"HTTP/1.1 413 Too Large\r\nContent-Length: 3\r\n\r\nbig")
                .unwrap();
            // stop reading: the client's body backs up until its write times out; then close with data unread
            std::thread::sleep(Duration::from_millis(1800));
        });
        let mut body = std::io::repeat(7).take(64 * 1024 * 1024);
        let r = request_reader(
            "POST",
            &url,
            &[],
            (&mut body, 64 * 1024 * 1024),
            (Duration::from_millis(600), Duration::from_millis(600)),
            1 << 20,
        )
        .unwrap();
        assert_eq!((r.status, r.text().as_str()), (413, "big"));
        h.join().unwrap();
    }

    #[test]
    fn content_length_chunked_and_refusals() {
        let (url, h) =
            serve_once(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-A: b\r\n\r\nhello".to_vec());
        let r = request(
            "POST",
            &format!("{url}/ocr?x=1"),
            &[("X-Filename", "a.png")],
            b"data",
            Duration::from_secs(5),
            1 << 20,
        )
        .unwrap();
        assert_eq!(
            (r.status, r.text().as_str(), r.header("x-a")),
            (200, "hello", Some("b"))
        );
        let req = String::from_utf8(h.join().unwrap()).unwrap();
        assert!(
            req.starts_with("POST /ocr?x=1 HTTP/1.1")
                && req.contains("X-Filename: a.png")
                && req.ends_with("data")
        );
        let (url, h) = serve_once(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n".to_vec());
        let r = request("GET", &url, &[], b"", Duration::from_secs(5), 1 << 20).unwrap();
        assert_eq!(r.text(), "abcde");
        h.join().unwrap();
        assert!(
            request(
                "GET",
                "https://x.example/",
                &[],
                b"",
                Duration::from_secs(1),
                10
            )
            .is_err()
        );
        let (url, h) = serve_once(b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\n0123456789012345678901234567890123456789012345678".to_vec());
        assert!(
            request("GET", &url, &[], b"", Duration::from_secs(5), 10).is_err(),
            "body cap"
        );
        h.join().unwrap();
    }
}
