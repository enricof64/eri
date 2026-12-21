// SPDX-License-Identifier: MPL-2.0
//! Header names of the auth chain and forwarded-header hygiene (port of `brain_core.auth.headers`).
//! Names are lowercase: compare in lowercase only.

use std::collections::HashMap;

use crate::util::strip;

pub const H_FORWARDED_EMAIL: &str = "x-forwarded-email";
pub const H_PROXY_SECRET: &str = "x-brain-proxy-secret";
pub const H_ADMIN_TOKEN: &str = "x-admin-token";
pub const H_AUTHORIZATION: &str = "authorization";
pub const H_BRAIN_SPACE: &str = "x-brain-space";
pub const H_IMPERSONATION: &str = "x-brain-impersonation";
pub const H_ORIGIN: &str = "x-brain-origin";
pub const MCP_TOKEN_PREFIX: &str = "sbmcp_";
pub const FORWARDED_PREFIX: &str = "x-forwarded-";

/// Longest bearer credential any layer will look at (a real token is ~54 characters); the same
/// value as the front door's `MAX_TOKEN_LEN`.
pub const MAX_TOKEN_LEN: usize = 512;

const EXTRA_IDENTITY_HEADERS: [&str; 6] = [
    "x-auth-request-email",
    "x-auth-request-user",
    "x-auth-request-preferred-username",
    "x-auth-request-groups",
    "x-auth-request-access-token",
    "x-real-ip",
];

/// True if `name` is an identity or forwarding header a proxy must not propagate.
pub fn is_forwarded(name: &str) -> bool {
    let n = strip(name).to_lowercase();
    n.starts_with(FORWARDED_PREFIX) || EXTRA_IDENTITY_HEADERS.contains(&n.as_str())
}

/// The headers without any inbound `X-Forwarded-*` / `X-Auth-Request-*` (names lowercased).
pub fn strip_forwarded<'a, I>(headers: I) -> Vec<(String, String)>
where
    I: IntoIterator<Item = (&'a str, &'a str)>,
{
    headers
        .into_iter()
        .filter(|(k, _)| !is_forwarded(k))
        .map(|(k, v)| (strip(k).to_lowercase(), v.to_string()))
        .collect()
}

/// Lowercase-keyed copy of a header list; the last duplicate wins (like a Python dict).
pub fn lower_headers<K: AsRef<str>, V: AsRef<str>>(headers: &[(K, V)]) -> HashMap<String, String> {
    headers
        .iter()
        .map(|(k, v)| (strip(k.as_ref()).to_lowercase(), v.as_ref().to_string()))
        .collect()
}

/// The bearer credential of a lowercased header map ("" when there is none).
pub fn bearer(h: &HashMap<String, String>) -> String {
    let raw = strip(h.get(H_AUTHORIZATION).map_or("", String::as_str));
    let head: String = raw.chars().take(7).collect();
    if head.to_lowercase() == "bearer " {
        strip(&raw.chars().skip(7).collect::<String>()).to_string()
    } else {
        String::new()
    }
}

/// A credential either layer is willing to hash or compare: at most [`MAX_TOKEN_LEN`] code points
/// and pure ASCII. Every minted token is ASCII; a non-ASCII bearer is refused outright instead of
/// re-decoded (`brain_core.auth.headers.well_formed`).
pub fn well_formed(token: &str) -> bool {
    token.chars().count() <= MAX_TOKEN_LEN && token.is_ascii()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn forwarded_headers_are_dropped() {
        let h = [
            ("X-Forwarded-Email", "a"),
            ("x-real-ip", "b"),
            ("Accept", "c"),
        ];
        assert_eq!(
            strip_forwarded(h),
            vec![("accept".to_string(), "c".to_string())]
        );
    }

    #[test]
    fn a_credential_is_short_and_ascii() {
        assert!(well_formed(&"a".repeat(512)));
        assert!(!well_formed(&"a".repeat(513)));
        assert!(!well_formed("sbmcp_caf\u{e9}"));
    }

    #[test]
    fn bearer_is_case_insensitive_on_the_scheme() {
        let h = lower_headers(&[("Authorization", "  BEARER  tok ")]);
        assert_eq!(bearer(&h), "tok");
        assert_eq!(bearer(&lower_headers(&[("Authorization", "Basic x")])), "");
    }
}
