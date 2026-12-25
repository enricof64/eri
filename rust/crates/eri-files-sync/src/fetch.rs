// SPDX-License-Identifier: MPL-2.0
//! One item's bytes into one file: streamed, hashed while written, verified against the index (BLAKE3 and
//! size), fsynced, installed with one atomic rename. A cut or a mismatch leaves no destination change and
//! no `.eri-part` behind. This is the body of a File Provider `fetchContents`.

use eri_sync_core::transport::{TErr, Transport};
use eri_sync_core::types::{Hash, RItem};
use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};

struct HashingWriter<W: Write> {
    inner: W,
    h: blake3::Hasher,
    n: u64,
}

impl<W: Write> Write for HashingWriter<W> {
    fn write(&mut self, b: &[u8]) -> std::io::Result<usize> {
        let k = self.inner.write(b)?;
        self.h.update(&b[..k]);
        self.n += k as u64;
        Ok(k)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

#[derive(Debug, PartialEq, Eq)]
pub enum FetchErr {
    /// The bytes served are not the bytes the index describes (the item changed meanwhile): refresh and retry.
    Changed,
    Transport(TErr),
    Io(String),
}

/// A part file of its own for each fetch: two fetches to one target (two threads, two processes) never write the same bytes.
/// The name still ends in `.eri-part`, so every tool that skips staging files skips it.
pub fn part_path(dest: &Path) -> PathBuf {
    use std::sync::atomic::{AtomicU64, Ordering};
    static SEQ: AtomicU64 = AtomicU64::new(0);
    let mut n = dest
        .file_name()
        .map(|s| s.to_os_string())
        .unwrap_or_default();
    n.push(format!(
        ".{}-{}.eri-part",
        std::process::id(),
        SEQ.fetch_add(1, Ordering::Relaxed)
    ));
    dest.with_file_name(n)
}

/// Returns the verified hash of the installed file.
pub fn fetch_to(t: &mut dyn Transport, it: &RItem, dest: &Path) -> Result<Hash, FetchErr> {
    let part = part_path(dest);
    let io = |e: std::io::Error| FetchErr::Io(e.to_string());
    let f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&part)
        .map_err(io)?;
    let mut w = HashingWriter {
        inner: f,
        h: blake3::Hasher::new(),
        n: 0,
    };
    let res = t.get(&it.id, &mut w);
    let outcome = match res {
        Err(e) => Err(FetchErr::Transport(e)),
        Ok(()) => {
            let got = Hash(*w.h.finalize().as_bytes());
            if w.n != it.size || it.hash.is_some_and(|h| h != got) {
                Err(FetchErr::Changed)
            } else {
                w.inner.sync_all().map_err(io).map(|_| got)
            }
        }
    };
    match outcome {
        Ok(h) => match std::fs::rename(&part, dest) {
            Ok(()) => Ok(h),
            Err(e) => {
                let _ = std::fs::remove_file(&part);
                Err(io(e))
            }
        },
        Err(e) => {
            let _ = std::fs::remove_file(&part);
            Err(e)
        }
    }
}
