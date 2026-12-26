// SPDX-License-Identifier: MPL-2.0
//! Configuration from environment variables (read once at startup).
//!
//! The variables, their defaults and the checks of `problems()` are those of
//! `docker_proxy/config.py`. Nothing about a particular host is baked in:
//! images, networks, bind roots and limits are configured, and missing
//! mandatory settings make the proxy refuse to start (fail closed).

use crate::{fsx, platform, py};
use eri_config::Source;

/// One configuration. Field names and meaning as in the Python `Config`.
#[derive(Clone, Debug, PartialEq)]
pub struct Config {
    pub listen: String,
    pub upstream: String,
    pub socket_mode: u32,
    pub socket_gid: Option<u32>,
    /// An entry ending in ':' or '@' is a prefix (a repository with any tag /
    /// any digest); otherwise an exact match.
    pub images: Vec<String>,
    pub networks: Vec<String>,
    /// DNS server addresses a create may name (`--dns`): exactly one of them, or none. Empty = `Dns` is refused.
    pub dns: Vec<String>,
    pub bind_roots: Vec<String>,
    pub label: String,
    pub max_memory: i128,
    pub max_pids: i128,
    pub max_nano_cpus: i128,
    pub max_body: i128,
    pub max_connections: i128,
    pub log_allowed: bool,
    pub name_prefixes: Vec<String>,
    pub isolated: bool,
    /// Non-isolated instances can ask for the same digest pinning isolated mode always has.
    pub require_digest: bool,
    pub pinned_argv: Vec<String>,
    pub head_timeout: f64,
    pub body_timeout: f64,
    pub request_timeout: f64,
    pub max_headers: usize,
    pub max_header_line: usize,
    /// Host paths that may never be bind-mounted (core + ERI_HOST_PLATFORM profile).
    pub forbidden_paths: Vec<String>,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            listen: "unix:///run/docker-proxy/docker.sock".into(),
            upstream: "/var/run/docker.sock".into(),
            socket_mode: 0o660,
            socket_gid: None,
            images: vec![],
            networks: vec!["code-sandbox".into()],
            dns: vec![],
            bind_roots: vec![],
            label: "eri.code.session".into(),
            max_memory: 8 * 1024 * 1024 * 1024,
            max_pids: 1024,
            max_nano_cpus: 8 * 1_000_000_000,
            max_body: 1024 * 1024,
            max_connections: 64,
            log_allowed: false,
            name_prefixes: vec!["eri-code-".into(), "eri-py-".into(), "eri-maps-".into()],
            isolated: false,
            require_digest: false,
            pinned_argv: vec![],
            head_timeout: 10.0,
            body_timeout: 30.0,
            request_timeout: 60.0,
            max_headers: 100,
            max_header_line: 8 * 1024,
            forbidden_paths: vec![],
        }
    }
}

/// A setting the Python service would have crashed on at startup (ValueError).
#[derive(Debug, PartialEq, Eq)]
pub struct Invalid(pub &'static str);

impl std::fmt::Display for Invalid {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: invalid value", self.0)
    }
}

fn csv(value: &str) -> Vec<String> {
    value
        .split(',')
        .map(py::strip)
        .filter(|x| !x.is_empty())
        .map(str::to_string)
        .collect()
}

fn flag(v: Option<String>) -> bool {
    matches!(v.as_deref(), Some("1" | "true" | "yes"))
}

/// `int(text, base)` for base 8 or 10 (`0o` prefix allowed for 8, like Python).
fn int_radix(text: &str, radix: u32) -> Option<i128> {
    if radix == 10 {
        return py::int(text);
    }
    let s = py::strip(text);
    let (neg, s) = match s.strip_prefix('-') {
        Some(r) => (true, r),
        None => (false, s.strip_prefix('+').unwrap_or(s)),
    };
    let (s, mut prev_us) = match s.get(..2) {
        Some(p) if p.eq_ignore_ascii_case("0o") => (&s[2..], false),
        _ => (s, true),
    };
    if s.is_empty() {
        return None;
    }
    let mut v: i128 = 0;
    for c in s.chars() {
        if c == '_' {
            if prev_us {
                return None;
            }
            prev_us = true;
            continue;
        }
        let d = py::digit(c).filter(|d| *d < radix)?;
        v = v
            .saturating_mul(i128::from(radix))
            .saturating_add(i128::from(d));
        prev_us = false;
    }
    (!prev_us).then_some(if neg { -v } else { v })
}

/// `float(text)`: surrounding whitespace, Unicode digits, underscores between digits, inf/nan.
pub fn py_float(text: &str) -> Option<f64> {
    let s = py::strip(text);
    let mut ascii = String::with_capacity(s.len());
    let chars: Vec<char> = s.chars().collect();
    for (i, &c) in chars.iter().enumerate() {
        if c == '_' {
            let digit_around = |j: Option<usize>| {
                j.and_then(|j| chars.get(j))
                    .and_then(|&c| py::digit(c))
                    .is_some()
            };
            if !(digit_around(i.checked_sub(1)) && digit_around(Some(i + 1))) {
                return None;
            }
            continue;
        }
        match py::digit(c) {
            Some(d) => ascii.push(char::from(b'0' + d as u8)),
            None if c.is_ascii() => ascii.push(c),
            None => return None,
        }
    }
    let lower = ascii.to_ascii_lowercase();
    let body = lower.trim_start_matches(['+', '-']);
    if lower.len() - body.len() > 1 || body.is_empty() {
        return None;
    }
    match body {
        "inf" | "infinity" | "nan" => {}
        _ if !body
            .bytes()
            .all(|b| b.is_ascii_digit() || matches!(b, b'.' | b'e' | b'+' | b'-')) =>
        {
            return None;
        }
        _ => {}
    }
    ascii.parse().ok()
}

/// `int(float(text) * factor)`: Python truncates toward zero; inf/nan raise.
fn float_times(text: &str, factor: f64) -> Option<i128> {
    let x = py_float(text)? * factor;
    x.is_finite().then(|| x.trunc() as i128)
}

/// `'6g'` → bytes; `None` where Python raises ValueError. The pattern is
/// `^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)b?\s*$` with IGNORECASE (Unicode).
pub fn parse_size(text: &str) -> Option<i128> {
    let chars: Vec<char> = text.chars().collect();
    let mut i = 0;
    let skip_ws = |i: &mut usize| {
        while chars.get(*i).is_some_and(|c| py::is_space(*c)) {
            *i += 1;
        }
    };
    let digits = |i: &mut usize, out: &mut String| {
        let start = *i;
        while let Some(d) = chars.get(*i).and_then(|c| py::digit(*c)) {
            out.push(char::from(b'0' + d as u8));
            *i += 1;
        }
        *i > start
    };
    skip_ws(&mut i);
    let mut num = String::new();
    if !digits(&mut i, &mut num) {
        return None;
    }
    if chars.get(i) == Some(&'.') {
        let save = (i, num.len());
        i += 1;
        num.push('.');
        if !digits(&mut i, &mut num) {
            (i, _) = save;
            num.truncate(save.1);
        }
    }
    skip_ws(&mut i);
    let mut unit = 1f64;
    if let Some(&c) = chars.get(i) {
        let u = if py::ic_eq(c, 'k') {
            Some(1024f64)
        } else if py::ic_eq(c, 'm') {
            Some(1024f64.powi(2))
        } else if py::ic_eq(c, 'g') {
            Some(1024f64.powi(3))
        } else if py::ic_eq(c, 't') {
            Some(1024f64.powi(4))
        } else {
            None
        };
        if let Some(u) = u {
            unit = u;
            i += 1;
        }
    }
    if chars.get(i).is_some_and(|c| py::ic_eq(*c, 'b')) {
        i += 1;
    }
    skip_ws(&mut i);
    if i != chars.len() {
        return None;
    }
    let x = num.parse::<f64>().ok()? * unit;
    x.is_finite().then(|| x.trunc() as i128)
}

/// `shlex.split(text)` (POSIX mode, no comments); `None` for an unclosed
/// quote or a trailing escape (Python raises ValueError).
pub fn shlex_split(text: &str) -> Option<Vec<String>> {
    #[derive(PartialEq, Clone, Copy)]
    enum St {
        Space,
        Word,
        Quote(char),
        Escape(Option<char>), // Some(q) inside a double-quoted string, None outside quotes
    }
    let mut out = Vec::new();
    let mut tok = String::new();
    let mut quoted = false;
    let mut st = St::Space;
    for c in text.chars() {
        match st {
            St::Space | St::Word => match c {
                ' ' | '\t' | '\r' | '\n' => {
                    if st == St::Word || quoted {
                        out.push(std::mem::take(&mut tok));
                        quoted = false;
                    }
                    st = St::Space;
                }
                '\\' => st = St::Escape(None),
                '\'' | '"' => {
                    quoted = true;
                    st = St::Quote(c);
                }
                c => {
                    tok.push(c);
                    st = St::Word;
                }
            },
            St::Quote(q) => {
                if c == q {
                    st = St::Word;
                } else if c == '\\' && q == '"' {
                    st = St::Escape(Some(q));
                } else {
                    tok.push(c);
                }
            }
            St::Escape(inside) => {
                if let Some(q) = inside {
                    if c != '\\' && c != q {
                        tok.push('\\');
                    }
                    tok.push(c);
                    st = St::Quote(q);
                } else {
                    tok.push(c);
                    st = St::Word;
                }
            }
        }
    }
    match st {
        St::Quote(_) | St::Escape(_) => None,
        St::Word => {
            out.push(tok);
            Some(out)
        }
        St::Space => {
            if quoted {
                out.push(tok);
            }
            Some(out)
        }
    }
}

impl Config {
    /// `Config.from_env(env)` with the forbidden paths of `ERI_HOST_PLATFORM`.
    pub fn from_env(
        e: &(impl Source + ?Sized),
        forbidden_paths: Vec<String>,
    ) -> Result<Config, Invalid> {
        let d = Config::default();
        let get = |k: &str, default: &str| e.raw(k).unwrap_or_else(|| default.to_string());
        let isolated = flag(e.raw("DOCKER_PROXY_ISOLATED"));
        let gid = py::strip(&get("DOCKER_PROXY_SOCKET_GID", "")).to_string();
        let int = |k: &'static str, default: &str| py::int(&get(k, default)).ok_or(Invalid(k));
        let size = |k: &'static str, default: &str| parse_size(&get(k, default)).ok_or(Invalid(k));
        let float = |k: &'static str, default: f64| match e.raw(k) {
            None => Ok(default),
            Some(v) => py_float(&v).ok_or(Invalid(k)),
        };
        let prefixes_default = d.name_prefixes.join(",");
        Ok(Config {
            listen: get("DOCKER_PROXY_LISTEN", &d.listen),
            upstream: get("DOCKER_PROXY_UPSTREAM", &d.upstream),
            socket_mode: int_radix(&get("DOCKER_PROXY_SOCKET_MODE", "660"), 8)
                .and_then(|m| u32::try_from(m).ok())
                .ok_or(Invalid("DOCKER_PROXY_SOCKET_MODE"))?,
            socket_gid: if gid.is_empty() {
                None
            } else {
                Some(
                    py::int(&gid)
                        .and_then(|g| u32::try_from(g).ok())
                        .ok_or(Invalid("DOCKER_PROXY_SOCKET_GID"))?,
                )
            },
            images: csv(&get("DOCKER_PROXY_IMAGES", "")),
            networks: csv(&get(
                "DOCKER_PROXY_NETWORKS",
                if isolated { "" } else { "code-sandbox" },
            )),
            dns: csv(&get("DOCKER_PROXY_DNS", "")),
            bind_roots: csv(&get("DOCKER_PROXY_BIND_ROOTS", ""))
                .into_iter()
                .map(|r| r.trim_end_matches('/').to_string())
                .collect(),
            label: py::strip(&get("DOCKER_PROXY_LABEL", &d.label)).to_string(),
            max_memory: size("DOCKER_PROXY_MAX_MEMORY", "8g")?,
            max_pids: int("DOCKER_PROXY_MAX_PIDS", "1024")?,
            max_nano_cpus: float_times(&get("DOCKER_PROXY_MAX_CPUS", "8"), 1e9)
                .ok_or(Invalid("DOCKER_PROXY_MAX_CPUS"))?,
            max_body: size("DOCKER_PROXY_MAX_BODY", "1m")?,
            max_connections: int("DOCKER_PROXY_MAX_CONNECTIONS", "64")?,
            log_allowed: flag(e.raw("DOCKER_PROXY_LOG_ALLOWED")),
            name_prefixes: csv(&get("DOCKER_PROXY_NAME_PREFIXES", &prefixes_default)),
            isolated,
            require_digest: flag(e.raw("DOCKER_PROXY_REQUIRE_DIGEST")),
            pinned_argv: shlex_split(&get("DOCKER_PROXY_PINNED_ARGV", ""))
                .ok_or(Invalid("DOCKER_PROXY_PINNED_ARGV"))?,
            head_timeout: float("DOCKER_PROXY_HEAD_TIMEOUT", d.head_timeout)?,
            body_timeout: float("DOCKER_PROXY_BODY_TIMEOUT", d.body_timeout)?,
            request_timeout: float("DOCKER_PROXY_REQUEST_TIMEOUT", d.request_timeout)?,
            max_headers: d.max_headers,
            max_header_line: d.max_header_line,
            forbidden_paths,
        })
    }

    /// The forbidden paths of the platform named by ERI_HOST_PLATFORM (and the
    /// profile name, `strict` for an unknown value).
    pub fn platform_paths(e: &(impl Source + ?Sized)) -> Result<(String, Vec<String>), String> {
        let data = platform::load(
            e.raw("ERI_PLATFORMS_FILE")
                .filter(|v| !v.is_empty())
                .as_deref(),
        )?;
        Ok(platform::resolve(e.raw(platform::ENV).as_deref(), &data))
    }

    /// Why this configuration is unsafe or unusable (empty = fine). Same
    /// messages, same order as the Python `problems()`.
    pub fn problems(&self) -> Vec<String> {
        let mut out = Vec::new();
        if self.images.is_empty() {
            out.push("DOCKER_PROXY_IMAGES is empty".to_string());
        }
        for img in &self.images {
            if img == ":" || img == "@" || img.starts_with([':', '@']) {
                out.push(format!(
                    "image entry without a repository: {}",
                    py::repr_str(img)
                ));
            }
        }
        if self.require_digest && !self.isolated {
            for img in &self.images {
                let id = img.strip_prefix("sha256:").is_some_and(|h| {
                    h.len() == 64
                        && h.bytes()
                            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                });
                if img.ends_with([':', '@']) || (!img.contains("@sha256:") && !id) {
                    out.push(format!(
                        "DOCKER_PROXY_REQUIRE_DIGEST needs images pinned by digest (or image id): {}",
                        py::repr_str(img)
                    ));
                }
            }
        }
        if self.isolated {
            if !self.bind_roots.is_empty() {
                out.push(
                    "isolated mode takes no bind roots (it allows no bind mount at all)".into(),
                );
            }
            for img in &self.images {
                let id = img.strip_prefix("sha256:").is_some_and(|h| {
                    h.len() == 64
                        && h.bytes()
                            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
                });
                if img.ends_with([':', '@']) || (!img.contains("@sha256:") && !id) {
                    out.push(format!("isolated mode needs the image pinned by digest (or image id), not a prefix or a tag: {}", py::repr_str(img)));
                }
            }
            if self.networks.iter().any(|n| n != "none") {
                out.push("isolated mode takes no networks (NetworkMode none only)".into());
            }
        } else {
            if self.bind_roots.is_empty() {
                out.push("DOCKER_PROXY_BIND_ROOTS is empty".into());
            }
            for root in &self.bind_roots {
                if !root.starts_with('/') || root.is_empty() || root == "/" {
                    out.push(format!(
                        "bind root must be an absolute path other than /: {}",
                        py::repr_str(root)
                    ));
                    continue;
                }
                if self.forbidden(root) {
                    out.push(format!(
                        "bind root under a forbidden host path: {}",
                        py::repr_str(root)
                    ));
                }
                if fsx::realpath(root) != *root {
                    out.push(format!(
                        "bind root is not a canonical path (symlink?): {}",
                        py::repr_str(root)
                    ));
                }
                if !fsx::isdir(root) {
                    out.push(format!("bind root not visible to the proxy (mount it read-only at the same path): {}", py::repr_str(root)));
                }
            }
        }
        if self.label.is_empty() || self.label.contains('=') {
            out.push("DOCKER_PROXY_LABEL is empty or contains '='".into());
        }
        if !self.isolated {
            if !self.networks.iter().any(|n| n != "none") {
                out.push("DOCKER_PROXY_NETWORKS has no sandbox network".into());
            }
            for n in &self.networks {
                if matches!(n.as_str(), "host" | "bridge" | "default")
                    || n.starts_with("container:")
                {
                    out.push(format!(
                        "network not allowed for sandboxes: {}",
                        py::repr_str(n)
                    ));
                }
            }
        } else if self.pinned_argv.is_empty() {
            out.push("isolated mode needs DOCKER_PROXY_PINNED_ARGV (the only command the sandbox image may run)".into());
        }
        if self
            .head_timeout
            .min(self.body_timeout)
            .min(self.request_timeout)
            <= 0.0
        {
            out.push("timeouts must be positive".into());
        }
        if self.max_memory <= 0 || self.max_pids <= 0 || self.max_nano_cpus <= 0 {
            out.push("limits must be positive".into());
        }
        out
    }

    /// True when `path` is `/`, a forbidden host path or below one, or names a
    /// Docker socket. Case-insensitive.
    pub fn forbidden(&self, path: &str) -> bool {
        let lower = path.to_lowercase();
        let p = lower.trim_end_matches('/');
        let p = if p.is_empty() { "/" } else { p };
        if p == "/" || p.contains("docker.sock") || p.ends_with(".sock") {
            return true;
        }
        self.forbidden_paths.iter().any(|f| {
            p == f
                || p.strip_prefix(f.as_str())
                    .is_some_and(|r| r.starts_with('/'))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sizes() {
        for (t, v) in [
            ("512m", Some(512 * 1024 * 1024)),
            ("1g", Some(1 << 30)),
            ("100", Some(100)),
            (" 2 KB ", Some(2048)),
            ("1.5g", Some(1_610_612_736)),
            ("8\u{212a}", Some(8192)),
            ("\u{665}m", Some(5 * 1024 * 1024)),
            ("lots", None),
            ("", None),
            ("1.", None),
            (".5g", None),
            ("1e3", None),
            ("-1", None),
        ] {
            assert_eq!(parse_size(t), v, "{t:?}");
        }
    }

    #[test]
    fn shlex() {
        let v = |s: &str| shlex_split(s).map(|v| v.join("|"));
        assert_eq!(
            v("python -m brain_core.attachments.worker").as_deref(),
            Some("python|-m|brain_core.attachments.worker")
        );
        assert_eq!(
            v(r#"a 'b c' "d\"e" f\ g"#).as_deref(),
            Some(r#"a|b c|d"e|f g"#)
        );
        assert_eq!(v(r#""a\b" '' x"#).as_deref(), Some(r#"a\b||x"#));
        assert_eq!(v("").as_deref(), Some(""));
        assert_eq!(v("'unclosed"), None);
        assert_eq!(v("trailing\\"), None);
    }

    #[test]
    fn floats_and_octal() {
        assert_eq!(py_float(" 2.5 "), Some(2.5));
        assert_eq!(py_float("1_0.5"), Some(10.5));
        assert_eq!(py_float("1__0"), None);
        assert_eq!(py_float("x"), None);
        assert!(py_float("inf").is_some_and(f64::is_infinite));
        assert_eq!(float_times("inf", 1e9), None);
        assert_eq!(float_times("0.0000000001", 1e9), Some(0));
        assert_eq!(int_radix("660", 8), Some(0o660));
        assert_eq!(int_radix("0o777", 8), Some(0o777));
        assert_eq!(int_radix("9", 8), None);
    }
}
