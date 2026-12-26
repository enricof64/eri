// SPDX-License-Identifier: MPL-2.0
//! Scheduling in the service (phase 6): the ONE place that decides whether a write by a person invites anybody, and the only code
//! that holds an [`Outbound`].
//!
//! It is called from the handlers of a person's own writes (`/v1/calendar` and a device's CalDAV PUT / DELETE), synchronously, after
//! the write succeeded. Nothing here is driven by the change log, the mirror writer, a startup scan, `rebuild`, import or restore:
//! those never see this module (docs/dev/eri-pim.md, "Scheduling and invitations").

pub mod guests;
pub mod routes;

use chrono::{DateTime, Utc};
use eri_pim_core::ical::{self, Calendar};
use eri_pim_sched::gate::{self, Ask, Facts, Mode, Policy, Verdict, Who};
use eri_pim_sched::intent::{self, Intent};
use eri_pim_sched::outbound::{NoSender, OutMessage, Outbound, SendError};
use eri_pim_sched::{imip, itip};
use eri_pim_store::Store;
use eri_pim_store::sched::NewLedger;
use sha2::{Digest, Sha256};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};

pub type Now = Arc<dyn Fn() -> DateTime<Utc> + Send + Sync>;

/// Who made the write.
#[derive(Debug, Clone)]
pub struct Writer {
    pub person: String,
    pub via: String,
    pub impersonator: String,
    pub service: bool,
    /// `api:<scope>` or `device:<token id>`: what the burst breaker counts
    pub source: String,
}

impl Writer {
    pub fn from_actor(a: &crate::actorauth::Actor) -> Writer {
        Writer {
            person: a.person.clone(),
            via: a.via.clone(),
            impersonator: a.impersonator.clone(),
            service: a.service,
            source: format!("api:{}", a.person),
        }
    }

    /// A device of `person`: its token id is what the burst breaker counts.
    pub fn device(person: &str, token: &str) -> Writer {
        Writer {
            person: person.to_string(),
            via: "device".into(),
            impersonator: String::new(),
            service: false,
            source: format!("device:{token}"),
        }
    }

    /// The Brain's task client: never a person's own send (the gate only lets `oidc` and `device` send), and tasks imply no message.
    pub fn brain(person: &str) -> Writer {
        Writer {
            person: person.to_string(),
            via: "brain-tasks".into(),
            impersonator: String::new(),
            service: true,
            source: format!("brain:{person}"),
        }
    }

    fn who(&self) -> Who {
        gate::who(&self.via, &self.impersonator, self.service)
    }
}

/// What happened to the messages a write implied. Counts only.
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Outcome {
    pub sent: usize,
    pub dry_run: usize,
    pub pending: usize,
    pub suppressed: usize,
    pub proposed: usize,
    pub duplicate: usize,
}

/// Read before a write, for what the write is about to change.
#[derive(Debug, Clone, Copy, Default)]
pub struct Pre {
    pub marked: bool,
}

pub struct Sched {
    pub store: Store,
    pub mode: Mode,
    pub kill: AtomicBool,
    pub hosted_domains: Vec<String>,
    /// `person=address` pairs (`ERI_PIM_SCHED_ADDRESSES`): the addresses a person's calendar answers for
    pub addresses: Vec<(String, String)>,
    pub daily_limit: usize,
    pub burst_limit: usize,
    pub outbound: Arc<dyn Outbound>,
    pub now: Now,
}

pub fn system_now() -> Now {
    Arc::new(Utc::now)
}

impl Sched {
    /// Scheduling off: nothing is sent, nothing is recorded.
    pub fn off(store: Store) -> Sched {
        Sched {
            store,
            mode: Mode::Off,
            kill: AtomicBool::new(false),
            hosted_domains: vec![],
            addresses: vec![],
            daily_limit: 50,
            burst_limit: 30,
            outbound: Arc::new(NoSender),
            now: system_now(),
        }
    }

    /// Scheduling is configured off: the data path of a write need not even look.
    pub fn is_off(&self) -> bool {
        self.mode == Mode::Off
    }

    /// From the environment: off unless `ERI_PIM_SCHED_MODE` says `dry_run` or `live`, with no mail sender: `live` does not start,
    /// nothing is ever sent by accident. The process that hosts the mail layer calls [`Sched::from_env_with`] with its sender.
    pub fn from_env(store: Store) -> Result<Sched, String> {
        Sched::from_env_with(store, None)
    }

    /// As [`Sched::from_env`], with the sender the host process wired in. `live` starts only when there is one.
    pub fn from_env_with(
        store: Store,
        outbound: Option<Arc<dyn Outbound>>,
    ) -> Result<Sched, String> {
        use eri_config::Env;
        let mode = Mode::parse(&eri_config::get_or(&Env, "ERI_PIM_SCHED_MODE", "off"));
        if mode == Mode::Live && outbound.is_none() {
            return Err(
                "ERI_PIM_SCHED_MODE=live needs a mail sender, and none is wired in: use dry_run"
                    .into(),
            );
        }
        let mut s = Sched::off(store);
        if let Some(o) = outbound {
            s.outbound = o;
        }
        s.mode = mode;
        s.kill = eri_config::flag(&Env, "ERI_PIM_SCHED_KILL").into();
        s.hosted_domains = eri_config::list(&Env, "ERI_PIM_SCHED_DOMAINS");
        s.addresses = eri_config::list(&Env, "ERI_PIM_SCHED_ADDRESSES")
            .iter()
            .filter_map(|p| p.split_once('='))
            .map(|(a, b)| (a.trim().to_lowercase(), b.trim().to_lowercase()))
            .filter(|(a, b)| !a.is_empty() && b.contains('@'))
            .collect();
        s.daily_limit = eri_config::parse_or(&Env, "ERI_PIM_SCHED_DAILY_LIMIT", 50usize)
            .map_err(|e| e.to_string())?;
        s.burst_limit = eri_config::parse_or(&Env, "ERI_PIM_SCHED_BURST_LIMIT", 30usize)
            .map_err(|e| e.to_string())?;
        Ok(s)
    }

    /// The addresses a person's calendar answers for (configured; none by default).
    pub fn addresses_of(&self, person: &str) -> Vec<String> {
        self.addresses
            .iter()
            .filter(|(p, _)| p == person)
            .map(|(_, a)| a.clone())
            .collect()
    }

    /// Who owns this address, if it is one of the configured ones.
    pub fn person_of(&self, addr: &str) -> Option<String> {
        self.addresses
            .iter()
            .find(|(_, a)| a == addr)
            .map(|(p, _)| p.clone())
    }

    async fn policy(&self) -> (Policy, Option<DateTime<Utc>>) {
        let st = self.store.sched_settings().await.unwrap_or_default();
        let live = st
            .live_since
            .as_deref()
            .and_then(|s| DateTime::parse_from_rfc3339(s).ok())
            .map(|d| d.with_timezone(&Utc));
        (
            Policy {
                mode: self.mode,
                setting_on: st.enabled,
                kill: self.kill.load(Ordering::SeqCst),
                hosted_domains: self.hosted_domains.clone(),
                daily_limit: self.daily_limit,
                burst_limit: self.burst_limit,
            },
            live,
        )
    }

    pub async fn policy_for_routes(&self) -> (Policy, Option<DateTime<Utc>>) {
        self.policy().await
    }

    /// Whether the event that is about to change carries the mark. One query, only when scheduling is on.
    pub async fn pre(&self, cal: i64, href: &str) -> Pre {
        if self.mode == Mode::Off {
            return Pre::default();
        }
        Pre {
            marked: self
                .store
                .sched_mode_of(cal, href)
                .await
                .ok()
                .flatten()
                .as_deref()
                == Some("person"),
        }
    }

    /// The write succeeded: decide what it implies. Never fails the write; an error is logged and nothing is sent.
    pub async fn after_write(
        &self,
        w: &Writer,
        cal_id: i64,
        href: &str,
        old: Option<&Calendar>,
        new: Option<&Calendar>,
        pre: Pre,
    ) -> Outcome {
        let (policy, live_since) = self.policy().await;
        if policy.effective() == Mode::Off {
            return Outcome::default();
        }
        match self
            .run(w, cal_id, href, old, new, pre, &policy, live_since)
            .await
        {
            Ok(o) => o,
            Err(e) => {
                // the error text may carry what a database says about a row: only the fact is logged
                let _ = e;
                eri_obs::tracing::warn!("scheduling failed; nothing was sent for this write");
                Outcome::default()
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    async fn run(
        &self,
        w: &Writer,
        cal_id: i64,
        href: &str,
        old: Option<&Calendar>,
        new: Option<&Calendar>,
        pre: Pre,
        policy: &Policy,
        live_since: Option<DateTime<Utc>>,
    ) -> Result<Outcome, String> {
        let db = |e: eri_pim_store::StoreError| e.to_string();
        let who = w.who();
        let now = (self.now)();
        // invitations are for events: a task list's attendees are data
        let is_event = |c: &Calendar| c.items().first().is_some_and(|i| i.name == "VEVENT");
        if !old.is_none_or(is_event) || !new.is_none_or(is_event) {
            return Ok(Outcome::default());
        }
        let mut marked = pre.marked;
        if old.is_none()
            && let Some(n) = new
        {
            // a new event: it may invite only if a person made it, after go-live, and it is new, in the future, and not an upload
            // of something older (a device that re-adds its calendar)
            let idx = n.index().map_err(|e| e.to_string())?;
            let known = self
                .store
                .sched_uid_known(cal_id, &idx.uid)
                .await
                .map_err(db)?;
            let created = created_of(n);
            if who == Who::Person
                && gate::may_invite_when_created(
                    live_since,
                    created,
                    idx.last_occurrence_utc,
                    idx.unbounded || idx.needs_expansion,
                    now,
                    known,
                )
            {
                self.store
                    .set_sched_mode(cal_id, href, "person")
                    .await
                    .map_err(db)?;
                marked = true;
            }
        }
        let intents = intent::plan(old, new);
        if intents.is_empty() {
            return Ok(Outcome::default());
        }
        let basis = new.or(old).ok_or("no object")?;
        self.execute(w, who, cal_id, basis, &intents, marked, policy, now)
            .await
    }

    /// Carry out intents through the gate. Also what approving a proposal does.
    #[allow(clippy::too_many_arguments)]
    pub async fn execute(
        &self,
        w: &Writer,
        who: Who,
        cal_id: i64,
        basis: &Calendar,
        intents: &[Intent],
        marked: bool,
        policy: &Policy,
        now: DateTime<Utc>,
    ) -> Result<Outcome, String> {
        let db = |e: eri_pim_store::StoreError| e.to_string();
        let org = intent::organizer(basis);
        let mut out = Outcome::default();
        let keys: Vec<String> = intents.iter().map(|i| i.key(&w.person, cal_id)).collect();
        let addrs: Vec<String> = intents.iter().map(|i| i.attendee.clone()).collect();
        let (known, planned, confirmed) = self
            .store
            .sched_facts(&w.person, &keys, &addrs)
            .await
            .map_err(db)?;
        let recent = self
            .store
            .recent_writes_by(&w.source, 10)
            .await
            .map_err(db)?;
        let mut facts = Facts {
            known_keys: known,
            planned_today: planned,
            recent_burst: recent,
            confirmed,
            internal: addrs.iter().filter(|a| policy.hosts(a)).cloned().collect(),
        };
        let mut proposals: Vec<&Intent> = Vec::new();
        for (i, key) in intents.iter().zip(&keys) {
            let v = gate::decide(&Ask {
                policy,
                who,
                event_marked: marked,
                organizer: org.as_deref(),
                intent: i,
                key,
                facts: &facts,
            });
            match v {
                Verdict::Propose => proposals.push(i),
                Verdict::Duplicate => out.duplicate += 1,
                Verdict::Suppress(r) => {
                    out.suppressed += 1;
                    // only a limit is worth a row: an unmarked event or a foreign organizer is the ordinary case of most writes
                    if !matches!(r, gate::Reason::DailyLimit) {
                        continue;
                    }
                    // recorded under a key of its own: a refused message must not stop the same state from being sent tomorrow
                    let k = format!("{key}:suppressed:{}", now.format("%Y%m%d"));
                    self.ledger(&k, w, cal_id, i, "suppressed", r.as_str(), "")
                        .await?;
                }
                Verdict::PendingConfirmation => {
                    let k = format!("{key}:pending:{}", now.format("%Y%m%d"));
                    if self.ledger(&k, w, cal_id, i, "pending_confirmation", "waits for the person to confirm this address; save the event again after confirming", "").await? {
                        out.pending += 1;
                        facts.planned_today += 1;
                    }
                }
                Verdict::DryRun | Verdict::Send => {
                    let live = v == Verdict::Send;
                    let (mail, mime) =
                        self.render(basis, i, org.as_deref().unwrap_or_default(), now);
                    let hash = hex(&Sha256::digest(&mime));
                    let status = if live { "planned" } else { "dry_run" };
                    if !self.ledger(key, w, cal_id, i, status, "", &hash).await? {
                        out.duplicate += 1;
                        continue;
                    }
                    facts.planned_today += 1;
                    if !live {
                        out.dry_run += 1;
                        continue;
                    }
                    // every switch again, now: it may have been turned off while this was being prepared
                    let (p2, _) = self.policy().await;
                    if p2.effective() != Mode::Live {
                        self.store
                            .ledger_set(key, "suppressed", "switched off before sending")
                            .await
                            .map_err(db)?;
                        out.suppressed += 1;
                        continue;
                    }
                    let msg = OutMessage {
                        person: w.person.clone(),
                        mailbox: mail.clone(),
                        idempotency_key: key.clone(),
                        envelope_from: mail,
                        envelope_to: vec![i.attendee.clone()],
                        mime,
                    };
                    match self.outbound.send(&msg).await {
                        Ok(()) => {
                            self.store.ledger_set(key, "sent", "").await.map_err(db)?;
                            out.sent += 1;
                        }
                        Err(SendError::Held(why)) => {
                            self.store
                                .ledger_set(key, "suppressed", &why)
                                .await
                                .map_err(db)?;
                            out.suppressed += 1;
                        }
                        Err(SendError::Unknown(why)) => {
                            // it may have left: shown as failed with the reason, never resent by anything
                            self.store
                                .ledger_set(
                                    key,
                                    "failed",
                                    &format!("outcome unknown, do not resend: {why}"),
                                )
                                .await
                                .map_err(db)?;
                        }
                        Err(e) => {
                            let why = match e {
                                SendError::Refused(c) => format!("refused: {c}"),
                                SendError::Transient(c) => format!("transient: {c}"),
                                _ => String::new(),
                            };
                            self.store
                                .ledger_set(key, "failed", &why)
                                .await
                                .map_err(db)?;
                        }
                    }
                }
            }
        }
        if !proposals.is_empty() {
            let uid = proposals[0].uid.clone();
            let body = serde_json::Value::Array(
                proposals
                    .iter()
                    .map(|i| {
                        serde_json::json!({"method": i.method.as_str(), "attendee": i.attendee, "sequence": i.sequence, "state_hash": i.state_hash})
                    })
                    .collect(),
            );
            self.store
                .proposal_insert(&w.person, cal_id, &uid, &w.source, &body)
                .await
                .map_err(db)?;
            out.proposed = proposals.len();
        }
        Ok(out)
    }

    #[allow(clippy::too_many_arguments)]
    async fn ledger(
        &self,
        key: &str,
        w: &Writer,
        cal_id: i64,
        i: &Intent,
        status: &str,
        reason: &str,
        hash: &str,
    ) -> Result<bool, String> {
        self.store
            .ledger_insert(&NewLedger {
                idem_key: key,
                person: &w.person,
                calendar_id: cal_id,
                uid: &i.uid,
                attendee: &i.attendee,
                method: i.method.as_str(),
                sequence: i.sequence as i32,
                status,
                reason,
                message_hash: hash,
            })
            .await
            .map_err(|e| e.to_string())
    }

    fn render(
        &self,
        basis: &Calendar,
        i: &Intent,
        organizer: &str,
        now: DateTime<Utc>,
    ) -> (String, Vec<u8>) {
        let stamp = now.format("%Y%m%dT%H%M%SZ").to_string();
        let msg = itip::build(basis, i, &stamp);
        let title = basis
            .items()
            .first()
            .and_then(|c| c.prop("SUMMARY"))
            .map(|l| eri_pim_core::content::unescape_text(&l.value))
            .unwrap_or_default();
        let (verb, text) = match i.method {
            intent::Method::Cancel => {
                ("Cancelled", format!("The event \"{title}\" was cancelled."))
            }
            _ => (
                "Invitation",
                format!("You are invited to \"{title}\". The calendar attachment has the details."),
            ),
        };
        let date = now.to_rfc2822();
        let id = format!(
            "{}@eri-pim",
            &hex(&Sha256::digest(format!(
                "{}{}{}{}",
                i.uid, i.attendee, i.sequence, i.state_hash
            )))[..24]
        );
        let mime = imip::render(
            &imip::Mail {
                from: organizer,
                to: &i.attendee,
                subject: &format!("{verb}: {title}"),
                text: &text,
                method: i.method.as_str(),
                message_id: &id,
                date: &date,
            },
            &msg,
        );
        (organizer.to_string(), mime)
    }
}

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

/// `CREATED`, or the `DTSTAMP` when there is none.
fn created_of(c: &Calendar) -> Option<DateTime<Utc>> {
    let items = c.items();
    let m = items.first()?;
    let l = m.prop("CREATED").or_else(|| m.prop("DTSTAMP"))?;
    ical_time(&l.value)
}

fn ical_time(v: &str) -> Option<DateTime<Utc>> {
    let n = chrono::NaiveDateTime::parse_from_str(v.trim().trim_end_matches('Z'), "%Y%m%dT%H%M%S")
        .ok()?;
    Some(DateTime::from_naive_utc_and_offset(n, Utc))
}

pub fn parse_stored(raw: &[u8]) -> Option<Calendar> {
    ical::parse(raw).ok()
}
