// SPDX-License-Identifier: MPL-2.0
//! The outbox engine: cards, the undo window, send later, retry, `unknown` resolution, limits, kill switch, dry run.
//!
//! State machine (docs/dev/eri-mail-send-contract.md section 3):
//! `draft|undone|failed -> sending -> dispatching -> sent|failed|unknown`, `draft|undone|failed -> scheduled -> sending`,
//! `sending -> undone` (only inside the window), `scheduled -> draft` (cancel).
//! Every move out of `sending` and `scheduled` is ONE conditional UPDATE: undo, cancel, the scheduler and two workers cannot both win.
use crate::clock::Clock;
use crate::error::{ApiError, Outcome, SendError};
use crate::message::{self, Draft};
use crate::outbox::{Card, Outbox, Take, take_all_in};
use crate::schedule;
use crate::sender::{Authority, Prepared, SendResult, Sender};
use eri_mail_core::crypto::random_bytes;
use rusqlite::params;
use serde_json::{Value, json};
use std::collections::HashSet;
use std::sync::Arc;
use std::sync::atomic::{AtomicU8, Ordering};

#[derive(Clone)]
pub struct MailboxInfo {
    pub address: String,
    /// The person's own send-as addresses for this mailbox.
    pub aliases: Vec<String>,
    /// The person's own SEND switch for this mailbox (never the «organise» one).
    pub send_enabled: bool,
    pub undo_s: i64,
    /// Provider kind, for the per-provider quota (`gmail_api`, `smtp`).
    pub provider: String,
    pub sender: Arc<dyn Sender>,
}

pub trait Directory: Send + Sync {
    fn mailbox(&self, person: &str, mailbox: &str) -> Option<MailboxInfo>;
    /// Is this address already known to the person (contacts, previous correspondents)? Drives the «new recipient» hint.
    fn knows(&self, _person: &str, _addr: &str) -> bool {
        true
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Mode {
    /// Kill switch: nothing is sent, no new send is accepted; stored cards wait.
    Off,
    /// Everything runs except the provider call; the card ends `sent` with result `dry_run`.
    DryRun,
    Live,
}

#[derive(Clone)]
pub struct Config {
    pub per_min: u32,
    pub per_day: u32,
    pub per_recipient_day: u32,
    /// Per provider kind and day, all persons together (0 = off).
    pub provider_day: u32,
    pub max_scheduled: i64,
    pub max_tries: i64,
    pub backoff_s: [i64; 5],
    pub lease_s: i64,
    /// How long an `unknown` card waits before `find_sent == false` allows one automatic retry (the provider's index lags).
    pub settle_s: i64,
    pub msgid_key: Vec<u8>,
}

impl Config {
    /// `master` is the same secret the outbox is opened with; the Message-ID key is derived from it.
    pub fn new(master: &[u8]) -> Self {
        let msgid_key = &crate::outbox::subkey(master, "msgid");
        Config {
            per_min: 5,
            per_day: 100,
            per_recipient_day: 10,
            provider_day: 0,
            max_scheduled: 50,
            max_tries: 5,
            backoff_s: [60, 300, 900, 3600, 3600],
            lease_s: 600,
            settle_s: 60,
            msgid_key: msgid_key.to_vec(),
        }
    }
}

pub struct Engine {
    pub out: Outbox,
    dir: Arc<dyn Directory>,
    clock: Arc<dyn Clock>,
    pub cfg: Config,
    mode: AtomicU8,
}

#[derive(Default, Clone)]
pub struct SendReq {
    pub draft: Option<Draft>,
    pub later: Option<Later>,
}

#[derive(Clone, Default)]
pub struct Later {
    pub due_utc: Option<i64>,
    pub preset: Option<String>,
    pub tz: String,
}

/// The recipients a caller says a message may go to. Built by the caller from ITS data (an invitation's attendees), never from the
/// message being sent.
#[derive(Clone, Default)]
pub struct AllowList(HashSet<String>);

impl AllowList {
    pub fn new<I: IntoIterator<Item = S>, S: AsRef<str>>(it: I) -> Self {
        AllowList(
            it.into_iter()
                .map(|s| s.as_ref().trim().to_ascii_lowercase())
                .collect(),
        )
    }
    fn covers(&self, a: &str) -> bool {
        self.0.contains(&a.trim().to_ascii_lowercase())
    }
}

fn mode_u8(m: Mode) -> u8 {
    match m {
        Mode::Off => 0,
        Mode::DryRun => 1,
        Mode::Live => 2,
    }
}

fn api(e: &'static str) -> ApiError {
    let _ = e;
    ApiError::new(503, "mail.outbox_unavailable")
}

impl Engine {
    pub fn new(
        out: Outbox,
        dir: Arc<dyn Directory>,
        clock: Arc<dyn Clock>,
        cfg: Config,
        mode: Mode,
    ) -> Self {
        Engine {
            out,
            dir,
            clock,
            cfg,
            mode: AtomicU8::new(mode_u8(mode)),
        }
    }

    pub fn cfg_now(&self) -> i64 {
        self.clock.now()
    }

    pub fn mode(&self) -> Mode {
        match self.mode.load(Ordering::SeqCst) {
            0 => Mode::Off,
            1 => Mode::DryRun,
            _ => Mode::Live,
        }
    }

    pub fn set_mode(&self, m: Mode) {
        self.mode.store(mode_u8(m), Ordering::SeqCst);
    }

    fn now(&self) -> i64 {
        self.clock.now()
    }

    fn new_id() -> String {
        let b = random_bytes(16).unwrap_or_else(|_| vec![0; 16]);
        format!(
            "mc_{}",
            b.iter().map(|x| format!("{x:02x}")).collect::<String>()
        )
    }

    fn info(&self, person: &str, mailbox: &str) -> Result<MailboxInfo, ApiError> {
        self.dir
            .mailbox(person, mailbox)
            .ok_or(ApiError::new(404, "mail.mailbox"))
    }

    fn gate(&self, info: &MailboxInfo) -> Result<(), ApiError> {
        if self.mode() == Mode::Off {
            return Err(ApiError::new(403, "mail.write_disabled"));
        }
        if !info.send_enabled {
            return Err(ApiError::new(403, "mail.write_off"));
        }
        Ok(())
    }

    fn check_draft(info: &MailboxInfo, d: &mut Draft) -> Result<(), ApiError> {
        if d.from.trim().is_empty() {
            d.from = info.address.clone();
        }
        let f = d.from.trim().to_ascii_lowercase();
        if f != info.address.to_ascii_lowercase()
            && !info.aliases.iter().any(|a| a.eq_ignore_ascii_case(&f))
        {
            return Err(ApiError::new(422, "mail.from_alias"));
        }
        message::build(d, "<check@example.invalid>", 0)
            .map(|_| ())
            .map_err(|c| ApiError::new(422, c))
    }

    pub fn view(&self, c: &Card) -> Value {
        let now = self.now();
        let mut v = json!({"id": c.id, "state": c.state, "mailbox": c.mailbox, "attempt": c.attempt, "tries": c.tries, "result": c.result});
        if c.state == "sending"
            && let Some(t) = c.send_at
        {
            if c.tries == 0 {
                v["undo_left_s"] = json!((t - now).max(0));
            } else {
                v["retry_at"] = json!(t);
            }
        }
        if c.state == "scheduled" {
            v["due_utc"] = json!(c.due_utc);
            v["tz"] = json!(c.tz);
        }
        v
    }

    fn own(&self, person: &str, id: &str) -> Result<Card, ApiError> {
        match self.out.card(id).map_err(api)? {
            Some(c) if c.person == person => Ok(c),
            _ => Err(ApiError::new(404, "mail.card_missing")),
        }
    }

    /// The card's nonce, constant-time: holding the card id alone never lets anything send, undo or cancel.
    pub fn verify_nonce(&self, person: &str, id: &str, nonce: &str) -> Result<(), ApiError> {
        use subtle::ConstantTimeEq;
        let c = self.own(person, id)?;
        if c.nonce.is_empty() || !bool::from(c.nonce.as_bytes().ct_eq(nonce.as_bytes())) {
            return Err(ApiError::new(403, "mail.nonce"));
        }
        Ok(())
    }

    pub fn get(&self, person: &str, id: &str) -> Result<Value, ApiError> {
        let c = self.own(person, id)?;
        let mut v = self.view(&c);
        if let (Some(d), Ok(info)) = (self.out.open_draft(&c), self.info(person, &c.mailbox)) {
            let all: Vec<String> = d.to.iter().chain(&d.cc).cloned().collect();
            v["warnings"] =
                json!(
                    all.iter()
                        .filter(|a| !self.dir.knows(person, a)
                            || !a.rsplit('@').next().unwrap_or("").eq_ignore_ascii_case(
                                info.address.rsplit('@').next().unwrap_or("")
                            ))
                        .map(|a| json!({"address": a, "new": !self.dir.knows(person, a)}))
                        .collect::<Vec<_>>()
                );
            v["from"] = json!(d.from);
        }
        Ok(v)
    }

    pub fn create_card(
        &self,
        person: &str,
        mailbox: &str,
        mut draft: Draft,
        thread_id: &str,
    ) -> Result<Value, ApiError> {
        let info = self.info(person, mailbox)?;
        Self::check_draft(&info, &mut draft)?;
        let id = Self::new_id();
        let payload = self.out.seal_draft(mailbox, &id, &draft).map_err(api)?;
        let now = self.now();
        let thread = if thread_id.len() <= 64 { thread_id } else { "" };
        let nonce = random_bytes(16)
            .map_err(|_| ApiError::new(500, "mail.internal"))?
            .iter()
            .map(|x| format!("{x:02x}"))
            .collect::<String>();
        self.out.with(|c| c.execute(
            "INSERT INTO cards(id, person, mailbox, state, payload, nonce, thread_id, created, updated) VALUES (?1,?2,?3,'draft',?4,?5,?6,?7,?7)",
            params![id, person, mailbox, payload, nonce, thread, now])).map_err(api)?;
        let mut v = self.get(person, &id)?;
        v["nonce"] = json!(nonce); // the only place the nonce is ever shown
        Ok(v)
    }

    /// The buckets one send consumes, in the order the oracle checks them. They are recorded together with the state change
    /// (`send`), so a refused or lost race leaves no token behind.
    fn limits<'a>(&self, person: &'a str, info: &MailboxInfo, d: &Draft) -> Vec<Take<'a>> {
        let mut v = vec![Take::new(
            person,
            "send",
            "",
            self.cfg.per_min,
            self.cfg.per_day,
            "mail.rate",
        )];
        if self.cfg.provider_day > 0 {
            v.push(Take::new(
                "*",
                &format!("prov:{}", info.provider),
                "",
                0,
                self.cfg.provider_day,
                "mail.rate",
            ));
        }
        let mut seen = HashSet::new();
        for a in d.to.iter().chain(&d.cc) {
            let r = self.out.opaque(a);
            if seen.insert(r.clone()) && self.cfg.per_recipient_day > 0 {
                v.push(Take::new(
                    person,
                    &format!("rcpt:{r}"),
                    &r,
                    0,
                    self.cfg.per_recipient_day,
                    "mail.rate_recipient",
                ));
            }
        }
        v
    }

    pub fn send(&self, person: &str, id: &str, req: SendReq) -> Result<Value, ApiError> {
        let c = self.own(person, id)?;
        let info = self.info(person, &c.mailbox)?;
        self.gate(&info)?;
        if req.later.is_none()
            && matches!(
                c.state.as_str(),
                "sending" | "dispatching" | "sent" | "unknown"
            )
        {
            return Ok(self.view(&c)); // a double click: the same attempt, once
        }
        if !matches!(c.state.as_str(), "draft" | "undone" | "failed") {
            return Err(ApiError::new(409, "mail.state"));
        }
        let mut draft = match req.draft {
            Some(d) => d,
            None => self
                .out
                .open_draft(&c)
                .ok_or(ApiError::new(500, "mail.card_unreadable"))?,
        };
        Self::check_draft(&info, &mut draft)?;
        let now = self.now();
        let due = match &req.later {
            None => None,
            Some(l) => {
                let tz = schedule::parse_tz(&l.tz).ok_or(ApiError::new(422, "mail.bad_tz"))?;
                let t = match (&l.preset, l.due_utc) {
                    (Some(p), _) => {
                        schedule::preset(p, tz, now).ok_or(ApiError::new(422, "mail.bad_preset"))?
                    }
                    (None, Some(t)) => t,
                    _ => return Err(ApiError::new(422, "mail.bad_time")),
                };
                if t <= now || t > now + schedule::MAX_HORIZON_S {
                    return Err(ApiError::new(422, "mail.bad_time"));
                }
                let n: i64 = self
                    .out
                    .with(|db| {
                        db.query_row(
                            "SELECT COUNT(*) FROM cards WHERE person=?1 AND state='scheduled'",
                            params![person],
                            |r| r.get(0),
                        )
                    })
                    .map_err(api)?;
                if n >= self.cfg.max_scheduled {
                    return Err(ApiError::new(429, "mail.too_many_scheduled"));
                }
                Some((t, l.tz.clone()))
            }
        };
        let takes = self.limits(person, &info, &draft);
        let payload = self
            .out
            .seal_draft(&c.mailbox, &c.id, &draft)
            .map_err(api)?;
        // ONE transaction: the conditional state change first (a lost race is a 409 and consumes nothing), then every
        // bucket together (a refusal rolls the state change back).
        let res = self
            .out
            .with_tx(|db| {
                let n = match &due {
                    None => {
                        let window = info.undo_s.clamp(5, 30);
                        db.execute(
                            "UPDATE cards SET state='sending', attempt=attempt+1, tries=0, send_at=?1, due_utc=NULL, tz='', result='', payload=?2, \
                             lease_until=NULL, resolved=0, updated=?3 WHERE id=?4 AND person=?5 AND state IN ('draft','undone','failed')",
                            params![now + window, payload, now, id, person])?
                    }
                    Some((t, tz)) => db.execute(
                        "UPDATE cards SET state='scheduled', due_utc=?1, tz=?2, result='', payload=?3, updated=?4 \
                         WHERE id=?5 AND person=?6 AND state IN ('draft','undone','failed')",
                        params![t, tz, payload, now, id, person])?,
                };
                if n == 0 {
                    return Ok((Err(("mail.state", 409)), false));
                }
                match take_all_in(db, now, &takes)? {
                    Some(i) => Ok((Err((takes[i].code, 429)), false)),
                    None => Ok((Ok(()), true)),
                }
            })
            .map_err(api)?;
        if let Err((code, status)) = res {
            return Err(ApiError::new(status, code));
        }
        self.get(person, id)
    }

    pub fn undo(&self, person: &str, id: &str) -> Result<Value, ApiError> {
        self.own(person, id)?;
        let now = self.now();
        let n = self.out.with(|db| db.execute(
            "UPDATE cards SET state='undone', send_at=NULL, updated=?1 WHERE id=?2 AND person=?3 AND state='sending' AND tries=0 AND send_at>?1",
            params![now, id, person])).map_err(api)?;
        let c = self.own(person, id)?;
        let mut v = self.view(&c);
        if n == 0 {
            v["undo_refused"] = json!(if matches!(
                c.state.as_str(),
                "dispatching" | "sent" | "unknown" | "failed"
            ) {
                "mail.too_late"
            } else {
                "mail.nothing_to_undo"
            });
        }
        Ok(v)
    }

    pub fn cancel(&self, person: &str, id: &str) -> Result<Value, ApiError> {
        self.own(person, id)?;
        let now = self.now();
        let n = self.out.with(|db| db.execute(
            "UPDATE cards SET state='draft', due_utc=NULL, tz='', updated=?1 WHERE id=?2 AND person=?3 AND state='scheduled'",
            params![now, id, person])).map_err(api)?;
        if n == 0 {
            return Err(ApiError::new(409, "mail.state"));
        }
        self.get(person, id)
    }

    /// At startup. A message inside its undo window fails CLOSED (back to `draft`, or back to `scheduled` when it came from there),
    /// a dispatch that was running may have happened (`unknown`, resolved by the next tick).
    pub fn recover(&self) -> Result<usize, ApiError> {
        let now = self.now();
        self.out.with(|db| {
            let mut n = db.execute("UPDATE cards SET state='unknown', send_at=?1+?2, result='restart', updated=?1 WHERE state='dispatching'", params![now, self.cfg.settle_s])?;
            n += db.execute("UPDATE cards SET state='scheduled', send_at=NULL, updated=?1 WHERE state='sending' AND tries=0 AND due_utc IS NOT NULL", params![now])?;
            n += db.execute("UPDATE cards SET state='draft', send_at=NULL, result='mail.interrupted', updated=?1 WHERE state='sending' AND tries=0", params![now])?;
            Ok(n)
        }).map_err(api)
    }

    /// One scheduler pass. Returns how many cards it moved to a final state or to a retry.
    pub async fn tick(&self) -> Result<usize, ApiError> {
        if self.mode() == Mode::Off {
            return Ok(0);
        }
        let now = self.now();
        let mut done = 0;
        let due = self
            .out
            .cards_where("state='scheduled' AND due_utc<=?1", &[&now])
            .map_err(api)?;
        for c in due {
            // the atomic claim: only one worker gets rowcount 1
            self.out.with(|db| db.execute(
                "UPDATE cards SET state='sending', attempt=attempt+1, tries=0, send_at=?1, result='', resolved=0, updated=?1 \
                 WHERE id=?2 AND state='scheduled' AND due_utc<=?1", params![now, c.id])).map_err(api)?;
        }
        self.out.with(|db| db.execute(
            "UPDATE cards SET state='unknown', send_at=?1+?2, result='lease_expired', updated=?1 WHERE state='dispatching' AND lease_until<?1", params![now, self.cfg.settle_s])).map_err(api)?;
        let unknown = self
            .out
            .cards_where("state='unknown' AND send_at<=?1", &[&now])
            .map_err(api)?;
        for c in unknown {
            self.resolve(&c).await;
            done += 1;
        }
        let ready = self
            .out
            .cards_where("state='sending' AND send_at<=?1", &[&now])
            .map_err(api)?;
        for c in ready {
            self.dispatch(&c.id).await;
            done += 1;
        }
        Ok(done)
    }

    fn finish(&self, c: &Card, state: &str, code: &str) {
        let now = self.now();
        let _ = self.out.with(|db| db.execute(
            "UPDATE cards SET state=?1, result=?2, updated=?3, send_at=NULL WHERE id=?4 AND attempt=?5 AND state IN ('dispatching','unknown')",
            params![state, code, now, c.id, c.attempt]));
        self.out.audit(
            now,
            &c.id,
            &c.mailbox,
            c.attempt,
            state,
            code,
            c.payload.len(),
        );
    }

    fn prepare(&self, c: &Card, info: &MailboxInfo) -> Result<Prepared, SendError> {
        let draft = self
            .out
            .open_draft(c)
            .ok_or(SendError::not_sent("mail.card_unreadable"))?;
        let domain = info.address.rsplit('@').next().unwrap_or("localhost");
        let mid = message::message_id_for(&self.cfg.msgid_key, domain, &c.id, c.attempt);
        let rfc822 = message::build(&draft, &mid, self.now()).map_err(SendError::not_sent)?;
        let mut rcpt: Vec<String> = Vec::new();
        for a in draft.to.iter().chain(&draft.cc) {
            let a = a.trim().to_string();
            if !rcpt.iter().any(|x| x.eq_ignore_ascii_case(&a)) {
                rcpt.push(a);
            }
        }
        Ok(Prepared {
            mailbox: c.mailbox.clone(),
            mail_from: draft.from.clone(),
            rcpt,
            message_id: mid,
            thread_id: c.thread_id.clone(),
            rfc822,
        })
    }

    /// The undo window ended (or a retry is due): leave the mailbox, once.
    pub async fn dispatch(&self, id: &str) -> String {
        let now = self.now();
        let claimed = self.out.with(|db| db.execute(
            "UPDATE cards SET state='dispatching', lease_until=?1, updated=?2 WHERE id=?3 AND state='sending' AND send_at<=?2",
            params![now + self.cfg.lease_s, now, id])).unwrap_or(0);
        let Ok(Some(c)) = self.out.card(id) else {
            return "gone".into();
        };
        if claimed == 0 {
            return c.state;
        }
        let key = format!("card:{}:{}", c.id, c.attempt);
        match self.out.idem_claim(&key, now) {
            Ok(None) => {}
            Ok(Some(s)) if s == "done" => {
                self.finish(&c, "sent", "replay");
                return "sent".into();
            }
            Ok(Some(s)) if s == "failed" => {
                let _ = self.out.idem_set(&key, "running", now);
            }
            _ => {
                // `running` or `unknown` from an earlier life: never sent twice, resolved through the provider
                return self.fail(&c, &key, SendError::unknown("mail.unknown"));
            }
        }
        let info = match self.info(&c.person, &c.mailbox) {
            Ok(i) if i.send_enabled => i,
            Ok(_) => return self.fail(&c, &key, SendError::not_sent("mail.write_off")),
            Err(_) => return self.fail(&c, &key, SendError::not_sent("mail.mailbox_gone")),
        };
        let prep = match self.prepare(&c, &info) {
            Ok(p) => p,
            Err(e) => return self.fail(&c, &key, e),
        };
        if self.mode() == Mode::DryRun {
            let _ = self.out.idem_set(&key, "done", self.now());
            self.finish(&c, "sent", "dry_run");
            return "sent".into();
        }
        let auth = Authority::person_click(&c.person, &c.mailbox);
        match info.sender.send(&prep, &auth).await {
            Ok(r) => self.sent(&c, &key, &r),
            Err(e) => self.fail(&c, &key, e),
        }
    }

    fn sent(&self, c: &Card, key: &str, r: &SendResult) -> String {
        let _ = self.out.idem_set(key, "done", self.now());
        self.finish(c, "sent", if r.note.is_empty() { "sent" } else { r.note });
        "sent".into()
    }

    fn fail(&self, c: &Card, key: &str, e: SendError) -> String {
        let now = self.now();
        match e.outcome {
            Outcome::Unknown => {
                let _ = self.out.idem_set(key, "unknown", now);
                // resolution waits `settle_s`: the provider's sent index lags the send
                let _ = self.out.with(|db| db.execute(
                    "UPDATE cards SET state='unknown', result=?1, send_at=?2, updated=?3 WHERE id=?4 AND attempt=?5 AND state='dispatching'",
                    params![e.code, now + self.cfg.settle_s, now, c.id, c.attempt]));
                self.out.audit(
                    now,
                    &c.id,
                    &c.mailbox,
                    c.attempt,
                    "unknown",
                    e.code,
                    c.payload.len(),
                );
                "unknown".into()
            }
            Outcome::NotSent => {
                let _ = self.out.idem_set(key, "failed", now);
                let tries = c.tries + 1;
                if e.retryable && tries < self.cfg.max_tries {
                    let wait =
                        self.cfg.backoff_s[(tries as usize - 1).min(4)].max(e.retry_after_s as i64);
                    let _ = self.out.with(|db| db.execute(
                        "UPDATE cards SET state='sending', tries=?1, send_at=?2, result=?3, lease_until=NULL, updated=?4 \
                         WHERE id=?5 AND attempt=?6 AND state='dispatching'", params![tries, now + wait, e.code, now, c.id, c.attempt]));
                    self.out.audit(
                        now,
                        &c.id,
                        &c.mailbox,
                        c.attempt,
                        "retry",
                        e.code,
                        c.payload.len(),
                    );
                    "sending".into()
                } else {
                    self.finish(c, "failed", e.code);
                    "failed".into()
                }
            }
        }
    }

    /// An `unknown` card: ask the provider whether the message is in the sent mail.
    async fn resolve(&self, c: &Card) {
        let now = self.now();
        let key = format!("card:{}:{}", c.id, c.attempt);
        let Ok(info) = self.info(&c.person, &c.mailbox) else {
            return;
        };
        let Some(draft) = self.out.open_draft(c) else {
            return;
        };
        let domain = info.address.rsplit('@').next().unwrap_or("localhost");
        let mid = message::message_id_for(&self.cfg.msgid_key, domain, &c.id, c.attempt);
        let _ = draft;
        match info.sender.find_sent(&c.mailbox, &mid).await {
            Some(true) => {
                let _ = self.out.idem_set(&key, "done", now);
                self.finish(c, "sent", "confirmed");
            }
            Some(false) if !c.resolved && self.mode() != Mode::Off => {
                // not there after the settle time: ONE automatic retry of the same attempt (same Message-ID)
                let _ = self.out.idem_set(&key, "failed", now);
                let _ = self.out.with(|db| db.execute(
                    "UPDATE cards SET state='sending', resolved=1, send_at=?1, tries=1, result='mail.retry_after_unknown', updated=?1 \
                     WHERE id=?2 AND attempt=?3 AND state='unknown'", params![now, c.id, c.attempt]));
            }
            _ => {
                // cannot tell (or already retried once): stays `unknown` for the person; look again later
                let _ = self.out.with(|db| {
                    db.execute(
                        "UPDATE cards SET send_at=?1 WHERE id=?2 AND state='unknown'",
                        params![now + 600, c.id],
                    )
                });
            }
        }
    }

    /// The small internal interface other services call (calendar invitations): send this PREPARED message once, under this
    /// idempotency key. Recipients are never taken from the message: the caller's allow-list must cover the envelope AND every
    /// recipient header, or nothing is sent.
    pub async fn send_prepared(
        &self,
        person: &str,
        msg: &Prepared,
        idem_key: &str,
        allow: &AllowList,
    ) -> Result<SendResult, SendError> {
        if self.mode() == Mode::Off {
            return Err(SendError::not_sent("mail.write_disabled"));
        }
        let hdr = message::header_recipients(&msg.rfc822);
        let ok = !msg.rcpt.is_empty()
            && msg.rcpt.len() <= message::MAX_RECIPIENTS
            && msg.rcpt.iter().chain(&hdr).all(|a| allow.covers(a))
            && msg.rcpt.iter().all(|a| message::valid_address(a));
        if !ok || idem_key.is_empty() || idem_key.len() > 120 {
            return Err(SendError::not_sent("mail.recipient_not_allowed"));
        }
        let info = self
            .dir
            .mailbox(person, &msg.mailbox)
            .ok_or(SendError::not_sent("mail.mailbox"))?;
        if !info.send_enabled {
            return Err(SendError::not_sent("mail.write_off"));
        }
        let key = format!("ext:{person}:{}:{idem_key}", msg.mailbox);
        let now = self.now();
        match self
            .out
            .idem_claim(&key, now)
            .map_err(|_| SendError::retry("mail.outbox_unavailable", 30))?
        {
            None => {}
            Some(s) if s == "done" => {
                return Ok(SendResult {
                    note: "replay",
                    ..Default::default()
                });
            }
            Some(s) if s == "failed" => {
                let _ = self.out.idem_set(&key, "running", now);
            }
            Some(s) if s == "running" => {
                // a claim a crash left behind (older than any live send) is `unknown`, never retried
                let age = now - self.out.idem_updated(&key).ok().flatten().unwrap_or(now);
                return Err(if age > self.cfg.lease_s {
                    SendError::unknown("mail.unknown")
                } else {
                    SendError::retry("mail.in_progress", 5)
                });
            }
            Some(_) => return Err(SendError::unknown("mail.unknown")),
        }
        if !self
            .out
            .take(
                person,
                "send",
                "",
                now,
                self.cfg.per_min.max(30),
                self.cfg.per_day.max(500),
            )
            .unwrap_or(false)
        {
            let _ = self.out.idem_set(&key, "failed", now);
            return Err(SendError::retry("mail.rate_limited", 60));
        }
        let res = if self.mode() == Mode::DryRun {
            Ok(SendResult {
                note: "dry_run",
                ..Default::default()
            })
        } else {
            info.sender
                .send(msg, &Authority::allow_listed(person, &msg.mailbox))
                .await
        };
        let (status, code) = match &res {
            Ok(_) => ("done", "sent"),
            Err(e) if e.outcome == Outcome::Unknown => ("unknown", e.code),
            Err(e) => ("failed", e.code),
        };
        let _ = self.out.idem_set(&key, status, self.now());
        self.out.audit(
            self.now(),
            &key,
            &msg.mailbox,
            0,
            status,
            code,
            msg.rfc822.len(),
        );
        res
    }
}
