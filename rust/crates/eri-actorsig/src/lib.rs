// SPDX-License-Identifier: MPL-2.0
//! The signed actor between services, and the shadow digest (D2 and D5 of the Rust plan).
//!
//! PROPOSED CONTRACT, held to its Python reference (`brain_core.auth.actorsig`) byte for byte by
//! `shared/authz-golden/actorsig.jsonl`. Nothing here reads the clock, the environment or a socket;
//! no service calls it yet.
//!
//! - [`canon`]: the one byte string a value has (canonical JSON);
//! - [`b64`]: the strict base64url the actor travels in (header values are latin-1 on the Python side);
//! - [`digest`]: `X-ERI-Actor-Digest` for the 14-day shadow of D2 (`actor:` / `refusal:` / absent);
//! - [`sig`]: `X-ERI-Actor-Sig`, HMAC-SHA256 over a versioned framing, +-30 s window (D5).
//!
//! Headers: `X-ERI-Actor` (base64url of the canonical bytes), `X-ERI-Actor-Ts` (whole seconds),
//! `X-ERI-Actor-Sig` (`v1=<hex>`), `X-ERI-Actor-Digest`, and the request id in `X-Request-Id`.

use std::collections::BTreeSet;

use eri_authz::actor::Actor;
use serde_json::{Value, json};

pub mod b64;
pub mod canon;
pub mod digest;
pub mod sig;

pub const H_ACTOR: &str = "X-ERI-Actor";
pub const H_TS: &str = "X-ERI-Actor-Ts";
pub const H_SIG: &str = "X-ERI-Actor-Sig";
pub const H_DIGEST: &str = "X-ERI-Actor-Digest";
pub const H_REQUEST_ID: &str = "X-Request-Id";

fn sorted(s: &BTreeSet<String>) -> Value {
    json!(s.iter().collect::<Vec<_>>())
}

fn sorted_opt(s: &Option<BTreeSet<String>>) -> Value {
    s.as_ref().map_or(Value::Null, sorted)
}

/// Every field of the [`Actor`], JSON-shaped (`actor_fields` of the Python reference). A field
/// added to `Actor` must be added here: the exhaustive destructuring below stops compiling
/// otherwise, so the shadow cannot silently stop seeing it.
pub fn actor_value(a: &Actor) -> Value {
    let Actor {
        user_id,
        is_admin,
        via,
        email,
        scopes,
        write_scopes,
        space,
        deny,
        bound_space,
        bound_project,
        capabilities,
        service,
        read_only,
        impersonator,
        imp_session,
    } = a;
    let space = space.as_ref().map_or(Value::Null, |s| {
        let eri_authz::spaces::SpaceContext {
            id,
            kind,
            scope_id,
            role,
            bound,
            project_filter,
            project_slugs,
        } = s;
        json!({
            "id": id, "kind": kind, "scope_id": scope_id, "role": role, "bound": bound,
            "project_filter": sorted_opt(project_filter), "project_slugs": sorted_opt(project_slugs),
        })
    });
    json!({
        "user_id": user_id, "is_admin": is_admin, "via": via, "email": email,
        "scopes": scopes, "write_scopes": write_scopes, "space": space, "deny": sorted(deny),
        "bound_space": bound_space, "bound_project": bound_project,
        "capabilities": sorted_opt(capabilities), "service": service, "read_only": read_only,
        "impersonator": impersonator, "imp_session": imp_session,
    })
}

/// The canonical bytes of an actor: what is digested and what is signed.
pub fn actor_bytes(a: &Actor) -> Result<Vec<u8>, canon::CanonError> {
    canon::canonical_bytes(&actor_value(a))
}
