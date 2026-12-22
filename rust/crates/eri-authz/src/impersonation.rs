// SPDX-License-Identifier: MPL-2.0
//! «Configure as <person>»: the hard limits of an administrator's session on somebody else's
//! profile (port of the pure policy of `brain_core.auth.impersonation`). The session store (SQL)
//! is in `eri-pg`.
//!
//! `$` of the Python patterns is `\n?\z` here (see `capabilities`).

use std::sync::OnceLock;

use regex::Regex;

use crate::util::strip;

/// Sliding idle window and absolute cap of a session (seconds).
pub const IDLE_TTL_S: u64 = 60 * 60;
pub const HARD_CAP_S: u64 = 4 * 60 * 60;

fn rx(p: &str) -> Regex {
    Regex::new(&p.replace('$', r"\n?\z")).expect("static impersonation pattern")
}

struct Patterns {
    always_denied: Regex,
    safe_post: Regex,
    service_path: Regex,
    task_path: Regex,
}

fn patterns() -> &'static Patterns {
    static P: OnceLock<Patterns> = OnceLock::new();
    P.get_or_init(|| Patterns {
        always_denied: rx(
            r"^/(?:api/)?v1/(?:mcp-tokens|app-pairing|auth|passkeys?|devices|secrets?|approvals|export|exports)(?:/|$)|/(?:secrets?|passkeys?|devices|approvals|export|credentials|erase)(?:/|$)",
        ),
        safe_post: rx(
            r"^/v1/(?:ask(?:/answer)?|knowledge/search|memories/search/?|graph/query|graph/memory-entities|search|documents/query)/?$",
        ),
        service_path: rx(r"^/v1/users/([^/]+)/services/([^/]+)/?$"),
        task_path: rx(r"^/v1/tasks(?:/|$)"),
    })
}

pub const HARD_LIMIT_MAIL: &str = "impersonation.hard_limit.mail";
pub const HARD_LIMIT_OAUTH: &str = "impersonation.hard_limit.oauth";
pub const HARD_LIMIT_SECRETS: &str = "impersonation.hard_limit.secrets";
pub const READ_ONLY: &str = "impersonation.read_only";
pub const NESTED: &str = "impersonation.nested";
pub const EXPIRED: &str = "impersonation.expired";

/// `code -> (English, Italian)`: the words the dashboard shows.
pub fn message(code: &str) -> (&'static str, &'static str) {
    match code {
        HARD_LIMIT_MAIL => (
            "Mailboxes can only be connected, edited or tested by their owner. Sit with her and do it in her own session.",
            "Le caselle di posta le collega, modifica e prova solo la proprietaria. Siediti con lei e fatelo nella sua sessione.",
        ),
        HARD_LIMIT_OAUTH => (
            "External accounts (Google, GitHub...) are connected by the person herself. Sit with her and do it in her own session.",
            "Gli account esterni (Google, GitHub...) li collega la persona stessa. Siediti con lei e fatelo nella sua sessione.",
        ),
        HARD_LIMIT_SECRETS => (
            "Tokens, passwords, sign-in methods, devices and exports are not available while you act as her. Sit with her and do it in her own session.",
            "Token, password, metodi di accesso, dispositivi ed esportazioni non sono disponibili mentre agisci come lei. Siediti con lei e fatelo nella sua sessione.",
        ),
        NESTED => (
            "Exit the current session before entering as somebody else.",
            "Esci dalla sessione in corso prima di entrare come un'altra persona.",
        ),
        EXPIRED => (
            "The session has expired or was ended. Sign in again from Manage users.",
            "La sessione è scaduta o è stata chiusa. Rientra da Gestisci utenti.",
        ),
        _ => (
            "While you act as her this is read-only: sending, approving, deleting and editing her data are not allowed. Sit with her and do it in her own session.",
            "Mentre agisci come lei questo è in sola lettura: inviare, approvare, cancellare e modificare i suoi dati non è consentito. Siediti con lei e fatelo nella sua sessione.",
        ),
    }
}

/// The message of a refusal code, in `en` or `it`.
pub fn refusal(code: &str, lang: &str) -> &'static str {
    let (en, it) = message(code);
    if lang == "it" { it } else { en }
}

fn service_root(key: &str) -> String {
    strip(key)
        .to_lowercase()
        .split(':')
        .next()
        .unwrap_or("")
        .to_string()
}

/// `mail` / `oauth` for the connectors reserved to their owner, else `None`.
pub fn service_kind(key: &str) -> Option<&'static str> {
    let k = service_root(key);
    let hit = |names: &[&str]| names.iter().any(|m| k == *m || k.starts_with(m));
    if hit(&[
        "email", "mail", "gmail", "imap", "smtp", "icloud", "outlook",
    ]) {
        Some("mail")
    } else if hit(&["google", "github", "oauth"]) {
        Some("oauth")
    } else {
        None
    }
}

fn path_part(path: &str) -> String {
    path.split('?').next().unwrap_or("").to_lowercase()
}

/// `None` = allowed; otherwise the refusal code. `target` is the person being impersonated.
/// Fail-closed: a mutation is refused unless explicitly allowed.
pub fn check(method: &str, path: &str, target: &str) -> Option<&'static str> {
    let pt = patterns();
    let m = if method.is_empty() {
        "GET".to_string()
    } else {
        method.to_uppercase()
    };
    let mut p = path_part(path);
    if p.starts_with("/api/") {
        p = p.chars().skip(4).collect();
    }
    if matches!(
        p.trim_end_matches('/'),
        "/v1/impersonation/end" | "/v1/impersonation/status"
    ) {
        return None;
    }
    if p.starts_with("/v1/impersonation/") {
        return Some(NESTED);
    }
    let sm = pt.service_path.captures(&p);
    if let Some(c) = &sm {
        match service_kind(&c[2]) {
            Some("mail") => return Some(HARD_LIMIT_MAIL),
            Some("oauth") => return Some(HARD_LIMIT_OAUTH),
            _ => {}
        }
    }
    if pt.always_denied.is_match(&p) {
        return Some(HARD_LIMIT_SECRETS);
    }
    if matches!(m.as_str(), "GET" | "HEAD" | "OPTIONS") {
        return None;
    }
    if m == "POST" && pt.safe_post.is_match(&p) {
        return None;
    }
    if matches!(m.as_str(), "PUT" | "PATCH")
        && sm.as_ref().is_some_and(|c| c[1] == target.to_lowercase())
    {
        return None;
    }
    if pt.task_path.is_match(&p) && matches!(m.as_str(), "POST" | "PATCH" | "PUT") {
        return None;
    }
    Some(READ_ONLY)
}

/// Requests worth an audit row of their own: every mutation that is not a search.
pub fn is_sensitive(method: &str, path: &str) -> bool {
    let m = if method.is_empty() {
        "GET".to_string()
    } else {
        method.to_uppercase()
    };
    if matches!(m.as_str(), "GET" | "HEAD" | "OPTIONS") {
        return false;
    }
    !(m == "POST" && patterns().safe_post.is_match(&path_part(path)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_session_cannot_mint_tokens_or_touch_mailboxes() {
        assert_eq!(
            check("GET", "/v1/mcp-tokens/", "bob"),
            Some(HARD_LIMIT_SECRETS)
        );
        assert_eq!(
            check("PUT", "/v1/users/bob/services/imap", "bob"),
            Some(HARD_LIMIT_MAIL)
        );
        assert_eq!(check("GET", "/v1/memories/", "bob"), None);
        assert_eq!(check("POST", "/v1/memories/", "bob"), Some(READ_ONLY));
        assert_eq!(check("POST", "/v1/search", "bob"), None);
        assert_eq!(
            check("POST", "/v1/impersonation/start", "bob"),
            Some(NESTED)
        );
    }
}
