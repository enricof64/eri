// SPDX-License-Identifier: MPL-2.0
//! A WebDAV lock system with limits.
//!
//! The in-memory lock system of the WebDAV crate has no cap: a client that keeps taking locks (or takes them with no timeout)
//! grows the table for as long as the process lives. This wrapper counts the locks it handed out, refuses new ones past a total
//! cap and a per-person cap (the client sees `423 Locked`), and gives every lock a finite lifetime.

use dav_server::davpath::DavPath;
use dav_server::ls::{DavLock, DavLockSystem, LsFuture};
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime};
use xmltree::Element;

/// Locks held at once, over everybody.
pub const MAX_LOCKS: usize = 10_000;
/// Locks held at once by one principal.
pub const MAX_LOCKS_PER_PRINCIPAL: usize = 500;
/// Longest lifetime of a lock; also the lifetime of one asked for with no timeout.
pub const MAX_LOCK_SECS: u64 = 3600;

#[derive(Debug)]
struct Entry {
    path: Vec<u8>,
    principal: String,
    until: SystemTime,
}

#[derive(Debug, Clone)]
pub struct CappedLs {
    inner: Box<dyn DavLockSystem>,
    held: Arc<Mutex<HashMap<String, Entry>>>,
    max: usize,
    max_per: usize,
}

impl CappedLs {
    pub fn new(inner: Box<dyn DavLockSystem>) -> Box<CappedLs> {
        Self::with_caps(inner, MAX_LOCKS, MAX_LOCKS_PER_PRINCIPAL)
    }

    pub fn with_caps(inner: Box<dyn DavLockSystem>, max: usize, max_per: usize) -> Box<CappedLs> {
        Box::new(CappedLs {
            inner,
            held: Arc::new(Mutex::new(HashMap::new())),
            max,
            max_per,
        })
    }

    /// Number of locks counted right now (expired ones dropped first).
    pub fn count(&self) -> usize {
        let mut h = self.held.lock().unwrap_or_else(|e| e.into_inner());
        let now = SystemTime::now();
        h.retain(|_, e| e.until > now);
        h.len()
    }
}

fn clamp(t: Option<Duration>) -> Duration {
    let max = Duration::from_secs(MAX_LOCK_SECS);
    t.map_or(max, |d| d.min(max))
}

impl DavLockSystem for CappedLs {
    fn lock(
        &'_ self,
        path: &DavPath,
        principal: Option<&str>,
        owner: Option<&Element>,
        timeout: Option<Duration>,
        shared: bool,
        deep: bool,
    ) -> LsFuture<'_, Result<DavLock, DavLock>> {
        let who = principal.unwrap_or("").to_owned();
        {
            let mut h = self.held.lock().unwrap_or_else(|e| e.into_inner());
            let now = SystemTime::now();
            h.retain(|_, e| e.until > now);
            let mine = h.values().filter(|e| e.principal == who).count();
            if h.len() >= self.max || mine >= self.max_per {
                // the caller reads an Err as "someone else holds it": 423 Locked
                let l = DavLock {
                    token: String::new(),
                    path: Box::new(path.clone()),
                    principal: None,
                    owner: None,
                    timeout_at: None,
                    timeout: None,
                    shared: false,
                    deep: false,
                };
                return Box::pin(std::future::ready(Err(l)));
            }
        }
        let t = clamp(timeout);
        let r = self
            .inner
            .lock(path, principal, owner, Some(t), shared, deep);
        let held = self.held.clone();
        let (p, who2) = (path.as_bytes().to_vec(), who);
        Box::pin(async move {
            let r = r.await;
            if let Ok(l) = &r {
                held.lock().unwrap_or_else(|e| e.into_inner()).insert(
                    l.token.clone(),
                    Entry {
                        path: p,
                        principal: who2,
                        until: SystemTime::now() + t,
                    },
                );
            }
            r
        })
    }

    fn unlock(&'_ self, path: &DavPath, token: &str) -> LsFuture<'_, Result<(), ()>> {
        let r = self.inner.unlock(path, token);
        let held = self.held.clone();
        let tok = token.to_owned();
        Box::pin(async move {
            let r = r.await;
            if r.is_ok() {
                held.lock().unwrap_or_else(|e| e.into_inner()).remove(&tok);
            }
            r
        })
    }

    fn refresh(
        &'_ self,
        path: &DavPath,
        token: &str,
        timeout: Option<Duration>,
    ) -> LsFuture<'_, Result<DavLock, ()>> {
        let t = clamp(timeout);
        let r = self.inner.refresh(path, token, Some(t));
        let held = self.held.clone();
        let tok = token.to_owned();
        Box::pin(async move {
            let r = r.await;
            if r.is_ok()
                && let Some(e) = held.lock().unwrap_or_else(|e| e.into_inner()).get_mut(&tok)
            {
                e.until = SystemTime::now() + t;
            }
            r
        })
    }

    fn check(
        &'_ self,
        path: &DavPath,
        principal: Option<&str>,
        ignore_principal: bool,
        deep: bool,
        submitted_tokens: &[String],
    ) -> LsFuture<'_, Result<(), DavLock>> {
        self.inner
            .check(path, principal, ignore_principal, deep, submitted_tokens)
    }

    fn discover(&'_ self, path: &DavPath) -> LsFuture<'_, Vec<DavLock>> {
        self.inner.discover(path)
    }

    fn delete(&'_ self, path: &DavPath) -> LsFuture<'_, Result<(), ()>> {
        let r = self.inner.delete(path);
        let held = self.held.clone();
        let p = path.as_bytes().to_vec();
        Box::pin(async move {
            let r = r.await;
            held.lock()
                .unwrap_or_else(|e| e.into_inner())
                .retain(|_, e| !e.path.starts_with(&p));
            r
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use dav_server::memls::MemLs;

    fn p(s: &str) -> DavPath {
        DavPath::new(s).unwrap()
    }

    #[tokio::test]
    async fn caps_total_and_per_person_and_frees_on_unlock() {
        let ls = CappedLs::with_caps(MemLs::new(), 3, 2);
        let a1 = ls
            .lock(&p("/a1"), Some("ann"), None, None, false, false)
            .await
            .unwrap();
        ls.lock(&p("/a2"), Some("ann"), None, None, false, false)
            .await
            .unwrap();
        // third lock of the same person: refused, others still fit
        assert!(
            ls.lock(&p("/a3"), Some("ann"), None, None, false, false)
                .await
                .is_err()
        );
        ls.lock(&p("/b1"), Some("bob"), None, None, false, false)
            .await
            .unwrap();
        // total cap reached
        assert!(
            ls.lock(&p("/c1"), Some("cy"), None, None, false, false)
                .await
                .is_err()
        );
        assert_eq!(ls.count(), 3);
        ls.unlock(&p("/a1"), &a1.token).await.unwrap();
        assert_eq!(ls.count(), 2);
        ls.lock(&p("/c1"), Some("cy"), None, None, false, false)
            .await
            .unwrap();
    }

    #[tokio::test]
    async fn no_timeout_becomes_finite_and_delete_frees_below() {
        let ls = CappedLs::with_caps(MemLs::new(), 10, 10);
        let l = ls
            .lock(&p("/d/x"), Some("ann"), None, None, false, false)
            .await
            .unwrap();
        assert!(
            l.timeout
                .is_some_and(|t| t <= Duration::from_secs(MAX_LOCK_SECS))
        );
        let l = ls
            .lock(
                &p("/d/y"),
                Some("ann"),
                None,
                Some(Duration::from_secs(999_999)),
                false,
                false,
            )
            .await
            .unwrap();
        assert!(l.timeout.unwrap() <= Duration::from_secs(MAX_LOCK_SECS));
        assert_eq!(ls.count(), 2);
        ls.delete(&p("/d")).await.unwrap();
        assert_eq!(ls.count(), 0);
    }
}
