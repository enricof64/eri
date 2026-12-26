// SPDX-License-Identifier: MPL-2.0
//! The shadow digest of D2: what `X-ERI-Actor-Digest` carries, and how two of them compare.
//!
//! Three states, never confused: `actor:<hex>` (the SHA-256 of the actor's canonical bytes),
//! `refusal:<hex>` (of the canonical `{"code", "status"}` of the refusal), and no header at all (the
//! route never resolved an actor, which is not a difference).

use serde_json::{Value, json};
use sha2::{Digest as _, Sha256};

use crate::canon::{CanonError, canonical_bytes};

/// What one side resolved.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Resolved {
    /// Nothing: the route did not ask for an actor.
    Nothing,
    Actor([u8; 32]),
    Refusal([u8; 32]),
}

fn sha(b: &[u8]) -> [u8; 32] {
    Sha256::digest(b).into()
}

fn hex(h: &[u8; 32]) -> String {
    h.iter().map(|b| format!("{b:02x}")).collect()
}

/// The digest of an actor already written canonically.
pub fn actor(canonical: &[u8]) -> Resolved {
    Resolved::Actor(sha(canonical))
}

/// The digest of a refusal; `code` is the `X-Error-Code` header (`None`: there was none).
pub fn refusal(status: u16, code: Option<&str>) -> Result<Resolved, CanonError> {
    let v: Value = json!({"code": code, "status": status});
    Ok(Resolved::Refusal(sha(&canonical_bytes(&v)?)))
}

impl Resolved {
    /// The header value, or `None` for [`Resolved::Nothing`].
    pub fn header(&self) -> Option<String> {
        match self {
            Resolved::Nothing => None,
            Resolved::Actor(h) => Some(format!("actor:{}", hex(h))),
            Resolved::Refusal(h) => Some(format!("refusal:{}", hex(h))),
        }
    }

    /// A header value as one side sent it. `None` for anything that is not exactly the one
    /// spelling (lower-case hex, 64 digits, one of the two prefixes).
    pub fn parse(value: &str) -> Option<Resolved> {
        let (kind, h) = value.split_once(':')?;
        if h.len() != 64 || !h.bytes().all(|c| matches!(c, b'0'..=b'9' | b'a'..=b'f')) {
            return None;
        }
        let mut out = [0u8; 32];
        for (i, b) in out.iter_mut().enumerate() {
            *b = u8::from_str_radix(&h[2 * i..2 * i + 2], 16).ok()?;
        }
        match kind {
            "actor" => Some(Resolved::Actor(out)),
            "refusal" => Some(Resolved::Refusal(out)),
            _ => None,
        }
    }
}

/// The verdict of comparing what the proxy resolved with what the service answered.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Comparison {
    /// Same actor, or same refusal.
    Same,
    /// The service resolved no actor: nothing to compare (not counted as a difference).
    NotResolved,
    /// Both resolved an actor and they differ: the one that stops D5.
    ActorDiffers,
    /// Both refused, with another status or code.
    RefusalDiffers,
    /// One resolved an actor and the other refused.
    KindDiffers,
    /// The service's header was there but unreadable.
    Unreadable,
}

/// `mine` is what the proxy computed; `theirs` is the raw header of the service's response (`None`
/// when the service sent none).
pub fn compare(mine: &Resolved, theirs: Option<&str>) -> Comparison {
    let Some(raw) = theirs else {
        return Comparison::NotResolved;
    };
    let Some(t) = Resolved::parse(raw) else {
        return Comparison::Unreadable;
    };
    match (mine, &t) {
        (Resolved::Actor(a), Resolved::Actor(b)) => {
            if a == b {
                Comparison::Same
            } else {
                Comparison::ActorDiffers
            }
        }
        (Resolved::Refusal(a), Resolved::Refusal(b)) => {
            if a == b {
                Comparison::Same
            } else {
                Comparison::RefusalDiffers
            }
        }
        // the proxy resolved nothing but the service did: the proxy is the one that is behind
        _ => Comparison::KindDiffers,
    }
}

/// A header the proxy removes from every inbound request and every response: the whole
/// `X-ERI-Actor*` family (a client must never be able to hand the proxy a digest or a signature).
pub fn must_strip(header_name: &str) -> bool {
    header_name.to_ascii_lowercase().starts_with("x-eri-actor")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn three_states_and_the_header_round_trips() {
        assert_eq!(Resolved::Nothing.header(), None);
        let a = actor(b"{}");
        let r = refusal(403, None).unwrap();
        assert_ne!(a.header(), r.header());
        assert_eq!(Resolved::parse(&a.header().unwrap()), Some(a.clone()));
        assert_eq!(Resolved::parse(&r.header().unwrap()), Some(r));
        assert_eq!(refusal(403, None).unwrap(), refusal(403, None).unwrap());
        assert_ne!(
            refusal(403, None).unwrap(),
            refusal(403, Some("x")).unwrap()
        );
    }

    #[test]
    fn comparison_cases() {
        let a = actor(b"{\"a\":1}");
        let b = actor(b"{\"a\":2}");
        let r = refusal(403, None).unwrap();
        let h = |x: &Resolved| x.header();
        assert_eq!(compare(&a, None), Comparison::NotResolved);
        assert_eq!(compare(&a, h(&a).as_deref()), Comparison::Same);
        assert_eq!(compare(&a, h(&b).as_deref()), Comparison::ActorDiffers);
        assert_eq!(compare(&r, h(&r).as_deref()), Comparison::Same);
        assert_eq!(
            compare(&r, h(&refusal(401, None).unwrap()).as_deref()),
            Comparison::RefusalDiffers
        );
        assert_eq!(compare(&a, h(&r).as_deref()), Comparison::KindDiffers);
        assert_eq!(
            compare(&Resolved::Nothing, h(&a).as_deref()),
            Comparison::KindDiffers
        );
        assert_eq!(compare(&a, Some("actor:xyz")), Comparison::Unreadable);
        assert_eq!(
            compare(&a, Some(&h(&a).unwrap().to_uppercase())),
            Comparison::Unreadable
        );
    }

    #[test]
    fn the_actor_family_is_stripped() {
        for n in ["X-ERI-Actor", "x-eri-actor-digest", "X-ERI-ACTOR-TS"] {
            assert!(must_strip(n));
        }
        for n in ["X-ERI-Peer", "X-Request-Id", "Authorization", ""] {
            assert!(!must_strip(n));
        }
    }
}
