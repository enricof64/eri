// SPDX-License-Identifier: MPL-2.0
//! Spaces: the pure rules (port of `brain_core.scopes.spaces`): the §3.1 role/capability matrix,
//! the scopes of a request in a work space and `resolve_active_space`.
//!
//! The clock is an argument: `now` is microseconds since the epoch, `None` meaning "the system
//! clock" (what Python does with `now=None`).

use std::collections::{BTreeMap, BTreeSet};
use std::sync::OnceLock;

use crate::ownership;
use crate::registry::{MemberRow, Registry};
use crate::util::{norm, parse_iso_micros, strip};

pub const SPACE_PERSONAL: &str = "personal";
pub const SPACE_WORK: &str = "work";
pub const PERSONAL_PREFIX: &str = "personal:";

pub const ROLE_OWNER: &str = "owner";
pub const ROLE_ADMIN: &str = "admin";
pub const ROLE_MEMBER: &str = "member";
pub const ROLE_GUEST: &str = "guest";
pub const ROLE_SERVICE: &str = "service";
const ROLES: [&str; 5] = [
    ROLE_OWNER,
    ROLE_ADMIN,
    ROLE_MEMBER,
    ROLE_GUEST,
    ROLE_SERVICE,
];

pub const PROJECT_SCOPE_ALL: &str = "all";
pub const PROJECT_SCOPE_SELECTED: &str = "selected";

/// A refusal about a space: a stable `code` (the `X-Error-Code`) and the HTTP `status`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SpaceError {
    pub message: String,
    pub code: &'static str,
    pub status: u16,
}

impl SpaceError {
    fn new(message: &str, code: &'static str, status: u16) -> SpaceError {
        SpaceError {
            message: message.to_string(),
            code,
            status,
        }
    }
}

pub fn personal_space_id(user_id: &str) -> Result<String, SpaceError> {
    let u = norm(user_id);
    if u.is_empty() {
        return Err(SpaceError::new(
            "user_id is required",
            "space.bad_user",
            422,
        ));
    }
    Ok(format!("{PERSONAL_PREFIX}{u}"))
}

pub fn is_personal_space_id(space_id: &str) -> bool {
    space_id.starts_with(PERSONAL_PREFIX) && space_id.len() > PERSONAL_PREFIX.len()
}

// ── capabilities (§3.1) ──────────────────────────────────────────────────────────

const C_SPACE_READ: &str = "space.read";
const C_SPACE_WRITE: &str = "space.write";
const C_SPACE_DELETE: &str = "space.delete";
const C_MEMBERS_READ: &str = "members.read";
const C_MEMBERS_WRITE: &str = "members.write";
const C_MEMBERS_OWNERS: &str = "members.owners";
const C_PROJECTS_READ: &str = "projects.read";
const C_PROJECTS_WRITE: &str = "projects.write";
const C_PROJECTS_DELETE: &str = "projects.delete";
const C_LINKS_READ: &str = "links.read";
const C_LINKS_WRITE: &str = "links.write";
const C_TICKETS_READ: &str = "tickets.read";
const C_TICKETS_WRITE: &str = "tickets.write";
const C_TICKETS_DELETE: &str = "tickets.delete";
const C_TICKETS_MOVE: &str = "tickets.move";
const C_TICKETS_CLOSE: &str = "tickets.close";
const C_COMMENTS_READ: &str = "comments.read";
const C_COMMENTS_WRITE: &str = "comments.write";
const C_COMMENTS_DELETE: &str = "comments.delete";
const C_COMMENTS_DELETE_OWN: &str = "comments.delete_own";
const C_CHATS_READ: &str = "chats.read";
const C_CHATS_WRITE: &str = "chats.write";
const C_MEMORY_READ: &str = "memory.read";
const C_MEMORY_WRITE: &str = "memory.write";
const C_AGENT_MEMORY_READ: &str = "agent_memory.read";
const C_AGENT_MEMORY_WRITE: &str = "agent_memory.write";
const C_DOCUMENTS_READ: &str = "documents.read";
const C_AGENTS_READ: &str = "agents.read";
const C_AGENTS_USE_EXPOSED: &str = "agents.use_exposed";
const C_AGENTS_WRITE: &str = "agents.write";
const C_AGENTS_WRITE_OWN: &str = "agents.write_own";
const C_AGENTS_DELETE: &str = "agents.delete";
const C_CONNECTORS_READ: &str = "connectors.read";
const C_CONNECTORS_WRITE: &str = "connectors.write";
const C_MCP_USE: &str = "mcp.use";
const C_MCP_USE_ALLOWLISTED: &str = "mcp.use_allowlisted";
const C_MCP_WRITE: &str = "mcp.write";
const C_APPROVALS_ANY: &str = "approvals.decide_any";
const C_APPROVALS_OWN: &str = "approvals.decide_own";
const C_AUTOMATIONS_READ: &str = "automations.read";
const C_AUTOMATIONS_WRITE: &str = "automations.write";
const C_AUTOMATIONS_WRITE_OWN: &str = "automations.write_own";
const C_AUTOMATIONS_DELETE: &str = "automations.delete";
const C_CODE: &str = "code.sessions";
const C_AUDIT_READ: &str = "audit.read";
const C_AUDIT_READ_OWN: &str = "audit.read_own";
const C_FEDERATION_READ: &str = "federation.read";
const C_FEDERATION_WRITE: &str = "federation.write";

type Caps = BTreeSet<&'static str>;

struct Matrix {
    owner: Caps,
    admin: Caps,
    member: Caps,
    guest: Caps,
    service_base: Caps,
    service_declarable: Caps,
    all: Caps,
    project_level: Caps,
    selected_space_wide: Caps,
    project_role: BTreeMap<&'static str, Caps>,
}

fn set(items: &[&'static str]) -> Caps {
    items.iter().copied().collect()
}

fn matrix() -> &'static Matrix {
    static M: OnceLock<Matrix> = OnceLock::new();
    M.get_or_init(|| {
        let member = set(&[
            C_SPACE_READ,
            C_MEMBERS_READ,
            C_PROJECTS_READ,
            C_PROJECTS_WRITE,
            C_LINKS_READ,
            C_TICKETS_READ,
            C_TICKETS_WRITE,
            C_TICKETS_MOVE,
            C_TICKETS_CLOSE,
            C_COMMENTS_READ,
            C_COMMENTS_WRITE,
            C_COMMENTS_DELETE_OWN,
            C_CHATS_READ,
            C_CHATS_WRITE,
            C_MEMORY_READ,
            C_MEMORY_WRITE,
            C_AGENT_MEMORY_READ,
            C_AGENT_MEMORY_WRITE,
            C_DOCUMENTS_READ,
            C_AGENTS_READ,
            C_AGENTS_WRITE_OWN,
            C_MCP_USE,
            C_APPROVALS_OWN,
            C_AUTOMATIONS_READ,
            C_AUTOMATIONS_WRITE_OWN,
            C_CODE,
            C_AUDIT_READ_OWN,
            C_FEDERATION_READ,
        ]);
        let admin: Caps = member
            .iter()
            .copied()
            .chain([
                C_SPACE_WRITE,
                C_MEMBERS_WRITE,
                C_PROJECTS_DELETE,
                C_LINKS_WRITE,
                C_TICKETS_DELETE,
                C_COMMENTS_DELETE,
                C_AGENTS_WRITE,
                C_AGENTS_DELETE,
                C_CONNECTORS_READ,
                C_CONNECTORS_WRITE,
                C_MCP_WRITE,
                C_APPROVALS_ANY,
                C_AUTOMATIONS_WRITE,
                C_AUTOMATIONS_DELETE,
                C_AUDIT_READ,
            ])
            .collect();
        let owner: Caps = admin
            .iter()
            .copied()
            .chain([C_SPACE_DELETE, C_MEMBERS_OWNERS, C_FEDERATION_WRITE])
            .collect();
        let guest = set(&[
            C_MEMBERS_READ,
            C_PROJECTS_READ,
            C_LINKS_READ,
            C_TICKETS_READ,
            C_TICKETS_WRITE,
            C_COMMENTS_READ,
            C_COMMENTS_WRITE,
            C_COMMENTS_DELETE_OWN,
            C_CHATS_READ,
            C_CHATS_WRITE,
            C_MEMORY_READ,
            C_DOCUMENTS_READ,
            C_AGENTS_USE_EXPOSED,
            C_MCP_USE_ALLOWLISTED,
            C_APPROVALS_OWN,
        ]);
        let service_base = set(&[
            C_PROJECTS_READ,
            C_LINKS_READ,
            C_TICKETS_READ,
            C_MEMORY_READ,
            C_DOCUMENTS_READ,
        ]);
        let service_declarable = set(&[
            C_TICKETS_WRITE,
            C_TICKETS_CLOSE,
            C_COMMENTS_WRITE,
            C_CHATS_WRITE,
            C_MEMORY_WRITE,
            C_AGENT_MEMORY_READ,
            C_AGENT_MEMORY_WRITE,
            C_MCP_USE,
            C_CODE,
        ]);
        let all: Caps = owner
            .iter()
            .chain(guest.iter())
            .chain(service_declarable.iter())
            .copied()
            .collect();
        let project_level = set(&[
            C_MEMBERS_READ,
            C_PROJECTS_READ,
            C_PROJECTS_WRITE,
            C_PROJECTS_DELETE,
            C_LINKS_READ,
            C_LINKS_WRITE,
            C_TICKETS_READ,
            C_TICKETS_WRITE,
            C_TICKETS_DELETE,
            C_TICKETS_MOVE,
            C_TICKETS_CLOSE,
            C_COMMENTS_READ,
            C_COMMENTS_WRITE,
            C_COMMENTS_DELETE,
            C_COMMENTS_DELETE_OWN,
            C_CHATS_READ,
            C_CHATS_WRITE,
            C_MEMORY_READ,
            C_MEMORY_WRITE,
            C_DOCUMENTS_READ,
            C_CODE,
        ]);
        let selected_space_wide = set(&[
            C_AGENTS_READ,
            C_AGENTS_USE_EXPOSED,
            C_MCP_USE,
            C_MCP_USE_ALLOWLISTED,
            C_APPROVALS_OWN,
        ]);
        let inter = |a: &Caps, b: &Caps| -> Caps { a.intersection(b).copied().collect() };
        let mut project_role = BTreeMap::new();
        project_role.insert("admin", inter(&admin, &project_level));
        project_role.insert("member", inter(&member, &project_level));
        project_role.insert("guest", inter(&guest, &project_level));
        project_role.insert(
            "guest_readonly",
            set(&[
                C_MEMBERS_READ,
                C_PROJECTS_READ,
                C_LINKS_READ,
                C_TICKETS_READ,
                C_COMMENTS_READ,
                C_CHATS_READ,
                C_MEMORY_READ,
                C_DOCUMENTS_READ,
            ]),
        );
        Matrix {
            owner,
            admin,
            member,
            guest,
            service_base,
            service_declarable,
            all,
            project_level,
            selected_space_wide,
            project_role,
        }
    })
}

/// Capabilities of a role before any project restriction (`declared` counts only for `service`,
/// and only inside the declarable set).
pub fn role_caps(role: &str, declared: &BTreeSet<String>) -> Caps {
    let m = matrix();
    match role {
        ROLE_OWNER => m.owner.clone(),
        ROLE_ADMIN => m.admin.clone(),
        ROLE_MEMBER => m.member.clone(),
        ROLE_GUEST => m.guest.clone(),
        ROLE_SERVICE => {
            let mut s = m.service_base.clone();
            s.extend(
                m.service_declarable
                    .iter()
                    .copied()
                    .filter(|c| declared.contains(*c)),
            );
            s
        }
        _ => Caps::new(),
    }
}

// ── memberships ──────────────────────────────────────────────────────────────────

/// One membership of a person in a space, plus its project rows.
#[derive(Debug, Clone)]
pub struct Membership {
    pub space_id: String,
    pub user_id: String,
    pub role: String,
    pub project_scope: String,
    /// project id -> project role
    pub projects: BTreeMap<String, String>,
    pub expires_at: Option<i128>,
    pub caps: BTreeSet<String>,
}

fn system_now_micros() -> i128 {
    use std::time::{SystemTime, UNIX_EPOCH};
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_micros() as i128)
}

impl Membership {
    /// `Membership(...)` with its validation: a bad role, a bad project scope or a guest that is not
    /// project-scoped is an error (the caller of a snapshot ignores such a row).
    pub fn new(
        space_id: &str,
        user_id: &str,
        role: &str,
        project_scope: &str,
    ) -> Result<Membership, SpaceError> {
        if !ROLES.contains(&role) {
            return Err(SpaceError::new("unknown role", "space.bad_role", 422));
        }
        if project_scope != PROJECT_SCOPE_ALL && project_scope != PROJECT_SCOPE_SELECTED {
            return Err(SpaceError::new(
                "unknown project_scope",
                "space.bad_project_scope",
                422,
            ));
        }
        if role == ROLE_GUEST && project_scope != PROJECT_SCOPE_SELECTED {
            return Err(SpaceError::new(
                "guests are always project-scoped",
                "space.guest_scope",
                422,
            ));
        }
        Ok(Membership {
            space_id: space_id.to_string(),
            user_id: user_id.to_string(),
            role: role.to_string(),
            project_scope: project_scope.to_string(),
            projects: BTreeMap::new(),
            expires_at: None,
            caps: BTreeSet::new(),
        })
    }

    pub fn project_scoped(&self) -> bool {
        self.project_scope == PROJECT_SCOPE_SELECTED
    }

    pub fn expired(&self, now: Option<i128>) -> bool {
        match self.expires_at {
            None => false,
            Some(exp) => now.unwrap_or_else(system_now_micros) >= exp,
        }
    }
}

/// `can`: fail-closed (no membership, expired, unknown capability: false).
pub fn can(
    m: Option<&Membership>,
    capability: &str,
    project_id: Option<&str>,
    code_permission: bool,
    now: Option<i128>,
) -> bool {
    let mx = matrix();
    let Some(m) = m else { return false };
    if !mx.all.contains(capability) || m.expired(now) {
        return false;
    }
    if capability == C_CODE && m.role == ROLE_MEMBER && !code_permission {
        return false;
    }
    if !m.project_scoped() {
        return role_caps(&m.role, &m.caps).contains(capability);
    }
    if !mx.project_level.contains(capability) {
        return mx.selected_space_wide.contains(capability)
            && role_caps(&m.role, &m.caps).contains(capability);
    }
    let pid = project_id.unwrap_or("");
    if pid.is_empty() || !m.projects.contains_key(pid) {
        return false;
    }
    let declared = m.projects.get(pid).map(String::as_str).unwrap_or("");
    let prole = if !declared.is_empty() {
        declared
    } else if mx.project_role.contains_key(m.role.as_str()) {
        m.role.as_str()
    } else {
        ""
    };
    let mut allowed: Caps = mx.project_role.get(prole).cloned().unwrap_or_default();
    if m.role == ROLE_GUEST {
        allowed = allowed.intersection(&mx.guest).copied().collect();
    } else if m.role == ROLE_SERVICE {
        let rc = role_caps(&m.role, &m.caps);
        allowed = allowed.intersection(&rc).copied().collect();
    }
    allowed.contains(capability)
}

/// A work space, as the rules see it.
#[derive(Debug, Clone)]
pub struct Space {
    pub id: String,
    pub kind: String,
    pub scope_id: String,
}

impl Space {
    fn is_personal(&self) -> bool {
        self.kind == SPACE_PERSONAL
    }
    fn agent_scope(&self) -> String {
        if self.kind == SPACE_WORK {
            ownership::work_agent_scope(&self.scope_id)
        } else {
            String::new()
        }
    }
}

/// The readable / writable scopes of a request in a space.
#[derive(Debug, Clone, Default)]
pub struct SpaceScopes {
    pub readable: Vec<String>,
    pub writable: Vec<String>,
    pub project_filter: Option<BTreeSet<String>>,
}

fn can_somewhere(m: &Membership, capability: &str, now: Option<i128>) -> bool {
    if !m.project_scoped() {
        return can(Some(m), capability, None, false, now);
    }
    m.projects
        .keys()
        .any(|pid| can(Some(m), capability, Some(pid), false, now))
}

/// Scopes of membership `m` in `space` (personal spaces pass the caller's own sets through).
pub fn space_scopes(
    space: &Space,
    m: Option<&Membership>,
    personal_readable: &[String],
    personal_writable: &[String],
    now: Option<i128>,
) -> SpaceScopes {
    let Some(m) = m else {
        return SpaceScopes::default();
    };
    if m.expired(now) || m.space_id != space.id {
        return SpaceScopes::default();
    }
    if space.is_personal() {
        if m.user_id != space.scope_id {
            return SpaceScopes::default();
        }
        return SpaceScopes {
            readable: personal_readable.to_vec(),
            writable: personal_writable.to_vec(),
            project_filter: None,
        };
    }
    let (sc, ag) = (space.scope_id.clone(), space.agent_scope());
    let (mut readable, mut writable) = (Vec::new(), Vec::new());
    if can_somewhere(m, C_MEMORY_READ, now) {
        readable.push(sc.clone());
    }
    if can_somewhere(m, C_MEMORY_WRITE, now) {
        writable.push(sc);
    }
    if can(Some(m), C_AGENT_MEMORY_READ, None, false, now) {
        readable.push(ag.clone());
    }
    if can(Some(m), C_AGENT_MEMORY_WRITE, None, false, now) {
        writable.push(ag);
    }
    let pf = m
        .project_scoped()
        .then(|| m.projects.keys().cloned().collect());
    SpaceScopes {
        readable,
        writable,
        project_filter: pf,
    }
}

// ── the active space of a request ────────────────────────────────────────────────

/// The active work space of a request.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SpaceContext {
    pub id: String,
    pub kind: String,
    pub scope_id: String,
    pub role: String,
    pub bound: bool,
    pub project_filter: Option<BTreeSet<String>>,
    pub project_slugs: Option<BTreeSet<String>>,
}

impl SpaceContext {
    pub fn agent_scope(&self) -> String {
        ownership::work_agent_scope(&self.scope_id)
    }
}

/// What `resolve_active_space` decided.
#[derive(Debug, Clone)]
pub struct ActiveSpace {
    pub context: SpaceContext,
    pub readable: Vec<String>,
    pub writable: Vec<String>,
}

/// Every registry row that belongs to a work space (work scopes and the agent scopes they own).
pub fn space_scope_ids(reg: &Registry) -> BTreeSet<String> {
    reg.users
        .keys()
        .filter(|u| ownership::is_space_scope(reg, u))
        .cloned()
        .collect()
}

fn snapshot_membership(reg: &Registry, space_id: &str, user_id: &str) -> Option<Membership> {
    let row: &MemberRow = reg
        .space_members
        .get(space_id)?
        .as_ref()?
        .get(user_id)?
        .as_ref()?;
    let scope = row
        .project_scope
        .as_deref()
        .filter(|s| !s.is_empty())
        .unwrap_or(PROJECT_SCOPE_ALL);
    let mut m =
        Membership::new(space_id, user_id, row.role.as_deref().unwrap_or(""), scope).ok()?;
    m.projects = row
        .projects
        .iter()
        .map(|(k, v)| (k.clone(), v.clone().unwrap_or_default()))
        .collect();
    m.expires_at = row.expires_at.as_deref().and_then(parse_iso_micros);
    Some(m)
}

/// `m` narrowed to ONE project (SPEC §65). `None` when the person cannot read that project.
pub fn bind_project(m: Option<Membership>, project_id: &str) -> Option<Membership> {
    let pid = strip(project_id);
    let m = m?;
    if pid.is_empty() || !can(Some(&m), C_PROJECTS_READ, Some(pid), false, None) {
        return None;
    }
    let prole = if m.project_scoped() {
        match m.projects.get(pid) {
            Some(r) if !r.is_empty() => r.clone(),
            _ => "member".to_string(),
        }
    } else if m.role == ROLE_OWNER || m.role == ROLE_ADMIN {
        "admin".to_string()
    } else {
        "member".to_string()
    };
    let mut out = m;
    out.project_scope = PROJECT_SCOPE_SELECTED.to_string();
    out.projects = BTreeMap::from([(pid.to_string(), prole)]);
    Some(out)
}

/// Arguments of [`resolve_active_space`].
#[derive(Debug, Clone, Default)]
pub struct SpaceRequest<'a> {
    pub person: &'a str,
    pub requested: &'a str,
    pub bound: &'a str,
    pub service: bool,
    pub enabled: bool,
    pub bound_project: &'a str,
    pub now: Option<i128>,
}

/// The work space a request acts in, or `None` for the personal space.
pub fn resolve_active_space(
    reg: &Registry,
    rq: &SpaceRequest<'_>,
) -> Result<Option<ActiveSpace>, SpaceError> {
    let mut req = strip(rq.requested).to_string();
    let b = strip(rq.bound).to_string();
    if !rq.enabled {
        if !b.is_empty() {
            return Err(SpaceError::new(
                "spaces are not enabled on this server",
                "space.disabled",
                403,
            ));
        }
        return Ok(None);
    }
    if !b.is_empty() {
        if !req.is_empty() && req != b {
            return Err(SpaceError::new(
                "this token is bound to another space",
                "space.token_bound",
                403,
            ));
        }
        req = b.clone();
    }
    let person = norm(rq.person);
    let own_personal = personal_space_id(if person.is_empty() { "_" } else { &person })?;
    if req.is_empty() || req == own_personal {
        return Ok(None);
    }
    let not_found = || SpaceError::new("space not found", "space.not_found", 404);
    if is_personal_space_id(&req) {
        return Err(not_found());
    }
    let space = reg
        .spaces
        .get(&req)
        .and_then(|s| s.as_ref())
        .filter(|s| s.kind.as_deref() == Some(SPACE_WORK))
        .ok_or_else(not_found)?;
    let mut m = if rq.service && b.is_empty() {
        Membership::new(&req, "service", ROLE_ADMIN, PROJECT_SCOPE_ALL).ok()
    } else {
        snapshot_membership(reg, &req, &person)
    };
    if m.as_ref().is_none_or(|m| m.expired(rq.now)) {
        return Err(not_found());
    }
    let bp = strip(rq.bound_project);
    if !bp.is_empty() {
        let in_space = reg
            .projects
            .get(bp)
            .and_then(|p| p.as_ref())
            .is_some_and(|p| p.space_id.as_deref() == Some(req.as_str()));
        m = if in_space { bind_project(m, bp) } else { None };
        if m.is_none() {
            return Err(SpaceError::new(
                "this token's project is gone or no longer yours",
                "token.project_gone",
                403,
            ));
        }
    }
    let m = m.ok_or_else(not_found)?;
    let scope_id = space.scope_id.clone().unwrap_or_default();
    let sp = Space {
        id: req.clone(),
        kind: SPACE_WORK.to_string(),
        scope_id: scope_id.clone(),
    };
    let sc = space_scopes(&sp, Some(&m), &[], &[], rq.now);
    let slugs = sc.project_filter.as_ref().map(|pf| {
        pf.iter()
            .map(|p| {
                reg.projects
                    .get(p)
                    .and_then(|r| r.as_ref())
                    .and_then(|r| r.slug.clone())
                    .unwrap_or_default()
            })
            .filter(|s| !s.is_empty())
            .collect::<BTreeSet<String>>()
    });
    let ctx = SpaceContext {
        id: req,
        kind: SPACE_WORK.to_string(),
        scope_id,
        role: m.role.clone(),
        bound: !b.is_empty(),
        project_filter: sc.project_filter,
        project_slugs: slugs,
    };
    Ok(Some(ActiveSpace {
        context: ctx,
        readable: sc.readable,
        writable: sc.writable,
    }))
}
