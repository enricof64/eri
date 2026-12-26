// SPDX-License-Identifier: MPL-2.0
//! Conversation grouping, a port of `brain-assist/assist/mailclient/threads.py` (the code, not its docstring: on a merge the
//! SMALLEST key survives, `sorted(found)[0]`, which is what contract §3 says). Pure functions over a small `Lookup`.
//!
//! Order of the rules: the provider's thread id for Gmail (trusted, never regrouped); the conversations of the messages this one
//! answers (In-Reply-To / References) or that already cited it; the IMAP adapter's own root id as a hint; a reply-prefixed subject
//! within 30 days sharing a correspondent; else a new conversation.

use regex::Regex;
use std::collections::BTreeSet;
use std::sync::LazyLock;

pub const SUBJECT_WINDOW_DAYS: i64 = 30;

static RE_PREFIX: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"(?i)^(?:\s*(?:re|fwd?|tr|r|aw|sv|vs|rv|antw|enc|rif|wg)(?:\[\d+\])?\s*:\s*)+")
        .expect("prefix regex")
});
static RE_TAG: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^(?:\s*\[[^\]]{1,30}\]\s*)+").expect("tag regex"));
static RE_MSGID: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"<[^<>\s]{1,300}>").expect("msgid regex"));
static RE_SPACES: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\s+").expect("space regex"));
static RE_SAFE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^[A-Za-z0-9_.:~=-]{1,300}$").expect("safe key regex"));

/// The subject without reply/forward prefixes and list tags, lower case, single spaces, at most 200 characters.
pub fn norm_subject(s: &str) -> String {
    let mut s = s.to_string();
    for _ in 0..3 {
        let s2 = RE_TAG.replace(&RE_PREFIX.replace(&s, ""), "").into_owned();
        if s2 == s {
            break;
        }
        s = s2;
    }
    RE_SPACES
        .replace_all(&s, " ")
        .trim()
        .to_lowercase()
        .chars()
        .take(200)
        .collect()
}

pub fn is_reply_subject(s: &str) -> bool {
    RE_PREFIX.is_match(s)
}

/// Every `<id>` of the headers, lower case, in order, without duplicates, at most 50.
pub fn message_ids(headers: &[&str]) -> Vec<String> {
    let mut out: Vec<String> = vec![];
    for h in headers {
        for m in RE_MSGID.find_iter(h) {
            let m = m.as_str().to_lowercase();
            if !out.contains(&m) {
                out.push(m);
            }
        }
    }
    out.truncate(50);
    out
}

/// `prefix:value` when URL-safe, else `prefix:` + the digest.
pub fn safe_key(prefix: &str, value: &str, digest: &str) -> String {
    let k = format!("{prefix}:{value}");
    if RE_SAFE.is_match(&k) {
        k
    } else {
        format!("{prefix}:{digest}")
    }
}

/// What the grouping asks of a mailbox. Every hash is the store's keyed hash: the lookup never sees text.
pub trait Lookup {
    fn keys_of_msgids(&self, hashes: &[String]) -> BTreeSet<String>;
    fn keys_citing(&self, own_hash: &str) -> BTreeSet<String>;
    fn keys_by_subject(
        &self,
        subject_hash: &str,
        ts: i64,
        window_s: i64,
        people: &[String],
    ) -> BTreeSet<String>;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Placement {
    pub key: String,
    /// Other keys that are the same conversation: re-key them to `key`.
    pub merge: Vec<String>,
}

pub struct PlaceIn<'a> {
    pub provider_thread: &'a str,
    pub is_gmail: bool,
    pub own_hash: &'a str,
    pub ref_hashes: &'a [String],
    pub subject: &'a str,
    pub ts: i64,
    pub people: &'a [String],
    pub fallback_id_hash: &'a str,
    pub subject_hash: &'a str,
}

/// Decide the conversation of one incoming message.
pub fn place(i: &PlaceIn, lookup: &dyn Lookup) -> Placement {
    let hint = if i.provider_thread.is_empty() {
        String::new()
    } else {
        safe_key("p", i.provider_thread, i.fallback_id_hash)
    };
    if !hint.is_empty() && i.is_gmail {
        return Placement {
            key: hint,
            merge: vec![],
        };
    }
    let mut found: BTreeSet<String> = BTreeSet::new();
    if !i.ref_hashes.is_empty() {
        found.extend(lookup.keys_of_msgids(i.ref_hashes));
    }
    if !i.own_hash.is_empty() {
        found.extend(lookup.keys_citing(i.own_hash));
    }
    if found.is_empty() && !hint.is_empty() {
        return Placement {
            key: hint,
            merge: vec![],
        };
    }
    if found.is_empty()
        && !i.subject.is_empty()
        && is_reply_subject(i.subject)
        && !i.subject_hash.is_empty()
        && !i.people.is_empty()
    {
        found = lookup.keys_by_subject(i.subject_hash, i.ts, SUBJECT_WINDOW_DAYS * 86400, i.people);
    }
    if found.is_empty() {
        let key = if i.own_hash.is_empty() {
            format!("i:{}", i.fallback_id_hash)
        } else {
            format!("m:{}", i.own_hash)
        };
        return Placement { key, merge: vec![] };
    }
    let mut keys = found.into_iter();
    let key = keys.next().expect("not empty");
    Placement {
        key,
        merge: keys.collect(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn subjects_are_normalised() {
        assert_eq!(
            norm_subject("RE: Re[2]: [list] Fwd:  Hello   World "),
            "hello world"
        );
        assert_eq!(norm_subject("AW: SV: Rif: Enc: Wg: Antw: TR: x"), "x");
        assert_eq!(norm_subject("Invoice"), "invoice");
        assert!(
            is_reply_subject("Re: x")
                && is_reply_subject("RE[2]: x")
                && !is_reply_subject("Regarding x")
        );
    }

    #[test]
    fn message_ids_dedupe_and_lowercase() {
        assert_eq!(message_ids(&["<A@x> <b@x>", "<a@X>"]), ["<a@x>", "<b@x>"]);
    }

    #[test]
    fn unsafe_values_fall_back_to_the_digest() {
        assert_eq!(safe_key("p", "abc-1", "dd"), "p:abc-1");
        assert_eq!(safe_key("p", "a b", "dd"), "p:dd");
    }
}
