// SPDX-License-Identifier: MPL-2.0
//! Who sees what: the `ScopeResolver` of `brain_core.scopes.resolver`, in Rust.
//!
//! Two questions, not the same one: *whose data may I read?* ([`Snapshot::scopes_of`]) and *whose
//! existence may I know?* ([`Snapshot::visible_users`]). Both come from one source of truth, the
//! rows of `brain_scope_grants` (`member`: the subject belongs to a shared container; `reader`: the
//! subject may read the object's data), plus the registry's ownership of agent scopes. There is no
//! transitivity, and a work scope is never reached through a grant.
//!
//! The crate is pure. The registry snapshot and the grants arrive through two readers, the same
//! shape as Python's `ScopeResolver(registry_reader, grants_reader)`; [`ScopeResolver`] caches the
//! pair for a TTL with an injected clock, and [`Snapshot`] holds every rule (and is what the golden
//! vectors `shared/authz-golden/scopes.jsonl` exercise). A [`Statement`] is the SQL of a grant or
//! a revoke: executing it, and calling [`ScopeResolver::invalidate`] afterwards, is the caller's.
//!
//! Python behaviours that are kept on purpose, because the vectors observe them:
//!
//! - ids are `str(v or "").strip().lower()` (`util::norm`), including `\x1c`-`\x1f` and `İ`;
//! - `kind` is compared **raw** in `grant`, `memberships` and the sort of `visible_users` (a
//!   registry value `"Agent"` is not an agent there), while `ownership` normalises it;
//! - the administrator shortcut walks the registry keys as stored, not normalised;
//! - rows of `users` are never empty objects in a real registry: an empty row would be "no user"
//!   for Python's `if me:`, and is not represented here.
//!
//! The legacy `groups` of the snapshot are **not** read for visibility ([`Snapshot::merge_scopes`]
//! takes `member` grants); only [`Snapshot::memberships`] adds them, for display.

use std::collections::BTreeSet;
use std::fmt;
use std::sync::{Arc, Mutex};

use indexmap::IndexMap;
use serde_json::{Value, json};

use crate::ownership;
use crate::registry::{GrantRow, Registry, UserRow};
use crate::util::{norm, norm_opt, truthy};

pub const MODE_MEMBER: &str = "member";
pub const MODE_READER: &str = "reader";
pub const MODES: [&str; 2] = [MODE_MEMBER, MODE_READER];

pub const REL_SELF: &str = "self";
pub const REL_MEMBER: &str = MODE_MEMBER;
pub const REL_READER: &str = MODE_READER;
pub const REL_ADMIN: &str = "admin";
/// `object` is an agent scope owned by `subject`.
pub const REL_OWNER: &str = "owner";

pub const GRANTS_TABLE: &str = "brain_scope_grants";

/// The query a caller runs to feed the grants reader. The `ORDER BY` is not decoration: the order
/// of the rows is the order of `merge_scopes`.
pub const SELECT_GRANTS_SQL: &str = "SELECT subject, object, mode, granted_by, created_at FROM brain_scope_grants ORDER BY created_at, subject, object";

const INSERT_GRANT_SQL: &str = "INSERT INTO brain_scope_grants(subject, object, mode, granted_by) VALUES (%s, %s, %s, %s) ON CONFLICT (subject, object, mode) DO UPDATE SET granted_by = EXCLUDED.granted_by";
const DELETE_ALL_SQL: &str = "DELETE FROM brain_scope_grants WHERE subject=%s AND object=%s";
const DELETE_MODE_SQL: &str =
    "DELETE FROM brain_scope_grants WHERE subject=%s AND object=%s AND mode=%s";

// ── errors ───────────────────────────────────────────────────────────────────────────────────

/// An invalid grant request, raised before any SQL is produced. The `code` is the contract (the
/// golden vectors carry it); the text is for people.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScopeError {
    /// subject or object is empty
    Required,
    /// a person grants nothing to themselves
    SelfGrant,
    /// mode is neither `member` nor `reader`
    BadMode,
    SubjectInactive,
    ObjectInactive,
    /// a work scope neither receives nor gives a grant
    SpaceScope,
    /// `member` is for a shared container only
    MemberNeedsShared,
    /// a shared container cannot be the subject of a `reader` grant
    SharedSubject,
    /// a grant row that is neither an object nor a list
    BadRow,
}

impl ScopeError {
    pub fn code(self) -> &'static str {
        match self {
            ScopeError::Required => "required",
            ScopeError::SelfGrant => "self_grant",
            ScopeError::BadMode => "bad_mode",
            ScopeError::SubjectInactive => "subject_inactive",
            ScopeError::ObjectInactive => "object_inactive",
            ScopeError::SpaceScope => "space_scope",
            ScopeError::MemberNeedsShared => "member_needs_shared",
            ScopeError::SharedSubject => "shared_subject",
            ScopeError::BadRow => "bad_row",
        }
    }
}

impl fmt::Display for ScopeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            ScopeError::Required => "subject and object are required",
            ScopeError::SelfGrant => "a user grants nothing to themselves",
            ScopeError::BadMode => "mode must be member or reader",
            ScopeError::SubjectInactive => "the subject is unknown or deactivated",
            ScopeError::ObjectInactive => "the object is unknown or deactivated",
            ScopeError::SpaceScope => {
                "work scopes neither receive nor give grants: use the space membership"
            }
            ScopeError::MemberNeedsShared => {
                "member needs a shared container as its object: use reader"
            }
            ScopeError::SharedSubject => "a shared container cannot be the subject of a grant",
            ScopeError::BadRow => "unrecognised grant row",
        })
    }
}

impl std::error::Error for ScopeError {}

// ── grants ───────────────────────────────────────────────────────────────────────────────────

/// `str(v or "").strip().lower()` of a JSON cell.
fn text_of(v: Option<&Value>) -> String {
    match v {
        Some(Value::String(s)) => norm(s),
        Some(v) if truthy(v) => norm(&v.to_string()),
        _ => String::new(),
    }
}

/// One row of `brain_scope_grants`.
#[derive(Debug, Clone, PartialEq)]
pub struct Grant {
    pub subject: String,
    pub object: String,
    pub mode: String,
    pub granted_by: String,
    /// Passed through untouched (a timestamp from the database, a string, or nothing).
    pub created_at: Value,
}

impl Grant {
    /// A grant from raw columns; every id is normalised.
    pub fn new(subject: &str, object: &str, mode: &str, granted_by: &str) -> Grant {
        Grant {
            subject: norm(subject),
            object: norm(object),
            mode: norm(mode),
            granted_by: norm(granted_by),
            created_at: Value::Null,
        }
    }

    /// A grant from a JSON object row or a positional row (`subject, object, mode, granted_by,
    /// created_at`, missing cells are empty, extra ones are dropped). Anything else is
    /// [`ScopeError::BadRow`].
    pub fn parse(row: &Value) -> Result<Grant, ScopeError> {
        let (cells, created): ([Option<&Value>; 4], Value) = match row {
            Value::Object(m) => (
                [
                    m.get("subject"),
                    m.get("object"),
                    m.get("mode"),
                    m.get("granted_by"),
                ],
                m.get("created_at").cloned().unwrap_or(Value::Null),
            ),
            Value::Array(a) => (
                [a.first(), a.get(1), a.get(2), a.get(3)],
                a.get(4).cloned().unwrap_or(Value::Null),
            ),
            _ => return Err(ScopeError::BadRow),
        };
        Ok(Grant {
            subject: text_of(cells[0]),
            object: text_of(cells[1]),
            mode: text_of(cells[2]),
            granted_by: text_of(cells[3]),
            created_at: created,
        })
    }

    /// The row as a JSON object; `direction` (`outgoing` / `incoming`) is added when given.
    pub fn as_json(&self, direction: Option<&str>) -> Value {
        let mut v = json!({
            "subject": self.subject, "object": self.object, "mode": self.mode,
            "granted_by": self.granted_by, "created_at": self.created_at,
        });
        if let Some(d) = direction.filter(|d| !d.is_empty()) {
            v["direction"] = json!(d);
        }
        v
    }
}

/// A parameterized statement the caller executes on its own connection (`%s` placeholders, the
/// dialect of the Python driver; `None` is SQL `NULL`).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Statement {
    pub sql: String,
    pub params: Vec<Option<String>>,
}

impl Statement {
    pub fn as_json(&self) -> Value {
        json!({"sql": self.sql, "params": self.params})
    }
}

/// The INSERT of one grant (idempotent on the primary key). Syntax only: whether the people exist
/// and what kind they are belongs to [`Snapshot::grant`].
pub fn grant_sql(
    subject: &str,
    object: &str,
    mode: &str,
    granted_by: &str,
) -> Result<Statement, ScopeError> {
    let (s, o, m) = (norm(subject), norm(object), norm(mode));
    if s.is_empty() || o.is_empty() {
        return Err(ScopeError::Required);
    }
    if s == o {
        return Err(ScopeError::SelfGrant);
    }
    if !MODES.contains(&m.as_str()) {
        return Err(ScopeError::BadMode);
    }
    let by = norm(granted_by);
    Ok(Statement {
        sql: INSERT_GRANT_SQL.to_string(),
        params: vec![Some(s), Some(o), Some(m), (!by.is_empty()).then_some(by)],
    })
}

/// The DELETE of a grant; `mode: None` revokes every mode between the two.
pub fn revoke_sql(
    subject: &str,
    object: &str,
    mode: Option<&str>,
) -> Result<Statement, ScopeError> {
    let (s, o) = (norm(subject), norm(object));
    if s.is_empty() || o.is_empty() {
        return Err(ScopeError::Required);
    }
    let Some(mode) = mode else {
        return Ok(Statement {
            sql: DELETE_ALL_SQL.to_string(),
            params: vec![Some(s), Some(o)],
        });
    };
    let m = norm(mode);
    if !MODES.contains(&m.as_str()) {
        return Err(ScopeError::BadMode);
    }
    Ok(Statement {
        sql: DELETE_MODE_SQL.to_string(),
        params: vec![Some(s), Some(o), Some(m)],
    })
}

/// `member` grants derived from the legacy `groups` of a snapshot (the transition bridge). It does
/// NOT convert the old rule on agents: that is exactly the one being retired.
pub fn grants_from_legacy_registry(reg: &Registry) -> Vec<Grant> {
    let mut out = Vec::new();
    for (uid, groups) in &reg.groups {
        for sid in groups.iter().flatten() {
            let mut g = Grant::new(uid, sid, MODE_MEMBER, "legacy");
            g.created_at = Value::Null;
            out.push(g);
        }
    }
    out
}

// ── the answers ──────────────────────────────────────────────────────────────────────────────

fn kind_rank(kind: &str) -> u8 {
    match kind {
        "human" => 0,
        "shared" => 1,
        "agent" => 2,
        _ => 3,
    }
}

/// The registry and the grants at one instant, and every rule that answers from them.
#[derive(Debug, Clone, Default)]
pub struct Snapshot {
    /// The registry as read, with `grants` replaced by the rows this resolver reads (the
    /// ownership rules take them from there).
    reg: Registry,
    /// The reader returned something. Python reloads on every call while the registry is empty.
    present: bool,
    by_subject: IndexMap<String, Vec<Grant>>,
    by_object: IndexMap<String, Vec<Grant>>,
}

impl Snapshot {
    /// Index `grants` by subject and by object. A malformed row (no subject, no object, or a mode
    /// that is neither `member` nor `reader`) is ignored, never interpreted.
    pub fn new(registry: Option<Registry>, grants: Vec<Grant>) -> Snapshot {
        let present = registry.is_some();
        let mut reg = registry.unwrap_or_default();
        let mut by_subject: IndexMap<String, Vec<Grant>> = IndexMap::new();
        let mut by_object: IndexMap<String, Vec<Grant>> = IndexMap::new();
        for g in grants {
            if g.subject.is_empty() || g.object.is_empty() || !MODES.contains(&g.mode.as_str()) {
                continue;
            }
            by_subject
                .entry(g.subject.clone())
                .or_default()
                .push(g.clone());
            by_object.entry(g.object.clone()).or_default().push(g);
        }
        reg.grants = Some(
            by_subject
                .values()
                .flatten()
                .map(|g| GrantRow {
                    subject: g.subject.clone(),
                    object: g.object.clone(),
                    mode: g.mode.clone(),
                })
                .collect(),
        );
        Snapshot {
            reg,
            present,
            by_subject,
            by_object,
        }
    }

    // -- registry ----------------------------------------------------------------------------

    pub fn primary(&self) -> String {
        norm_opt(self.reg.primary.as_deref())
    }

    pub fn user(&self, uid: &str) -> Option<&UserRow> {
        self.reg.user(uid)
    }

    pub fn is_active(&self, uid: &str) -> bool {
        self.user(uid).is_some_and(|d| d.active)
    }

    pub fn is_admin(&self, uid: &str) -> bool {
        self.user(uid).is_some_and(|d| d.active && d.is_admin)
    }

    fn is_space_scope(&self, uid: &str) -> bool {
        ownership::is_space_scope(&self.reg, uid)
    }

    /// Raw `kind` of a user ("" when none or unknown): compared as stored, like Python's
    /// `self.user(x).get("kind")`.
    fn raw_kind(&self, uid: &str) -> &str {
        self.user(uid).and_then(|d| d.kind.as_deref()).unwrap_or("")
    }

    // -- grants ------------------------------------------------------------------------------

    /// Grants where `uid` is the subject (what `uid` was given).
    pub fn outgoing(&self, uid: &str, mode: Option<&str>) -> Vec<&Grant> {
        Self::pick(self.by_subject.get(&norm(uid)), mode)
    }

    /// Grants where `uid` is the object (who was given access to `uid`).
    pub fn incoming(&self, uid: &str, mode: Option<&str>) -> Vec<&Grant> {
        Self::pick(self.by_object.get(&norm(uid)), mode)
    }

    fn pick<'a>(rows: Option<&'a Vec<Grant>>, mode: Option<&str>) -> Vec<&'a Grant> {
        let m = mode.filter(|m| !m.is_empty()).map(norm).unwrap_or_default();
        rows.into_iter()
            .flatten()
            .filter(|g| m.is_empty() || g.mode == m)
            .collect()
    }

    /// Every grant touching `user_id`, both directions, for the UI.
    pub fn grants_of(&self, user_id: &str) -> Vec<Value> {
        let uid = norm(user_id);
        let mut out: Vec<Value> = self
            .outgoing(&uid, None)
            .iter()
            .map(|g| g.as_json(Some("outgoing")))
            .collect();
        out.extend(
            self.incoming(&uid, None)
                .iter()
                .map(|g| g.as_json(Some("incoming"))),
        );
        out
    }

    // -- the main question -------------------------------------------------------------------

    /// The user_ids whose data `user_id` may read (itself included). Unknown or deactivated: the
    /// empty set, not its own id: deactivation is the administrator's one immediate revocation.
    pub fn scopes_of(&self, user_id: &str) -> BTreeSet<String> {
        let uid = norm(user_id);
        if uid.is_empty() || !self.is_active(&uid) {
            return BTreeSet::new();
        }
        if self.is_admin(&uid) {
            // The union of every active scope computed from the same data; work scopes stay out,
            // an administrator's access to a space is decided by the space policy.
            return self
                .reg
                .users
                .iter()
                .filter(|(u, d)| d.active && !self.is_space_scope(u))
                .map(|(u, _)| u.clone())
                .collect();
        }
        let mut scopes: BTreeSet<String> = BTreeSet::new();
        scopes.insert(uid.clone());
        scopes.extend(ownership::owned_agents(&self.reg, &uid));
        for g in self.outgoing(&uid, None) {
            if self.is_active(&g.object) && !self.is_space_scope(&g.object) {
                scopes.insert(g.object.clone());
            }
        }
        scopes
    }

    /// Where `user_id` may WRITE: itself, shared groups, owned agents; never through `reader`.
    pub fn writable_of(&self, user_id: &str) -> Vec<String> {
        ownership::writable_scopes(&self.reg, user_id)
    }

    /// Where `user_id` may READ, without the administrator shortcut (the expansion of tokens).
    pub fn readable_of(&self, user_id: &str) -> Vec<String> {
        ownership::readable_scopes(&self.reg, user_id)
    }

    pub fn owner_of(&self, agent_id: &str) -> String {
        ownership::owner_of(&self.reg, agent_id)
    }

    pub fn can_read(&self, subject: &str, object: &str) -> bool {
        let o = norm(object);
        !o.is_empty() && self.scopes_of(subject).contains(&o)
    }

    /// Why `object` is visible to `subject`: `self|owner|member|reader|admin|""`.
    pub fn relation(&self, subject: &str, object: &str) -> &'static str {
        let (s, o) = (norm(subject), norm(object));
        if s.is_empty() || o.is_empty() {
            return "";
        }
        if s == o {
            return REL_SELF;
        }
        if self.is_space_scope(&o) {
            return "";
        }
        if self.owner_of(&o) == s {
            return REL_OWNER;
        }
        let modes: Vec<&str> = self
            .outgoing(&s, None)
            .into_iter()
            .filter(|g| g.object == o)
            .map(|g| g.mode.as_str())
            .collect();
        if modes.contains(&MODE_MEMBER) {
            return REL_MEMBER;
        }
        if modes.contains(&MODE_READER) {
            return REL_READER;
        }
        if self.is_admin(&s) && self.is_active(&o) {
            return REL_ADMIN;
        }
        ""
    }

    /// What `user_id` may know about the existence of other accounts. Asymmetric on purpose: the
    /// caller's own record is complete, every other record carries only what a selector needs and
    /// **never** another account's email addresses, administrator included.
    pub fn visible_users(&self, user_id: &str) -> Vec<Value> {
        let uid = norm(user_id);
        let name = |d: Option<&UserRow>, fallback: &str| -> Value {
            match d
                .and_then(|d| d.display_name.as_ref())
                .filter(|v| truthy(v))
            {
                Some(v) => v.clone(),
                None => json!(fallback),
            }
        };
        let kind_of = |d: Option<&UserRow>| -> String {
            d.and_then(|d| d.kind.clone())
                .filter(|k| !k.is_empty())
                .unwrap_or_else(|| "human".to_string())
        };
        let mut out = Vec::new();
        if let Some(me) = self.user(&uid) {
            let mut memberships: Vec<&str> = self
                .outgoing(&uid, Some(MODE_MEMBER))
                .iter()
                .map(|g| g.object.as_str())
                .collect();
            memberships.sort_unstable();
            out.push(json!({
                "user_id": uid, "display_name": name(Some(me), &uid), "kind": kind_of(Some(me)),
                "active": me.active, "is_admin": me.is_admin, "is_primary": me.is_primary,
                "emails": me.emails, "memberships": memberships,
                "relation": REL_SELF, "is_self": true,
            }));
        }
        let mut others: Vec<String> = self
            .scopes_of(&uid)
            .into_iter()
            .filter(|o| *o != uid)
            .collect();
        others.sort_by_key(|o| (kind_rank(&kind_of(self.user(o))), o.clone()));
        for oid in others {
            let d = self.user(&oid);
            out.push(json!({
                "user_id": oid, "display_name": name(d, &oid), "kind": kind_of(d),
                "active": d.is_some_and(|d| d.active), "relation": self.relation(&uid, &oid),
                "is_self": false,
            }));
        }
        out
    }

    // -- compatibility with eri-brain-api -----------------------------------------------------

    /// `[user] + the active shared containers it is a member of`, the user first. Unknown or
    /// deactivated: `[]` (the Python server returns the scope of a revoked account). Never a work
    /// scope, even with a hand-written `member` row.
    pub fn merge_scopes(&self, user: &str) -> Vec<String> {
        let uid = norm(user);
        if uid.is_empty() || !self.is_active(&uid) {
            return Vec::new();
        }
        let mut out = vec![uid.clone()];
        for g in self.outgoing(&uid, Some(MODE_MEMBER)) {
            if !out.contains(&g.object)
                && self.is_active(&g.object)
                && !self.is_space_scope(&g.object)
            {
                out.push(g.object.clone());
            }
        }
        out
    }

    /// Shared containers `user` belongs to: the `member` grants, then the legacy `groups` of the
    /// snapshot (active ones, never agents or work scopes), for display and the default scope of
    /// the person's own app tokens.
    pub fn memberships(&self, user: &str) -> Vec<String> {
        let uid = norm(user);
        if uid.is_empty() || !self.is_active(&uid) {
            return Vec::new();
        }
        let mut out: Vec<String> = self
            .merge_scopes(&uid)
            .into_iter()
            .filter(|g| *g != uid)
            .collect();
        let legacy = self.reg.groups.get(&uid).and_then(|g| g.as_ref());
        for sid in legacy.into_iter().flatten() {
            let s = norm(sid);
            let kind = self.raw_kind(&s);
            if !s.is_empty()
                && s != uid
                && !out.contains(&s)
                && self.is_active(&s)
                && kind != "agent"
                && kind != ownership::KIND_WORK
            {
                out.push(s);
            }
        }
        out
    }

    /// The full readable set as an ordered list: `merge_scopes` first, then the rest sorted.
    pub fn expand_scopes(&self, user: &str) -> Vec<String> {
        let scopes = self.scopes_of(user);
        let mut ordered: Vec<String> = self
            .merge_scopes(user)
            .into_iter()
            .filter(|s| scopes.contains(s))
            .collect();
        let seen: BTreeSet<String> = ordered.iter().cloned().collect();
        ordered.extend(scopes.into_iter().filter(|s| !seen.contains(s)));
        ordered
    }

    // -- writes: validate, then the pure statements ------------------------------------------

    /// Validate a grant against the registry and return its INSERT. Nothing is executed.
    pub fn grant(
        &self,
        subject: &str,
        object: &str,
        mode: &str,
        granted_by: &str,
    ) -> Result<Statement, ScopeError> {
        let stmt = grant_sql(subject, object, mode, granted_by)?;
        let (s, o, m) = (norm(subject), norm(object), norm(mode));
        if !self.is_active(&s) {
            return Err(ScopeError::SubjectInactive);
        }
        if !self.is_active(&o) {
            return Err(ScopeError::ObjectInactive);
        }
        if self.is_space_scope(&s) || self.is_space_scope(&o) {
            return Err(ScopeError::SpaceScope);
        }
        if m == MODE_MEMBER && self.raw_kind(&o) != "shared" {
            return Err(ScopeError::MemberNeedsShared);
        }
        if m == MODE_READER && self.raw_kind(&s) == "shared" {
            return Err(ScopeError::SharedSubject);
        }
        Ok(stmt)
    }

    /// The DELETE of a grant. No registry check: revoking is always possible, also towards an
    /// account deactivated or deleted in the meantime.
    pub fn revoke(
        &self,
        subject: &str,
        object: &str,
        mode: Option<&str>,
    ) -> Result<Statement, ScopeError> {
        revoke_sql(subject, object, mode)
    }
}

// ── the cache ────────────────────────────────────────────────────────────────────────────────

type RegistryReader = Box<dyn Fn() -> Option<Registry> + Send + Sync>;
type GrantsReader = Box<dyn Fn() -> Vec<Grant> + Send + Sync>;
type Clock = Box<dyn Fn() -> f64 + Send + Sync>;

#[derive(Default)]
struct Cache {
    expires: f64,
    snapshot: Option<Arc<Snapshot>>,
}

/// A [`Snapshot`] refreshed from two readers at most once per `ttl` seconds (Python: 60), so that
/// a request does not pay two queries to decide who may read what. The clock is injected.
///
/// The readers run under the cache lock (one refresh at a time); they are synchronous, so a caller
/// that reads a database should hand them an already-fetched copy or run the resolver off the
/// async executor. An empty registry (`None`) is never cached: the next call reads again.
pub struct ScopeResolver {
    registry_reader: RegistryReader,
    grants_reader: GrantsReader,
    ttl: f64,
    clock: Clock,
    cache: Mutex<Cache>,
}

impl ScopeResolver {
    pub fn new<R, G, C>(registry_reader: R, grants_reader: G, ttl: f64, clock: C) -> ScopeResolver
    where
        R: Fn() -> Option<Registry> + Send + Sync + 'static,
        G: Fn() -> Vec<Grant> + Send + Sync + 'static,
        C: Fn() -> f64 + Send + Sync + 'static,
    {
        ScopeResolver {
            registry_reader: Box::new(registry_reader),
            grants_reader: Box::new(grants_reader),
            ttl,
            clock: Box::new(clock),
            cache: Mutex::new(Cache::default()),
        }
    }

    /// Drop the cached snapshot (call after writing a grant).
    pub fn invalidate(&self) {
        self.lock().expires = 0.0;
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Cache> {
        // a poisoned lock only means a reader panicked: the cache itself is always consistent
        self.cache.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// The current snapshot, refreshed when it has expired.
    pub fn snapshot(&self) -> Arc<Snapshot> {
        let mut c = self.lock();
        if let Some(s) = &c.snapshot
            && s.present
            && (self.clock)() < c.expires
        {
            return Arc::clone(s);
        }
        let reg = (self.registry_reader)();
        let snap = Arc::new(Snapshot::new(reg, (self.grants_reader)()));
        c.expires = (self.clock)() + self.ttl;
        c.snapshot = Some(Arc::clone(&snap));
        snap
    }

    pub fn scopes_of(&self, user_id: &str) -> BTreeSet<String> {
        self.snapshot().scopes_of(user_id)
    }

    pub fn can_read(&self, subject: &str, object: &str) -> bool {
        self.snapshot().can_read(subject, object)
    }

    pub fn relation(&self, subject: &str, object: &str) -> &'static str {
        self.snapshot().relation(subject, object)
    }

    pub fn visible_users(&self, user_id: &str) -> Vec<Value> {
        self.snapshot().visible_users(user_id)
    }

    pub fn merge_scopes(&self, user: &str) -> Vec<String> {
        self.snapshot().merge_scopes(user)
    }

    pub fn memberships(&self, user: &str) -> Vec<String> {
        self.snapshot().memberships(user)
    }

    pub fn expand_scopes(&self, user: &str) -> Vec<String> {
        self.snapshot().expand_scopes(user)
    }

    pub fn writable_of(&self, user_id: &str) -> Vec<String> {
        self.snapshot().writable_of(user_id)
    }

    pub fn readable_of(&self, user_id: &str) -> Vec<String> {
        self.snapshot().readable_of(user_id)
    }

    pub fn grant(
        &self,
        subject: &str,
        object: &str,
        mode: &str,
        granted_by: &str,
    ) -> Result<Statement, ScopeError> {
        self.snapshot().grant(subject, object, mode, granted_by)
    }

    pub fn revoke(
        &self,
        subject: &str,
        object: &str,
        mode: Option<&str>,
    ) -> Result<Statement, ScopeError> {
        revoke_sql(subject, object, mode)
    }
}

#[cfg(test)]
mod tests {
    use std::sync::atomic::{AtomicUsize, Ordering};

    use super::*;

    fn registry() -> Registry {
        serde_json::from_value(json!({
            "primary": "alice",
            "users": {
                "alice": {"kind": "human", "active": true},
                "bob": {"kind": "human", "active": true},
                "root": {"kind": "human", "active": true, "is_admin": true},
                "family": {"kind": "shared", "active": true},
                "helper": {"kind": "agent", "active": true},
                "sara": {"kind": "human", "active": false},
                "w-1": {"kind": "work", "active": true},
            },
            "groups": {"alice": ["family"], "bob": ["family"], "helper": ["family"]},
        }))
        .unwrap()
    }

    fn grants() -> Vec<Grant> {
        vec![
            Grant::new("alice", "family", "member", "root"),
            Grant::new("bob", "family", "member", "root"),
            Grant::new("alice", "helper", "reader", "root"),
            Grant::new("bob", "sara", "reader", "root"),
            Grant::new("alice", "w-1", "reader", "root"),
        ]
    }

    fn snap() -> Snapshot {
        Snapshot::new(Some(registry()), grants())
    }

    fn set(v: &[&str]) -> BTreeSet<String> {
        v.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn an_agent_is_visible_to_one_person_only() {
        let s = snap();
        assert_eq!(s.scopes_of("alice"), set(&["alice", "family", "helper"]));
        assert_eq!(s.scopes_of("bob"), set(&["bob", "family"]));
        assert_eq!(s.relation("alice", "helper"), REL_READER);
        assert_eq!(s.relation("bob", "helper"), "");
    }

    #[test]
    fn nothing_is_transitive_and_a_work_scope_is_never_granted() {
        let s = snap();
        // alice reads `family`, bob is a member of `family`: neither sees the other
        assert!(!s.can_read("alice", "bob"));
        assert!(!s.can_read("alice", "w-1"));
        assert_eq!(s.relation("alice", "w-1"), "");
    }

    #[test]
    fn a_grant_to_a_deactivated_account_does_not_count_and_the_account_sees_nothing() {
        let s = snap();
        assert!(!s.can_read("bob", "sara"));
        assert!(s.scopes_of("sara").is_empty());
        assert!(s.merge_scopes("sara").is_empty());
        assert!(s.memberships("sara").is_empty());
    }

    #[test]
    fn the_administrator_gets_every_active_scope_but_the_work_ones() {
        let s = snap();
        assert_eq!(
            s.scopes_of("root"),
            set(&["alice", "bob", "root", "family", "helper"])
        );
        assert_eq!(s.relation("root", "bob"), REL_ADMIN);
    }

    #[test]
    fn legacy_groups_are_not_read_for_visibility_but_are_added_to_the_memberships() {
        let s = Snapshot::new(Some(registry()), vec![]);
        assert_eq!(s.merge_scopes("alice"), vec!["alice"]);
        assert_eq!(s.memberships("alice"), vec!["family"]);
    }

    #[test]
    fn expand_scopes_is_merge_scopes_then_the_rest_sorted() {
        let s = snap();
        assert_eq!(s.expand_scopes("alice"), vec!["alice", "family", "helper"]);
    }

    #[test]
    fn visible_users_never_carries_another_accounts_emails() {
        let mut reg = registry();
        reg.users.get_mut("bob").unwrap().emails = vec![Some("b@example.org".into())];
        reg.users.get_mut("root").unwrap().emails = vec![Some("r@example.org".into())];
        let s = Snapshot::new(Some(reg), grants());
        for u in s.visible_users("root") {
            if u["is_self"] == json!(false) {
                assert!(u.get("emails").is_none(), "{u}");
            } else {
                assert_eq!(u["emails"], json!(["r@example.org"]));
            }
        }
    }

    #[test]
    fn writes_are_validated_before_any_sql() {
        let s = snap();
        assert_eq!(
            s.grant("alice", "alice", "reader", ""),
            Err(ScopeError::SelfGrant)
        );
        assert_eq!(
            s.grant("alice", "bob", "member", ""),
            Err(ScopeError::MemberNeedsShared)
        );
        assert_eq!(
            s.grant("family", "bob", "reader", ""),
            Err(ScopeError::SharedSubject)
        );
        assert_eq!(
            s.grant("alice", "w-1", "reader", ""),
            Err(ScopeError::SpaceScope)
        );
        assert_eq!(
            s.grant("alice", "sara", "reader", ""),
            Err(ScopeError::ObjectInactive)
        );
        assert_eq!(
            s.grant("alice", "bob", "owner", ""),
            Err(ScopeError::BadMode)
        );
        let ok = s.grant(" Alice ", "bob", "READER", "Root").unwrap();
        assert_eq!(
            ok.params,
            vec![
                Some("alice".into()),
                Some("bob".into()),
                Some("reader".into()),
                Some("root".into())
            ]
        );
        // revoking has no registry check
        assert!(s.revoke("ghost", "bob", None).is_ok());
    }

    #[test]
    fn malformed_rows_are_ignored_and_bad_rows_are_errors() {
        let g = vec![
            Grant::new("alice", "bob", "owner", ""),
            Grant::new("", "bob", "reader", ""),
            Grant::new("alice", "", "reader", ""),
        ];
        let s = Snapshot::new(Some(registry()), g);
        assert_eq!(s.scopes_of("alice"), set(&["alice"]));
        assert_eq!(Grant::parse(&json!("abc")), Err(ScopeError::BadRow));
        assert_eq!(
            Grant::parse(&json!(["A", "B", "READER"])).unwrap().mode,
            "reader"
        );
    }

    #[test]
    fn the_cache_reads_once_per_ttl_and_never_keeps_an_empty_registry() {
        let reads = Arc::new(AtomicUsize::new(0));
        let now = Arc::new(Mutex::new(100.0_f64));
        let (r2, n2) = (Arc::clone(&reads), Arc::clone(&now));
        let res = ScopeResolver::new(
            move || {
                r2.fetch_add(1, Ordering::SeqCst);
                Some(registry())
            },
            grants,
            60.0,
            move || *n2.lock().unwrap(),
        );
        res.scopes_of("alice");
        res.scopes_of("bob");
        assert_eq!(reads.load(Ordering::SeqCst), 1);
        *now.lock().unwrap() += 59.0;
        res.scopes_of("alice");
        assert_eq!(reads.load(Ordering::SeqCst), 1);
        *now.lock().unwrap() += 2.0;
        res.scopes_of("alice");
        assert_eq!(reads.load(Ordering::SeqCst), 2);
        res.invalidate();
        res.scopes_of("alice");
        assert_eq!(reads.load(Ordering::SeqCst), 3);

        let empty_reads = Arc::new(AtomicUsize::new(0));
        let e2 = Arc::clone(&empty_reads);
        let empty = ScopeResolver::new(
            move || {
                e2.fetch_add(1, Ordering::SeqCst);
                None
            },
            Vec::new,
            60.0,
            || 0.0,
        );
        empty.scopes_of("alice");
        empty.scopes_of("alice");
        assert_eq!(empty_reads.load(Ordering::SeqCst), 2);
    }
}
