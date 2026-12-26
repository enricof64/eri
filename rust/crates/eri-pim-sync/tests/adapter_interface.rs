// SPDX-License-Identifier: MPL-2.0
//! A fake adapter implements the trait: the interface is implementable by a remote that groups instances (like Google or Graph)
//! and by one that diffs ETags (CalDAV), and the engine-side vocabulary is enough for both. Invented data only.
use eri_pim_sync::*;
use std::cell::RefCell;
use std::collections::BTreeMap;

#[derive(Default)]
struct Fake {
    objects: RefCell<BTreeMap<String, (String, Vec<u8>)>>,
    writes: RefCell<Vec<(String, Notify)>>,
}

impl RemoteCalendar for Fake {
    fn capabilities(&self) -> Capabilities {
        Capabilities {
            incremental: false,
            conditional_writes: true,
            can_suppress_notifications: false,
            version_in_write_answer: true,
        }
    }
    fn changes(&self, req: &ChangesRequest<'_>) -> Result<RemoteDelta, AdapterError> {
        let objs = self.objects.borrow();
        let mut changed = vec![];
        for (id, (v, ics)) in objs.iter() {
            let (rid, rv) = (RemoteId(id.clone()), RemoteVersion(v.clone()));
            if req.known.get(&rid) != Some(&rv) {
                changed.push(RemoteObject {
                    id: rid,
                    version: rv,
                    ics: ics.clone(),
                });
            }
        }
        let removed = req
            .known
            .keys()
            .filter(|k| !objs.contains_key(&k.0))
            .cloned()
            .collect();
        Ok(RemoteDelta {
            cursor: RemoteCursor("c1".into()),
            full: req.since.is_none(),
            changed,
            removed,
        })
    }
    fn put(&self, grant: &WriteGrant, req: &PutRequest<'_>) -> Result<WriteAck, AdapterError> {
        assert_eq!(grant.link_id(), "lnk-1");
        let mut o = self.objects.borrow_mut();
        match (&req.precondition, o.get(&req.id.0)) {
            (Precondition::IfNoneMatch, Some(_)) => return Err(AdapterError::PreconditionFailed),
            (Precondition::IfMatch(v), Some((cur, _))) if *cur != v.0 => {
                return Err(AdapterError::PreconditionFailed);
            }
            (Precondition::IfMatch(_), None) => return Err(AdapterError::NotFound),
            _ => {}
        }
        let v = format!("v{}", o.len() + self.writes.borrow().len() + 1);
        o.insert(req.id.0.clone(), (v.clone(), req.ics.to_vec()));
        self.writes
            .borrow_mut()
            .push((req.uid.to_string(), req.notify));
        Ok(WriteAck {
            id: req.id.clone(),
            version: Some(RemoteVersion(v)),
        })
    }
    fn delete(&self, _grant: &WriteGrant, req: &DeleteRequest<'_>) -> Result<(), AdapterError> {
        match self.objects.borrow_mut().remove(&req.id.0) {
            Some(_) => Ok(()),
            None => Err(AdapterError::NotFound),
        }
    }
}

fn grant() -> WriteGrant {
    let mut l = LinkConfig::new("lnk-1", "work", "/cal/work/");
    l.enabled = true;
    l.direction = Direction::Both;
    let st = LinkState {
        first_sync_done: true,
        ..LinkState::default()
    };
    let f = GlobalFlags {
        write_enabled: true,
        kill_switch: false,
    };
    WriteGrant::issue(&l, &f, &st, RunMode::Apply).unwrap()
}

const ICS: &[u8] = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\nUID:u1@example.test\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261224T090000Z\r\nSUMMARY:Invented\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";

#[test]
fn create_then_conditional_replace_then_conflict() {
    let f = Fake::default();
    let g = grant();
    let id = RemoteId("u1.ics".into());
    let ack = f
        .put(
            &g,
            &PutRequest {
                id: &id,
                uid: "u1@example.test",
                ics: ICS,
                precondition: Precondition::IfNoneMatch,
                notify: Notify::Suppress,
            },
        )
        .unwrap();
    let v1 = ack.version.unwrap();
    // creating again is refused
    let again = f.put(
        &g,
        &PutRequest {
            id: &id,
            uid: "u1@example.test",
            ics: ICS,
            precondition: Precondition::IfNoneMatch,
            notify: Notify::Suppress,
        },
    );
    assert_eq!(again.unwrap_err(), AdapterError::PreconditionFailed);
    // a stale version is refused: the engine would re-read and resolve
    let stale = f.put(
        &g,
        &PutRequest {
            id: &id,
            uid: "u1@example.test",
            ics: ICS,
            precondition: Precondition::IfMatch(RemoteVersion("old".into())),
            notify: Notify::Suppress,
        },
    );
    assert_eq!(stale.unwrap_err().code(), "precondition_failed");
    f.put(
        &g,
        &PutRequest {
            id: &id,
            uid: "u1@example.test",
            ics: ICS,
            precondition: Precondition::IfMatch(v1),
            notify: Notify::Suppress,
        },
    )
    .unwrap();
    assert!(
        f.writes
            .borrow()
            .iter()
            .all(|(_, n)| *n == Notify::Suppress)
    );
}

#[test]
fn a_delta_names_changed_and_removed_objects() {
    let f = Fake::default();
    let g = grant();
    let id = RemoteId("u1.ics".into());
    f.put(
        &g,
        &PutRequest {
            id: &id,
            uid: "u1@example.test",
            ics: ICS,
            precondition: Precondition::IfNoneMatch,
            notify: Notify::Suppress,
        },
    )
    .unwrap();
    let mut known = BTreeMap::new();
    known.insert(RemoteId("gone.ics".into()), RemoteVersion("v0".into()));
    let w = Window::of(chrono::Utc::now(), 30);
    let d = f
        .changes(&ChangesRequest {
            since: None,
            known: &known,
            window: w,
        })
        .unwrap();
    assert!(d.full);
    assert_eq!(d.changed.len(), 1);
    assert_eq!(d.removed, vec![RemoteId("gone.ics".into())]);
}

#[test]
fn error_codes_are_stable_and_carry_no_detail() {
    assert_eq!(
        AdapterError::RateLimited {
            retry_after_secs: Some(30)
        }
        .code(),
        "rate_limited"
    );
    assert_eq!(AdapterError::Auth.code(), "auth");
    assert_eq!(AdapterError::Transient("timeout".into()).code(), "timeout");
    assert_eq!(
        AdapterError::SyncTokenInvalid.to_string(),
        "sync_token_invalid"
    );
}
