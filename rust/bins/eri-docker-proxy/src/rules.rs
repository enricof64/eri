// SPDX-License-Identifier: MPL-2.0
//! The policy: which Docker API calls pass, and what a container create may ask.
//!
//! A port of `docker_proxy/rules.py`, decision for decision and message for
//! message (shared/docker-proxy-golden/cases.jsonl is the contract). Pure
//! functions; the only I/O is `realpath`/`isdir` on bind sources.
//!
//! Endpoint allowlist (paths after the optional `/vX.Y` version prefix), the
//! exact set the docker CLI issues for code-runner's commands:
//!
//! ```text
//! GET|HEAD /_ping, GET /version                     handshake
//! POST   /containers/create                         body validated (check_create)
//! POST   /containers/{id}/start|attach|wait|kill    labelled containers only
//! POST   /containers/{id}/resize                    labelled only
//! GET    /containers/{id}/json|logs                 labelled only
//! DELETE /containers/{id}                           labelled only
//! GET    /containers/json                           the label filter is forced in
//! GET    /networks/{name}                           configured sandbox networks only
//! GET    /images/{ref}/json                         allowed images only
//! ```
//!
//! Everything else (exec, build, pull/push, volumes, swarm, system, events,
//! plugins, secrets, network create/connect, commit, archive/cp, …) is denied.
//! A container create is checked against an allowlist of fields: a field not
//! listed must be absent or empty, so a new dangerous Docker option is denied
//! by default instead of slipping through.

use crate::config::Config;
use crate::pyjson::{self, Num, Value};
use crate::query;
use crate::{fsx, py};

/// The outcome of a check that did not pass.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Fail {
    /// The policy refuses: HTTP `status` (403, or 400 for malformed input) with
    /// `reason` in the response. `code` is a stable reason code for the logs
    /// (never user data).
    Denied {
        status: u16,
        reason: String,
        code: &'static str,
    },
    /// The Python proxy raises something that is not a policy decision here
    /// (TypeError, ValueError, RecursionError): the server closes the
    /// connection without an answer. Same here.
    Crash(&'static str),
}

pub type Result<T> = std::result::Result<T, Fail>;

fn deny<T>(code: &'static str, reason: impl Into<String>) -> Result<T> {
    Err(Fail::Denied {
        status: 403,
        reason: reason.into(),
        code,
    })
}

fn bad<T>(code: &'static str, reason: impl Into<String>) -> Result<T> {
    Err(Fail::Denied {
        status: 400,
        reason: reason.into(),
        code,
    })
}

/// What the server must do with an allowed request.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Route {
    /// "forward" | "create" | "labelled" | "list"
    pub action: &'static str,
    /// The path to forward (version prefix kept).
    pub path: String,
    /// The query string to forward (possibly rewritten).
    pub query: String,
    /// The reference to label-check (action "labelled").
    pub container: Option<String>,
    /// The path after /containers/{ref} (for the rewrite to the full id).
    pub suffix: String,
    /// A hijacked stream (attach).
    pub upgrade: bool,
    /// The `/vX.Y` prefix of the path ("" when absent).
    pub prefix: String,
    /// The path template for logs (`/containers/{ref}/kill`): never a name or an id.
    pub template: String,
}

impl Route {
    fn new(action: &'static str, path: &str, query: &str, template: String) -> Self {
        Route {
            action,
            path: path.into(),
            query: query.into(),
            container: None,
            suffix: String::new(),
            upgrade: false,
            prefix: String::new(),
            template,
        }
    }
}

// ── path / query hygiene ────────────────────────────────────────────────────

/// Raw request target → (path, query). Rejects anything ambiguous: no
/// percent-encoding in the path, no `//`, no dot segments, no absolute-form URLs.
pub fn split_target(target: &str) -> Result<(&str, &str)> {
    if !target.starts_with('/') {
        return bad("target_form", "request target must be origin-form");
    }
    if target.contains(['#', '\0', ' ', '\t', '\r', '\n']) {
        return bad("target_chars", "unsafe characters in the request target");
    }
    let (path, query) = target.split_once('?').unwrap_or((target, ""));
    if path.contains(['%', '\\']) {
        return bad(
            "path_chars",
            "encoded or unsafe characters in the request path",
        );
    }
    if path.contains("//") {
        return bad("path_empty_segment", "empty path segment");
    }
    if path.split('/').skip(1).any(|s| s == "." || s == "..") {
        return bad("path_dot_segment", "dot segment in path");
    }
    Ok((path, query))
}

fn parse_query(query: &str, allowed: &[&str]) -> Result<Vec<(String, String)>> {
    let pairs = query::parse_qsl_strict(query)
        .or_else(|query::BadQuery| bad("query_malformed", "malformed query string"))?;
    for (i, (k, _)) in pairs.iter().enumerate() {
        if pairs[..i].iter().any(|(p, _)| p == k) {
            return bad("query_duplicate", "duplicate query parameter");
        }
    }
    if let Some((k, _)) = pairs.iter().find(|(k, _)| !allowed.contains(&k.as_str())) {
        return deny("query_param", format!("query parameter not allowed: {k}"));
    }
    Ok(pairs)
}

/// `^/v\d{1,2}\.\d{1,3}(?=/)` on a path whose characters are all below U+0100
/// (where `\d` is 0-9 only).
fn version_prefix(path: &str) -> &str {
    let b = path.as_bytes();
    if !path.starts_with("/v") {
        return "";
    }
    let major = b[2..].iter().take_while(|c| c.is_ascii_digit()).count();
    if !(1..=2).contains(&major) || b.get(2 + major) != Some(&b'.') {
        return "";
    }
    let start = 3 + major;
    let minor = b[start..].iter().take_while(|c| c.is_ascii_digit()).count();
    if !(1..=3).contains(&minor) || b.get(start + minor) != Some(&b'/') {
        return "";
    }
    &path[..start + minor]
}

/// `^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z` (ASCII).
fn is_ref(s: &str) -> bool {
    let b = s.as_bytes();
    !b.is_empty()
        && b.len() <= 128
        && b[0].is_ascii_alphanumeric()
        && b[1..]
            .iter()
            .all(|c| c.is_ascii_alphanumeric() || matches!(c, b'_' | b'.' | b'-'))
}

/// `^/?[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z` (ASCII).
fn is_name(s: &str) -> bool {
    is_ref(s.strip_prefix('/').unwrap_or(s))
}

fn container_op_query(method: &str, suffix: &str) -> Option<&'static [&'static str]> {
    Some(match (method, suffix) {
        ("POST", "/start") => &[],
        ("POST", "/attach") => &["stream", "stdin", "stdout", "stderr", "logs", "detachKeys"],
        ("POST", "/wait") => &["condition"],
        ("POST", "/kill") => &["signal"],
        ("POST", "/resize") => &["h", "w"],
        ("POST", "/pause") => &[], // the runner freezes a sandbox while it reads its git state
        ("POST", "/unpause") => &[],
        ("GET", "/json") => &["size"],
        ("GET", "/logs") => &[
            "stdout",
            "stderr",
            "follow",
            "tail",
            "timestamps",
            "since",
            "until",
        ],
        ("DELETE", "") => &["force", "v"],
        _ => return None,
    })
}

/// Python slicing `s[a:len(s)-b]` (empty when the slice is reversed).
fn slice(s: &str, a: usize, b: usize) -> &str {
    if a + b >= s.len() {
        ""
    } else {
        &s[a..s.len() - b]
    }
}

/// Decide what to do with `method target`.
pub fn route(method: &str, target: &str, cfg: &Config) -> Result<Route> {
    let (raw_path, query) = split_target(target)?;
    let prefix = version_prefix(raw_path);
    let path = &raw_path[prefix.len()..];

    if path == "/_ping" && (method == "GET" || method == "HEAD") {
        parse_query(query, &[])?;
        return Ok(Route::new("forward", raw_path, "", "/_ping".into()));
    }
    if path == "/version" && method == "GET" {
        parse_query(query, &[])?;
        return Ok(Route::new("forward", raw_path, "", "/version".into()));
    }

    if path == "/containers/create" {
        if method != "POST" {
            return deny("method", "method not allowed");
        }
        let pairs = parse_query(query, &["name", "platform"])?;
        if let Some((_, name)) = pairs.iter().find(|(k, _)| k == "name") {
            if !is_name(name) {
                return deny("container_name", "invalid container name");
            }
            // A container name is also its DNS name on the shared sandbox network:
            // `code-egress` / `eri-brain-api` must never be claimable by a create.
            let bare = name.trim_start_matches('/');
            if !cfg.name_prefixes.is_empty()
                && !cfg
                    .name_prefixes
                    .iter()
                    .any(|p| bare.starts_with(p.as_str()) && bare.len() > p.len())
            {
                return deny(
                    "container_name_prefix",
                    format!(
                        "container name must start with {}",
                        cfg.name_prefixes.join(" or ")
                    ),
                );
            }
        }
        return Ok(Route::new(
            "create",
            raw_path,
            query,
            "/containers/create".into(),
        ));
    }

    if path == "/containers/json" {
        if method != "GET" {
            return deny("method", "method not allowed");
        }
        let mut pairs = parse_query(query, &["all", "filters", "limit", "size"])?;
        let filters_text = pairs
            .iter()
            .find(|(k, _)| k == "filters")
            .map(|(_, v)| v.as_str())
            .filter(|v| !v.is_empty());
        let filters = match pyjson::loads(filters_text.unwrap_or("{}")) {
            Ok(v) => v,
            Err(pyjson::Error::Invalid) => return bad("filters_malformed", "malformed filters"),
            Err(pyjson::Error::TooDeep) => return Err(Fail::Crash("RecursionError")),
        };
        let Value::Dict(mut filters) = filters else {
            return bad("filters_malformed", "malformed filters");
        };
        let labels_value = filters
            .iter()
            .find(|(k, _)| k == "label")
            .map(|(_, v)| v.clone())
            .filter(Value::truthy);
        let mut labels: Vec<String> = match labels_value {
            None => vec![],
            // old map form {"k=v": true}
            Some(Value::Dict(m)) => m
                .into_iter()
                .filter(|(_, v)| v.truthy())
                .map(|(k, _)| k)
                .collect(),
            Some(Value::List(l)) => {
                let mut out = Vec::with_capacity(l.len());
                for x in l {
                    match x {
                        Value::Str(s) => out.push(s),
                        _ => return bad("label_filter_malformed", "malformed label filter"),
                    }
                }
                out
            }
            Some(_) => return bad("label_filter_malformed", "malformed label filter"),
        };
        let label_eq = format!("{}=", cfg.label);
        if !labels
            .iter()
            .any(|x| *x == cfg.label || x.starts_with(&label_eq))
        {
            labels.push(cfg.label.clone()); // filters are ANDed: only labelled containers
        }
        let labels = Value::List(labels.into_iter().map(Value::Str).collect());
        match filters.iter_mut().find(|(k, _)| k == "label") {
            Some(slot) => slot.1 = labels,
            None => filters.push(("label".into(), labels)),
        }
        let dumped = pyjson::dumps_compact(&Value::Dict(filters));
        match pairs.iter_mut().find(|(k, _)| k == "filters") {
            Some(slot) => slot.1 = dumped,
            None => pairs.push(("filters".into(), dumped)),
        }
        return Ok(Route::new(
            "list",
            raw_path,
            &query::urlencode(&pairs),
            "/containers/json".into(),
        ));
    }

    if let Some(rest) = path.strip_prefix("/containers/") {
        let (cref, sub) = rest.split_once('/').unwrap_or((rest, ""));
        let suffix = if sub.is_empty() {
            String::new()
        } else {
            format!("/{sub}")
        };
        if !is_ref(cref) || sub.contains('/') {
            return bad("container_ref", "invalid container reference");
        }
        let Some(allowed) = container_op_query(method, &suffix) else {
            let shown = if suffix.is_empty() {
                "/"
            } else {
                suffix.as_str()
            };
            return deny(
                "container_op",
                format!("container operation not allowed: {method} {shown}"),
            );
        };
        parse_query(query, allowed)?;
        return Ok(Route {
            action: "labelled",
            path: raw_path.into(),
            query: query.into(),
            container: Some(cref.into()),
            upgrade: suffix == "/attach",
            template: format!("/containers/{{ref}}{suffix}"),
            suffix,
            prefix: prefix.into(),
        });
    }

    if let Some(name) = path.strip_prefix("/networks/")
        && method == "GET"
    {
        parse_query(query, &["verbose", "scope"])?;
        if !cfg.networks.iter().any(|n| n != "none" && n == name) {
            return deny("network", "network not allowed");
        }
        return Ok(Route::new(
            "forward",
            raw_path,
            query,
            "/networks/{name}".into(),
        ));
    }

    if path.starts_with("/images/") && path.ends_with("/json") && method == "GET" {
        let iref = slice(path, "/images/".len(), "/json".len());
        parse_query(query, &[])?;
        if !image_allowed(&Value::Str(iref.into()), cfg) {
            return deny("image", "image not allowed");
        }
        return Ok(Route::new(
            "forward",
            raw_path,
            "",
            "/images/{ref}/json".into(),
        ));
    }

    deny("endpoint", format!("endpoint not allowed: {method} {path}"))
}

// ── container create ────────────────────────────────────────────────────────

/// An allowed image reference (exact, or a repository prefix entry ending in `:`/`@`).
pub fn image_allowed(image: &Value, cfg: &Config) -> bool {
    let Value::Str(image) = image else {
        return false;
    };
    if image.is_empty() || image.chars().any(py::is_space) {
        return false;
    }
    cfg.images.iter().any(|entry| {
        if entry.ends_with([':', '@']) {
            image.starts_with(entry.as_str())
                && image.len() > entry.len()
                && !image[entry.len()..].contains('/')
        } else {
            image == entry
        }
    })
}

/// Absent/zero/empty, recursively (the CLI sends many zero-valued fields).
/// A map with keys is never empty: `{"/data": {}}` declares a volume.
pub fn empty(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::Str(s) => s.is_empty(),
        Value::List(l) => l.iter().all(empty),
        Value::Dict(d) => d.is_empty(),
        other => other.eq_zero(),
    }
}

fn get<'a>(d: &'a [(String, Value)], k: &str) -> Option<&'a Value> {
    d.iter().find(|(key, _)| key == k).map(|(_, v)| v)
}

/// `v` of `d.get(k)`, None as `Value::Null`.
fn get_or_null<'a>(d: &'a [(String, Value)], k: &str) -> &'a Value {
    get(d, k).unwrap_or(&Value::Null)
}

fn int_of(v: &Value, what: &str) -> Result<i128> {
    v.strict_int().ok_or_else(|| Fail::Denied {
        status: 403,
        reason: format!("{what} must be an integer"),
        code: "not_integer",
    })
}

fn check_user(user: &Value) -> Result<()> {
    let Value::Str(u) = user else {
        return deny("user", "User is required (numeric uid:gid, not root)");
    };
    if u.is_empty() {
        return deny("user", "User is required (numeric uid:gid, not root)");
    }
    // ^(\d{1,10})(?::(\d{1,10}))?\Z  (ASCII)
    let (uid, gid) = match u.split_once(':') {
        Some((a, b)) => (a, Some(b)),
        None => (u.as_str(), None),
    };
    let num = |s: &str| (1..=10).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    if !num(uid) || gid.is_some_and(|g| !num(g)) {
        return deny("user_numeric", "User must be numeric uid[:gid]");
    }
    let zero = |s: &str| s.bytes().all(|b| b == b'0');
    if zero(uid) || gid.is_some_and(zero) {
        return deny("user_root", "User must not be root");
    }
    Ok(())
}

fn clean_abs<'a>(p: &'a Value, what: &str) -> Result<&'a str> {
    let Value::Str(p) = p else {
        return deny("path_absolute", format!("{what} must be an absolute path"));
    };
    if !p.starts_with('/') {
        return deny("path_absolute", format!("{what} must be an absolute path"));
    }
    if p.contains('\0') || p.contains("//") || (p != "/" && p.ends_with('/')) {
        return deny("path_canonical", format!("{what} is not a canonical path"));
    }
    if p.split('/').skip(1).any(|s| s == "." || s == "..") {
        return deny("path_dot_segment", format!("{what} contains a dot segment"));
    }
    Ok(p)
}

fn clean_abs_str<'a>(p: &'a str, what: &str) -> Result<&'a str> {
    // the same checks on a string that is already known to be a str
    if !p.starts_with('/') {
        return deny("path_absolute", format!("{what} must be an absolute path"));
    }
    if p.contains('\0') || p.contains("//") || (p != "/" && p.ends_with('/')) {
        return deny("path_canonical", format!("{what} is not a canonical path"));
    }
    if p.split('/').skip(1).any(|s| s == "." || s == "..") {
        return deny("path_dot_segment", format!("{what} contains a dot segment"));
    }
    Ok(p)
}

/// Validate one tmpfs option string; returns its `size` in bytes (0 when absent).
///
/// Docker's default for a tmpfs is rw,noexec,nosuid,nodev and the options go
/// to the kernel, so anything that LOOSENS it (`exec`, `suid`, `dev`) or that
/// the proxy does not know is refused. `size` is bounded by the memory ceiling.
pub fn check_tmpfs_options(opts: &str, cfg: &Config) -> Result<i128> {
    let mut size = 0i128;
    if py::strip(opts).is_empty() {
        return Ok(0);
    }
    for tok in opts.split(',').map(py::strip) {
        if let Some(s) = tmpfs_size(tok) {
            size = s;
            if size <= 0 {
                return deny(
                    "tmpfs_size",
                    "tmpfs size must be positive (0 means unlimited to the kernel)",
                );
            }
            if size > cfg.max_memory {
                return deny("tmpfs_size", "tmpfs size over the memory limit");
            }
        } else if py::lower_starts_with(tok, "nr_inodes=") && {
            let v = &tok["nr_inodes=".len()..];
            let n = if v.is_empty() { Some(0) } else { py::int(v) };
            match n {
                None => return Err(Fail::Crash("ValueError")),
                Some(n) => n == 0,
            }
        } {
            return deny(
                "tmpfs_nr_inodes",
                "tmpfs nr_inodes must be positive (0 means unlimited to the kernel)",
            );
        } else if [
            "rw", "ro", "noexec", "nosuid", "nodev", "noatime", "relatime",
        ]
        .iter()
        .any(|f| py::lower_eq(tok, f))
            || tmpfs_num(tok)
            || tmpfs_mode(tok)
        {
            continue;
        } else {
            return deny(
                "tmpfs_option",
                format!("tmpfs option not allowed: {}", py::head(tok, 40)),
            );
        }
    }
    Ok(size)
}

/// `^size=(\d+)([kmg]?)$` with IGNORECASE (Unicode) → bytes.
fn tmpfs_size(tok: &str) -> Option<i128> {
    let mut it = tok.chars();
    for want in ['s', 'i', 'z', 'e'] {
        if !it.next().is_some_and(|c| py::ic_eq(c, want)) {
            return None;
        }
    }
    if it.next() != Some('=') {
        return None;
    }
    let rest: Vec<char> = it.collect();
    let ndig = rest.iter().take_while(|c| py::digit(**c).is_some()).count();
    if ndig == 0 {
        return None;
    }
    let digits: String = rest[..ndig].iter().collect();
    let unit = match &rest[ndig..] {
        [] => 1,
        [c] if py::ic_eq(*c, 'k') => 1024,
        [c] if py::ic_eq(*c, 'm') => 1024 * 1024,
        [c] if py::ic_eq(*c, 'g') => 1024 * 1024 * 1024,
        _ => return None,
    };
    Some(py::int(&digits)?.saturating_mul(unit))
}

/// `^(uid|gid|nr_inodes)=\d{1,10}$` (case-sensitive, Unicode digits).
fn tmpfs_num(tok: &str) -> bool {
    let Some((k, v)) = tok.split_once('=') else {
        return false;
    };
    matches!(k, "uid" | "gid" | "nr_inodes")
        && (1..=10).contains(&v.chars().count())
        && v.chars().all(|c| py::digit(c).is_some())
}

/// `^mode=[0-7]{3,4}$`.
fn tmpfs_mode(tok: &str) -> bool {
    tok.strip_prefix("mode=").is_some_and(|m| {
        (3..=4).contains(&m.len()) && m.bytes().all(|b| (b'0'..=b'7').contains(&b))
    })
}

fn check_tmpfs(v: &Value, cfg: &Config) -> Result<()> {
    let Value::Dict(d) = v else {
        return deny("tmpfs", "invalid Tmpfs");
    };
    for (k, o) in d {
        if !matches!(o, Value::Str(_)) {
            return deny("tmpfs", "invalid Tmpfs");
        }
        clean_abs_str(k, "tmpfs path")?;
        if k == "/" {
            return deny("tmpfs", "invalid Tmpfs");
        }
    }
    let mut total = 0i128;
    for (_, o) in d {
        total = total.saturating_add(check_tmpfs_options(o.as_str().unwrap_or(""), cfg)?);
    }
    if total > cfg.max_memory {
        return deny("tmpfs_size", "tmpfs sizes together over the memory limit");
    }
    Ok(())
}

/// A host directory strictly below a bind root, canonical (realpath equal: no
/// symlink anywhere on the path), existing, not forbidden.
pub fn check_bind_source(src: &Value, cfg: &Config) -> Result<()> {
    let src = clean_abs(src, "bind source")?;
    if cfg.forbidden(src) {
        return deny(
            "bind_forbidden",
            format!("bind source is a forbidden host path: {src}"),
        );
    }
    if !cfg.bind_roots.iter().any(|r| {
        src.strip_prefix(r.as_str())
            .is_some_and(|rest| rest.starts_with('/'))
    }) {
        return deny(
            "bind_outside_roots",
            format!("bind source outside the allowed roots: {src}"),
        );
    }
    if fsx::realpath(src) != src {
        return deny(
            "bind_not_canonical",
            format!("bind source is not canonical (symlink): {src}"),
        );
    }
    if !fsx::isdir(src) {
        return deny(
            "bind_not_directory",
            format!("bind source is not an existing directory: {src}"),
        );
    }
    Ok(())
}

/// `<repo>/.git/worktrees/<name>`: a worktree's admin dir, which the sandbox must write.
fn is_git_admin(src: &str) -> bool {
    let parts: Vec<&str> = src.split('/').collect();
    let n = parts.len();
    n >= 4
        && py::lower_eq(parts[n - 3], ".git")
        && parts[n - 2] == "worktrees"
        && !parts[n - 1].is_empty()
        && !parts[..n - 3].iter().any(|x| py::lower_eq(x, ".git"))
}

pub fn check_bind(spec: &Value, cfg: &Config) -> Result<()> {
    let Value::Str(spec) = spec else {
        return deny("bind", "bind must be a string");
    };
    let parts: Vec<&str> = spec.split(':').collect();
    if parts.len() != 2 && parts.len() != 3 {
        return deny("bind", format!("bind must be src:dst[:mode]: {spec}"));
    }
    let (src, dst) = (parts[0], parts[1]);
    let opts: Vec<&str> = if parts.len() == 3 {
        parts[2].split(',').collect()
    } else {
        vec![]
    };
    if opts.iter().any(|o| *o != "ro" && *o != "rw") || opts.len() > 1 {
        return deny(
            "bind_options",
            format!("bind options other than ro/rw are not allowed: {spec}"),
        );
    }
    let readonly = opts == ["ro"];
    check_bind_source(&Value::Str(src.into()), cfg)?;
    clean_abs_str(dst, "bind destination")?;
    if dst == "/" {
        return deny("bind_destination", "bind destination cannot be /");
    }
    if src.split('/').any(|x| py::lower_eq(x, ".git")) && !readonly && !is_git_admin(src) {
        return deny(
            "bind_git_rw",
            format!("a repository's .git may only be mounted read-only: {src}"),
        );
    }
    // the destination counts too: a writable bind laid over a `.git` path inside the container would replace the
    // repository's metadata there, whatever the source is called
    if dst.split('/').any(|x| py::lower_eq(x, ".git")) && !readonly && !is_git_admin(dst) {
        return deny(
            "bind_git_rw",
            format!("a writable bind may not be placed on a .git path: {dst}"),
        );
    }
    Ok(())
}

fn check_security_opts(opts: &Value) -> Result<()> {
    let Some(list) = opts
        .as_list()
        .filter(|l| l.iter().all(|x| matches!(x, Value::Str(_))))
    else {
        return deny("security_opt", "SecurityOpt must be a list of strings");
    };
    let mut nnp = false;
    for o in list {
        let o = o.as_str().unwrap_or("");
        let norm = o.replace('=', ":");
        let norm = py::strip(&norm);
        if py::lower_eq(norm, "no-new-privileges") || py::lower_eq(norm, "no-new-privileges:true") {
            nnp = true;
            continue;
        }
        return deny("security_opt", format!("security option not allowed: {o}"));
    }
    if !nnp {
        return deny(
            "security_opt_nnp",
            "SecurityOpt must include no-new-privileges",
        );
    }
    Ok(())
}

/// Isolated mode: the only ulimits a sandbox may set, with their ceilings
/// (soft and hard). All of them LOWER what the process can do.
const ULIMIT_CAPS: [(&str, i128); 3] = [("nofile", 1024), ("core", 0), ("fsize", 64 * 1024 * 1024)];

fn check_ulimits(v: &Value) -> Result<()> {
    let Value::List(list) = v else {
        return deny("ulimits", "Ulimits must be a list");
    };
    for u in list {
        let Value::Dict(d) = u else {
            return deny("ulimits", "invalid ulimit entry");
        };
        if d.iter()
            .any(|(k, _)| !matches!(k.as_str(), "Name" | "Soft" | "Hard"))
        {
            return deny("ulimits", "invalid ulimit entry");
        }
        let name = get_or_null(d, "Name");
        if !name.hashable() {
            return Err(Fail::Crash("TypeError")); // `name not in dict` with a list/dict
        }
        let Some(&(n, cap)) = ULIMIT_CAPS.iter().find(|(n, _)| name.is_str(n)) else {
            return deny(
                "ulimit_name",
                format!("ulimit not allowed: {}", py::head(&name.py_str(), 30)),
            );
        };
        for k in ["Soft", "Hard"] {
            let x = int_of(get_or_null(d, k), &format!("ulimit {n} {k}"))?;
            if !(0..=cap).contains(&x) {
                return deny("ulimit_range", format!("ulimit {n} {k} out of range"));
            }
        }
    }
    Ok(())
}

fn need(cond: bool, code: &'static str, msg: impl Into<String>) -> Result<()> {
    if cond { Ok(()) } else { deny(code, msg) }
}

fn is_int_in(v: &Value, lo: i128, hi: i128) -> bool {
    v.py_int().is_some_and(|x| lo <= x && x <= hi)
}

fn check_host_config(hc: &Value, cfg: &Config) -> Result<()> {
    let Value::Dict(hc) = hc else {
        return deny("host_config", "HostConfig is required");
    };

    // [] here would REPLACE Docker's default masked /proc paths, i.e. unmask them.
    for k in ["MaskedPaths", "ReadonlyPaths"] {
        if !matches!(get(hc, k), None | Some(Value::Null)) {
            return deny("masked_paths", format!("{k} may not be set"));
        }
    }
    for (k, v) in hc {
        if empty(v) {
            continue;
        }
        match k.as_str() {
            "Binds" => {
                if cfg.isolated {
                    return deny(
                        "binds_isolated",
                        "bind mounts are not allowed (isolated mode)",
                    );
                }
                let Value::List(binds) = v else {
                    return deny("binds", "Binds must be a list");
                };
                for b in binds {
                    check_bind(b, cfg)?;
                }
            }
            "Tmpfs" => check_tmpfs(v, cfg)?,
            "NetworkMode" => need(
                v.as_str()
                    .is_some_and(|s| s == "none" || cfg.networks.iter().any(|n| n == s)),
                "network",
                format!("network not allowed: {}", v.py_str()),
            )?,
            "Dns" if !cfg.dns.is_empty() => need(
                matches!(v, Value::List(l) if l.len() == 1
                    && l[0].as_str().is_some_and(|s| cfg.dns.iter().any(|d| d == s))),
                "dns",
                "Dns must be exactly one configured address",
            )?,
            "CapDrop" | "SecurityOpt" | "ReadonlyRootfs" | "Memory" | "MemorySwap" | "NanoCpus"
            | "PidsLimit" | "ContainerIDFile" => {}
            "AutoRemove" => need(
                matches!(v, Value::Bool(_)),
                "auto_remove",
                "AutoRemove must be a boolean",
            )?,
            "Init" => need(
                matches!(v, Value::Bool(_)),
                "init",
                "Init must be a boolean",
            )?,
            "RestartPolicy" => {
                let ok = v.as_dict().is_some_and(|d| {
                    let name = get(d, "Name").cloned().unwrap_or(Value::Str(String::new()));
                    (name.is_str("") || name.is_str("no"))
                        && !get(d, "MaximumRetryCount").is_some_and(Value::truthy)
                });
                need(ok, "restart_policy", "restart policy not allowed")?
            }
            "LogConfig" => {
                let ok = v.as_dict().is_some_and(|d| {
                    let t = get(d, "Type").cloned().unwrap_or(Value::Str(String::new()));
                    (t.is_str("") || t.is_str("json-file") || t.is_str("local"))
                        && empty(get_or_null(d, "Config"))
                });
                need(ok, "log_config", "log driver not allowed")?
            }
            "ConsoleSize" => need(
                v.as_list()
                    .is_some_and(|l| l.len() == 2 && l.iter().all(|x| is_int_in(x, 0, 9999))),
                "console_size",
                "invalid ConsoleSize",
            )?,
            "ShmSize" => need(
                is_int_in(v, 0, cfg.max_memory),
                "shm_size",
                "ShmSize over the limit",
            )?,
            "OomScoreAdj" => need(
                is_int_in(v, 0, 1000),
                "oom_score_adj",
                "OomScoreAdj must be 0..1000",
            )?,
            "MemorySwappiness" => need(
                is_int_in(v, -1, 100),
                "memory_swappiness",
                "invalid MemorySwappiness",
            )?,
            "CpuShares" => need(is_int_in(v, 0, 1024), "cpu_shares", "CpuShares over 1024")?,
            "IpcMode" => need(
                v.is_str("private") || v.is_str("none") || v.is_str("shareable"),
                "ipc_mode",
                format!("IpcMode not allowed: {}", v.py_str()),
            )?,
            "CgroupnsMode" => need(
                v.is_str("private"),
                "cgroupns_mode",
                format!("CgroupnsMode not allowed: {}", v.py_str()),
            )?,
            "Isolation" => need(
                v.is_str("default"),
                "isolation",
                format!("Isolation not allowed: {}", v.py_str()),
            )?,
            "Runtime" => need(
                v.is_str("runc"),
                "runtime",
                format!("runtime not allowed: {}", v.py_str()),
            )?,
            "Ulimits" if cfg.isolated => check_ulimits(v)?,
            _ => {
                return deny(
                    "host_config_field",
                    format!("HostConfig.{k} is not allowed"),
                );
            }
        }
    }

    // Positive requirements.
    if get(hc, "Privileged").is_some_and(Value::truthy) {
        return deny("privileged", "privileged containers are not allowed");
    }
    let cap_drop = get(hc, "CapDrop")
        .filter(|v| v.truthy())
        .cloned()
        .unwrap_or(Value::List(vec![]));
    let has_all = cap_drop.as_list().is_some_and(|l| {
        l.iter()
            .any(|c| c.as_str().is_some_and(|s| py::lower_eq(s, "all")))
    });
    if !has_all {
        return deny("cap_drop", "CapDrop must include ALL");
    }
    let sec = get(hc, "SecurityOpt")
        .filter(|v| v.truthy())
        .cloned()
        .unwrap_or(Value::List(vec![]));
    check_security_opts(&sec)?;
    if get(hc, "ReadonlyRootfs") != Some(&Value::Bool(true)) {
        return deny("readonly_rootfs", "ReadonlyRootfs must be true");
    }
    let zero = Value::Num(Num::Int(0, "0".into()));
    let mem = int_of(get(hc, "Memory").unwrap_or(&zero), "Memory")?;
    if !(0 < mem && mem <= cfg.max_memory) {
        return deny("memory", "Memory limit missing or over the maximum");
    }
    let swap = int_of(get(hc, "MemorySwap").unwrap_or(&zero), "MemorySwap")?;
    if swap != 0 && swap != mem {
        return deny("memory_swap", "MemorySwap must equal Memory (no swap)");
    }
    let pids_v = get(hc, "PidsLimit").filter(|v| v.truthy()).unwrap_or(&zero);
    let pids = int_of(pids_v, "PidsLimit")?;
    if !(0 < pids && pids <= cfg.max_pids) {
        return deny("pids_limit", "PidsLimit missing or over the maximum");
    }
    let cpus = int_of(get(hc, "NanoCpus").unwrap_or(&zero), "NanoCpus")?;
    if !(0 < cpus && cpus <= cfg.max_nano_cpus) {
        return deny("nano_cpus", "NanoCpus limit missing or over the maximum");
    }
    let nm = get_or_null(hc, "NetworkMode");
    if !nm
        .as_str()
        .is_some_and(|s| s == "none" || cfg.networks.iter().any(|n| n == s))
    {
        return deny(
            "network_mode",
            "NetworkMode must be the sandbox network or none",
        );
    }
    Ok(())
}

/// The interpreter / loader hooks a caller could use to run other code from the
/// image: `^(LD_|PYTHON|GCONV_PATH$|LOCPATH$|NLSPATH$|MALLOC_)` with IGNORECASE.
fn isolated_bad_env(name: &str) -> bool {
    let chars: Vec<char> = name.chars().collect();
    let starts = |p: &str| {
        p.chars().count() <= chars.len()
            && p.chars()
                .zip(&chars)
                .all(|(w, c)| py::ic_eq(*c, w) || (w == '_' && *c == '_'))
    };
    // `X$`: the whole name, or the name followed by one final newline
    let whole = |p: &str| {
        let n = p.chars().count();
        starts(p) && (chars.len() == n || (chars.len() == n + 1 && chars[n] == '\n'))
    };
    starts("LD_")
        || starts("PYTHON")
        || whole("GCONV_PATH")
        || whole("LOCPATH")
        || whole("NLSPATH")
        || starts("MALLOC_")
}

const CONFIG_FIELDS: [&str; 23] = [
    "Hostname",
    "Domainname",
    "User",
    "AttachStdin",
    "AttachStdout",
    "AttachStderr",
    "Tty",
    "OpenStdin",
    "StdinOnce",
    "Env",
    "Cmd",
    "Image",
    "WorkingDir",
    "Entrypoint",
    "Labels",
    "StopSignal",
    "StopTimeout",
    "ArgsEscaped",
    "NetworkDisabled",
    "Shell",
    "Healthcheck",
    "HostConfig",
    "NetworkingConfig",
];

/// Validate a POST /containers/create body.
pub fn check_create(body: &Value, cfg: &Config) -> Result<()> {
    let Value::Dict(b) = body else {
        return bad("create_body", "create body must be a JSON object");
    };
    for (k, v) in b {
        if !CONFIG_FIELDS.contains(&k.as_str()) && !empty(v) {
            return deny(
                "config_field",
                format!("container config field not allowed: {k}"),
            );
        }
    }
    let image = get_or_null(b, "Image");
    if !image_allowed(image, cfg) {
        return deny("image", format!("image not allowed: {}", image.py_repr()));
    }
    check_user(get_or_null(b, "User"))?;
    for k in ["Hostname", "Domainname"] {
        if !empty(get_or_null(b, k)) {
            return deny("hostname", format!("{k} may not be set"));
        }
    }
    let labels = get(b, "Labels").filter(|v| v.truthy());
    let label_ok = labels
        .and_then(Value::as_dict)
        .and_then(|l| get(l, &cfg.label))
        .is_some_and(|v| matches!(v, Value::Str(s) if !s.is_empty()));
    if !label_ok {
        return deny("label", format!("label {} is required", cfg.label));
    }
    for k in ["Env", "Cmd", "Entrypoint", "Shell"] {
        let v = get_or_null(b, k);
        if *v != Value::Null
            && !v
                .as_list()
                .is_some_and(|l| l.iter().all(|x| matches!(x, Value::Str(_))))
        {
            return deny("string_list", format!("{k} must be a list of strings"));
        }
    }
    if cfg.isolated {
        let strs = |k: &str| -> Vec<String> {
            get(b, k)
                .filter(|v| v.truthy())
                .and_then(Value::as_list)
                .map(|l| {
                    l.iter()
                        .filter_map(|x| x.as_str().map(str::to_string))
                        .collect()
                })
                .unwrap_or_default()
        };
        for e in strs("Env") {
            if isolated_bad_env(e.split_once('=').map_or(e.as_str(), |(n, _)| n)) {
                return deny(
                    "isolated_env",
                    "environment variable not allowed in the isolated sandbox",
                );
            }
        }
        for k in ["WorkingDir", "Healthcheck", "StopSignal"] {
            if !empty(get_or_null(b, k)) {
                return deny(
                    "isolated_field",
                    format!("{k} may not be set in the isolated sandbox"),
                );
            }
        }
        let mut argv = strs("Entrypoint");
        argv.extend(strs("Cmd"));
        if argv != cfg.pinned_argv {
            return deny(
                "pinned_command",
                "the sandbox image may only run its pinned command",
            );
        }
    }
    let hc = get_or_null(b, "HostConfig");
    check_host_config(hc, cfg)?;
    let net = hc.get("NetworkMode").cloned().unwrap_or(Value::Null);
    check_networking(get_or_null(b, "NetworkingConfig"), &net)
}

/// NetworkingConfig is network IDENTITY: the docker CLI sends
/// `{"EndpointsConfig": {}}` for `--network <n>`, so nothing but that is
/// accepted: no Aliases / DNSNames (a sandbox answering to `code-egress`
/// would receive the other sandboxes' LLM traffic and tokens), no IPAMConfig /
/// Links / MacAddress / DriverOpts. Every endpoint field must be empty.
pub fn check_networking(nc: &Value, net: &Value) -> Result<()> {
    if *nc == Value::Null || *nc == Value::Dict(vec![]) {
        return Ok(());
    }
    let Value::Dict(d) = nc else {
        return deny(
            "networking_config",
            "NetworkingConfig may only carry EndpointsConfig",
        );
    };
    if d.iter().any(|(k, _)| k != "EndpointsConfig") {
        return deny(
            "networking_config",
            "NetworkingConfig may only carry EndpointsConfig",
        );
    }
    let eps = get(d, "EndpointsConfig")
        .filter(|v| v.truthy())
        .cloned()
        .unwrap_or(Value::Dict(vec![]));
    let Value::Dict(eps) = eps else {
        return deny(
            "networking_own",
            "NetworkingConfig may only name the container's own network",
        );
    };
    if eps.iter().any(|(k, _)| !net.is_str(k)) {
        return deny(
            "networking_own",
            "NetworkingConfig may only name the container's own network",
        );
    }
    for (_, ep) in &eps {
        match ep {
            Value::Null => continue,
            Value::Dict(fields) => {
                for (k, v) in fields {
                    if !empty(v) {
                        return deny(
                            "endpoint_field",
                            format!(
                                "endpoint field not allowed: {k} (network aliases and addresses are not settable by a sandbox)"
                            ),
                        );
                    }
                }
            }
            _ => return deny("endpoint_config", "invalid endpoint config"),
        }
    }
    Ok(())
}

/// Re-validate a created container's mounts when it is STARTED.
///
/// `check_bind_source` ran on the create body; between `create` and `start`
/// whoever can write a bind root could swap a directory for a symlink, and
/// the daemon follows it when it mounts. Checking the inspected Binds again
/// closes that gap down to the inspect-to-start round trip.
pub fn check_start(info: &Value, cfg: &Config) -> Result<()> {
    let Value::Dict(info) = info else {
        return deny("inspect", "container inspect without a body");
    };
    let hc = get(info, "HostConfig")
        .filter(|v| v.truthy())
        .cloned()
        .unwrap_or(Value::Dict(vec![]));
    let Value::Dict(hc) = hc else {
        return deny("inspect", "container inspect without HostConfig");
    };
    if get(&hc, "Privileged").is_some_and(Value::truthy) {
        return deny("privileged", "privileged container");
    }
    let binds = get(&hc, "Binds")
        .filter(|v| v.truthy())
        .cloned()
        .unwrap_or(Value::List(vec![]));
    let Value::List(binds) = binds else {
        return deny("binds", "Binds must be a list");
    };
    for b in &binds {
        check_bind(b, cfg)?;
    }
    let mounts: Vec<Value> = match get(info, "Mounts").filter(|v| v.truthy()) {
        None => vec![],
        Some(Value::List(l)) => l.clone(),
        Some(Value::Dict(_) | Value::Str(_)) => vec![], // iterating yields keys/characters: never a dict
        Some(_) => return Err(Fail::Crash("TypeError")), // a number or true is not iterable
    };
    for m in &mounts {
        if let Value::Dict(m) = m
            && get(m, "Type").is_some_and(|t| t.is_str("bind"))
        {
            let src = get(m, "Source")
                .filter(|v| v.truthy())
                .cloned()
                .unwrap_or(Value::Str(String::new()));
            check_bind_source(&src, cfg)?;
        }
    }
    Ok(())
}

/// True when a container inspect result carries the managed label.
pub fn labelled(inspect: &Value, cfg: &Config) -> bool {
    let Some(config) = inspect.as_dict().and_then(|d| get(d, "Config")) else {
        return false;
    };
    let Value::Dict(config) = config else {
        return false;
    };
    let Some(labels) = get(config, "Labels") else {
        return false;
    };
    if !labels.truthy() {
        return false; // `or {}`
    }
    labels
        .as_dict()
        .is_some_and(|l| get(l, &cfg.label).is_some_and(Value::truthy))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn version_prefixes() {
        assert_eq!(version_prefix("/v1.47/_ping"), "/v1.47");
        assert_eq!(version_prefix("/v12.345/x"), "/v12.345");
        for p in [
            "/v123.4/x",
            "/v1.2345/x",
            "/v1./x",
            "/v.1/x",
            "/V1.4/x",
            "/v1.47",
        ] {
            assert_eq!(version_prefix(p), "", "{p}");
        }
    }

    #[test]
    fn env_hooks() {
        for bad in [
            "LD_PRELOAD",
            "ld_x",
            "PYTHONPATH",
            "Python",
            "GCONV_PATH",
            "gconv_path\n",
            "NL\u{17f}PATH",
            "MALLOC_ARENA_MAX",
        ] {
            assert!(isolated_bad_env(bad), "{bad:?}");
        }
        for ok in [
            "LD",
            "XLD_PRELOAD",
            "GCONV_PATHX",
            "LOCPATH2",
            "ATTACH_MAX_BYTES",
            "L\u{130}D_X",
        ] {
            assert!(!isolated_bad_env(ok), "{ok:?}");
        }
    }

    #[test]
    fn python_slicing() {
        assert_eq!(slice("/images/json", 8, 5), "");
        assert_eq!(slice("/images/x/json", 8, 5), "x");
    }
}
