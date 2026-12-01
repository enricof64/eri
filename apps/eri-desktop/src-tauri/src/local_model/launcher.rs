// SPDX-License-Identifier: AGPL-3.0-only
//! Starting and stopping the person's own `llama-server` on request (SPEC §789.13).
//!
//! Nothing is downloaded and nothing starts by itself: the person points the app at a `llama-server` they installed and a `.gguf` file they
//! have, and presses Start. Before it starts the app checks the free memory (a model that does not fit swaps the whole machine, §772.1) and
//! refuses with the numbers when it is below the need. The child listens on 127.0.0.1:8181 only, its output goes to a private log file the
//! window can show the end of, and it is stopped by the Stop button or when the app quits. The checks, the command line and the
//! memory parsers are pure and unit-tested; the spawn is tested with a fake `llama-server` script on Unix.

use serde::{Deserialize, Serialize};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;

pub const GIB: u64 = 1024 * 1024 * 1024;
/// What the suggested model needs free (it peaks at about 14 GB, SPEC §789.6a), with a little margin.
pub const NEED_FREE_BYTES: u64 = 15 * GIB;
pub const PORT: u16 = 8181;
pub const DEFAULT_CONTEXT: u32 = 32768;
pub const RECOMMENDED: &str = "Qwen3.6-35B-A3B UD-IQ3_XXS";

#[derive(Serialize, Deserialize, Clone, Debug, PartialEq)]
pub struct Launcher {
    /// absolute path of the person's `llama-server`
    pub server_path: String,
    /// absolute path of a `.gguf` file
    pub model_path: String,
    #[serde(default = "ctx")]
    pub context: u32,
}

fn ctx() -> u32 {
    DEFAULT_CONTEXT
}

fn abs_ok(p: &str) -> bool {
    let path = Path::new(p);
    path.is_absolute() && !p.contains('\0') && !p.chars().any(|c| c.is_control()) && !path.components().any(|c| matches!(c, std::path::Component::ParentDir))
}

/// The shape only (no file system): the program is named `llama-server`, the model is a `.gguf`, the context is sane.
pub fn validate(l: &Launcher) -> Result<(), &'static str> {
    if !abs_ok(&l.server_path) || !abs_ok(&l.model_path) {
        return Err("paths: absolute, no .. and no control characters");
    }
    let name = Path::new(&l.server_path).file_name().and_then(|n| n.to_str()).unwrap_or("");
    if name != "llama-server" && name != "llama-server.exe" {
        return Err("the program must be called llama-server (the one from llama.cpp)");
    }
    if !Path::new(&l.model_path).extension().and_then(|e| e.to_str()).map(|e| e.eq_ignore_ascii_case("gguf")).unwrap_or(false) {
        return Err("the model must be a .gguf file");
    }
    if !(4096..=262_144).contains(&l.context) {
        return Err("context: 4096-262144 tokens");
    }
    Ok(())
}

/// The files exist and the program can run (checked when Start is pressed, not when the settings are typed).
pub fn check_files(l: &Launcher) -> Result<(), &'static str> {
    let m = std::fs::metadata(&l.model_path).map_err(|_| "the model file is not there")?;
    if !m.is_file() {
        return Err("the model path is not a file");
    }
    let s = std::fs::metadata(&l.server_path).map_err(|_| "llama-server is not there")?;
    if !s.is_file() {
        return Err("the llama-server path is not a file");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if s.permissions().mode() & 0o111 == 0 {
            return Err("llama-server is not executable");
        }
    }
    Ok(())
}

/// The command line, as an argument list (never through a shell): loopback only, the person's context, the chat template of the model.
pub fn args(l: &Launcher) -> Vec<String> {
    ["-m", &l.model_path, "--host", "127.0.0.1", "--port", &PORT.to_string(), "-c", &l.context.to_string(), "--jinja", "-ngl", "99"].iter().map(|s| s.to_string()).collect()
}

// ── free memory ─────────────────────────────────────────────────────────────

/// Linux: `MemAvailable` of `/proc/meminfo`, in bytes.
pub fn parse_meminfo(text: &str) -> Option<u64> {
    let l = text.lines().find(|l| l.starts_with("MemAvailable:"))?;
    l.split_whitespace().nth(1)?.parse::<u64>().ok().map(|kb| kb * 1024)
}

/// macOS: `vm_stat` output; free + inactive + speculative + purgeable pages, times the page size it prints on its first line.
pub fn parse_vm_stat(text: &str) -> Option<u64> {
    let page: u64 = text.lines().next()?.split("page size of ").nth(1)?.split_whitespace().next()?.parse().ok()?;
    let pages = |key: &str| -> u64 { text.lines().find(|l| l.starts_with(key)).and_then(|l| l.split(':').nth(1)).and_then(|v| v.trim().trim_end_matches('.').parse().ok()).unwrap_or(0) };
    let n = pages("Pages free") + pages("Pages inactive") + pages("Pages speculative") + pages("Pages purgeable");
    (n > 0).then_some(n * page)
}

/// Bytes the machine could give a model now; None where it cannot be measured (Windows today): Start then refuses.
pub fn free_bytes() -> Option<u64> {
    #[cfg(target_os = "linux")]
    {
        return parse_meminfo(&std::fs::read_to_string("/proc/meminfo").ok()?);
    }
    #[cfg(target_os = "macos")]
    {
        let o = Command::new("/usr/bin/vm_stat").output().ok()?;
        return parse_vm_stat(&String::from_utf8_lossy(&o.stdout));
    }
    #[allow(unreachable_code)]
    None
}

#[derive(Serialize, Debug, PartialEq, Clone, Copy)]
#[serde(rename_all = "snake_case")]
pub enum Memory {
    Enough,
    TooLittle,
    Unknown,
}

pub fn memory_verdict(free: Option<u64>) -> Memory {
    match free {
        None => Memory::Unknown,
        Some(f) if f >= NEED_FREE_BYTES => Memory::Enough,
        Some(_) => Memory::TooLittle,
    }
}

// ── the child ───────────────────────────────────────────────────────────────

struct Running {
    child: Child,
}
static CHILD: Mutex<Option<Running>> = Mutex::new(None);
static LAST_EXIT: Mutex<Option<i32>> = Mutex::new(None);

#[derive(Serialize, Debug, PartialEq, Clone)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum Process {
    /// not started by this app
    Stopped,
    /// started by this app, alive
    Alive,
    /// it ended by itself (or was killed): the exit code when there is one
    Exited { code: Option<i32> },
}

pub fn process() -> Process {
    let mut g = CHILD.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(r) = g.as_mut() {
        match r.child.try_wait() {
            Ok(None) => return Process::Alive,
            Ok(Some(st)) => {
                let code = st.code();
                *g = None;
                *LAST_EXIT.lock().unwrap_or_else(|e| e.into_inner()) = Some(code.unwrap_or(-1));
                return Process::Exited { code };
            }
            Err(_) => {
                *g = None;
            }
        }
    }
    match *LAST_EXIT.lock().unwrap_or_else(|e| e.into_inner()) {
        Some(c) => Process::Exited { code: (c != -1).then_some(c) },
        None => Process::Stopped,
    }
}

/// Starts it. `free` is what the machine has now (injected so a test can say it); refuses with the numbers when it is under the need,
/// and does nothing when one is already running.
pub fn start(l: &Launcher, log: &Path, free: Option<u64>) -> Result<(), String> {
    validate(l).map_err(|e| e.to_string())?;
    check_files(l).map_err(|e| e.to_string())?;
    match memory_verdict(free) {
        Memory::TooLittle => return Err(format!("not enough free memory: {:.1} GB free, about {} GB needed. Close something or start it when the Mac is idle.", free.unwrap_or(0) as f64 / GIB as f64, NEED_FREE_BYTES / GIB)),
        Memory::Unknown => return Err("cannot measure the free memory on this system, so nothing is started".into()),
        Memory::Enough => {}
    }
    if process() == Process::Alive {
        return Err("already running".into());
    }
    if let Some(d) = log.parent() {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
    }
    let out = std::fs::File::create(log).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(log, std::fs::Permissions::from_mode(0o600));
    }
    let err = out.try_clone().map_err(|e| e.to_string())?;
    let child = Command::new(&l.server_path).args(args(l)).stdin(Stdio::null()).stdout(Stdio::from(out)).stderr(Stdio::from(err)).spawn().map_err(|_| "llama-server could not be started".to_string())?;
    *LAST_EXIT.lock().unwrap_or_else(|e| e.into_inner()) = None;
    *CHILD.lock().unwrap_or_else(|e| e.into_inner()) = Some(Running { child });
    Ok(())
}

/// Stops the one this app started (never one the person started in a terminal).
pub fn stop() -> bool {
    let mut g = CHILD.lock().unwrap_or_else(|e| e.into_inner());
    match g.take() {
        Some(mut r) => {
            let _ = r.child.kill();
            let _ = r.child.wait();
            true
        }
        None => false,
    }
}

/// The last lines of the log: what llama-server said last (a missing GPU backend, a model that does not load).
pub fn log_tail(log: &Path, lines: usize) -> String {
    use std::io::{Read, Seek, SeekFrom};
    let Ok(mut f) = std::fs::File::open(log) else { return String::new() };
    let len = f.metadata().map(|m| m.len()).unwrap_or(0);
    let _ = f.seek(SeekFrom::Start(len.saturating_sub(8192)));
    let mut b = Vec::new();
    let _ = f.read_to_end(&mut b);
    let text = String::from_utf8_lossy(&b);
    let all: Vec<&str> = text.lines().collect();
    all[all.len().saturating_sub(lines)..].join("\n")
}

pub fn log_path(config_path: &Path) -> PathBuf {
    config_path.with_file_name("llama-server.log")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn l() -> Launcher {
        Launcher { server_path: "/opt/llama.cpp/build/bin/llama-server".into(), model_path: "/models/Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf".into(), context: 32768 }
    }

    #[test]
    fn only_a_llama_server_and_a_gguf_with_absolute_paths() {
        assert!(validate(&l()).is_ok());
        let mut x = l();
        x.server_path = "/usr/bin/sh".into();
        assert!(validate(&x).is_err(), "not an arbitrary program");
        x.server_path = "llama-server".into();
        assert!(validate(&x).is_err(), "not looked up in PATH");
        x = l();
        x.model_path = "/models/../etc/x.gguf".into();
        assert!(validate(&x).is_err());
        x.model_path = "/models/model.bin".into();
        assert!(validate(&x).is_err());
        x = l();
        x.context = 100;
        assert!(validate(&x).is_err());
        x.context = 4_000_000;
        assert!(validate(&x).is_err());
        x = l();
        x.server_path = "/x/llama-server.exe".into();
        assert!(validate(&x).is_ok());
    }

    #[test]
    fn the_command_line_is_loopback_only_and_has_no_shell() {
        let a = args(&l());
        assert_eq!(a[0], "-m");
        assert_eq!(a[1], "/models/Qwen3.6-35B-A3B-UD-IQ3_XXS.gguf");
        let i = a.iter().position(|x| x == "--host").unwrap();
        assert_eq!(a[i + 1], "127.0.0.1");
        assert_eq!(a[a.iter().position(|x| x == "--port").unwrap() + 1], "8181");
        assert_eq!(a[a.iter().position(|x| x == "-c").unwrap() + 1], "32768");
        assert!(a.contains(&"--jinja".to_string()));
    }

    #[test]
    fn free_memory_is_read_on_linux_and_macos_the_way_each_prints_it() {
        assert_eq!(parse_meminfo("MemTotal: 98000000 kB\nMemFree: 1 kB\nMemAvailable:   16777216 kB\n"), Some(16 * GIB));
        assert_eq!(parse_meminfo("MemTotal: 1 kB\n"), None);
        let vm = "Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free:                               100000.\nPages active:                             500000.\nPages inactive:                           200000.\nPages speculative:                         10000.\nPages purgeable:                            5000.\n";
        assert_eq!(parse_vm_stat(vm), Some((100_000 + 200_000 + 10_000 + 5_000) * 16384));
        assert_eq!(parse_vm_stat("garbage"), None);
    }

    #[test]
    fn the_verdict_needs_15_gb_and_unknown_is_not_a_yes() {
        assert_eq!(memory_verdict(Some(15 * GIB)), Memory::Enough);
        assert_eq!(memory_verdict(Some(15 * GIB - 1)), Memory::TooLittle);
        assert_eq!(memory_verdict(None), Memory::Unknown);
    }

    #[cfg(unix)]
    #[test]
    fn start_refuses_without_memory_runs_a_child_logs_and_stops_it() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("eri-launcher-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let server = dir.join("llama-server");
        std::fs::write(&server, "#!/bin/sh\necho \"listening $*\"\nsleep 30\n").unwrap();
        std::fs::set_permissions(&server, std::fs::Permissions::from_mode(0o755)).unwrap();
        let model = dir.join("m.gguf");
        std::fs::write(&model, b"x").unwrap();
        let launcher = Launcher { server_path: server.display().to_string(), model_path: model.display().to_string(), context: 8192 };
        let log = dir.join("llama-server.log");
        let e = start(&launcher, &log, Some(3 * GIB)).unwrap_err();
        assert!(e.contains("3.0 GB free") && e.contains("15 GB"), "{e}");
        assert!(start(&launcher, &log, None).is_err());
        assert_eq!(process(), Process::Stopped);
        start(&launcher, &log, Some(20 * GIB)).unwrap();
        assert_eq!(process(), Process::Alive);
        assert!(start(&launcher, &log, Some(20 * GIB)).is_err(), "one at a time");
        let mut tail = String::new();
        for _ in 0..50 {
            tail = log_tail(&log, 5);
            if tail.contains("listening") {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(50));
        }
        assert!(tail.contains("listening -m") && tail.contains("--host 127.0.0.1"), "{tail}");
        #[cfg(unix)]
        assert_eq!(std::fs::metadata(&log).unwrap().permissions().mode() & 0o777, 0o600);
        assert!(stop() && !stop());
        assert_eq!(process(), Process::Stopped);
        std::fs::remove_file(&model).unwrap();
        assert_eq!(check_files(&launcher), Err("the model file is not there"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
