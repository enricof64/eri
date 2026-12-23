// SPDX-License-Identifier: MPL-2.0
//! A bundle as a streamed ZIP, built on a dedicated thread and handed to the response through a small bounded channel (so memory
//! does not grow with the archive). "Stored" mode: no compression, so no ratio to abuse and no CPU to burn. Entry names come from the
//! manifest, which the reader has already validated (no `..`, no absolute path, no backslash, no control character).

use crate::bundle::Bundle;
use bytes::Bytes;
use std::io::Write;
use tokio::sync::mpsc;
use zip::write::{SimpleFileOptions, ZipWriter};

struct Chan {
    tx: mpsc::Sender<std::io::Result<Bytes>>,
    buf: Vec<u8>,
}

impl Chan {
    fn flush_buf(&mut self) -> std::io::Result<()> {
        if self.buf.is_empty() {
            return Ok(());
        }
        let b = Bytes::from(std::mem::take(&mut self.buf));
        // the receiver is gone when the client went away: stop building
        self.tx
            .blocking_send(Ok(b))
            .map_err(|_| std::io::Error::new(std::io::ErrorKind::BrokenPipe, "client gone"))
    }
}

impl Write for Chan {
    fn write(&mut self, data: &[u8]) -> std::io::Result<usize> {
        self.buf.extend_from_slice(data);
        if self.buf.len() >= 64 * 1024 {
            self.flush_buf()?;
        }
        Ok(data.len())
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.flush_buf()
    }
}

fn build(b: &Bundle, tx: mpsc::Sender<std::io::Result<Bytes>>) -> Result<(), String> {
    let mut z = ZipWriter::new_stream(Chan {
        tx,
        buf: Vec::new(),
    });
    let opt = SimpleFileOptions::default()
        .compression_method(zip::CompressionMethod::Stored)
        .large_file(true);
    for e in &b.m.entries {
        let mut f = b.open_blob(e).map_err(|e| e.to_string())?;
        z.start_file(e.path.as_str(), opt)
            .map_err(|e| e.to_string())?;
        std::io::copy(&mut std::io::Read::take(&mut f, e.size), &mut z)
            .map_err(|e| e.to_string())?;
    }
    let mut c = z.finish().map_err(|e| e.to_string())?;
    c.flush().map_err(|e| e.to_string())
}

/// Start the archive. `hold` is dropped when the thread ends (a permit of the concurrency limit).
pub fn start<H: Send + 'static>(b: Bundle, hold: H) -> mpsc::Receiver<std::io::Result<Bytes>> {
    let (tx, rx) = mpsc::channel(4);
    std::thread::spawn(move || {
        let _hold = hold;
        let t2 = tx.clone();
        if let Err(e) = build(&b, tx) {
            // a failure after the first byte can only be shown as a broken download
            let _ = t2.blocking_send(Err(std::io::Error::other(e)));
        }
    });
    rx
}
