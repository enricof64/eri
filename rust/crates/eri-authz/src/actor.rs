// SPDX-License-Identifier: MPL-2.0
//! The Actor and its resolver (port of `brain_core.auth.actor` and the checks of `deps`).
//!
//! Precedence: OIDC identity > admin token > MCP token > service token. The identity wins over the
//! admin token on purpose: behind an authenticating proxy the admin/service token is injected on
//! EVERY request, so if the token won everybody would be an administrator.

use std::collections::{BTreeSet, HashMap};
use std::fmt;

use crate::capabilities;
use crate::headers::{
    H_ADMIN_TOKEN, H_BRAIN_SPACE, H_FORWARDED_EMAIL, H_IMPERSONATION, H_ORIGIN, H_PROXY_SECRET,
    MCP_TOKEN_PREFIX, bearer, lower_headers, well_formed,
};
use crate::impersonation;
use crate::registry::Registry;
use crate::spaces::{self, SpaceContext, SpaceRequest};
use crate::tokens::{SCOPE_ALL, TokenVerdict};
use crate::util::{code_points, ct_eq, norm, norm_opt, strip};

/// The read-only service token (eri-brain-api registers it from `BRAIN_REST_TOKEN_RO`).
pub const READ_ONLY_TOKEN_NAME: &str = "internal-services-ro";

pub const VIA_OIDC: &str = "oidc";
pub const VIA_ADMIN_TOKEN: &str = "admin-token";
pub const VIA_MCP_TOKEN: &str = "mcp-token";
pub const VIA_SERVICE_TOKEN: &str = "service-token";
pub const VIA_LAN: &str = "lan";
pub const VIA_IMPERSONATION: &str = "impersonation";
pub const VIA_ANONYMOUS: &str = "anonymous";

/// Shortest `BRAIN_PROXY_SECRET` that is believed.
pub const PROXY_SECRET_MIN: usize = 32;

/// A refusal: an HTTP status, a message that never holds a credential, and the optional
/// `X-Error-Code` header.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AuthError {
    pub status: u16,
    pub detail: String,
    pub code: Option<String>,
}

impl AuthError {
    pub fn new(status: u16, detail: &str) -> AuthError {
        AuthError {
            status,
            detail: detail.to_string(),
            code: None,
        }
    }
    pub fn with_code(status: u16, detail: &str, code: &str) -> AuthError {
        AuthError {
            status,
            detail: detail.to_string(),
            code: Some(code.to_string()),
        }
    }
}

impl fmt::Display for AuthError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} {}", self.status, self.detail)
    }
}

impl std::error::Error for AuthError {}

impl From<spaces::SpaceError> for AuthError {
    fn from(e: spaces::SpaceError) -> AuthError {
        AuthError {
            status: e.status,
            detail: e.message,
            code: Some(e.code.to_string()),
        }
    }
}

// ── the Actor ────────────────────────────────────────────────────────────────────

/// Who is calling, how they proved it, and what they may touch.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Actor {
    pub user_id: String,
    pub is_admin: bool,
    pub via: String,
    pub email: String,
    /// Scopes the actor may READ; `["all"]` = no limit.
    pub scopes: Vec<String>,
    /// Scopes the actor may WRITE; `None` = the same as `scopes`.
    pub write_scopes: Option<Vec<String>>,
    /// The active work space (`None` = the personal space).
    pub space: Option<SpaceContext>,
    /// Scopes this request never touches, whatever the scope or privilege.
    pub deny: BTreeSet<String>,
    pub bound_space: String,
    pub bound_project: String,
    pub capabilities: Option<BTreeSet<String>>,
    /// Credential between containers (service token, or a service-named MCP token).
    pub service: bool,
    /// The read-only service credential (the MCP token named `internal-services-ro`, scope `all`,
    /// not bound to a space). Not `service`: it never selects a space. Only [`ActorResolver::apply_origin`]
    /// reads it, to narrow it on the LAN port like the full one.
    pub read_only: bool,
    pub impersonator: String,
    pub imp_session: String,
}

impl Actor {
    /// True if the scope has no limit (service token, admin token, `all`).
    pub fn unrestricted(&self) -> bool {
        self.scopes.iter().any(|s| s == SCOPE_ALL)
    }

    /// May the actor act on `user_id`'s data? (Admin is not enough: that is about the registry.)
    pub fn allows(&self, user_id: &str) -> bool {
        let u = norm(user_id);
        !u.is_empty()
            && !self.deny.contains(&u)
            && (self.unrestricted() || self.scopes.contains(&u))
    }

    /// Whose data a request without `user_id` acts on.
    pub fn data_user(&self) -> &str {
        self.space
            .as_ref()
            .map_or(self.user_id.as_str(), |s| s.scope_id.as_str())
    }

    /// May the actor WRITE `user_id`'s data? A reader grant reads and never writes.
    pub fn can_write(&self, user_id: &str) -> bool {
        let u = norm(user_id);
        if u.is_empty() || self.deny.contains(&u) {
            return false;
        }
        if self.is_admin || self.unrestricted() {
            return true;
        }
        self.write_scopes
            .as_ref()
            .unwrap_or(&self.scopes)
            .contains(&u)
    }

    pub fn ensure_write(&self, user_id: &str) -> Result<String, AuthError> {
        let uid = norm(user_id);
        if uid.is_empty() {
            return Err(AuthError::new(422, "missing user_id"));
        }
        if self.can_write(&uid) {
            return Ok(uid);
        }
        if self.allows(&uid) {
            return Err(AuthError::with_code(
                403,
                "user is readable but not writable for you",
                "scope.read_only",
            ));
        }
        Err(AuthError::new(403, "not authorised for this user"))
    }

    pub fn is_self(&self, user_id: &str) -> bool {
        norm(user_id) == self.user_id
    }

    pub fn ensure_admin(&self) -> Result<(), AuthError> {
        if self.is_admin {
            Ok(())
        } else {
            Err(AuthError::new(403, "administrator privileges required"))
        }
    }

    pub fn ensure_self_or_admin(&self, user_id: &str) -> Result<String, AuthError> {
        let uid = norm(user_id);
        if !self.is_admin && !self.is_self(&uid) {
            return Err(AuthError::new(
                403,
                "you can only manage your own connections",
            ));
        }
        Ok(uid)
    }

    /// The data rule: the administrator passes (unless the scope is denied), everybody else needs
    /// the scope.
    pub fn ensure_scope(&self, user_id: &str) -> Result<String, AuthError> {
        let uid = norm(user_id);
        if uid.is_empty() {
            return Err(AuthError::new(422, "missing user_id"));
        }
        if (self.is_admin && !self.deny.contains(&uid)) || self.allows(&uid) {
            return Ok(uid);
        }
        Err(AuthError::new(403, "not authorised for this user"))
    }

    /// A copy with another read set; the write set is narrowed with it (writing never reaches past
    /// reading).
    pub fn with_scopes(&self, scopes: Vec<String>) -> Actor {
        let write = self
            .write_scopes
            .as_ref()
            .map(|w| w.iter().filter(|x| scopes.contains(x)).cloned().collect());
        Actor {
            scopes,
            write_scopes: write,
            ..self.clone()
        }
    }
}

// ── configuration ────────────────────────────────────────────────────────────────

/// Environment-derived knobs, injectable so tests never read the environment.
///
/// Holds three secrets: `Debug` is written by hand and prints none of them.
#[derive(Clone, PartialEq, Eq)]
pub struct AuthConfig {
    pub admin_token: String,
    pub rest_token: String,
    /// `X-Forwarded-Email` counts only behind the authenticating proxy.
    pub trust_identity_header: bool,
    /// `BRAIN_PROXY_SECRET` (>= 32 characters): the email is believed only with it (constant time).
    pub proxy_secret: String,
    pub allow_unsigned_identity: bool,
    pub allow_anonymous: bool,
    pub spaces_enabled: bool,
    /// MCP tokens with these names are service credentials.
    pub service_token_names: Vec<String>,
    /// The LAN port's injected credentials are narrowed to the primary person.
    pub lan_narrow: bool,
}

impl Default for AuthConfig {
    /// The dataclass defaults of Python (direct construction, i.e. tests).
    fn default() -> AuthConfig {
        AuthConfig {
            admin_token: String::new(),
            rest_token: String::new(),
            trust_identity_header: false,
            proxy_secret: String::new(),
            allow_unsigned_identity: true,
            allow_anonymous: false,
            spaces_enabled: false,
            service_token_names: vec!["internal-services".to_string()],
            lan_narrow: true,
        }
    }
}

impl fmt::Debug for AuthConfig {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        let set = |s: &str| if s.is_empty() { "unset" } else { "<redacted>" };
        f.debug_struct("AuthConfig")
            .field("admin_token", &set(&self.admin_token))
            .field("rest_token", &set(&self.rest_token))
            .field("proxy_secret", &set(&self.proxy_secret))
            .field("trust_identity_header", &self.trust_identity_header)
            .field("allow_unsigned_identity", &self.allow_unsigned_identity)
            .field("allow_anonymous", &self.allow_anonymous)
            .field("spaces_enabled", &self.spaces_enabled)
            .field("service_token_names", &self.service_token_names)
            .field("lan_narrow", &self.lan_narrow)
            .finish()
    }
}

fn truthy_env(v: Option<&String>, default: &str) -> bool {
    let raw = v.filter(|s| !s.is_empty()).map_or(default, String::as_str);
    ["1", "true", "yes", "si", "sì", "on"].contains(&norm(raw).as_str())
}

impl AuthConfig {
    /// `AuthConfig.from_env`: the same variables, the same defaults.
    pub fn from_env(env: &HashMap<String, String>) -> AuthConfig {
        let get = |k: &str| env.get(k).filter(|s| !s.is_empty());
        let trust = truthy_env(env.get("BRAIN_TRUST_IDENTITY_HEADER"), "0");
        let mut secret = strip(
            get("BRAIN_PROXY_SECRET")
                .or_else(|| get("ASSIST_PROXY_SECRET"))
                .map_or("", String::as_str),
        )
        .to_string();
        if !secret.is_empty() && code_points(&secret) < PROXY_SECRET_MIN {
            tracing::warn!(
                "BRAIN_PROXY_SECRET is shorter than {PROXY_SECRET_MIN} characters: ignored"
            );
            secret.clear();
        }
        let unsigned_ok = truthy_env(env.get("BRAIN_ALLOW_UNSIGNED_IDENTITY"), "0");
        if trust && secret.is_empty() && !unsigned_ok {
            tracing::error!(
                "BRAIN_TRUST_IDENTITY_HEADER=1 without BRAIN_PROXY_SECRET: requests carrying X-Forwarded-Email are refused (403)"
            );
        }
        let names: Vec<String> = get("BRAIN_SERVICE_TOKEN_NAMES")
            .map_or("internal-services", String::as_str)
            .split(',')
            .map(norm)
            .filter(|n| !n.is_empty())
            .collect();
        AuthConfig {
            admin_token: strip(get("BRAIN_ADMIN_TOKEN").map_or("", String::as_str)).to_string(),
            rest_token: strip(get("BRAIN_REST_TOKEN").map_or("", String::as_str)).to_string(),
            trust_identity_header: trust,
            proxy_secret: secret,
            allow_unsigned_identity: unsigned_ok,
            allow_anonymous: truthy_env(env.get("BRAIN_ALLOW_ANONYMOUS"), "0"),
            spaces_enabled: truthy_env(env.get("SPACES_ENABLED"), "0"),
            lan_narrow: truthy_env(env.get("BRAIN_LAN_NARROW"), "1"),
            service_token_names: names,
        }
    }
}

// ── the resolver ─────────────────────────────────────────────────────────────────

/// Why a verifier could not answer: the service refused with a status of its own (propagated), or
/// it failed (the resolver answers 503: fail closed, a revoked token must not pass during an outage).
#[derive(Debug, Clone)]
pub enum VerifyFailure {
    Http(AuthError),
    Failed,
}

/// An open «configura come» session: the person the administrator acts as.
#[derive(Debug, Clone)]
pub struct ImpSession {
    pub target: String,
    pub session_id: String,
}

type McpVerifier = Box<dyn Fn(&str) -> Result<Option<TokenVerdict>, VerifyFailure> + Send + Sync>;
type ImpVerifier =
    Box<dyn Fn(&str, &str) -> Result<Option<ImpSession>, VerifyFailure> + Send + Sync>;

/// Turns request headers into an [`Actor`], or refuses.
pub struct ActorResolver {
    pub config: AuthConfig,
    /// `BRAIN_DEFAULT_USER`, normalised: who stands in when the registry names no primary person.
    pub default_user: String,
    mcp_verifier: Option<McpVerifier>,
    imp_verifier: Option<ImpVerifier>,
    now_micros: Option<i128>,
}

impl ActorResolver {
    pub fn new(config: AuthConfig, default_user: &str) -> ActorResolver {
        let d = norm(default_user);
        ActorResolver {
            config,
            default_user: if d.is_empty() { "owner".to_string() } else { d },
            mcp_verifier: None,
            imp_verifier: None,
            now_micros: None,
        }
    }

    /// The verifier of MCP tokens (without one, an `sbmcp_` token is refused, never ignored).
    pub fn with_mcp_verifier<F>(mut self, f: F) -> ActorResolver
    where
        F: Fn(&str) -> Result<Option<TokenVerdict>, VerifyFailure> + Send + Sync + 'static,
    {
        self.mcp_verifier = Some(Box::new(f));
        self
    }

    /// The verifier of impersonation sessions: `(token, administrator) -> session`.
    pub fn with_imp_verifier<F>(mut self, f: F) -> ActorResolver
    where
        F: Fn(&str, &str) -> Result<Option<ImpSession>, VerifyFailure> + Send + Sync + 'static,
    {
        self.imp_verifier = Some(Box::new(f));
        self
    }

    /// Pin the clock (microseconds since the epoch) used for membership expiry; default: system.
    pub fn with_clock(mut self, now_micros: i128) -> ActorResolver {
        self.now_micros = Some(now_micros);
        self
    }

    fn primary_or_default(&self, reg: &Registry) -> String {
        let p = reg.primary_user();
        if p.is_empty() {
            self.default_user.clone()
        } else {
            p
        }
    }

    /// Resolve from any list of headers; the whole logic lives here.
    pub fn resolve_headers<K: AsRef<str>, V: AsRef<str>>(
        &self,
        reg: &Registry,
        headers: &[(K, V)],
        path: &str,
    ) -> Result<Actor, AuthError> {
        let h = lower_headers(headers);
        let mut act = self.by_identity(reg, &h)?;
        if act.is_none() {
            act = self.by_admin_token(reg, &h)?;
        }
        if act.is_none() {
            act = self.by_mcp_token(reg, &h)?;
        }
        if act.is_none() {
            act = self.by_service_token(reg, &h);
        }
        if act.is_none() && self.config.allow_anonymous {
            let primary = self.primary_or_default(reg);
            act = Some(Actor {
                user_id: primary.clone(),
                via: VIA_ANONYMOUS.to_string(),
                scopes: reg.expand_scopes(&primary),
                write_scopes: reg.writable_scopes(&primary),
                ..Actor::default()
            });
        }
        let act = act.ok_or_else(|| AuthError::new(403, "not authenticated"))?;
        let act = self.apply_origin(reg, act, h.get(H_ORIGIN).map_or("", String::as_str));
        let act = self.apply_impersonation(
            reg,
            act,
            h.get(H_IMPERSONATION).map_or("", String::as_str),
            path,
        )?;
        // A session sees her personal space: the administrator's own work-space selector is ignored.
        let requested = if act.impersonator.is_empty() {
            h.get(H_BRAIN_SPACE).map_or("", String::as_str)
        } else {
            ""
        };
        self.apply_space(reg, act, requested)
    }

    /// The unauthenticated LAN port injects the admin and service token for everybody: on that port
    /// the actor is the primary person, not an administrator. Narrowing only.
    pub fn apply_origin(&self, reg: &Registry, act: Actor, origin: &str) -> Actor {
        if !self.config.lan_narrow || norm(origin) != "lan" {
            return act;
        }
        let injected = matches!(
            act.via.as_str(),
            VIA_ADMIN_TOKEN | VIA_SERVICE_TOKEN | VIA_ANONYMOUS
        ) || (act.via == VIA_MCP_TOKEN && (act.service || act.read_only));
        if !injected {
            return act;
        }
        let primary = self.primary_or_default(reg);
        Actor {
            user_id: primary.clone(),
            via: VIA_LAN.to_string(),
            scopes: reg.expand_scopes(&primary),
            write_scopes: reg.writable_scopes(&primary),
            ..Actor::default()
        }
    }

    /// A valid session turns the administrator's OIDC actor into the person's own (non-admin)
    /// actor. Invalid/expired/forged: 403, except on the session's own routes.
    pub fn apply_impersonation(
        &self,
        reg: &Registry,
        act: Actor,
        token: &str,
        path: &str,
    ) -> Result<Actor, AuthError> {
        let token = strip(token);
        if token.is_empty() {
            return Ok(act);
        }
        let own = path.split('?').next().unwrap_or("").trim_end_matches('/');
        let own = [
            "/v1/impersonation/status",
            "/v1/impersonation/end",
            "/v1/impersonation/start",
        ]
        .iter()
        .any(|s| own.ends_with(s));
        // The two routes that only look at, or end, a session: they stay reachable when the
        // session store is down, or the administrator could not even clear her cookie. `start` is
        // not one of them: with her own actor it would skip the nested-session rule.
        let exit_route = ["/v1/impersonation/status", "/v1/impersonation/end"]
            .iter()
            .any(|s| {
                path.split('?')
                    .next()
                    .unwrap_or("")
                    .trim_end_matches('/')
                    .ends_with(s)
            });
        let expired = || {
            AuthError::with_code(
                403,
                "impersonation session invalid or expired",
                impersonation::EXPIRED,
            )
        };
        let mut verdict = None;
        if act.via == VIA_OIDC
            && act.is_admin
            && let Some(v) = &self.imp_verifier
        {
            verdict = match v(token, &act.user_id) {
                Ok(x) => x,
                Err(VerifyFailure::Http(e)) => return Err(e),
                Err(VerifyFailure::Failed) => {
                    if exit_route {
                        return Ok(act); // store down: the real administrator can still look at / end it
                    }
                    return Err(AuthError::new(503, "impersonation verification failed"));
                }
            };
        }
        let Some(verdict) = verdict else {
            return if own { Ok(act) } else { Err(expired()) };
        };
        let target = norm(&verdict.target);
        let d = reg.active(&target);
        if target.is_empty()
            || d.is_none_or(|d| d.kind.as_deref() != Some("human"))
            || target == act.user_id
        {
            return if own { Ok(act) } else { Err(expired()) };
        }
        Ok(Actor {
            user_id: target.clone(),
            via: VIA_IMPERSONATION.to_string(),
            scopes: reg.expand_scopes(&target),
            write_scopes: reg.writable_scopes(&target),
            impersonator: act.user_id,
            imp_session: verdict.session_id,
            ..Actor::default()
        })
    }

    /// Narrow `act` to its active space: the personal space (plus `deny` = every work-space scope), or
    /// a work space (the person stays `user_id`, the data become the space's scopes only, no admin
    /// shortcut).
    pub fn apply_space(
        &self,
        reg: &Registry,
        act: Actor,
        requested: &str,
    ) -> Result<Actor, AuthError> {
        let deny = spaces::space_scope_ids(reg);
        let rq = SpaceRequest {
            person: &act.user_id,
            requested,
            bound: &act.bound_space,
            service: act.service,
            enabled: self.config.spaces_enabled,
            bound_project: if act.bound_space.is_empty() {
                ""
            } else {
                &act.bound_project
            },
            now: self.now_micros,
        };
        let Some(active) = spaces::resolve_active_space(reg, &rq)? else {
            return Ok(if deny.is_empty() {
                act
            } else {
                Actor { deny, ..act }
            });
        };
        let readable = active.readable.clone();
        let write_scopes = active
            .writable
            .iter()
            .filter(|w| readable.contains(w))
            .cloned()
            .collect();
        let deny = deny.into_iter().filter(|d| !readable.contains(d)).collect();
        Ok(Actor {
            is_admin: false,
            scopes: readable,
            write_scopes: Some(write_scopes),
            space: Some(active.context),
            deny,
            ..act
        })
    }

    // 1. OIDC identity
    fn by_identity(
        &self,
        reg: &Registry,
        h: &HashMap<String, String>,
    ) -> Result<Option<Actor>, AuthError> {
        if !self.config.trust_identity_header {
            // Not trusted is not the same as absent. The header only ever arrives through the
            // authenticated dashboard port, which injects the service token next to it: ignoring
            // it would fall through to that token, i.e. `all` for whoever signed in. A
            // configuration error is refused, in every service.
            if !strip(h.get(H_FORWARDED_EMAIL).map_or("", String::as_str)).is_empty() {
                return Err(AuthError::new(
                    403,
                    "identity header present but not trusted (set BRAIN_TRUST_IDENTITY_HEADER=1)",
                ));
            }
            return Ok(None);
        }
        let email = norm(h.get(H_FORWARDED_EMAIL).map_or("", String::as_str));
        if email.is_empty() {
            return Ok(None);
        }
        if !self.config.proxy_secret.is_empty() {
            let got = strip(h.get(H_PROXY_SECRET).map_or("", String::as_str));
            if got.is_empty() || !ct_eq(got.as_bytes(), self.config.proxy_secret.as_bytes()) {
                // Not from the authenticating proxy: refuse, never fall through to the credential
                // that came with it (on the dashboard port, the service token nginx injects).
                return Err(AuthError::new(
                    403,
                    "identity header not vouched for by the proxy",
                ));
            }
        } else if !self.config.allow_unsigned_identity {
            return Err(AuthError::new(
                403,
                "identity header present but BRAIN_PROXY_SECRET is not configured",
            ));
        }
        let Some(uid) = reg.by_email(&email) else {
            return Err(AuthError::new(403, "no user matches this identity"));
        };
        let is_admin = reg.active(uid).is_some_and(|d| d.is_admin);
        Ok(Some(Actor {
            user_id: uid.to_string(),
            is_admin,
            via: VIA_OIDC.to_string(),
            email,
            scopes: reg.expand_scopes(uid),
            write_scopes: reg.writable_scopes(uid),
            ..Actor::default()
        }))
    }

    // 2. administration token
    fn by_admin_token(
        &self,
        reg: &Registry,
        h: &HashMap<String, String>,
    ) -> Result<Option<Actor>, AuthError> {
        let supplied = strip(h.get(H_ADMIN_TOKEN).map_or("", String::as_str));
        if supplied.is_empty() || self.config.admin_token.is_empty() {
            return Ok(None); // not configured = mechanism off
        }
        if !ct_eq(supplied.as_bytes(), self.config.admin_token.as_bytes()) {
            return Err(AuthError::new(403, "invalid administration token"));
        }
        Ok(Some(Actor {
            user_id: self.primary_or_default(reg),
            is_admin: true,
            via: VIA_ADMIN_TOKEN.to_string(),
            scopes: vec![SCOPE_ALL.to_string()],
            ..Actor::default()
        }))
    }

    // 3. MCP token
    fn by_mcp_token(
        &self,
        reg: &Registry,
        h: &HashMap<String, String>,
    ) -> Result<Option<Actor>, AuthError> {
        let token = bearer(h);
        if !token.is_empty() && !well_formed(&token) {
            // Not "no credential": with allow_anonymous that would fall through to the primary person.
            return Err(AuthError::new(
                403,
                "malformed bearer token (too long or not ASCII)",
            ));
        }
        if token.is_empty() || !token.starts_with(MCP_TOKEN_PREFIX) {
            return Ok(None);
        }
        let Some(verify) = &self.mcp_verifier else {
            return Err(AuthError::new(
                403,
                "MCP token cannot be verified by this service",
            ));
        };
        let data = match verify(&token) {
            Ok(d) => d,
            Err(VerifyFailure::Http(e)) => return Err(e),
            Err(VerifyFailure::Failed) => {
                return Err(AuthError::new(503, "MCP token verification failed"));
            }
        };
        let Some(data) = data.filter(|d| d.valid) else {
            return Err(AuthError::new(403, "MCP token invalid or expired"));
        };
        // An absent scope is `all` (tokens older than scopes); an empty one is malformed data.
        let scope = data
            .user_scope
            .as_deref()
            .map_or_else(|| SCOPE_ALL.to_string(), norm);
        let mut allowed: Vec<String> = data
            .allowed_scopes
            .iter()
            .map(|s| norm(s))
            .filter(|s| !s.is_empty())
            .collect();
        if allowed.is_empty() && scope == SCOPE_ALL {
            allowed = vec![SCOPE_ALL.to_string()];
        }
        if allowed.is_empty() {
            // Fail closed: never `all`, not even re-reading `user_scope` (audit 2026-12, H1).
            return Err(AuthError::new(
                403,
                "MCP token carries no scope — request denied",
            ));
        }
        let primary = norm(&data.primary);
        let has_all = allowed.iter().any(|s| s == SCOPE_ALL);
        let mut user_id = if has_all { primary } else { allowed[0].clone() };
        if user_id.is_empty() {
            user_id = self.primary_or_default(reg);
        }
        let bound = strip(data.space_id.as_deref().unwrap_or("")).to_string();
        if !bound.is_empty() {
            user_id = norm(data.created_by.as_deref().unwrap_or(""));
            if user_id.is_empty() {
                return Err(AuthError::new(
                    403,
                    "space token without an owner — request denied",
                ));
            }
        }
        let service = has_all
            && bound.is_empty()
            && self
                .config
                .service_token_names
                .contains(&norm_opt(data.name.as_deref()));
        let read_only =
            has_all && bound.is_empty() && norm_opt(data.name.as_deref()) == READ_ONLY_TOKEN_NAME;
        let write = match &data.writable_scopes {
            Some(raw) if !has_all => Some(
                raw.iter()
                    .map(|w| norm(w))
                    .filter(|w| !w.is_empty() && allowed.contains(w))
                    .collect::<Vec<_>>(),
            ),
            _ => None,
        };
        let project = if bound.is_empty() {
            String::new()
        } else {
            strip(data.project_id.as_deref().unwrap_or("")).to_string()
        };
        let caps = data.capabilities.as_ref().map(|c| {
            c.iter()
                .map(|x| norm(x))
                .filter(|x| !x.is_empty())
                .collect::<BTreeSet<_>>()
        });
        Ok(Some(Actor {
            user_id,
            via: VIA_MCP_TOKEN.to_string(),
            scopes: allowed,
            write_scopes: write,
            bound_space: bound,
            service,
            read_only,
            bound_project: project,
            capabilities: caps,
            ..Actor::default()
        }))
    }

    // 4. service token
    fn by_service_token(&self, reg: &Registry, h: &HashMap<String, String>) -> Option<Actor> {
        let token = bearer(h);
        if token.is_empty() || self.config.rest_token.is_empty() {
            return None;
        }
        if !ct_eq(token.as_bytes(), self.config.rest_token.as_bytes()) {
            return None;
        }
        // Scope `all` but never administrator: every container holds this token.
        Some(Actor {
            user_id: self.primary_or_default(reg),
            via: VIA_SERVICE_TOKEN.to_string(),
            scopes: vec![SCOPE_ALL.to_string()],
            service: true,
            ..Actor::default()
        })
    }
}

/// SPEC §65: a token narrowed to some capabilities reaches only the routes that need one of them.
pub fn check_capabilities(act: &Actor, method: &str, path: &str) -> Result<(), AuthError> {
    match &act.capabilities {
        Some(caps) if !path.is_empty() && !capabilities::allows(Some(caps), method, path) => {
            Err(AuthError::with_code(
                403,
                "this token is not allowed to do that",
                "token.capability",
            ))
        }
        _ => Ok(()),
    }
}

/// The hard limits of a «configura come» session.
pub fn check_impersonation(act: &Actor, method: &str, path: &str) -> Result<(), AuthError> {
    if act.impersonator.is_empty() {
        return Ok(());
    }
    match impersonation::check(method, path, &act.user_id) {
        None => Ok(()),
        Some(code) => Err(AuthError::with_code(
            403,
            impersonation::refusal(code, "en"),
            code,
        )),
    }
}
