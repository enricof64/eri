// SPDX-License-Identifier: MPL-2.0
//! `PROPPATCH` of a calendar is all or nothing (RFC 4918 9.2): a property that cannot be changed is refused with its own status
//! and every other property of the request is `424 Failed Dependency`, nothing applied. Invented data. Needs `ERI_PIM_TEST_DSN`.

mod common;
use common::*;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const CAL: &str = "/dav/calendars/alice/calendar/";
const NS: &str = "xmlns:D=\"DAV:\" xmlns:A=\"http://apple.com/ns/ical/\" xmlns:CAL=\"urn:ietf:params:xml:ns:caldav\"";

fn update(set: &str, remove: &str) -> Vec<u8> {
    let rm = if remove.is_empty() {
        String::new()
    } else {
        format!("<D:remove><D:prop>{remove}</D:prop></D:remove>")
    };
    format!("<?xml version=\"1.0\"?><D:propertyupdate {NS}><D:set><D:prop>{set}</D:prop></D:set>{rm}</D:propertyupdate>").into_bytes()
}

async fn world() -> (Db, DavRun, Vec<(String, String)>, i64) {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store, 1000).await;
    let h = vec![
        ("Authorization".to_string(), basic_header("alice", &tok)),
        ("Content-Type".to_string(), "application/xml".to_string()),
    ];
    (db, dav, h, cal)
}

async fn props(db: &Db, cal: i64) -> (String, Option<String>, i32) {
    let r = db
        .admin
        .query_one(
            "SELECT display_name, color, sort_order FROM pim.calendar WHERE id = $1",
            &[&cal],
        )
        .await
        .unwrap();
    (r.get(0), r.get(1), r.get(2))
}

#[tokio::test(flavor = "multi_thread")]
async fn a_good_update_is_applied_and_said_200() {
    need_pg!();
    let (db, dav, h, cal) = world().await;
    let (s, _, b) = raw_http(
        dav.addr,
        "PROPPATCH",
        CAL,
        &h,
        &update("<D:displayname>Work</D:displayname><A:calendar-color>#336699</A:calendar-color><A:calendar-order>4</A:calendar-order>", ""),
    )
    .await;
    let body = String::from_utf8(b).unwrap();
    assert_eq!(s, 207, "{body}");
    assert!(
        body.contains("200 OK") && !body.contains("424") && !body.contains("403"),
        "{body}"
    );
    assert_eq!(
        props(&db, cal).await,
        ("Work".into(), Some("#336699".into()), 4)
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn one_property_that_fails_makes_the_others_424_and_nothing_changes() {
    need_pg!();
    let (db, dav, h, cal) = world().await;
    let before = props(&db, cal).await;
    // a protected property (resourcetype), a property the server does not store, a bad order, a bad colour
    for (set, remove, code, named) in [
        (
            "<D:displayname>New</D:displayname><D:resourcetype/>",
            "",
            "403",
            "resourcetype",
        ),
        (
            "<D:displayname>New</D:displayname><CAL:calendar-description>x</CAL:calendar-description>",
            "",
            "403",
            "calendar-description",
        ),
        (
            "<D:displayname>New</D:displayname><A:calendar-order>first</A:calendar-order>",
            "",
            "409",
            "calendar-order",
        ),
        (
            "<D:displayname>New</D:displayname><A:calendar-color>blue</A:calendar-color>",
            "",
            "409",
            "calendar-color",
        ),
        (
            "<D:displayname>New</D:displayname>",
            "<A:calendar-color/>",
            "403",
            "calendar-color",
        ),
        ("<D:displayname></D:displayname>", "", "409", "displayname"),
    ] {
        let (s, _, b) = raw_http(dav.addr, "PROPPATCH", CAL, &h, &update(set, remove)).await;
        let body = String::from_utf8(b).unwrap();
        assert_eq!(s, 207, "{body}");
        assert!(body.contains(&format!("HTTP/1.1 {code}")), "{set} {body}");
        assert!(body.contains(named), "{body}");
        assert!(
            !body.contains("200 OK"),
            "a refused update must not say 200: {body}"
        );
        // the property that was fine is a dependency of the failed one (except when it is the one that failed)
        if named != "displayname" {
            assert!(body.contains("HTTP/1.1 424"), "{set} {body}");
        }
        assert_eq!(props(&db, cal).await, before, "{set}: nothing may change");
    }
    // an update that names nothing
    let (s, _, _) = raw_http(
        dav.addr,
        "PROPPATCH",
        CAL,
        &h,
        b"<?xml version=\"1.0\"?><D:propertyupdate xmlns:D=\"DAV:\"/>",
    )
    .await;
    assert_eq!(s, 400);
    db.drop().await;
}
