// SPDX-License-Identifier: MPL-2.0
//! The audit log (spec 992.9): append-only JSONL, one line per call (refusals included), each line carrying the
//! BLAKE3 of the previous one. A line is written and synced BEFORE the response is sent; when it cannot be
//! written the request fails. The first line chains from the hash of the policy.

use serde_json::{Value, json};
use std::fs::{File, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::Path;
use std::sync::Mutex;

struct Tail {
    file: File,
    seq: u64,
    prev: String,
}

pub struct Audit {
    tail: Mutex<Tail>,
    broken: std::sync::atomic::AtomicBool,
}

pub struct Rec<'a> {
    pub peer: &'a str,
    pub sid: &'a str,
    pub action: &'a str,
    pub root: &'a str,
    pub path: &'a str,
    pub result: &'a str,
    pub bytes: u64,
}

fn now_secs() -> u64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs())
}

/// The last non-empty line of the file (at most the last 64 KiB are read).
fn last_line(f: &mut File) -> io::Result<Option<String>> {
    let len = f.metadata()?.len();
    let from = len.saturating_sub(64 * 1024);
    f.seek(SeekFrom::Start(from))?;
    let mut buf = Vec::new();
    f.take(64 * 1024).read_to_end(&mut buf)?;
    let text = String::from_utf8_lossy(&buf);
    Ok(text
        .lines()
        .rev()
        .find(|l| !l.trim().is_empty())
        .map(str::to_owned))
}

impl Audit {
    /// Open (creating) the log and continue its chain; a `start` line records the policy hash.
    pub fn open(path: &Path, policy_hash: &str) -> io::Result<Audit> {
        let mut file = OpenOptions::new()
            .create(true)
            .read(true)
            .append(true)
            .open(path)?;
        let (seq, prev) = match last_line(&mut file)? {
            Some(l) => {
                let v: Value = serde_json::from_str(&l).map_err(|e| {
                    io::Error::new(
                        io::ErrorKind::InvalidData,
                        format!("audit tail is not JSON: {e}"),
                    )
                })?;
                (
                    v.get("seq").and_then(Value::as_u64).unwrap_or(0),
                    blake3::hash(l.as_bytes()).to_hex().to_string(),
                )
            }
            None => (0, policy_hash.to_owned()),
        };
        let a = Audit {
            tail: Mutex::new(Tail { file, seq, prev }),
            broken: std::sync::atomic::AtomicBool::new(false),
        };
        a.log(&Rec {
            peer: "-",
            sid: "-",
            action: "start",
            root: "",
            path: policy_hash,
            result: "ok",
            bytes: 0,
        })?;
        Ok(a)
    }

    /// Make every later `log` fail (what a full disk does): lets a test prove the helper then serves nothing.
    #[doc(hidden)]
    pub fn break_for_test(&self) {
        self.broken.store(true, std::sync::atomic::Ordering::SeqCst);
    }

    pub fn log(&self, r: &Rec<'_>) -> io::Result<()> {
        if self.broken.load(std::sync::atomic::Ordering::SeqCst) {
            return Err(io::Error::other("audit log is broken (test)"));
        }
        let mut t = self
            .tail
            .lock()
            .map_err(|_| io::Error::other("audit lock poisoned"))?;
        let seq = t.seq + 1;
        let line =
            json!({"seq": seq, "ts": now_secs(), "peer": r.peer, "sid": r.sid, "action": r.action,
            "root": r.root, "path": r.path, "result": r.result, "bytes": r.bytes, "prev": t.prev})
            .to_string();
        let mut out = line.clone().into_bytes();
        out.push(b'\n');
        t.file.write_all(&out)?;
        t.file.sync_data()?;
        t.seq = seq;
        t.prev = blake3::hash(line.as_bytes()).to_hex().to_string();
        Ok(())
    }

    /// The last `n` lines, newest last (for `GET /v1/ro/audit`).
    pub fn tail_lines(path: &Path, n: usize) -> io::Result<Vec<Value>> {
        let mut f = File::open(path)?;
        let len = f.metadata()?.len();
        f.seek(SeekFrom::Start(len.saturating_sub(256 * 1024)))?;
        let mut s = String::new();
        f.take(256 * 1024)
            .read_to_string(&mut s)
            .or(Ok::<_, io::Error>(0))?;
        let mut v: Vec<Value> = s
            .lines()
            .filter_map(|l| serde_json::from_str(l).ok())
            .collect();
        let cut = v.len().saturating_sub(n);
        Ok(v.split_off(cut))
    }
}

/// Re-compute the chain of a log file: returns the number of lines checked, or a message naming the first bad one.
pub fn verify_file(path: &Path) -> Result<usize, String> {
    let text = std::fs::read_to_string(path).map_err(|e| e.to_string())?;
    let mut prev: Option<String> = None;
    let mut n = 0;
    for (i, l) in text.lines().enumerate() {
        if l.trim().is_empty() {
            continue;
        }
        let v: Value =
            serde_json::from_str(l).map_err(|e| format!("line {}: not JSON ({e})", i + 1))?;
        let p = v.get("prev").and_then(Value::as_str).unwrap_or("");
        if let Some(expect) = &prev
            && p != expect
        {
            return Err(format!(
                "line {}: the chain is broken (a line was changed, removed or inserted before it)",
                i + 1
            ));
        }
        prev = Some(blake3::hash(l.as_bytes()).to_hex().to_string());
        n += 1;
    }
    Ok(n)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "hostro-audit-{tag}-{}-{}",
            std::process::id(),
            now_secs()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d.join("audit.jsonl")
    }

    fn rec<'a>(p: &'a str, res: &'a str) -> Rec<'a> {
        Rec {
            peer: "127.0.0.1",
            sid: "abcd1234",
            action: "list",
            root: "cache",
            path: p,
            result: res,
            bytes: 0,
        }
    }

    #[test]
    fn the_chain_verifies_survives_a_reopen_and_detects_tampering() {
        let f = tmp("chain");
        let a = Audit::open(&f, "policyhash").unwrap();
        a.log(&rec("a", "ok")).unwrap();
        a.log(&rec("b", "denied")).unwrap();
        drop(a);
        let a = Audit::open(&f, "policyhash").unwrap();
        a.log(&rec("c", "ok")).unwrap();
        assert_eq!(verify_file(&f).unwrap(), 5);
        let lines = Audit::tail_lines(&f, 2).unwrap();
        assert_eq!(lines.len(), 2);
        assert_eq!(lines[1]["path"], "c");
        // change one line in the middle
        let t = std::fs::read_to_string(&f)
            .unwrap()
            .replace("\"b\"", "\"x\"");
        std::fs::write(&f, t).unwrap();
        assert!(verify_file(&f).is_err());
    }

    #[test]
    fn a_log_that_cannot_be_written_is_an_error_not_a_silent_drop() {
        // /dev/full accepts the open and refuses every write with ENOSPC
        assert!(Audit::open(Path::new("/dev/full"), "h").is_err());
        let a = Audit::open(&tmp("broken"), "h").unwrap();
        a.break_for_test();
        assert!(a.log(&rec("a", "ok")).is_err());
    }

    #[test]
    fn removing_a_line_breaks_the_chain() {
        let f = tmp("rm");
        let a = Audit::open(&f, "h").unwrap();
        for p in ["a", "b", "c"] {
            a.log(&rec(p, "ok")).unwrap();
        }
        let t = std::fs::read_to_string(&f).unwrap();
        let kept: Vec<&str> = t
            .lines()
            .enumerate()
            .filter(|(i, _)| *i != 2)
            .map(|(_, l)| l)
            .collect();
        std::fs::write(&f, kept.join("\n") + "\n").unwrap();
        assert!(verify_file(&f).is_err());
    }
}
