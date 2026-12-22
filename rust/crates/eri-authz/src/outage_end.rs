// SPDX-License-Identifier: MPL-2.0
//! Sessions an administrator ended while the session store was DOWN (point 8 of the coherence fix).
//!
//! `/v1/impersonation/end` can clear the cookie during an outage but cannot close the row. Without
//! a memory of it the token would come back to life when the store returns. So the process that
//! serves `/end` keeps the hash of the token, with the administrator who ended it, and:
//!
//! - refuses that token at once, even while the store is still down (it never asks the store);
//! - closes the row, and writes the `impersonation.end` audit row (`closed_after_store_outage`),
//!   as soon as the store answers: on the next `/end`, the next time anybody presents any session,
//!   or by the background retry (every [`RETRY_S`]) so that other services verifying the same table
//!   (eri-rag-api) refuse it too.
//!
//! This is **not** in `shared/authz-golden/`: the rule lives in eri-brain-api's verifier and in its
//! `/end` route (`brain_api/impersonation.py`), not in `brain_core`, so there is no function a Python
//! oracle could call without the web layer. The ported behaviour is pinned by one test per scenario
//! of `eri-brain-api/tests/test_impersonation.py` (named after them below) and by the dict
//! semantics of the Python table (eviction before insert, a known key keeps its place). The
//! resolver side (the real administrator is kept on `/status` and `/end` when the store crashes,
//! never on `/start` or a data route) IS golden: `impersonation.jsonl`, group `session_own_routes`.
//!
//! Limits, kept from Python: the table is in memory only (a restart before the store returns falls
//! back to the row's idle TTL of one hour and hard cap of four); only the administrator who owns the
//! row closes it; the table must live in the process that serves `/end` **and** verifies the
//! cookie. If the edge verifies while another process serves `/end` (D5, identity at the edge), a
//! cookie ended during an outage still works at the edge until the row is closed.
//!
//! The type is a plain table with no I/O and no clock of its own: the caller owns the lock, the
//! timer and the store. [`PendingEnds::snapshot`] and [`PendingEnds::settled`] let an async store
//! close the rows without holding the lock across an `.await`.

use indexmap::IndexMap;

use crate::actor::{Actor, VIA_OIDC};
use crate::tokens::hash_token;
use crate::util::strip;

/// How many ended-during-outage tokens are remembered (the oldest is evicted).
pub const PENDING_MAX: usize = 256;
/// How often a pending revocation is retried while the store is still down (seconds).
pub const RETRY_S: f64 = 10.0;

/// The store refused or could not be reached: stop, try again later.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct StoreDown;

/// What closing a row needs from the store (synchronous form, for tests and simple callers).
/// `Ok(())` means "closed, or nothing left to close for that pair": the entry is dropped.
pub trait SessionCloser {
    fn close(&mut self, token_hash: &str, admin: &str) -> Result<(), StoreDown>;
}

#[derive(Debug, Clone)]
pub struct PendingEnds {
    /// token hash -> the administrator who ended the session (insertion order = age)
    entries: IndexMap<String, String>,
    max: usize,
    retry_armed: bool,
    retry_due: f64,
}

impl Default for PendingEnds {
    fn default() -> PendingEnds {
        PendingEnds::with_max(PENDING_MAX)
    }
}

impl PendingEnds {
    pub fn with_max(max: usize) -> PendingEnds {
        PendingEnds {
            entries: IndexMap::new(),
            max,
            retry_armed: false,
            retry_due: 0.0,
        }
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    pub fn contains_hash(&self, token_hash: &str) -> bool {
        self.entries.contains_key(token_hash)
    }

    /// An `/end` that found no live session: remember the token if the caller is the real
    /// administrator (signed in, not inside a session) and sent a session token. Returns whether
    /// it was remembered. The oldest entry is evicted first, even when the key is already there:
    /// re-noting a known token keeps its place, so the table can sit one below the maximum.
    pub fn note_end(&mut self, act: &Actor, header_token: &str) -> bool {
        let tok = strip(header_token);
        if !act.impersonator.is_empty() || tok.is_empty() || act.via != VIA_OIDC || !act.is_admin {
            return false;
        }
        while self.entries.len() >= self.max {
            self.entries.shift_remove_index(0);
        }
        self.entries.insert(hash_token(tok), act.user_id.clone());
        true
    }

    /// The verifier asks before touching the store: a token in the table is dead, whatever the
    /// row still says.
    pub fn is_dead(&self, token: &str) -> bool {
        self.entries.contains_key(&hash_token(token))
    }

    /// The entries to close, oldest first (a copy: the caller closes them without holding the lock).
    pub fn snapshot(&self) -> Vec<(String, String)> {
        self.entries
            .iter()
            .map(|(h, a)| (h.clone(), a.clone()))
            .collect()
    }

    /// One entry is closed (or has nothing left to close): forget it.
    pub fn settled(&mut self, token_hash: &str) {
        self.entries.shift_remove(token_hash);
    }

    /// Close every entry the store accepts; the first refusal stops the loop and what is left
    /// stays pending (entries already closed stay forgotten).
    pub fn flush<S: SessionCloser>(&mut self, store: &mut S) {
        for (h, admin) in self.snapshot() {
            if store.close(&h, &admin).is_err() {
                return;
            }
            self.settled(&h);
        }
    }

    /// The verifier of the resolver, wrapped: a token ended during an outage is dead without a
    /// store call (and the pending rows are tried again); otherwise `verify` runs and, when it
    /// answered, the pending rows are tried again. An error of `verify` is returned as is, with no
    /// flush.
    pub fn verify_with<T, E, S: SessionCloser>(
        &mut self,
        token: &str,
        store: &mut S,
        verify: impl FnOnce() -> Result<Option<T>, E>,
    ) -> Result<Option<T>, E> {
        if self.is_dead(token) {
            self.flush(store);
            return Ok(None);
        }
        let out = verify()?;
        if !self.is_empty() {
            self.flush(store);
        }
        Ok(out)
    }

    // -- the background retry: single-flight, driven by the caller's clock -------------------

    /// Arm the retry timer if none is armed and something is pending. Returns whether it was armed
    /// (the caller then sleeps until [`PendingEnds::next_due`] and calls [`PendingEnds::tick`]).
    pub fn arm(&mut self, now: f64) -> bool {
        if self.retry_armed || self.entries.is_empty() {
            return false;
        }
        self.retry_armed = true;
        self.retry_due = now + RETRY_S;
        true
    }

    /// When the armed retry is due (`None` when none is armed).
    pub fn next_due(&self) -> Option<f64> {
        self.retry_armed.then_some(self.retry_due)
    }

    /// The retry fired: try every entry, free the timer, arm it again if something is still pending.
    pub fn tick<S: SessionCloser>(&mut self, now: f64, store: &mut S) {
        self.flush(store);
        self.retry_armed = false;
        self.arm(now);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The store, with the semantics of the SQL of `flush`: a row is closed only when it is open
    /// and belongs to that administrator; anything else is "nothing to close".
    #[derive(Default)]
    struct Fake {
        down: bool,
        calls: usize,
        /// token hash -> (admin, target, ended)
        rows: IndexMap<String, (String, String, bool)>,
        audit: Vec<(String, String, bool)>,
    }

    impl SessionCloser for Fake {
        fn close(&mut self, h: &str, admin: &str) -> Result<(), StoreDown> {
            self.calls += 1;
            if self.down {
                return Err(StoreDown);
            }
            if let Some((owner, target, ended)) = self.rows.get_mut(h)
                && !*ended
                && owner == admin
            {
                *ended = true;
                self.audit.push((admin.to_string(), target.clone(), true));
            }
            Ok(())
        }
    }

    fn admin() -> Actor {
        Actor {
            user_id: "alice".into(),
            is_admin: true,
            via: VIA_OIDC.into(),
            ..Actor::default()
        }
    }

    fn open_session(f: &mut Fake, token: &str) {
        f.rows
            .insert(hash_token(token), ("alice".into(), "bob".into(), false));
    }

    fn row_ended(f: &Fake, token: &str) -> bool {
        f.rows[&hash_token(token)].2
    }

    /// `test_end_during_a_store_outage_revokes_the_session_when_the_store_returns`
    #[test]
    fn an_end_during_an_outage_revokes_the_session_when_the_store_returns() {
        let (mut p, mut f) = (PendingEnds::default(), Fake::default());
        open_session(&mut f, "tok");
        f.down = true;
        assert!(p.note_end(&admin(), "tok"));
        p.flush(&mut f);
        assert!(
            !row_ended(&f, "tok") && p.len() == 1,
            "still down: the row stays open"
        );
        f.down = false;
        // the same cookie replayed after the store is back: refused, and the row is now closed
        let out = p.verify_with("tok", &mut f, || -> Result<Option<()>, ()> { Ok(Some(())) });
        assert_eq!(out, Ok(None));
        assert!(row_ended(&f, "tok"));
        assert_eq!(
            f.audit.len(),
            1,
            "one end audit row, flagged as closed after the outage"
        );
        let again = p.verify_with("tok", &mut f, || -> Result<Option<()>, ()> { Ok(None) });
        assert_eq!(again, Ok(None));
        assert_eq!(
            f.audit.len(),
            1,
            "and it stays dead, with no second audit row"
        );
        assert!(p.is_empty());
    }

    /// `test_a_stolen_cookie_ended_during_an_outage_is_dead_even_while_the_store_is_still_down`
    #[test]
    fn a_cookie_ended_during_an_outage_is_dead_while_the_store_is_still_down() {
        let (mut p, mut f) = (PendingEnds::default(), Fake::default());
        f.down = true;
        p.note_end(&admin(), "tok");
        let verifier_ran = std::cell::Cell::new(false);
        let out = p.verify_with("tok", &mut f, || -> Result<Option<()>, ()> {
            verifier_ran.set(true);
            Ok(Some(()))
        });
        assert_eq!(out, Ok(None));
        assert!(
            !verifier_ran.get(),
            "the verifier never consults the store for that token"
        );
        f.down = false;
        let out = p.verify_with("tok", &mut f, || -> Result<Option<()>, ()> { Ok(Some(())) });
        assert_eq!(out, Ok(None));
    }

    /// `test_end_during_an_outage_is_not_a_way_to_end_somebody_elses_session`
    #[test]
    fn only_the_owning_administrator_closes_the_row() {
        let (mut p, mut f) = (PendingEnds::default(), Fake::default());
        open_session(&mut f, "tok");
        // the table says another administrator ended it: the row is not closed, the entry is dropped
        p.entries.insert(hash_token("tok"), "somebody-else".into());
        p.flush(&mut f);
        assert!(!row_ended(&f, "tok") && p.is_empty() && f.audit.is_empty());
    }

    /// `test_a_pending_revocation_is_retried_without_any_request_and_the_row_closes`
    #[test]
    fn the_retry_closes_the_row_without_any_request() {
        let (mut p, mut f) = (PendingEnds::default(), Fake::default());
        open_session(&mut f, "tok");
        f.down = true;
        p.note_end(&admin(), "tok");
        assert!(p.arm(100.0) && p.next_due() == Some(110.0));
        assert!(!p.arm(101.0), "single flight: one timer at a time");
        p.tick(110.0, &mut f);
        assert_eq!(p.len(), 1, "still down: stays pending");
        assert_eq!(p.next_due(), Some(120.0), "and the timer is armed again");
        f.down = false;
        p.tick(120.0, &mut f);
        assert!(p.is_empty() && row_ended(&f, "tok") && f.audit.len() == 1);
        assert_eq!(p.next_due(), None, "nothing pending: no timer");
    }

    /// `test_the_pending_table_is_bounded_and_keeps_the_newest`
    #[test]
    fn the_table_is_bounded_and_keeps_the_newest() {
        let mut p = PendingEnds::with_max(3);
        for i in 0..5 {
            p.note_end(&admin(), &format!("tok-{i}"));
        }
        assert_eq!(p.len(), 3);
        assert!(p.is_dead("tok-4") && !p.is_dead("tok-0"));
    }

    /// Python's dict: the eviction loop runs before the insert, and a known key keeps its place.
    #[test]
    fn noting_a_known_token_at_the_limit_evicts_the_oldest_first() {
        let mut p = PendingEnds::with_max(3);
        for t in ["a", "b", "c"] {
            p.note_end(&admin(), t);
        }
        p.note_end(&admin(), "c"); // full: "a" goes, then "c" is set again where it is
        assert_eq!(p.len(), 2);
        assert!(!p.is_dead("a") && p.is_dead("b") && p.is_dead("c"));
        assert_eq!(p.snapshot()[0].0, hash_token("b"));
    }

    #[test]
    fn only_a_signed_in_administrator_outside_a_session_with_a_token_is_remembered() {
        let mut p = PendingEnds::default();
        let mut not_admin = admin();
        not_admin.is_admin = false;
        let mut via_token = admin();
        via_token.via = "admin-token".into();
        let mut inside = admin();
        inside.impersonator = "alice".into();
        assert!(!p.note_end(&not_admin, "tok"));
        assert!(!p.note_end(&via_token, "tok"));
        assert!(!p.note_end(&inside, "tok"));
        assert!(!p.note_end(&admin(), "  \x1f "), "blank after strip");
        assert!(p.is_empty());
        assert!(p.note_end(&admin(), " tok "));
        assert!(p.is_dead("tok"));
    }

    #[test]
    fn the_first_refusal_stops_the_flush_and_what_was_closed_stays_forgotten() {
        struct Flaky(usize);
        impl SessionCloser for Flaky {
            fn close(&mut self, _: &str, _: &str) -> Result<(), StoreDown> {
                if self.0 == 0 {
                    return Err(StoreDown);
                }
                self.0 -= 1;
                Ok(())
            }
        }
        let mut p = PendingEnds::default();
        for t in ["a", "b", "c"] {
            p.note_end(&admin(), t);
        }
        p.flush(&mut Flaky(1));
        assert_eq!(p.len(), 2);
        assert!(!p.is_dead("a") && p.is_dead("b") && p.is_dead("c"));
    }

    #[test]
    fn a_verifier_error_is_returned_and_nothing_is_flushed() {
        let (mut p, mut f) = (PendingEnds::default(), Fake::default());
        p.note_end(&admin(), "other");
        let out = p.verify_with("tok", &mut f, || -> Result<Option<()>, &str> {
            Err("boom")
        });
        assert_eq!(out, Err("boom"));
        assert_eq!(f.calls, 0);
    }
}
