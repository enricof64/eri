// SPDX-License-Identifier: MPL-2.0
//! Who is calling `/v1/mail`: the signed actor of `eri-actorsig` (the same contract and the same shape as `eri-pim`).
//!
//! The Brain side resolves the caller, applies the rule "a person's own interactive session, never an agent's token", signs the
//! result with a secret it shares with this service and sends `X-ERI-Actor`, `X-ERI-Actor-Ts`, `X-ERI-Actor-Sig` and
//! `X-Request-Id`. Anything else that reaches the port has no signature and is refused whatever headers it carries: there is no
//! unsigned path, and no secret means no service (it refuses to start with the flag on). A signature is good once: inside the
//! +-30 s window the verifier remembers the signatures it has seen and refuses a repeat.
//!
//! The signature covers the method, the path as sent, the time, the request id and the actor. The query and the body are not
//! signed (the actor does not depend on them): the port must still stay on a private network.
//!
//! On top of the signature this service keeps its own "person only" rule, because the Python reference does: a service
//! credential, a work space, an impersonation, the LAN break-glass identity, an admin token or an anonymous caller never opens a
//! personal mailbox, even when the Brain signs it. What the signed actor cannot tell (an agent holding the person's own device
//! token looks like the person) is the signer's job: it must not sign such a request for `/v1/mail`.

use axum::http::{HeaderMap, HeaderName, HeaderValue};
use eri_actorsig::{H_ACTOR, H_REQUEST_ID, H_SIG, H_TS, sig};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

/// The caller, as the Brain resolved it (only what this service reads).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Actor {
    pub person: String,
    pub service: bool,
    pub in_space: bool,
    pub admin: bool,
    pub via: String,
    pub impersonator: String,
}

/// How the Brain authenticated callers that are allowed to speak for a person's mailbox.
const PERSON_VIA: [&str; 3] = ["oidc", "mcp-token", "app-token"];

impl Actor {
    /// May this caller open a personal mailbox? (`brain_assist.mail_card.require_person`, minus what only the signer knows.)
    pub fn is_person(&self) -> bool {
        !self.person.is_empty()
            && !self.service
            && !self.in_space
            && !self.admin
            && self.impersonator.is_empty()
            && PERSON_VIA.contains(&self.via.as_str())
    }
}

/// Why a request has no caller. For the log; the client always reads the same 403.
pub type Refusal = &'static str;

pub type NowSecs = Arc<dyn Fn() -> i64 + Send + Sync>;

pub fn system_now() -> NowSecs {
    Arc::new(|| {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0, |d| d.as_secs() as i64)
    })
}

/// Signatures kept in memory this many seconds (twice the window: a signature can be good 30 s early and 30 s late).
const KEEP_S: i64 = 2 * sig::WINDOW_S + 2;
const MAX_SEEN: usize = 200_000;

pub struct ActorAuth {
    secret: String,
    now: NowSecs,
    seen: Mutex<HashMap<String, i64>>,
}

impl ActorAuth {
    /// A secret shorter than 32 bytes is refused (an empty one too: there is no unsigned mode).
    pub fn new(secret: &str, now: NowSecs) -> Result<ActorAuth, String> {
        if secret.len() < sig::SECRET_MIN_BYTES {
            return Err(format!(
                "ERI_MAIL_ACTOR_SECRET must be at least {} bytes",
                sig::SECRET_MIN_BYTES
            ));
        }
        Ok(ActorAuth {
            secret: secret.to_string(),
            now,
            seen: Mutex::new(HashMap::new()),
        })
    }

    pub fn verify(&self, method: &str, raw_path: &str, h: &HeaderMap) -> Result<Actor, Refusal> {
        let get = |k: &str| h.get(k).and_then(|v| v.to_str().ok());
        let (Some(actor_b64), Some(ts), Some(sg), Some(rid)) =
            (get(H_ACTOR), get(H_TS), get(H_SIG), get(H_REQUEST_ID))
        else {
            return Err("no signed actor");
        };
        let now = (self.now)();
        let raw = match sig::verify(&self.secret, method, raw_path, rid, actor_b64, ts, sg, now) {
            sig::Verdict::Ok(raw) => raw,
            v => return Err(v.code()),
        };
        {
            let Ok(mut seen) = self.seen.lock() else {
                return Err("verifier unavailable");
            };
            seen.retain(|_, t| now - *t <= KEEP_S);
            if seen.len() >= MAX_SEEN {
                return Err("verifier busy");
            }
            if seen.insert(sg.to_string(), now).is_some() {
                return Err("replay");
            }
        }
        let v: Value = serde_json::from_slice(&raw).map_err(|_| "bad_actor")?;
        from_value(&v).ok_or("bad_actor")
    }
}

fn from_value(v: &Value) -> Option<Actor> {
    let person = v.get("user_id")?.as_str()?.trim().to_lowercase();
    if person.is_empty() {
        return None;
    }
    Some(Actor {
        person,
        service: v.get("service")?.as_bool()?,
        in_space: v.get("space").is_some_and(|s| !s.is_null()),
        admin: v.get("is_admin")?.as_bool()?,
        via: v.get("via")?.as_str()?.to_string(),
        impersonator: v.get("impersonator")?.as_str()?.to_string(),
    })
}

/// Replace whatever identity headers the caller sent with the verified ones, so the routes (which read `X-ERI-Person` and
/// `X-ERI-Actor-Kind`) can only ever see what the signature vouches for. A caller that is not a plain person gets kind `other`
/// and the routes answer 403 `mail.person_only`.
pub fn stamp(h: &mut HeaderMap, actor: &Actor) {
    let person = HeaderName::from_static("x-eri-person");
    let kind = HeaderName::from_static("x-eri-actor-kind");
    h.remove(&person);
    h.remove(&kind);
    let (p, k) = if actor.is_person() {
        (actor.person.as_str(), "person")
    } else {
        ("", "other")
    };
    if let Ok(v) = HeaderValue::from_str(p) {
        h.insert(person, v);
    }
    h.insert(kind, HeaderValue::from_static(k));
}
