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
    ///
    /// An admin (or an unrestricted token) does NOT open another person's personal scope: a person's timeline, notes, commitments
    /// and calendar are the owner's. The broad right covers the caller's own scope and the shared scopes
    /// (`ERI_PIM_SHARED_SCOPES`, default `family`); another person's scope is reachable only with the explicit break-glass setting
    /// `ERI_PIM_ADMIN_BREAK_GLASS` on, and every such access leaves a log line. A service credential (container to container)
    /// keeps acting for the persons it is scoped to; an explicit grant of a scope (`write_scopes`) still counts.
    pub fn can_use(&self, scope: &str) -> bool {
        let shared = shared_scopes();
        let glass = break_glass();
        let ok = self.can_use_with(scope, &shared, glass);
        if ok && glass && self.crosses_personal(scope, &shared) {
            // identifiers only (who, whose), never content: the audit line of the exception
            eri_obs::tracing::warn!(
                caller = %self.person,
                scope = %scope.trim().to_lowercase(),
                admin = self.admin,
                "pim: break-glass access to another person's scope"
            );
        }
        ok
    }

    /// The rule of [`Actor::can_use`] with its two settings passed in (pure, so the tests need no environment).
    pub fn can_use_with(&self, scope: &str, shared: &[String], break_glass: bool) -> bool {
        let u = scope.trim().to_lowercase();
        if u.is_empty() || self.deny.contains(&u) {
            return false;
        }
        let ws = self.write_scopes.as_ref().unwrap_or(&self.scopes);
        let broad = self.admin || self.unrestricted();
        if self.service {
            return broad || ws.contains(&u);
        }
        if broad {
            return !self.crosses_personal(&u, shared) || break_glass;
        }
        ws.contains(&u)
    }

    /// Is `scope` another person's personal scope (not the caller's own, not a shared one)?
    fn crosses_personal(&self, scope: &str, shared: &[String]) -> bool {
        let u = scope.trim().to_lowercase();
        u != self.person && !shared.contains(&u)
    }
}

/// The shared scopes an admin may reach (comma list, lowercase): `ERI_PIM_SHARED_SCOPES`, default `family`.
fn shared_scopes() -> Vec<String> {
    let l = eri_config::list(&eri_config::Env, "ERI_PIM_SHARED_SCOPES");
    if l.is_empty() {
        vec!["family".to_string()]
    } else {
        l.into_iter().map(|s| s.to_lowercase()).collect()
    }
}

/// The audited exception: an admin may read another person's scope while this is on. Off by default; read at every call, so it is
/// a switch and not a restart.
fn break_glass() -> bool {
    eri_config::flag(&eri_config::Env, "ERI_PIM_ADMIN_BREAK_GLASS")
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
    /// the separate secret of the administrative routes (`ERI_PIM_ADMIN_SECRET`); `None` = they verify with `secret` (legacy)
    admin_secret: Option<String>,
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
            admin_secret: None,
            now,
            seen: Mutex::new(HashMap::new()),
        })
    }

    /// Give the administrative routes their own secret: a request to one of them is then verified with it and with nothing
    /// else, so a caller that only holds the ordinary secret (the task client) cannot sign an administrative call. Too short
    /// or equal to the ordinary secret is refused (a copy would separate nothing).
    pub fn with_admin_secret(mut self, admin: &str) -> Result<ActorAuth, String> {
        if admin.len() < sig::SECRET_MIN_BYTES {
            return Err(format!(
                "ERI_PIM_ADMIN_SECRET must be at least {} bytes",
                sig::SECRET_MIN_BYTES
            ));
        }
        if admin == self.secret {
            return Err("ERI_PIM_ADMIN_SECRET must differ from ERI_PIM_ACTOR_SECRET".to_string());
        }
        self.admin_secret = Some(admin.to_string());
        Ok(self)
    }

    /// Is the administrative secret separate from the ordinary one?
    pub fn admin_separated(&self) -> bool {
        self.admin_secret.is_some()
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
        let key = match &self.admin_secret {
            Some(a) if is_admin_path(raw_path) => a.as_str(),
            _ => self.secret.as_str(),
        };
        let raw = match sig::verify(key, method, raw_path, rid, actor_b64, ts, sg, now) {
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

/// The routes only the Brain's orchestrator may call: erase, forget, export. (A new `/v1/pim/admin/*` route is covered by the
/// prefix.)
pub fn is_admin_path(path: &str) -> bool {
    path.starts_with("/v1/pim/admin/") || path == "/v1/pim/export.zip"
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

#[cfg(test)]
mod tests {
    use super::*;

    fn actor(person: &str, admin: bool, service: bool, scopes: &[&str]) -> Actor {
        Actor {
            person: person.into(),
            admin,
            service,
            via: "oidc".into(),
            scopes: scopes.iter().map(|s| s.to_string()).collect(),
            ..Default::default()
        }
    }

    fn shared() -> Vec<String> {
        vec!["family".to_string()]
    }

    fn signed_headers(secret: &str, method: &str, path: &str, rid: &str) -> axum::http::HeaderMap {
        let raw = eri_actorsig::canon::canonical_bytes(&serde_json::json!({
            "user_id": "nova", "service": true, "is_admin": true, "via": "task-client", "impersonator": "",
            "scopes": ["all"], "write_scopes": null, "deny": [], "space": null
        }))
        .unwrap();
        let b64 = eri_actorsig::b64::encode(&raw);
        let ts = 1000;
        let sg = sig::sign(secret, method, path, ts, rid, &b64).unwrap();
        let mut h = axum::http::HeaderMap::new();
        h.insert(H_ACTOR, b64.parse().unwrap());
        h.insert(H_TS, ts.to_string().parse().unwrap());
        h.insert(H_SIG, sg.parse().unwrap());
        h.insert(H_REQUEST_ID, rid.parse().unwrap());
        h
    }

    #[test]
    fn admin_routes_need_the_admin_secret_once_it_is_set() {
        let a = "a".repeat(40);
        let b = "b".repeat(40);
        let now: NowSecs = Arc::new(|| 1000);
        let auth = ActorAuth::new(&a, now.clone())
            .unwrap()
            .with_admin_secret(&b)
            .unwrap();
        let p = "/v1/pim/admin/erase-scope";
        // the ordinary secret signs ordinary routes, not administrative ones
        assert!(
            auth.check("POST", p, &signed_headers(&a, "POST", p, "r1"))
                .is_err()
        );
        assert!(
            auth.check("POST", p, &signed_headers(&b, "POST", p, "r2"))
                .is_ok()
        );
        let z = "/v1/pim/export.zip";
        assert!(
            auth.check("GET", z, &signed_headers(&a, "GET", z, "r3"))
                .is_err()
        );
        assert!(
            auth.check("GET", z, &signed_headers(&b, "GET", z, "r4"))
                .is_ok()
        );
        // and the admin secret does not open the ordinary routes
        let c = "/v1/crm/contacts";
        assert!(
            auth.check("GET", c, &signed_headers(&a, "GET", c, "r5"))
                .is_ok()
        );
        assert!(
            auth.check("GET", c, &signed_headers(&b, "GET", c, "r6"))
                .is_err()
        );
    }

    #[test]
    fn without_an_admin_secret_nothing_changes() {
        let a = "a".repeat(40);
        let now: NowSecs = Arc::new(|| 1000);
        let auth = ActorAuth::new(&a, now).unwrap();
        assert!(!auth.admin_separated());
        let p = "/v1/pim/admin/forget-person";
        assert!(
            auth.check("POST", p, &signed_headers(&a, "POST", p, "r1"))
                .is_ok()
        );
    }

    #[test]
    fn the_admin_secret_must_be_long_and_different() {
        let a = "a".repeat(40);
        let now: NowSecs = Arc::new(|| 1000);
        assert!(
            ActorAuth::new(&a, now.clone())
                .unwrap()
                .with_admin_secret("short")
                .is_err()
        );
        assert!(
            ActorAuth::new(&a, now)
                .unwrap()
                .with_admin_secret(&a)
                .is_err()
        );
    }

    #[test]
    fn an_admin_reads_their_own_and_the_shared_scopes_only() {
        let a = actor("nova", true, false, &["all"]);
        assert!(a.can_use_with("nova", &shared(), false));
        assert!(a.can_use_with("FAMILY", &shared(), false));
        assert!(
            !a.can_use_with("luna", &shared(), false),
            "another person's scope is theirs"
        );
    }

    #[test]
    fn break_glass_is_the_only_way_in_and_it_is_explicit() {
        let a = actor("nova", true, false, &["all"]);
        assert!(a.can_use_with("luna", &shared(), true));
        assert!(a.crosses_personal("luna", &shared()));
        assert!(!a.crosses_personal("nova", &shared()));
        assert!(!a.crosses_personal("family", &shared()));
    }

    #[test]
    fn an_unrestricted_token_is_no_better_than_an_admin() {
        let a = actor("nova", false, false, &["all"]);
        assert!(!a.can_use_with("luna", &shared(), false));
        assert!(a.can_use_with("nova", &shared(), false));
    }

    #[test]
    fn a_member_keeps_exactly_what_the_brain_granted() {
        let a = actor("nova", false, false, &["nova", "family"]);
        assert!(
            a.can_use_with("nova", &shared(), false) && a.can_use_with("family", &shared(), false)
        );
        assert!(!a.can_use_with("luna", &shared(), false));
        let mut ro = actor("nova", false, false, &["nova", "family"]);
        ro.write_scopes = Some(vec!["nova".into()]);
        assert!(
            ro.can_use_with("nova", &shared(), false)
                && !ro.can_use_with("family", &shared(), false)
        );
        // an explicit grant of someone's scope (the Brain's decision) still counts
        let g = actor("nova", false, false, &["nova", "luna"]);
        assert!(g.can_use_with("luna", &shared(), false));
    }

    #[test]
    fn a_service_credential_keeps_acting_for_the_persons_it_is_scoped_to() {
        let s = actor("nova", true, true, &["all"]);
        assert!(s.can_use_with("luna", &shared(), false));
        let t = actor("nova", false, true, &["luna"]);
        assert!(
            t.can_use_with("luna", &shared(), false) && !t.can_use_with("nova", &shared(), false)
        );
    }

    #[test]
    fn deny_wins_over_everything_and_empty_is_nothing() {
        let mut a = actor("nova", true, true, &["all"]);
        a.deny = vec!["luna".into()];
        assert!(!a.can_use_with("luna", &shared(), true));
        assert!(!a.can_use_with("  ", &shared(), true));
    }
}
