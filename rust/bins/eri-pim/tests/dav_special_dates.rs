// SPDX-License-Identifier: MPL-2.0
//! The special-dates calendar through the CalDAV listener (invented data). Needs `ERI_PIM_TEST_DSN`; skipped without it.
//!
//! A device sees the calendar in its home, reads the exact derived bytes, can change nothing (`PUT`, `DELETE`, `PROPPATCH`,
//! `MKCALENDAR` all `403`), never reaches another person's copy, and learns through `sync-collection` that a hidden person's
//! dates are gone.
mod common;

use common::*;
use eri_pim_dates::{SLUG, reconcile};
use eri_pim_server::admin;

fn auth_h(person: &str, token: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header(person, token)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

async fn seed(db: &Db) {
    db.admin
        .batch_execute(
            "INSERT INTO pim.person (id, owner_scope, kind, display_name_idx) OVERRIDING SYSTEM VALUE VALUES
               (1, 'alice', 'external', 'Carol Example'), (2, 'alice', 'external', 'Dan Example'), (3, 'bob', 'external', 'Erin Example');
             INSERT INTO pim.addressbook (id, owner_scope, slug, display_name) OVERRIDING SYSTEM VALUE VALUES (1, 'alice', 'contacts', 'Contacts'), (2, 'bob', 'contacts', 'Contacts');
             INSERT INTO pim.card (book_id, person_id, uid, href, raw, etag, vcard_version, fn) VALUES
               (1, 1, 'u1', 'u1.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Carol Example\\r\\nBDAY:--0602\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e1', '4.0', 'Carol Example'),
               (1, 2, 'u2', 'u2.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Dan Example\\r\\nBDAY:--1130\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e2', '4.0', 'Dan Example'),
               (2, 3, 'u3', 'u3.vcf', convert_to(E'BEGIN:VCARD\\r\\nVERSION:4.0\\r\\nFN:Erin Example\\r\\nBDAY:--0101\\r\\nEND:VCARD\\r\\n', 'UTF8'), 'e3', '4.0', 'Erin Example');",
        )
        .await
        .unwrap();
}

fn sync_body(token: &str) -> String {
    format!(
        "<?xml version=\"1.0\"?><D:sync-collection xmlns:D=\"DAV:\"><D:sync-token>{token}</D:sync-token><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>"
    )
}

fn token_of(xml: &str) -> String {
    let i = xml.rfind("<D:sync-token>").unwrap() + 14;
    xml[i..]
        .split("</D:sync-token>")
        .next()
        .unwrap()
        .to_string()
}

#[tokio::test(flavor = "multi_thread")]
async fn a_device_reads_the_calendar_and_cannot_change_it() {
    if base_dsn().is_none() {
        eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
        return;
    }
    let db = Db::new(true).await;
    let store = db.store();
    seed(&db).await;
    reconcile(&admin::pool(&db.dsn, 2).unwrap()).await.unwrap();
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let (_, bob_tok) = make_token(&store, "bob", "phone").await;
    let dav = start_dav(store.clone(), 25).await;
    let h = auth_h("alice", &tok);
    let cal = format!("/dav/calendars/alice/{SLUG}/");
    let obj = format!("{cal}birthday-1.ics");

    // the home lists it
    let (s, _, b) = raw_http(dav.addr, "PROPFIND", "/dav/calendars/alice/", &[("Depth".into(), "1".into())].into_iter().chain(h.clone()).collect::<Vec<_>>(), b"<?xml version=\"1.0\"?><D:propfind xmlns:D=\"DAV:\"><D:prop><D:displayname/></D:prop></D:propfind>").await;
    assert_eq!(s, 207);
    let t = String::from_utf8(b).unwrap();
    assert!(t.contains(&cal), "{t}");
    assert!(t.contains("Birthdays and special dates"));

    // GET gives the exact derived bytes
    let stored: Vec<u8> = db
        .admin
        .query_one(
            "SELECT raw FROM pim.cal_object WHERE href = 'birthday-1.ics'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let (s, _, b) = raw_http(dav.addr, "GET", &obj, &h, b"").await;
    assert_eq!(s, 200);
    assert_eq!(b, stored);
    let text = String::from_utf8(b).unwrap();
    assert!(text.contains("SUMMARY:Birthday: Carol Example") && !text.contains("ATTENDEE"));

    // nothing can be changed
    let ev = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:x\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261224T090000Z\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    assert_eq!(
        raw_http(dav.addr, "PUT", &obj, &h, ev.as_bytes()).await.0,
        403
    );
    assert_eq!(
        raw_http(dav.addr, "PUT", &format!("{cal}new.ics"), &h, ev.as_bytes())
            .await
            .0,
        403
    );
    assert_eq!(raw_http(dav.addr, "DELETE", &obj, &h, b"").await.0, 403);
    assert_eq!(raw_http(dav.addr, "MKCALENDAR", &cal, &h, b"").await.0, 403);
    assert_eq!(raw_http(dav.addr, "PROPPATCH", &cal, &h, b"<?xml version=\"1.0\"?><D:propertyupdate xmlns:D=\"DAV:\"><D:set><D:prop><D:displayname>Mine</D:displayname></D:prop></D:set></D:propertyupdate>").await.0, 403);
    let n: i64 = db
        .admin
        .query_one("SELECT count(*) FROM pim.cal_object", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(n, 3, "nothing was added or removed");

    // another person never reaches it
    let hb = auth_h("bob", &bob_tok);
    let (s, _, _) = raw_http(dav.addr, "GET", &obj, &hb, b"").await;
    assert!(s == 403 || s == 404, "{s}");

    // sync-collection: a hidden person's dates leave with a tombstone
    let (s, _, b) = raw_http(dav.addr, "REPORT", &cal, &h, sync_body("").as_bytes()).await;
    assert_eq!(s, 207);
    let t = String::from_utf8(b).unwrap();
    assert_eq!(t.matches(".ics</D:href>").count(), 2);
    let token = token_of(&t);
    db.admin
        .batch_execute("INSERT INTO pim.person_tag (person_id, tag) VALUES (1, 'hide-dates')")
        .await
        .unwrap();
    reconcile(&admin::pool(&db.dsn, 2).unwrap()).await.unwrap();
    let (s, _, b) = raw_http(dav.addr, "REPORT", &cal, &h, sync_body(&token).as_bytes()).await;
    assert_eq!(s, 207);
    let t = String::from_utf8(b).unwrap();
    assert!(t.contains("birthday-1.ics") && t.contains("404"), "{t}");
    assert!(
        !t.contains("birthday-2.ics"),
        "the other person's date did not move"
    );
    assert_eq!(raw_http(dav.addr, "GET", &obj, &h, b"").await.0, 404);
    db.drop().await;
}
