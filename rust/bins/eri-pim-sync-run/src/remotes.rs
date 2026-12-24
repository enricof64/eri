// SPDX-License-Identifier: MPL-2.0
//! How the remote of a link is built: Google with a token source, CalDAV with the connector's credentials. Lives in the library (and not
//! in `main`) so the tests drive the same code over a fake transport.
//!
//! **CalDAV guards, in this order**, each failing as an adapter error so that the engine pauses the link and the audit records a code:
//!
//! 1. the credentials come from the connector (a refusal is `auth`: a 6 h pause);
//! 2. **origin binding**: the origin of the link's `base_url` must be the origin of the connector's URL. The password is the
//!    connector's, so it is only ever sent to the origin the person gave the connector, never to a host that a link names (`origin_mismatch`);
//! 3. **the calendar must be one of the person's**: discovery (read-only PROPFINDs) finds the `calendar-home-set` and its calendars,
//!    and `remote_ref` must be one of them (`calendar_not_found`). Checked once per process and link, not on every run.

use crate::api::Link;
use crate::caldav_creds::{BrainCaldavCreds, CaldavCreds};
use crate::runner::Remotes;
use crate::tokens::BrainTokens;
use eri_connect_http::HttpTransport;
use eri_pim_sync::Report;
use eri_pim_sync::adapter::{
    AdapterError, Capabilities, ChangesRequest, DeleteRequest, PutRequest, RemoteCalendar, WriteAck,
};
use eri_pim_sync::caldav::CalDavAdapter;
use eri_pim_sync::discover::{discover, in_home};
use eri_pim_sync::google::GoogleAdapter;
use eri_pim_sync::grant::WriteGrant;
use eri_pim_sync::transport::{SyncTransport, join, origin_of};
use eri_pim_sync::types::{Direction, RemoteDelta};
use std::cell::RefCell;
use std::collections::BTreeSet;

/// A remote that cannot be reached for a reason found before any request: every call answers that error, so the engine applies its
/// usual pause and the run is audited like any other failed run.
pub struct Refused(pub AdapterError);

impl RemoteCalendar for Refused {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: false,
            conditional_writes: true,
            can_suppress_notifications: false,
            version_in_write_answer: false,
        }
    }
    fn changes(&self, _: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        Err(self.0.clone())
    }
    fn put(&self, _: &WriteGrant, _: &PutRequest<'_>) -> Result<WriteAck, AdapterError> {
        Err(self.0.clone())
    }
    fn delete(&self, _: &WriteGrant, _: &DeleteRequest<'_>) -> Result<(), AdapterError> {
        Err(self.0.clone())
    }
}

/// The CalDAV remote of `link`, or the reason it is refused.
fn caldav_remote<'t>(
    transport: &'t dyn SyncTransport,
    creds: &dyn CaldavCreds,
    verified: &RefCell<BTreeSet<String>>,
    link: &Link,
) -> Result<CalDavAdapter<'t>, AdapterError> {
    let secret = creds.credentials(link)?;
    let base = origin_of(&secret.url).ok_or_else(|| AdapterError::Permanent("bad_url".into()))?;
    if origin_of(&link.base_url).as_deref() != Some(base.as_str()) {
        return Err(AdapterError::Permanent("origin_mismatch".into()));
    }
    let c = secret.credentials();
    let collection = if link.remote_ref.starts_with('/') {
        link.remote_ref.clone()
    } else {
        let u = join(&base, &link.remote_ref)
            .ok_or_else(|| AdapterError::Permanent("off_origin".into()))?;
        u[base.len()..].to_string()
    };
    let key = format!("{}|{base}|{collection}", link.id);
    if !verified.borrow().contains(&key) {
        let start = secret.url[base.len()..].to_string();
        let start = if start.is_empty() { "/".into() } else { start };
        let d = discover(transport, &base, &start, &c)?;
        if !in_home(&d, &base, &collection) {
            return Err(AdapterError::Permanent("calendar_not_found".into()));
        }
        verified.borrow_mut().insert(key);
    }
    Ok(CalDavAdapter::new(transport, &base, &collection, c))
}

/// The links whose calendar was already found in the person's calendar home by this process.
#[derive(Default)]
pub struct Verified(RefCell<BTreeSet<String>>);

/// Run `f` against the CalDAV remote of `link`, or against [`Refused`] with the reason. The transport and the credential source are the
/// caller's: [`Live`] gives the real ones, the tests a fake server.
pub fn run_caldav(
    transport: &dyn SyncTransport,
    creds: &dyn CaldavCreds,
    verified: &Verified,
    link: &Link,
    f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
) -> Report {
    match caldav_remote(transport, creds, &verified.0, link) {
        Ok(a) => f(&a),
        Err(e) => f(&Refused(e)),
    }
}

/// The real thing: Google through the Brain's tokens, CalDAV through the connector's credentials, one HTTP transport (with the optional
/// private authority) for both.
pub struct Live {
    pub http: HttpTransport,
    pub brain: String,
    pub brain_token: String,
    pub caldav: BrainCaldavCreds,
    pub verified: Verified,
}

impl Remotes for Live {
    fn with_remote(
        &self,
        link: &Link,
        f: &mut dyn FnMut(&dyn RemoteCalendar) -> Report,
    ) -> Result<Report, String> {
        match link.kind.as_str() {
            "google" => {
                let writes = Direction::parse(&link.direction).is_some_and(Direction::writes);
                let tokens = BrainTokens::new(
                    self.http.clone(),
                    &self.brain,
                    &self.brain_token,
                    &link.owner,
                    &link.account_ref,
                    writes,
                );
                let adapter = GoogleAdapter::new(&self.http, &tokens, &link.remote_ref);
                Ok(f(&adapter))
            }
            "caldav" => Ok(run_caldav(
                &self.http,
                &self.caldav,
                &self.verified,
                link,
                f,
            )),
            _ => Err("remote_kind_not_wired".into()),
        }
    }
}
