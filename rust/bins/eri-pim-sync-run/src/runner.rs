// SPDX-License-Identifier: MPL-2.0
//! One pass over the links.
//!
//! * **Per link, isolated.** Every link is read, run and recorded on its own; a failure of one (the remote, the native side, a token)
//!   is that link's outcome and never stops another.
//! * **Schedule and backoff.** A link runs when `interval_secs` have passed since its last run and its `not_before` (set by the engine
//!   after a rate limit, a server error or a refused token) is behind us.
//! * **The switches.** `ERI_PIM_SYNC_KILL` stops reads and writes of every link; `ERI_PIM_SYNC_WRITE` (off by default) is the global
//!   write flag; per link `enabled`, `direction` (`read|write|both`) and `dry_run`. The engine issues the write grant, not this module.
//! * **Dry run.** A link in preview computes the whole plan and touches nothing, locally or remotely. A `read` link in preview also
//!   gets a preview of what `both` would do, so a person can read "would create N, update N, delete N" BEFORE the first write.
//! * **Audit.** Counts and opaque ids, never a title, a place or an address.

use crate::api::{Link, LinkLocal, Pim};
use crate::state;
use chrono::{DateTime, Duration, Utc};
use eri_pim_sync::adapter::RemoteCalendar;
use eri_pim_sync::types::{
    Direction, GlobalFlags, InvitedPolicy, LinkConfig, NotifyPolicy, RunMode,
};
use eri_pim_sync::{Env, Report, run_link};
use serde_json::{Value, json};

/// How the remote of a link is reached: Google with a token source, CalDAV with its connector credentials. A closure per link keeps
/// the adapter (which borrows its transport and token source) on the stack of the run.
pub trait Remotes {
    fn with_remote(
        &self,
        link: &Link,
        f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
    ) -> Result<Report, String>;
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    /// not run, and why: `kill_switch`, `not_due`, `backoff`
    Skipped(&'static str),
    Ran {
        report_error: Option<String>,
    },
    /// the link could not be run at all (a code)
    Failed(String),
}

pub struct Runner<'a> {
    pub pim: &'a dyn Pim,
    pub remotes: &'a dyn Remotes,
    pub flags: GlobalFlags,
}

/// What the operator decides for every link of the installation (the runner's environment), as opposed to what a person sets on
/// one link. It exists so that neither can be changed from a screen: a person cannot lift the lock of a work calendar.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Policy {
    /// a deletion waits this long before it crosses to the other side (`ERI_PIM_SYNC_DELETE_GRACE_SECS`, one hour by default,
    /// 0 = at once)
    pub delete_grace_secs: u32,
    /// remote calendars (their `remote_ref`) that are only ever read (`ERI_PIM_SYNC_READONLY_REFS`, comma separated): work calendars
    pub read_only_refs: Vec<String>,
}

impl Default for Policy {
    fn default() -> Policy {
        Policy {
            delete_grace_secs: 3600,
            read_only_refs: vec![],
        }
    }
}

impl Policy {
    pub fn from_env() -> Result<Policy, String> {
        let e = &eri_config::Env;
        Ok(Policy {
            delete_grace_secs: eri_config::parse_or(e, "ERI_PIM_SYNC_DELETE_GRACE_SECS", 3600u32)
                .map_err(|x| x.to_string())?,
            read_only_refs: eri_config::get(e, "ERI_PIM_SYNC_READONLY_REFS")
                .map(|v| {
                    v.split(',')
                        .map(|s| s.trim().to_string())
                        .filter(|s| !s.is_empty())
                        .collect()
                })
                .unwrap_or_default(),
        })
    }
}

fn config_of(l: &Link) -> LinkConfig {
    config_with(l, &Policy::from_env().unwrap_or_default())
}

/// The engine's configuration of a link: what the person set, then what the operator's policy adds on top.
pub fn config_with(l: &Link, policy: &Policy) -> LinkConfig {
    let mut c = LinkConfig::new(&l.id, &l.owner, &l.remote_ref);
    c.enabled = true;
    c.direction = Direction::parse(&l.direction).unwrap_or(Direction::Read);
    c.notify = if l.notify == "remote_schedules" {
        NotifyPolicy::RemoteSchedules
    } else {
        NotifyPolicy::Suppress
    };
    c.invited = if l.invited == "pass_through" {
        InvitedPolicy::PassThrough
    } else {
        InvitedPolicy::Hold
    };
    c.window_back_days = l.window_back_days;
    c.max_writes_per_run = l.max_writes_per_run;
    c.delete_grace_secs = policy.delete_grace_secs;
    c.read_only_lock = policy.read_only_refs.contains(&l.remote_ref);
    c
}

/// The audit record of a run: counts and opaque ids only.
pub fn report_json(r: &Report) -> Value {
    json!({
        "dry_run": r.dry_run, "skipped": r.skipped, "write_denied": r.write_denied,
        "read": r.read, "pulled_new": r.pulled_new, "pulled_updated": r.pulled_updated, "pulled_deleted": r.pulled_deleted,
        "created": r.created, "updated": r.updated, "deleted": r.deleted, "merged": r.merged, "conflicts": r.conflicts,
        "delete_vs_edit": r.delete_vs_edit, "echoes": r.echoes, "outside_window": r.outside_window, "bad_object": r.bad_object,
        "held_invited": r.held_invited, "held_brake": r.held_brake, "held_capped": r.held_capped, "held_grace": r.held_grace,
        "precondition_failed": r.precondition_failed, "error": r.error,
        "items": r.items.iter().map(|(id, code)| json!([id, code])).collect::<Vec<_>>(),
    })
}

impl Runner<'_> {
    /// One pass: every enabled link that is due.
    pub fn tick(&self, now: DateTime<Utc>) -> Vec<(String, Outcome)> {
        if self.flags.kill_switch {
            return vec![];
        }
        let links = match self.pim.links() {
            Ok(l) => l,
            Err(_) => return vec![],
        };
        links
            .into_iter()
            .map(|l| {
                let o = self.one(&l, now);
                (l.id, o)
            })
            .collect()
    }

    fn one(&self, link: &Link, now: DateTime<Utc>) -> Outcome {
        let raw = match self.pim.state(&link.id) {
            Ok(v) => v,
            Err(e) => return Outcome::Failed(e),
        };
        let (mut st, last) = raw
            .as_ref()
            .map_or((Default::default(), None), state::from_json);
        if st.not_before.is_some_and(|nb| now < nb) {
            return Outcome::Skipped("backoff");
        }
        if last.is_some_and(|t| now < t + Duration::seconds(i64::from(link.interval_secs))) {
            return Outcome::Skipped("not_due");
        }
        let confirmed = match self.pim.confirmed(&link.id) {
            Ok(c) => c,
            Err(e) => return Outcome::Failed(e),
        };
        let cfg = config_of(link);
        let dir = cfg.direction;
        let preview_write = dir.writes() && link.dry_run && st.first_sync_done;
        let mode = if preview_write {
            RunMode::DryRun
        } else {
            RunMode::Apply
        };
        let rep = match self.run_once(link, &cfg, &mut st, mode, &confirmed, now) {
            Ok(r) => r,
            Err(e) => return Outcome::Failed(e),
        };
        let err = rep.error.clone();
        // a link in preview that only reads: also show what turning write on would do (touches nothing)
        if dir == Direction::Read && link.dry_run && st.first_sync_done && rep.error.is_none() {
            let mut both = cfg.clone();
            both.direction = Direction::Both;
            let mut scratch = st.clone();
            if let Ok(p) =
                self.run_once(link, &both, &mut scratch, RunMode::DryRun, &confirmed, now)
            {
                let _ = self
                    .pim
                    .add_run(&link.id, "dry_run", &report_json(&p), p.error.as_deref());
            }
        }
        let mode_s = if mode == RunMode::DryRun {
            "dry_run"
        } else {
            "apply"
        };
        let _ = self
            .pim
            .add_run(&link.id, mode_s, &report_json(&rep), err.as_deref());
        // the state is saved after every run (a dry run leaves the engine's state as it was and only stamps the time)
        if let Err(e) = self
            .pim
            .save_state(&link.id, &state::to_json(&st, Some(now)))
        {
            return Outcome::Failed(e);
        }
        Outcome::Ran { report_error: err }
    }

    fn run_once(
        &self,
        link: &Link,
        cfg: &LinkConfig,
        st: &mut eri_pim_sync::LinkState,
        mode: RunMode,
        confirmed: &std::collections::BTreeSet<(String, String)>,
        now: DateTime<Utc>,
    ) -> Result<Report, String> {
        let local = LinkLocal {
            pim: self.pim,
            link: &link.id,
        };
        let mut report: Option<Report> = None;
        let flags = self.flags;
        self.remotes
            .with_remote(link, &mut |remote| {
                let env = Env {
                    local: &local,
                    remote,
                    now,
                    confirmed,
                };
                run_link(cfg, &flags, st, mode, &env)
            })
            .map(|r| {
                report = Some(r);
            })?;
        report.ok_or_else(|| "no_report".to_string())
    }
}
