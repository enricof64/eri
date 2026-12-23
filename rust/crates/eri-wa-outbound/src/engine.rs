// SPDX-License-Identifier: MPL-2.0
//! The flow: propose, (release), view, approve, reject, undo. Time and the contact book come in as parameters; the bridge and the
//! audit sink are traits. The store is in memory: a durable ledger arrives with the service wiring (a later, reviewed PR).

use crate::audit::{Audit, Event, Kind};
use crate::bridge::{BridgeError, Outgoing, RevokeError, WaBridge};
use crate::card::{Card, CardView, State, UndoNote};
use crate::policy::{Mode, Policy};
use crate::recipient::{ContactBook, resolve};
use crate::rules::{self, Refusal, Who};
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex, RwLock};

/// Who is calling: the person whose account it is, and whether they are a person or something acting for them.
#[derive(Debug, Clone)]
pub struct Actor {
    pub person: String,
    pub who: Who,
}

#[derive(Clone)]
pub struct ProposeReq {
    /// idempotency key (a plain id): the same key from the same owner is the same card
    pub key: String,
    pub contact_id: i64,
    /// which of the contact's numbers; omitted when the contact has exactly one
    pub phone: Option<String>,
    pub text: String,
}

impl std::fmt::Debug for ProposeReq {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(
            f,
            "ProposeReq(key={}, contact={})",
            self.key, self.contact_id
        )
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Proposed {
    pub card_id: String,
    pub state: &'static str,
    /// the key was already used: this is the existing card, nothing new was made
    pub duplicate: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Outcome {
    Sent {
        message_id: String,
        undo_until: Option<i64>,
    },
    DryRun,
    /// nothing happened: ask the person once more, then approve again with `confirm_first = true`
    NeedsFirstConfirm,
    /// the card was already sent (or dry-run): nothing was sent again
    AlreadyDone,
}

#[derive(Default)]
struct Store {
    cards: HashMap<String, Card>,
    by_key: HashMap<(String, String), String>,
    /// (owner, at) of every real send
    sent_log: Vec<(String, i64)>,
    /// (owner, contact) already written to through here
    known: HashSet<(String, i64)>,
    next: u64,
}

pub struct Engine {
    policy: RwLock<Policy>,
    bridge: Arc<dyn WaBridge>,
    audit: Arc<dyn Audit>,
    store: Mutex<Store>,
}

fn who_code(w: Who) -> &'static str {
    match w {
        Who::Person => "person",
        Who::Other => "other",
    }
}

impl Engine {
    pub fn new(policy: Policy, bridge: Arc<dyn WaBridge>, audit: Arc<dyn Audit>) -> Self {
        Engine {
            policy: RwLock::new(policy),
            bridge,
            audit,
            store: Mutex::new(Store::default()),
        }
    }

    /// The policy in force now (a copy: the service re-reads its settings and calls [`Engine::set_policy`] before each request).
    pub fn policy(&self) -> Policy {
        self.policy.read().map(|g| g.clone()).unwrap_or_default()
    }

    /// Replaces the policy. A failed lock leaves the default, which is off.
    pub fn set_policy(&self, p: Policy) {
        if let Ok(mut g) = self.policy.write() {
            *g = p;
        }
    }

    fn lock(&self) -> Result<std::sync::MutexGuard<'_, Store>, Refusal> {
        self.store.lock().map_err(|_| Refusal::BridgeRefused)
    }

    #[allow(clippy::too_many_arguments)]
    fn log(
        &self,
        kind: Kind,
        card: &str,
        owner: &str,
        contact: i64,
        who: Who,
        code: &'static str,
        at: i64,
    ) {
        self.audit.record(&Event {
            kind,
            card: card.to_string(),
            owner: owner.to_string(),
            contact_id: contact,
            who: who_code(who),
            code,
            at,
        });
    }

    fn refuse<T>(
        &self,
        r: Refusal,
        card: &str,
        a: &Actor,
        contact: i64,
        now: i64,
    ) -> Result<T, Refusal> {
        self.log(
            Kind::Refused,
            card,
            &a.person,
            contact,
            a.who,
            r.code(),
            now,
        );
        Err(r)
    }

    /// Makes a card. An agent or a service may do this; nothing is sent. Inside quiet hours the card is held, not shown.
    pub fn propose(
        &self,
        actor: &Actor,
        req: &ProposeReq,
        book: &ContactBook,
        now: i64,
        local_minute: u16,
    ) -> Result<Proposed, Refusal> {
        if !rules::valid_id(&actor.person) || !rules::valid_id(&req.key) {
            return self.refuse(Refusal::BadId, "-", actor, req.contact_id, now);
        }
        if let Err(r) = rules::check_propose(&self.policy(), &actor.person, &req.text) {
            return self.refuse(r, "-", actor, req.contact_id, now);
        }
        let to = match resolve(
            book,
            req.contact_id,
            req.phone.as_deref(),
            &self.policy().default_cc,
        ) {
            Ok(t) => t,
            Err(e) => return self.refuse(Refusal::Recipient(e), "-", actor, req.contact_id, now),
        };
        let mut st = self.lock()?;
        let k = (actor.person.clone(), req.key.clone());
        if let Some(id) = st.by_key.get(&k)
            && let Some(c) = st.cards.get(id)
        {
            if c.to.contact_id != req.contact_id || c.to.phone != to.phone || c.text != req.text {
                drop(st);
                return self.refuse(Refusal::KeyReused, "-", actor, req.contact_id, now);
            }
            return Ok(Proposed {
                card_id: c.id.clone(),
                state: c.state.code(),
                duplicate: true,
            });
        }
        st.next += 1;
        let id = format!("wa-{}-{}", now, st.next);
        let held = rules::held_by_quiet_hours(&self.policy(), local_minute);
        let card = Card {
            id: id.clone(),
            key: req.key.clone(),
            owner: actor.person.clone(),
            proposed_by: actor.who,
            to,
            text: req.text.clone(),
            created_at: now,
            expires_at: now + self.policy().card_ttl_secs,
            state: if held { State::Held } else { State::Pending },
        };
        let state = card.state.code();
        st.by_key.insert(k, id.clone());
        st.cards.insert(id.clone(), card);
        drop(st);
        let kind = if held { Kind::Held } else { Kind::Proposed };
        self.log(
            kind,
            &id,
            &actor.person,
            req.contact_id,
            actor.who,
            "ok",
            now,
        );
        Ok(Proposed {
            card_id: id,
            state,
            duplicate: false,
        })
    }

    /// Run when quiet hours may have ended: held cards become visible, with a fresh expiry. Returns how many.
    pub fn release_held(&self, now: i64, local_minute: u16) -> usize {
        if rules::held_by_quiet_hours(&self.policy(), local_minute) {
            return 0;
        }
        let Ok(mut st) = self.store.lock() else {
            return 0;
        };
        let mut out = Vec::new();
        for c in st.cards.values_mut() {
            if c.state == State::Held {
                c.state = State::Pending;
                c.expires_at = now + self.policy().card_ttl_secs;
                out.push((
                    c.id.clone(),
                    c.owner.clone(),
                    c.to.contact_id,
                    c.proposed_by,
                ));
            }
        }
        drop(st);
        for (id, owner, contact, w) in &out {
            self.log(Kind::Released, id, owner, *contact, *w, "ok", now);
        }
        out.len()
    }

    /// Marks cards nobody approved in time. Returns how many.
    pub fn sweep(&self, now: i64) -> usize {
        let Ok(mut st) = self.store.lock() else {
            return 0;
        };
        let mut out = Vec::new();
        for c in st.cards.values_mut() {
            if matches!(c.state, State::Pending | State::Held) && now >= c.expires_at {
                c.state = State::Expired;
                out.push((
                    c.id.clone(),
                    c.owner.clone(),
                    c.to.contact_id,
                    c.proposed_by,
                ));
            }
        }
        drop(st);
        for (id, owner, contact, w) in &out {
            self.log(Kind::Expired, id, owner, *contact, *w, "ok", now);
        }
        out.len()
    }

    /// The card as its owner is shown it. Held cards are not shown.
    pub fn view(&self, actor: &Actor, card_id: &str, now: i64) -> Result<CardView, Refusal> {
        let st = self.lock()?;
        let Some(c) = st.cards.get(card_id) else {
            drop(st);
            return self.refuse(Refusal::UnknownCard, "-", actor, 0, now);
        };
        if c.owner != actor.person {
            let contact = c.to.contact_id;
            drop(st);
            return self.refuse(Refusal::NotOwner, card_id, actor, contact, now);
        }
        if c.state == State::Held {
            return Err(Refusal::NotYetShown);
        }
        let known = st.known.contains(&(c.owner.clone(), c.to.contact_id));
        Ok(CardView {
            id: c.id.clone(),
            channel: "whatsapp",
            contact_id: c.to.contact_id,
            phone_hint: c.to.hint(),
            text: c.text.clone(),
            proposed_by_other: c.proposed_by == Who::Other,
            first_contact: !known,
            undo: if self.bridge.can_revoke() && self.policy().undo_window_secs > 0 {
                UndoNote::Window(self.policy().undo_window_secs)
            } else {
                UndoNote::CannotUndo
            },
            expires_at: c.expires_at,
            state: c.state.code(),
        })
    }

    /// The person approves THIS card. Only a person can; an agent, a service or an impersonation gets `NotAPerson`.
    pub fn approve(
        &self,
        actor: &Actor,
        card_id: &str,
        confirm_first: bool,
        book: &ContactBook,
        now: i64,
    ) -> Result<Outcome, Refusal> {
        let mut st = self.lock()?;
        let Some(c) = st.cards.get(card_id).cloned() else {
            drop(st);
            return self.refuse(Refusal::UnknownCard, "-", actor, 0, now);
        };
        let contact = c.to.contact_id;
        let mode = match rules::check_actor(&self.policy(), actor.who, &actor.person, &c.owner) {
            Ok(m) => m,
            Err(r) => {
                drop(st);
                return self.refuse(r, card_id, actor, contact, now);
            }
        };
        match c.state {
            State::Pending => {}
            State::Held => {
                drop(st);
                return self.refuse(Refusal::NotYetShown, card_id, actor, contact, now);
            }
            State::Sending => {
                drop(st);
                return self.refuse(Refusal::InFlight, card_id, actor, contact, now);
            }
            State::Unknown => {
                drop(st);
                return self.refuse(Refusal::SendUnknown, card_id, actor, contact, now);
            }
            State::Sent { .. } | State::DryRun { .. } => return Ok(Outcome::AlreadyDone),
            _ => {
                drop(st);
                return self.refuse(Refusal::NotPending, card_id, actor, contact, now);
            }
        }
        if now >= c.expires_at {
            if let Some(m) = st.cards.get_mut(card_id) {
                m.state = State::Expired;
            }
            drop(st);
            self.log(
                Kind::Expired,
                card_id,
                &c.owner,
                contact,
                actor.who,
                "ok",
                now,
            );
            return Err(Refusal::Expired);
        }
        // the contact may have changed since the proposal: resolve again, and the number must still be theirs
        let to = match resolve(book, contact, Some(&c.to.phone), &self.policy().default_cc) {
            Ok(t) => t,
            Err(e) => {
                drop(st);
                return self.refuse(Refusal::Recipient(e), card_id, actor, contact, now);
            }
        };
        let known = st.known.contains(&(c.owner.clone(), contact));
        if rules::needs_first_confirm(known, confirm_first) {
            drop(st);
            self.log(
                Kind::NeedsFirstConfirm,
                card_id,
                &c.owner,
                contact,
                actor.who,
                "ok",
                now,
            );
            return Ok(Outcome::NeedsFirstConfirm);
        }
        let sent_today = st
            .sent_log
            .iter()
            .filter(|(o, at)| *o == c.owner && *at > now - 86_400)
            .count();
        let burst = st
            .sent_log
            .iter()
            .filter(|(o, at)| *o == c.owner && *at > now - self.policy().burst_window_secs)
            .count();
        if let Err(r) = rules::check_rate(&self.policy(), sent_today, burst) {
            drop(st);
            return self.refuse(r, card_id, actor, contact, now);
        }
        if mode == Mode::DryRun {
            if let Some(m) = st.cards.get_mut(card_id) {
                m.state = State::DryRun { at: now };
            }
            drop(st);
            self.log(
                Kind::DryRun,
                card_id,
                &c.owner,
                contact,
                actor.who,
                "ok",
                now,
            );
            return Ok(Outcome::DryRun);
        }
        if let Some(m) = st.cards.get_mut(card_id) {
            m.state = State::Sending;
        }
        drop(st);
        self.log(
            Kind::Approved,
            card_id,
            &c.owner,
            contact,
            actor.who,
            "ok",
            now,
        );

        let res = self.bridge.send(&Outgoing {
            idempotency_key: format!("{}:{}", c.owner, c.key),
            phone: to.phone.clone(),
            text: c.text.clone(),
        });
        let mut st = self.lock()?;
        match res {
            Ok(ack) => {
                let undo_until =
                    rules::undo_deadline(&self.policy(), now, self.bridge.can_revoke());
                if let Some(m) = st.cards.get_mut(card_id) {
                    m.state = State::Sent {
                        message_id: ack.message_id.clone(),
                        at: now,
                        undo_until,
                    };
                }
                st.sent_log.push((c.owner.clone(), now));
                st.known.insert((c.owner.clone(), contact));
                drop(st);
                self.log(Kind::Sent, card_id, &c.owner, contact, actor.who, "ok", now);
                Ok(Outcome::Sent {
                    message_id: ack.message_id,
                    undo_until,
                })
            }
            Err(e) => {
                let (state, r, code) = match e {
                    BridgeError::Refused => {
                        (State::Failed, Refusal::BridgeRefused, "bridge_refused")
                    }
                    BridgeError::NotConnected => (
                        State::Pending,
                        Refusal::BridgeTransient,
                        "bridge_not_connected",
                    ),
                    BridgeError::Transient => {
                        (State::Unknown, Refusal::SendUnknown, "bridge_unknown")
                    }
                };
                if let Some(m) = st.cards.get_mut(card_id) {
                    m.state = state;
                }
                drop(st);
                self.log(
                    Kind::SendFailed,
                    card_id,
                    &c.owner,
                    contact,
                    actor.who,
                    code,
                    now,
                );
                Err(r)
            }
        }
    }

    /// The owner says no. Allowed even when sending is off: refusing is always safe.
    pub fn reject(&self, actor: &Actor, card_id: &str, now: i64) -> Result<(), Refusal> {
        let mut st = self.lock()?;
        let Some(c) = st.cards.get_mut(card_id) else {
            drop(st);
            return self.refuse(Refusal::UnknownCard, "-", actor, 0, now);
        };
        let contact = c.to.contact_id;
        if actor.who != Who::Person || actor.person != c.owner {
            let r = if actor.who != Who::Person {
                Refusal::NotAPerson
            } else {
                Refusal::NotOwner
            };
            drop(st);
            return self.refuse(r, card_id, actor, contact, now);
        }
        if !matches!(c.state, State::Pending | State::Held | State::Unknown) {
            drop(st);
            return self.refuse(Refusal::NotPending, card_id, actor, contact, now);
        }
        c.state = State::Rejected;
        drop(st);
        self.log(
            Kind::Rejected,
            card_id,
            &actor.person,
            contact,
            actor.who,
            "ok",
            now,
        );
        Ok(())
    }

    /// Takes a sent message back (delete for everyone) inside the window, when the bridge can. Otherwise `CannotUndo`.
    pub fn undo(&self, actor: &Actor, card_id: &str, now: i64) -> Result<(), Refusal> {
        let st = self.lock()?;
        let Some(c) = st.cards.get(card_id).cloned() else {
            drop(st);
            return self.refuse(Refusal::UnknownCard, "-", actor, 0, now);
        };
        let contact = c.to.contact_id;
        if let Err(r) = rules::check_actor(&self.policy(), actor.who, &actor.person, &c.owner) {
            drop(st);
            return self.refuse(r, card_id, actor, contact, now);
        }
        let State::Sent {
            message_id,
            undo_until,
            ..
        } = &c.state
        else {
            drop(st);
            return self.refuse(Refusal::NotSent, card_id, actor, contact, now);
        };
        let r = match undo_until {
            None => Some(Refusal::CannotUndo),
            Some(u) if now > *u => Some(Refusal::UndoWindowOver),
            Some(_) => None,
        };
        if let Some(r) = r {
            drop(st);
            return self.refuse(r, card_id, actor, contact, now);
        }
        drop(st);
        let res = self.bridge.revoke(&c.to.phone, message_id);
        match res {
            Ok(()) => {
                if let Ok(mut st) = self.store.lock()
                    && let Some(m) = st.cards.get_mut(card_id)
                {
                    m.state = State::Undone { at: now };
                }
                self.log(
                    Kind::Undone,
                    card_id,
                    &c.owner,
                    contact,
                    actor.who,
                    "ok",
                    now,
                );
                Ok(())
            }
            Err(e) => {
                let r = match e {
                    RevokeError::Unsupported => Refusal::CannotUndo,
                    RevokeError::TooLate => Refusal::UndoWindowOver,
                    RevokeError::Failed => Refusal::BridgeTransient,
                };
                self.refuse(r, card_id, actor, contact, now)
            }
        }
    }
}
