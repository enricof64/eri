// SPDX-License-Identifier: MPL-2.0
//! The container health check. The one place in the PIM code that opens a socket: loopback only, to the service's own API listener
//! (the PIM lint `no_send_paths` allows this file, and only this file, to name `TcpStream::connect`).

use eri_config::Env;
use std::io::{Read, Write};
use std::time::Duration;

/// `eri-pim health`: the image has no shell and no curl, so the binary asks its own API listener for `/health` (loopback, the port of
/// `ERI_PIM_API_LISTEN`). Exit 0 only on a `200`; the mirror lag and the database make `/health` answer `503` when they are bad.
pub fn run() -> Result<u8, String> {
    let listen = eri_config::get_or(&Env, "ERI_PIM_API_LISTEN", "127.0.0.1:8800");
    let port = listen.rsplit(':').next().unwrap_or("8800");
    let mut s =
        std::net::TcpStream::connect(format!("127.0.0.1:{port}")).map_err(|e| e.to_string())?;
    s.set_read_timeout(Some(Duration::from_secs(2))).ok();
    s.write_all(b"GET /health HTTP/1.0\r\n\r\n")
        .map_err(|e| e.to_string())?;
    let mut out = String::new();
    s.read_to_string(&mut out).map_err(|e| e.to_string())?;
    if out.starts_with("HTTP/1.0 200") || out.starts_with("HTTP/1.1 200") {
        Ok(0)
    } else {
        Err("unhealthy".into())
    }
}
