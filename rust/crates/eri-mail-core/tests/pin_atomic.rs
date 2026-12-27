// SPDX-License-Identifier: MPL-2.0
//! A sender pin is all-or-none across the mailboxes of a person (invented stores): when one mailbox cannot be written, no other
//! mailbox keeps the pin.
mod common;
use common::{master, tmp};
use eri_mail_core::unified::Service;
use eri_mail_core::writer::Writer;
use rusqlite::Connection;

fn pins(dir: &std::path::Path) -> i64 {
    Connection::open(dir.join("meta.db"))
        .unwrap()
        .query_row("SELECT COUNT(*) FROM sender_pref", [], |r| r.get(0))
        .unwrap()
}

#[test]
fn a_locked_mailbox_leaves_no_pin_anywhere() {
    let root = tmp();
    let addr = ["owner@example.test".to_string()];
    let a = Writer::create(&root, &master(), "erin", "box-a", &addr).unwrap();
    let b = Writer::create(&root, &master(), "erin", "box-b", &addr).unwrap();
    let boxes = r#"{"persons": {"erin": [
        {"id":"box-a","label":"A","address":"owner@example.test","provider":"imap"},
        {"id":"box-b","label":"B","address":"owner@example.test","provider":"imap"}]}}"#;
    let svc = Service::new(root.clone(), master(), boxes, Box::new(|| 1_796_112_000)).unwrap();

    // both writable: the pin lands in both
    assert_eq!(
        svc.pin_sender("erin", "shop@example.test", Some("promo"))
            .unwrap(),
        2
    );
    assert_eq!((pins(&a.dir), pins(&b.dir)), (1, 1));
    assert_eq!(
        svc.pin_sender("erin", "shop@example.test", None).unwrap(),
        2
    );
    assert_eq!((pins(&a.dir), pins(&b.dir)), (0, 0));

    // box-b is held by another writer: the pin fails and box-a (opened first) is rolled back
    let hold = Connection::open(b.dir.join("meta.db")).unwrap();
    hold.execute_batch("BEGIN IMMEDIATE").unwrap();
    let err = svc
        .pin_sender("erin", "shop@example.test", Some("promo"))
        .unwrap_err();
    assert_eq!(err.code, "mail.store_unavailable");
    hold.execute_batch("ROLLBACK").unwrap();
    assert_eq!((pins(&a.dir), pins(&b.dir)), (0, 0));
}
