// SPDX-License-Identifier: MPL-2.0
//! Who is calling the internal API (port 8800): the signed actor of `eri-actorsig`.
//!
//! The Brain's API resolves the caller (token, session, grants), signs the result with a secret it shares with this service
//! and sends it in `X-ERI-Actor`, `X-ERI-Actor-Ts`, `X-ERI-Actor-Sig` and `X-Request-Id`. Anything else that reaches the port
//! has no signature and is refused, whatever headers it carries: there is no unsigned path, and no secret means no caller
//! (the service refuses to start with the flag on and no secret). A signature is good once: inside the +-30 s window the
//! verifier remembers the signatures it has seen and refuses a repeat (`eri-actorsig` leaves replay to the caller).
//!
//! The signature covers the method, the path as sent, the time, the request id and the actor. The query and the body are not
//! signed (the actor does not depend on them): the port must still stay on a private network.

use eri_actorsig::{H_ACTOR, H_REQUEST_ID, H_SIG, H_TS, sig};
use serde_json::Value;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};

/// The caller, as the Brain resolved it.
#[derive(Debug, Clone, Default)]
pub struct Actor {
    /// who the request is made as (lowercase)
    pub person: String,
    /// the credential between containers (a service token): may act for anyone it is scoped to
    pub service: bool,
    /// a work space: never gets sensitive notes
    pub in_space: bool,
    pub admin: bool,
    /// how the Brain authenticated the caller (`oidc`, `mcp-token`, ...) and who is impersonated, if anyone
    pub via: String,
    pub impersonator: String,
    /// scopes the caller may read; `all` means no limit
    pub scopes: Vec<String>,
    /// scopes the caller may write; `None` means the same as `scopes`
    pub write_scopes: Option<Vec<String>>,
    /// scopes this request never touches, whatever the privilege
    pub deny: Vec<String>,
}

impl Actor {
    /// The scope a call without `user_id` is about: the caller. (The Brain's adapter always sends the `user_id` it resolved, a
    /// work space's included.)
    pub fn default_scope(&self) -> String {
        self.person.clone()
    }

    fn unrestricted(&self) -> bool {
        self.scopes.iter().any(|s| s == "all")
    }

    /// May the caller act on `scope`'s personal services? A person's address book and calendar are the person's own (or a shared
    /// group's they belong to): a read-only grant opens memories and documents, never the live service behind them, so this is
    /// the WRITE right for reads too (the rule of the Brain's `_guard_service`).
    pub fn can_use(&self, scope: &str) -> bool {
        let u = scope.trim().to_lowercase();
        if u.is_empty() || self.deny.contains(&u) {
            return false;
        }
        if self.admin || self.unrestricted() {
            return true;
        }
        let ws = self.write_scopes.as_ref().unwrap_or(&self.scopes);
        ws.contains(&u)
    }
}

/// Why a request has no caller. For the log; the client always reads the same 403.
pub type Refusal = &'static str;

/// What the middleware hands the handlers.
#[derive(Debug, Clone)]
pub struct Verified(pub Result<Actor, Refusal>);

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
                "ERI_PIM_ACTOR_SECRET must be at least {} bytes",
                sig::SECRET_MIN_BYTES
            ));
        }
        Ok(ActorAuth {
            secret: secret.to_string(),
            now,
            seen: Mutex::new(HashMap::new()),
        })
    }

    pub fn verify(&self, method: &str, raw_path: &str, h: &axum::http::HeaderMap) -> Verified {
        Verified(self.check(method, raw_path, h))
    }

    fn check(
        &self,
        method: &str,
        raw_path: &str,
        h: &axum::http::HeaderMap,
    ) -> Result<Actor, Refusal> {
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
        // the signature is good once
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

fn strings(v: &Value) -> Option<Vec<String>> {
    v.as_array()?
        .iter()
        .map(|x| x.as_str().map(|s| s.trim().to_lowercase()))
        .collect()
}

fn from_value(v: &Value) -> Option<Actor> {
    let person = v.get("user_id")?.as_str()?.trim().to_lowercase();
    if person.is_empty() {
        return None;
    }
    let space = v.get("space").filter(|s| !s.is_null());
    Some(Actor {
        person,
        service: v.get("service")?.as_bool()?,
        in_space: space.is_some(),
        admin: v.get("is_admin")?.as_bool()?,
        via: v.get("via")?.as_str()?.to_string(),
        impersonator: v.get("impersonator")?.as_str()?.to_string(),
        scopes: strings(v.get("scopes")?)?,
        write_scopes: match v.get("write_scopes")? {
            Value::Null => None,
            w => Some(strings(w)?),
        },
        deny: strings(v.get("deny")?)?,
    })
}
