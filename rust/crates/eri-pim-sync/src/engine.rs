// SPDX-License-Identifier: MPL-2.0
//! The sync engine: one run of one link. Pure: it talks to the world only through [`RemoteCalendar`] and [`LocalCalendar`].
//!
//! See docs/dev/eri-pim-twoway-sync.md for the rules. In short: read the remote, read the local journal, classify every object
//! against the base (remote version, local hash), and per object either pull, push, merge, or resolve a conflict by last writer with
//! the loser kept as a local copy. Writes need a [`WriteGrant`]; a dry run and a first sync never get one.

use crate::adapter::{
    AdapterError, ChangesRequest, DeleteRequest, Notify, Precondition, PutRequest, RemoteCalendar,
};
use crate::grant::{Denied, WriteGrant};
use crate::local::{LocalCalendar, LocalSeq, Origin};
use crate::merge::{self, Merge, Parsed, hash};
use crate::types::{
    Direction, GlobalFlags, InvitedPolicy, LinkConfig, LinkState, NotifyPolicy, ObjectLink,
    RemoteCursor, RemoteDelta, RemoteId, RemoteObject, RemoteVersion, RunMode, Window,
};
use chrono::{DateTime, Duration, Utc};
use std::collections::{BTreeMap, BTreeSet};

/// What the runner gives the engine besides the link.
pub struct Env<'a> {
    pub local: &'a dyn LocalCalendar,
    pub remote: &'a dyn RemoteCalendar,
    pub now: DateTime<Utc>,
    /// changes a person has confirmed one by one: (uid, hash of the bytes about to be written; `"delete"` for a deletion)
    pub confirmed: &'a BTreeSet<(String, String)>,
}

/// The audit record of a run: counts and opaque ids, never a title, a place or an address.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Report {
    pub dry_run: bool,
    /// the run did not start: `kill_switch`, `link_disabled`, `backoff`
    pub skipped: Option<&'static str>,
    /// why no grant could be issued (informational: a read-only link has no grant by design)
    pub write_denied: Option<&'static str>,
    pub read: usize,
    pub pulled_new: usize,
    pub pulled_updated: usize,
    pub pulled_deleted: usize,
    /// remote writes (in a dry run: the ones that WOULD happen)
    pub created: usize,
    pub updated: usize,
    pub deleted: usize,
    pub merged: usize,
    pub conflicts: usize,
    pub delete_vs_edit: usize,
    pub echoes: usize,
    pub outside_window: usize,
    pub bad_object: usize,
    pub first_sync_diff: usize,
    pub held_invited: usize,
    pub held_brake: usize,
    pub held_capped: usize,
    /// deletions waiting for their grace period (`delete_grace_secs`), either direction
    pub held_grace: usize,
    pub precondition_failed: usize,
    /// a stable code when the run stopped early (`rate_limited`, `auth`, `transient`, `local_error`, ...)
    pub error: Option<String>,
    /// (opaque object id, action code)
    pub items: Vec<(String, &'static str)>,
}

fn oid(uid: &str) -> String {
    hash(uid.as_bytes())[..12].to_string()
}

enum RState {
    Unchanged,
    Changed(Box<RObj>),
    Removed,
}

struct RObj {
    obj: RemoteObject,
    parsed: Parsed,
    hash: String,
}

#[derive(Clone)]
struct Cand {
    origin: Origin,
    at: DateTime<Utc>,
    first_seq: LocalSeq,
}

enum Done {
    Yes,
    /// not done now, retry on a later run: keep the journal position
    Later,
    /// the run must stop (rate limit, auth, transient, local failure)
    Stop,
}

struct Ctx<'a> {
    link: &'a LinkConfig,
    env: &'a Env<'a>,
    st: LinkState,
    rep: Report,
    apply: bool,
    /// a write is possible in this run (checked as if applying, so a dry run can say what it would do)
    plan_writes: bool,
    grant: Option<WriteGrant>,
    caps: crate::adapter::Capabilities,
    writes: u32,
    max_applied_seq: LocalSeq,
    unresolved_seq: Option<LocalSeq>,
    reset_cursor: bool,
    window: Window,
}

pub fn run_link(
    link: &LinkConfig,
    flags: &GlobalFlags,
    state: &mut LinkState,
    mode: RunMode,
    env: &Env<'_>,
) -> Report {
    let mut rep = Report {
        dry_run: mode == RunMode::DryRun,
        ..Report::default()
    };
    if flags.kill_switch {
        rep.skipped = Some("kill_switch");
        return rep;
    }
    if !link.enabled {
        rep.skipped = Some("link_disabled");
        return rep;
    }
    if state.not_before.is_some_and(|nb| env.now < nb) {
        rep.skipped = Some("backoff");
        return rep;
    }
    // a hard-locked calendar (a work calendar) only ever reads, whatever the link says; the grant check below still names the lock
    let orig = link;
    let locked;
    let link = if link.read_only_lock && link.direction != Direction::Read {
        locked = LinkConfig {
            direction: Direction::Read,
            ..link.clone()
        };
        &locked
    } else {
        link
    };
    let apply = mode == RunMode::Apply;
    let plan = WriteGrant::issue(orig, flags, state, RunMode::Apply);
    rep.write_denied = WriteGrant::issue(orig, flags, state, mode)
        .err()
        .map(Denied::code);
    let plan_writes = plan.is_ok();
    let grant = if apply { plan.ok() } else { None };
    let mut cx = Ctx {
        link,
        env,
        st: state.clone(),
        rep,
        apply,
        plan_writes,
        grant,
        caps: env.remote.capabilities(),
        writes: 0,
        max_applied_seq: 0,
        unresolved_seq: None,
        reset_cursor: false,
        window: Window::of(env.now, link.window_back_days),
    };
    let stopped = cx.run();
    let Ctx { st, rep, .. } = cx;
    if apply {
        *state = st;
    }
    let mut rep = rep;
    if stopped && rep.error.is_none() {
        rep.error = Some("stopped".into());
    }
    rep
}

fn backoff(failures: u32) -> Duration {
    Duration::seconds(i64::from(
        (30u32.saturating_mul(1u32 << failures.min(7))).min(3600),
    ))
}

impl Ctx<'_> {
    /// Record a failure of the remote or of the local port. Returns true: the run stops.
    fn fail(&mut self, e: &AdapterError) -> bool {
        self.rep.error = Some(e.code().to_string());
        match e {
            AdapterError::RateLimited { retry_after_secs } => {
                let w = retry_after_secs.map_or_else(
                    || backoff(self.st.failures),
                    |s| Duration::seconds(i64::from(s)),
                );
                self.st.not_before = Some(self.env.now + w);
                self.st.failures = self.st.failures.saturating_add(1);
            }
            AdapterError::Transient(_) => {
                self.st.not_before = Some(self.env.now + backoff(self.st.failures));
                self.st.failures = self.st.failures.saturating_add(1);
            }
            AdapterError::Auth => {
                // the link stops until a person reconnects: a long pause, not a retry loop
                self.st.not_before = Some(self.env.now + Duration::hours(6));
            }
            _ => {
                self.st.not_before = Some(self.env.now + backoff(self.st.failures));
                self.st.failures = self.st.failures.saturating_add(1);
            }
        }
        true
    }

    fn run(&mut self) -> bool {
        let first = !self.st.first_sync_done;
        let window = Window::of(self.env.now, self.link.window_back_days);
        let known: BTreeMap<RemoteId, RemoteVersion> = self
            .st
            .objects
            .values()
            .map(|o| (o.remote_id.clone(), o.base_version.clone()))
            .collect();
        let delta = match self.read_remote(&known, window) {
            Ok(d) => d,
            Err(e) => return self.fail(&e),
        };
        self.st.failures = 0;
        self.st.not_before = None;

        // ---- remote side
        let mut remote: BTreeMap<String, RState> = BTreeMap::new();
        let by_id: BTreeMap<RemoteId, String> = self
            .st
            .objects
            .iter()
            .map(|(u, o)| (o.remote_id.clone(), u.clone()))
            .collect();
        for o in delta.changed {
            self.rep.read += 1;
            let ics_hash = hash(&o.ics);
            let Ok(parsed) = merge::parse(&o.ics) else {
                self.rep.bad_object += 1;
                continue;
            };
            let uid = parsed.uid().to_string();
            if let Some(l) = self.st.objects.get_mut(&uid)
                && let Some((ev, eh)) = &l.echo
                && (*ev == o.version || *eh == ics_hash)
            {
                l.base_version = o.version.clone();
                l.echo = None;
                self.rep.echoes += 1;
                continue;
            }
            remote.insert(
                uid,
                RState::Changed(Box::new(RObj {
                    obj: o,
                    parsed,
                    hash: ics_hash,
                })),
            );
        }
        for id in delta.removed {
            if let Some(uid) = by_id.get(&id) {
                remote.insert(uid.clone(), RState::Removed);
            }
        }

        // ---- local side
        let journal = match self.env.local.journal_since(self.st.local_seq) {
            Ok(j) => j,
            Err(e) => {
                self.rep.error = Some(e.0);
                return true;
            }
        };
        let head = journal
            .iter()
            .map(|c| c.seq)
            .max()
            .unwrap_or(self.st.local_seq)
            .max(self.st.local_seq);
        let mut cands: BTreeMap<String, Cand> = BTreeMap::new();
        if !first {
            for c in &journal {
                match c.origin {
                    Origin::Sync => {
                        cands.remove(&c.uid);
                    }
                    Origin::Conflict => {}
                    o => {
                        let first_seq = cands.get(&c.uid).map_or(c.seq, |x| x.first_seq);
                        cands.insert(
                            c.uid.clone(),
                            Cand {
                                origin: o,
                                at: c.at,
                                first_seq,
                            },
                        );
                    }
                }
            }
        }

        // ---- the plan: every uid with something to do
        let mut uids: BTreeSet<String> = remote.keys().cloned().collect();
        uids.extend(cands.keys().cloned());
        let mut tasks: Vec<(String, Task)> = vec![];
        for uid in &uids {
            let r = remote.remove(uid).unwrap_or(RState::Unchanged);
            match self.classify(uid, r, cands.get(uid), first, window) {
                Ok(Some(t)) => tasks.push((uid.clone(), t)),
                Ok(None) => {}
                Err(()) => return true,
            }
        }

        // ---- the grace period: a deletion is carried over only once it is old enough, so an accident or a change of mind
        // (the object comes back, the other side edits it) costs nothing. A local delete waits as a tombstone (the journal
        // position stays behind it); a remote one has to be seen missing for the whole period (`gone_since`).
        let grace = Duration::seconds(i64::from(self.link.delete_grace_secs));
        let pulling: BTreeSet<String> = tasks
            .iter()
            .filter(|(_, t)| matches!(t, Task::PullDelete))
            .map(|(u, _)| u.clone())
            .collect();
        if grace > Duration::zero() {
            let now = self.env.now;
            let mut keep = Vec::with_capacity(tasks.len());
            for (uid, task) in tasks {
                let wait = match &task {
                    Task::PushDelete(_) => cands.get(&uid).is_some_and(|c| now - c.at < grace),
                    Task::PullDelete => {
                        let since = *self.st.gone_since.entry(uid.clone()).or_insert(now);
                        now - since < grace
                    }
                    _ => false,
                };
                if !wait {
                    keep.push((uid, task));
                    continue;
                }
                self.rep.held_grace += 1;
                self.rep.items.push((oid(&uid), "held_grace"));
                if let Some(c) = cands.get(&uid) {
                    self.unresolved_seq = Some(
                        self.unresolved_seq
                            .map_or(c.first_seq, |x| x.min(c.first_seq)),
                    );
                }
                if matches!(task, Task::PullDelete) {
                    // a remote deletion is not in the journal: the next read must report it again
                    self.reset_cursor = true;
                }
            }
            tasks = keep;
        }
        // a wait only lives while the object is still missing: it came back, or was edited, or was handled
        self.st.gone_since.retain(|u, _| pulling.contains(u));

        // ---- the mass-deletion brake: deletions either way, held together, unless a person confirmed every one of them
        let deletes = tasks.iter().filter(|(_, t)| t.is_delete()).count();
        let linked = self.st.objects.len();
        let confirmed_all = tasks.iter().filter(|(_, t)| t.is_delete()).all(|(u, _)| {
            self.env
                .confirmed
                .contains(&(u.clone(), "delete".to_string()))
        });
        if (deletes > 10 || (deletes >= 3 && deletes * 5 > linked)) && !confirmed_all {
            self.rep.held_brake += deletes;
            for (u, t) in tasks.iter().filter(|(_, t)| t.is_delete()) {
                self.rep.items.push((oid(u), "held_brake"));
                if let Some(c) = cands.get(u) {
                    self.unresolved_seq = Some(
                        self.unresolved_seq
                            .map_or(c.first_seq, |x| x.min(c.first_seq)),
                    );
                }
                if matches!(t, Task::PullDelete) {
                    // a remote deletion is not in the journal: the next read must report it again
                    self.reset_cursor = true;
                }
            }
            tasks.retain(|(_, t)| !t.is_delete());
        }

        // ---- run them
        for (uid, task) in tasks {
            match self.exec(&uid, task, cands.get(&uid)) {
                Done::Yes => {}
                Done::Later => {
                    if let Some(c) = cands.get(&uid) {
                        self.unresolved_seq = Some(
                            self.unresolved_seq
                                .map_or(c.first_seq, |u| u.min(c.first_seq)),
                        );
                    }
                }
                Done::Stop => return true,
            }
        }

        // ---- commit the position
        if first {
            self.st.first_sync_done = true;
        }
        let top = head.max(self.max_applied_seq);
        self.st.local_seq = match self.unresolved_seq {
            Some(u) => self.st.local_seq.max(top.min(u.saturating_sub(1))),
            None => top,
        };
        self.st.cursor = if self.reset_cursor {
            None
        } else {
            Some(delta.cursor)
        };
        false
    }

    fn read_remote(
        &mut self,
        known: &BTreeMap<RemoteId, RemoteVersion>,
        window: Window,
    ) -> Result<RemoteDelta, AdapterError> {
        let since: Option<RemoteCursor> = self.st.cursor.clone();
        let req = ChangesRequest {
            since: since.as_ref(),
            known,
            window,
        };
        match self.env.remote.changes(&req) {
            Err(AdapterError::SyncTokenInvalid) => self.env.remote.changes(&ChangesRequest {
                since: None,
                known,
                window,
            }),
            other => other,
        }
    }

    fn classify(
        &mut self,
        uid: &str,
        r: RState,
        cand: Option<&Cand>,
        first: bool,
        window: Window,
    ) -> Result<Option<Task>, ()> {
        let link = self.st.objects.get(uid).cloned();
        let local = match self.env.local.get(uid) {
            Ok(b) => b,
            Err(e) => {
                self.rep.error = Some(e.0);
                return Err(());
            }
        };
        // out of the window: remembered, never applied or written
        if let RState::Changed(ro) = &r {
            let idx = &ro.parsed.index;
            let old = !idx.unbounded
                && !idx.needs_expansion
                && idx.last_occurrence_utc.is_some_and(|l| l < window.from);
            if old {
                self.rep.outside_window += 1;
                self.st.objects.insert(
                    uid.to_string(),
                    ObjectLink {
                        uid: uid.to_string(),
                        remote_id: ro.obj.id.clone(),
                        base_version: ro.obj.version.clone(),
                        base_hash: String::new(),
                        base_components: BTreeMap::new(),
                        echo: None,
                        has_attendees: false,
                        outside_window: true,
                    },
                );
                return Ok(None);
            }
        }
        let local_hash = local.as_deref().map(hash);
        let l_changed = match (&link, cand) {
            (Some(l), Some(_)) => {
                local_hash.as_deref() != Some(l.base_hash.as_str()) && !l.outside_window
            }
            (None, Some(_)) => true,
            _ => false,
        };
        let l_deleted = l_changed && local.is_none();
        match (link, r) {
            // ---- no link yet
            (None, RState::Changed(ro)) => {
                if local.is_none() {
                    Ok(Some(Task::PullNew(ro)))
                } else if local_hash.as_deref() == Some(ro.hash.as_str()) {
                    Ok(Some(Task::LinkOnly(ro)))
                } else {
                    // the same UID on both sides with different bytes: the remote wins on first contact, the local one is kept as a copy
                    if first {
                        self.rep.first_sync_diff += 1;
                    }
                    Ok(Some(Task::Resolve {
                        ro,
                        local: local.unwrap_or_default(),
                        forced_remote: first || !l_changed,
                    }))
                }
            }
            (None, RState::Removed | RState::Unchanged) => {
                if l_changed && !l_deleted {
                    Ok(Some(Task::PushCreate(local.unwrap_or_default())))
                } else {
                    Ok(None)
                }
            }
            // ---- linked
            (Some(l), RState::Unchanged) => {
                if !l_changed || l.outside_window {
                    Ok(None)
                } else if l_deleted {
                    Ok(Some(Task::PushDelete(l)))
                } else {
                    Ok(Some(Task::PushUpdate(l, local.unwrap_or_default())))
                }
            }
            (Some(l), RState::Changed(ro)) => {
                if !l_changed {
                    Ok(Some(Task::PullUpdate(ro)))
                } else if l_deleted {
                    self.rep.delete_vs_edit += 1;
                    Ok(Some(Task::Restore(ro)))
                } else if local_hash.as_deref() == Some(ro.hash.as_str()) {
                    Ok(Some(Task::Rebase(ro)))
                } else {
                    Ok(Some(Task::Merge {
                        link: l,
                        ro,
                        local: local.unwrap_or_default(),
                    }))
                }
            }
            (Some(l), RState::Removed) => {
                if l.outside_window {
                    self.st.objects.remove(uid);
                    Ok(None)
                } else if !l_changed {
                    Ok(Some(Task::PullDelete))
                } else if l_deleted {
                    self.st.objects.remove(uid);
                    Ok(None)
                } else {
                    self.rep.delete_vs_edit += 1;
                    Ok(Some(Task::PushCreate(local.unwrap_or_default())))
                }
            }
        }
    }

    fn exec(&mut self, uid: &str, task: Task, cand: Option<&Cand>) -> Done {
        let origin = cand.map_or(Origin::Sync, |c| c.origin);
        match task {
            Task::PullNew(ro) => {
                if !self.link.direction.reads() {
                    self.reset_cursor = true;
                    return Done::Yes;
                }
                self.pull(uid, &ro, "pulled_new")
            }
            Task::PullUpdate(ro) => {
                if !self.link.direction.reads() {
                    self.reset_cursor = true;
                    return Done::Yes;
                }
                self.pull(uid, &ro, "pulled_updated")
            }
            Task::Restore(ro) => {
                if !self.link.direction.reads() {
                    self.reset_cursor = true;
                    return Done::Yes;
                }
                self.pull(uid, &ro, "restored")
            }
            Task::LinkOnly(ro) | Task::Rebase(ro) => {
                self.set_link(uid, &ro, &ro.obj.ics.clone(), None);
                Done::Yes
            }
            Task::PullDelete => {
                if !self.link.direction.reads() {
                    self.reset_cursor = true;
                    return Done::Yes;
                }
                self.rep.pulled_deleted += 1;
                self.rep.items.push((oid(uid), "pulled_deleted"));
                if self.apply {
                    match self.env.local.apply_delete(uid) {
                        Ok(s) => self.max_applied_seq = self.max_applied_seq.max(s),
                        Err(e) => {
                            self.rep.error = Some(e.0);
                            return Done::Stop;
                        }
                    }
                    self.st.objects.remove(uid);
                    self.st.gone_since.remove(uid);
                }
                Done::Yes
            }
            Task::PushCreate(bytes) => {
                let Ok(p) = merge::parse(&bytes) else {
                    self.rep.bad_object += 1;
                    return Done::Yes;
                };
                self.push(uid, &bytes, &p, origin, None, "created")
            }
            Task::PushUpdate(l, bytes) => {
                let Ok(p) = merge::parse(&bytes) else {
                    self.rep.bad_object += 1;
                    return Done::Yes;
                };
                self.push(uid, &bytes, &p, origin, Some(&l), "updated")
            }
            Task::PushDelete(l) => self.push_delete(uid, &l, origin),
            Task::Merge { link, ro, local } => {
                self.resolve(uid, Some(&link), &ro, &local, cand, origin, false)
            }
            Task::Resolve {
                ro,
                local,
                forced_remote,
            } => self.resolve(uid, None, &ro, &local, cand, origin, forced_remote),
        }
    }

    fn pull(&mut self, uid: &str, ro: &RObj, code: &'static str) -> Done {
        if code == "pulled_new" {
            self.rep.pulled_new += 1;
        } else {
            self.rep.pulled_updated += 1;
        }
        self.rep.items.push((oid(uid), code));
        if self.apply {
            match self.env.local.apply_upsert(uid, &ro.obj.ics) {
                Ok(s) => self.max_applied_seq = self.max_applied_seq.max(s),
                Err(e) => {
                    self.rep.error = Some(e.0);
                    return Done::Stop;
                }
            }
            self.set_link(uid, ro, &ro.obj.ics.clone(), None);
        }
        Done::Yes
    }

    fn set_link(
        &mut self,
        uid: &str,
        ro: &RObj,
        local_bytes: &[u8],
        echo: Option<(RemoteVersion, String)>,
    ) {
        let comps = merge::parse(local_bytes)
            .map(|p| p.component_hashes())
            .unwrap_or_default();
        self.st.objects.insert(
            uid.to_string(),
            ObjectLink {
                uid: uid.to_string(),
                remote_id: ro.obj.id.clone(),
                base_version: ro.obj.version.clone(),
                base_hash: hash(local_bytes),
                base_components: comps,
                echo,
                has_attendees: ro.parsed.has_attendees(),
                outside_window: false,
            },
        );
    }

    /// May a write of an object with these properties go out now? (the invitation rules)
    fn may_notify(
        &mut self,
        uid: &str,
        key: &str,
        has_attendees: bool,
        origin: Origin,
    ) -> Result<Notify, ()> {
        let notify = if self.link.notify == NotifyPolicy::RemoteSchedules && origin.is_person() {
            Notify::RemoteSchedules
        } else {
            Notify::Suppress
        };
        if !has_attendees {
            return Ok(notify);
        }
        let ok = origin.is_person()
            && (self.link.notify == NotifyPolicy::RemoteSchedules
                || self.caps.can_suppress_notifications
                || self.link.invited == InvitedPolicy::PassThrough
                || self
                    .env
                    .confirmed
                    .contains(&(uid.to_string(), key.to_string())));
        if ok {
            Ok(notify)
        } else {
            self.rep.held_invited += 1;
            self.rep.items.push((oid(uid), "held_invited"));
            Err(())
        }
    }

    /// Count a write that happened (or, in a dry run, one that would).
    fn count_write(&mut self, uid: &str, code: &'static str) {
        self.writes += 1;
        match code {
            "created" => self.rep.created += 1,
            "deleted" => self.rep.deleted += 1,
            _ => self.rep.updated += 1,
        }
        self.rep.items.push((oid(uid), code));
    }

    fn can_write(&mut self, origin: Origin) -> Result<(), Done> {
        if !self.plan_writes {
            return Err(Done::Later);
        }
        // data movement (import, rebuild, restore, replay, sync, conflict) never writes to a remote
        if !matches!(origin, Origin::Person | Origin::Agent) {
            return Err(Done::Yes);
        }
        if self.writes >= self.link.max_writes_per_run {
            self.rep.held_capped += 1;
            return Err(Done::Later);
        }
        Ok(())
    }

    fn push(
        &mut self,
        uid: &str,
        bytes: &[u8],
        p: &Parsed,
        origin: Origin,
        base: Option<&ObjectLink>,
        code: &'static str,
    ) -> Done {
        if p.no_sync() {
            return Done::Yes;
        }
        // an event wholly before the window is neither read nor written, whichever side changed it
        let idx = &p.index;
        if !idx.unbounded
            && !idx.needs_expansion
            && idx
                .last_occurrence_utc
                .is_some_and(|l| l < self.window.from)
        {
            self.rep.outside_window += 1;
            return Done::Yes;
        }
        if let Err(d) = self.can_write(origin) {
            return d;
        }
        let h = hash(bytes);
        let Ok(notify) = self.may_notify(uid, &h, p.has_attendees(), origin) else {
            return Done::Later;
        };
        let Some(g) = &self.grant else {
            // a dry run: what WOULD be written
            self.count_write(uid, code);
            return Done::Yes;
        };
        let new_id = self.env.remote.new_id(uid);
        let (id, pre) = match base {
            Some(l) => (
                l.remote_id.clone(),
                Precondition::IfMatch(l.base_version.clone()),
            ),
            None => (new_id, Precondition::IfNoneMatch),
        };
        let res = self.env.remote.put(
            g,
            &PutRequest {
                id: &id,
                uid,
                ics: bytes,
                precondition: pre,
                notify,
            },
        );
        match res {
            Ok(ack) => {
                let echo_version = ack
                    .version
                    .clone()
                    .unwrap_or_else(|| RemoteVersion(String::new()));
                self.st.objects.insert(
                    uid.to_string(),
                    ObjectLink {
                        uid: uid.to_string(),
                        remote_id: ack.id,
                        base_version: ack.version.unwrap_or_else(|| RemoteVersion(String::new())),
                        base_hash: h.clone(),
                        base_components: p.component_hashes(),
                        echo: Some((echo_version, h)),
                        has_attendees: p.has_attendees(),
                        outside_window: false,
                    },
                );
                self.count_write(uid, code);
                Done::Yes
            }
            Err(AdapterError::PreconditionFailed | AdapterError::NotFound) => {
                // the remote moved under us: read it again next run and resolve then
                self.rep.precondition_failed += 1;
                self.reset_cursor = true;
                Done::Later
            }
            Err(e) => {
                self.fail(&e);
                Done::Stop
            }
        }
    }

    fn push_delete(&mut self, uid: &str, l: &ObjectLink, origin: Origin) -> Done {
        if let Err(d) = self.can_write(origin) {
            return d;
        }
        if self
            .may_notify(uid, "delete", l.has_attendees, origin)
            .is_err()
        {
            return Done::Later;
        }
        let Some(g) = &self.grant else {
            self.count_write(uid, "deleted");
            return Done::Yes;
        };
        let notify = if self.link.notify == NotifyPolicy::RemoteSchedules && origin.is_person() {
            Notify::RemoteSchedules
        } else {
            Notify::Suppress
        };
        match self.env.remote.delete(
            g,
            &DeleteRequest {
                id: &l.remote_id,
                precondition: Precondition::IfMatch(l.base_version.clone()),
                notify,
            },
        ) {
            Ok(()) | Err(AdapterError::NotFound) => {
                self.st.objects.remove(uid);
                self.count_write(uid, "deleted");
                Done::Yes
            }
            Err(AdapterError::PreconditionFailed) => {
                self.rep.precondition_failed += 1;
                self.reset_cursor = true;
                Done::Later
            }
            Err(e) => {
                self.fail(&e);
                Done::Stop
            }
        }
    }

    /// Both sides changed (or the same UID met for the first time): merge by component, else last writer wins and the loser
    /// is kept as a local copy.
    #[allow(clippy::too_many_arguments)]
    fn resolve(
        &mut self,
        uid: &str,
        link: Option<&ObjectLink>,
        ro: &RObj,
        local: &[u8],
        cand: Option<&Cand>,
        origin: Origin,
        forced_remote: bool,
    ) -> Done {
        let Ok(lp) = merge::parse(local) else {
            self.rep.bad_object += 1;
            return Done::Yes;
        };
        let dir = self.link.direction;
        // 1. a clean component merge
        if let Some(l) = link
            && !forced_remote
            && let Merge::Clean(bytes) = merge::three_way(&l.base_components, &lp, &ro.parsed)
        {
            self.rep.merged += 1;
            self.rep.items.push((oid(uid), "merged"));
            return self.write_both(uid, ro, &bytes, origin, dir);
        }
        // 2. last writer wins
        self.rep.conflicts += 1;
        let local_wins = if forced_remote {
            false
        } else {
            match dir {
                Direction::Read => false,
                Direction::Write => true,
                Direction::Both => {
                    let lt = cand.map(|c| c.at);
                    let rt = ro.parsed.last_modified();
                    match (lt, rt) {
                        (Some(a), Some(b)) => a > b,
                        (Some(_), None) => true,
                        _ => false,
                    }
                }
            }
        };
        let (loser_parsed, loser_bytes): (&Parsed, &[u8]) = if local_wins {
            (&ro.parsed, &ro.obj.ics)
        } else {
            (&lp, local)
        };
        self.rep.items.push((
            oid(uid),
            if local_wins {
                "conflict_local_wins"
            } else {
                "conflict_remote_wins"
            },
        ));
        if local_wins {
            // the remote object is overwritten: keep it first, then push ours over its version
            if !(self.plan_writes && matches!(origin, Origin::Person | Origin::Agent)) {
                self.rep.conflicts -= 1;
                self.rep.items.pop();
                return Done::Later;
            }
            if self.apply {
                let (cu, cb) = merge::conflict_copy(loser_parsed, loser_bytes);
                if let Err(e) = self.env.local.put_conflict_copy(&cu, &cb) {
                    self.rep.error = Some(e.0);
                    return Done::Stop;
                }
            }
            let l = ObjectLink {
                uid: uid.to_string(),
                remote_id: ro.obj.id.clone(),
                base_version: ro.obj.version.clone(),
                base_hash: String::new(),
                base_components: BTreeMap::new(),
                echo: None,
                has_attendees: ro.parsed.has_attendees(),
                outside_window: false,
            };
            return self.push(uid, local, &lp, origin, Some(&l), "updated");
        }
        if dir.reads() {
            if self.apply {
                let (cu, cb) = merge::conflict_copy(loser_parsed, loser_bytes);
                if let Err(e) = self.env.local.put_conflict_copy(&cu, &cb) {
                    self.rep.error = Some(e.0);
                    return Done::Stop;
                }
            }
            return self.pull(uid, ro, "pulled_updated");
        }
        // a write-only link whose remote won: nothing to apply locally; the remote's copy is already the remote
        Done::Yes
    }

    /// Apply a merged object to both sides: first the remote (conditional on the version we read), then the local calendar.
    fn write_both(
        &mut self,
        uid: &str,
        ro: &RObj,
        merged: &[u8],
        origin: Origin,
        dir: Direction,
    ) -> Done {
        if dir.writes() {
            let Ok(p) = merge::parse(merged) else {
                self.rep.bad_object += 1;
                return Done::Yes;
            };
            let base = ObjectLink {
                uid: uid.to_string(),
                remote_id: ro.obj.id.clone(),
                base_version: ro.obj.version.clone(),
                base_hash: String::new(),
                base_components: BTreeMap::new(),
                echo: None,
                has_attendees: ro.parsed.has_attendees(),
                outside_window: false,
            };
            match self.push(uid, merged, &p, origin, Some(&base), "updated") {
                Done::Yes => {}
                other => return other,
            }
        }
        if dir.reads() && self.apply {
            match self.env.local.apply_upsert(uid, merged) {
                Ok(s) => self.max_applied_seq = self.max_applied_seq.max(s),
                Err(e) => {
                    self.rep.error = Some(e.0);
                    return Done::Stop;
                }
            }
            if let Some(l) = self.st.objects.get_mut(uid) {
                l.base_hash = hash(merged);
            }
        }
        Done::Yes
    }
}

enum Task {
    PullNew(Box<RObj>),
    PullUpdate(Box<RObj>),
    PullDelete,
    /// the remote object is the same bytes as the local one: just link them
    LinkOnly(Box<RObj>),
    /// both changed to the same bytes
    Rebase(Box<RObj>),
    /// local delete against remote edit: the edit wins
    Restore(Box<RObj>),
    PushCreate(Vec<u8>),
    PushUpdate(ObjectLink, Vec<u8>),
    PushDelete(ObjectLink),
    Merge {
        link: ObjectLink,
        ro: Box<RObj>,
        local: Vec<u8>,
    },
    Resolve {
        ro: Box<RObj>,
        local: Vec<u8>,
        forced_remote: bool,
    },
}

impl Task {
    fn is_delete(&self) -> bool {
        matches!(self, Task::PullDelete | Task::PushDelete(_))
    }
}
