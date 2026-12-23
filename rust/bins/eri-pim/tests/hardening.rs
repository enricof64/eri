// SPDX-License-Identifier: MPL-2.0
//! Contract tests drawn from what other servers get wrong, held to the RFCs (6578 sync, 4791 5.3.4 ETags, 4918 / 7232
//! conditionals), for both address books and calendars: a first synchronisation carries no tombstones, a token that this server never
//! gave is refused with `valid-sync-token`, a truncated answer resumes, the bytes a client sends are the bytes it gets back with the
//! ETag it was given, and the same bytes again change nothing. Invented data. Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_core::etag;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

const NS: &str = "xmlns:D=\"DAV:\" xmlns:C=\"urn:ietf:params:xml:ns:carddav\" xmlns:CAL=\"urn:ietf:params:xml:ns:caldav\"";
const BOOK: &str = "/dav/addressbooks/alice/contacts/";
const CAL: &str = "/dav/calendars/alice/calendar/";

fn card(i: usize) -> Vec<u8> {
    format!("BEGIN:VCARD\r\nVERSION:3.0\r\nUID:h-{i:04}\r\nFN:Person {i}\r\nN:Person;{i};;;\r\nEND:VCARD\r\n").into_bytes()
}

fn event(i: usize) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:h-{i:04}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270301T100000Z\r\nDTEND:20270301T110000Z\r\nSUMMARY:Item {i}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").into_bytes()
}

fn hdr(tok: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header("alice", tok)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

fn sync(token: &str, n: Option<usize>) -> Vec<u8> {
    let limit = n
        .map(|n| format!("<D:limit><D:nresults>{n}</D:nresults></D:limit>"))
        .unwrap_or_default();
    format!("<?xml version=\"1.0\"?><D:sync-collection {NS}><D:sync-token>{token}</D:sync-token><D:sync-level>1</D:sync-level>{limit}<D:prop><D:getetag/></D:prop></D:sync-collection>").into_bytes()
}

fn token_of(body: &str) -> String {
    let i = body.rfind("<D:sync-token>").unwrap() + 14;
    body[i..]
        .split("</D:sync-token>")
        .next()
        .unwrap()
        .to_string()
}

/// (href, status) pairs of a multistatus
fn rows(body: &str) -> Vec<(String, String)> {
    body.split("<D:response>")
        .skip(1)
        .map(|r| {
            let href = r
                .split("<D:href>")
                .nth(1)
                .and_then(|s| s.split("</D:href>").next())
                .unwrap_or("")
                .to_string();
            let status = if r.contains("<D:status>HTTP/1.1 404") {
                "404"
            } else if r.contains("507") {
                "507"
            } else {
                "200"
            };
            (href, status.to_string())
        })
        .filter(|(h, _)| h.ends_with(".vcf") || h.ends_with(".ics") || h.ends_with('/'))
        .collect()
}

struct W {
    db: Db,
    dav: DavRun,
    tok: String,
    book: i64,
    cal: i64,
}

async fn world(page: usize) -> W {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let book = store.default_book("alice").await.unwrap().unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store, page).await;
    W {
        db,
        dav,
        tok,
        book,
        cal,
    }
}

async fn put(
    w: &W,
    path: &str,
    body: &[u8],
    extra: &[(&str, &str)],
) -> (u16, Vec<(String, String)>) {
    let mut h = vec![("Authorization".to_string(), basic_header("alice", &w.tok))];
    for (k, v) in extra {
        h.push((k.to_string(), v.to_string()));
    }
    let (s, hs, _) = raw_http(w.dav.addr, "PUT", path, &h, body).await;
    (s, hs)
}

fn header(hs: &[(String, String)], k: &str) -> Option<String> {
    hs.iter().find(|(n, _)| n == k).map(|(_, v)| v.clone())
}

#[tokio::test(flavor = "multi_thread")]
async fn a_first_synchronisation_carries_no_tombstones_and_the_next_one_does() {
    need_pg!();
    let w = world(1000).await;
    for (coll, ext, mk) in [
        (BOOK, "vcf", card as fn(usize) -> Vec<u8>),
        (CAL, "ics", event as fn(usize) -> Vec<u8>),
    ] {
        for i in 0..5 {
            assert!(
                [201, 204].contains(&put(&w, &format!("{coll}h{i}.{ext}"), &mk(i), &[]).await.0)
            );
        }
        let (s, _, b) = raw_http(w.dav.addr, "REPORT", coll, &hdr(&w.tok), &sync("", None)).await;
        assert_eq!(s, 207);
        let first = String::from_utf8(b).unwrap();
        let mid = token_of(&first);
        for i in 0..2 {
            let (s, _, _) = raw_http(
                w.dav.addr,
                "DELETE",
                &format!("{coll}h{i}.{ext}"),
                &[("Authorization".to_string(), basic_header("alice", &w.tok))],
                b"",
            )
            .await;
            assert_eq!(s, 204);
        }
        // a client with no token, after two deletions: only the three that exist, none as removed (RFC 6578 3.4)
        let (_, _, b) = raw_http(w.dav.addr, "REPORT", coll, &hdr(&w.tok), &sync("", None)).await;
        let fresh = rows(&String::from_utf8(b).unwrap());
        assert_eq!(
            fresh.iter().filter(|(h, _)| h.ends_with(ext)).count(),
            3,
            "{coll}"
        );
        assert!(
            fresh.iter().all(|(_, st)| st != "404"),
            "{coll}: a tombstone on a first sync"
        );
        // the client that had the earlier token hears about the two removals (RFC 6578 3.5)
        let (_, _, b) = raw_http(w.dav.addr, "REPORT", coll, &hdr(&w.tok), &sync(&mid, None)).await;
        let inc = rows(&String::from_utf8(b).unwrap());
        assert_eq!(
            inc.iter().filter(|(_, st)| st == "404").count(),
            2,
            "{coll}"
        );
    }
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_this_server_never_gave_is_refused_for_books_and_calendars_alike() {
    need_pg!();
    let w = world(1000).await;
    put(&w, &format!("{BOOK}a.vcf"), &card(1), &[]).await;
    put(&w, &format!("{CAL}a.ics"), &event(1), &[]).await;
    for (coll, id, prefix) in [
        (BOOK, w.book, "urn:eri-pim:"),
        (CAL, w.cal, "urn:eri-pim:cal"),
    ] {
        for bad in [
            format!("{prefix}{id}:99999"), // from the future (a restore from an older backup)
            format!("{prefix}{id}:-3"),
            format!("{prefix}{id}:abc"),
            format!("{prefix}{}:1", id + 1000), // another collection
            "urn:eri-pim:".to_string(),
            "http://example.test/ns/sync/3".to_string(), // a token of another server's making
            "3".to_string(),
            "garbage".to_string(),
        ] {
            let (s, _, b) =
                raw_http(w.dav.addr, "REPORT", coll, &hdr(&w.tok), &sync(&bad, None)).await;
            let body = String::from_utf8_lossy(&b);
            assert!(
                s == 403 && body.contains("<D:valid-sync-token/>"),
                "{coll} {bad}: {s} {body}"
            );
        }
    }
    // PINNED DEVIATION (DEVIATIONS.md): the cursor inside a continuation token is not authenticated, so a made-up one is accepted and
    // lists the cards after that position. It only ever gives a partial first synchronisation of a collection the caller can read
    // already, and the cursor is compared as text, never used as a path.
    for (coll, id, prefix) in [
        (BOOK, w.book, "urn:eri-pim:"),
        (CAL, w.cal, "urn:eri-pim:cal"),
    ] {
        let forged = format!("{prefix}{id}:0:zzz-made-up");
        let (s, _, _) = raw_http(
            w.dav.addr,
            "REPORT",
            coll,
            &hdr(&w.tok),
            &sync(&forged, None),
        )
        .await;
        assert_eq!(s, 207, "{coll}");
    }
    // an unsupported depth of synchronisation is a plain refusal, never a silent downgrade
    let infinite = format!(
        "<?xml version=\"1.0\"?><D:sync-collection {NS}><D:sync-token/><D:sync-level>infinite</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>"
    );
    let (s, _, _) = raw_http(
        w.dav.addr,
        "REPORT",
        BOOK,
        &hdr(&w.tok),
        infinite.as_bytes(),
    )
    .await;
    assert_eq!(s, 400);
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_truncated_answer_is_a_507_with_a_token_that_resumes_and_nothing_is_lost_or_doubled() {
    need_pg!();
    let w = world(1000).await;
    for i in 0..7 {
        put(&w, &format!("{CAL}c{i}.ics"), &event(i), &[]).await;
    }
    let mut seen = std::collections::BTreeSet::new();
    let mut token = String::new();
    let mut pages = 0;
    loop {
        let (s, _, b) = raw_http(
            w.dav.addr,
            "REPORT",
            CAL,
            &hdr(&w.tok),
            &sync(&token, Some(3)),
        )
        .await;
        assert_eq!(s, 207);
        let body = String::from_utf8(b).unwrap();
        for (h, st) in rows(&body) {
            if h.ends_with(".ics") {
                assert_eq!(st, "200");
                assert!(seen.insert(h.clone()), "{h} twice");
            }
        }
        pages += 1;
        token = token_of(&body);
        if !body.contains("507") {
            break;
        }
        assert!(pages < 10);
    }
    assert_eq!((seen.len(), pages), (7, 3));
    // the token at the end is current: nothing more to say
    let (_, _, b) = raw_http(w.dav.addr, "REPORT", CAL, &hdr(&w.tok), &sync(&token, None)).await;
    assert!(
        rows(&String::from_utf8(b).unwrap())
            .iter()
            .all(|(h, _)| !h.ends_with(".ics"))
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_bytes_sent_are_the_bytes_kept_and_the_etag_is_the_hash_of_them() {
    need_pg!();
    let w = world(1000).await;
    // things a re-serialiser loses: an ordinal in BYDAY, a long folded line, an X- property, a stale DTSTAMP, a lone LF in a value
    // that is escaped, lower-case parameter values, a blank-looking description
    let ugly = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nX-WR-CALNAME:Kept as written\r\nBEGIN:VEVENT\r\nUID:ugly-1\r\nDTSTAMP:19970101T000000Z\r\nDTSTART;TZID=Europe/Berlin:20270301T100000\r\nRRULE:FREQ=MONTHLY;BYDAY=1MO;COUNT=4\r\nSUMMARY:A very long title that is folded by the client at an awkward place so that a naive writer would fold it\r\n  somewhere else and change the bytes\r\nDESCRIPTION:line one\\nline two\r\nX-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE=\"Somewhere\":geo:52.5,13.4\r\nATTENDEE;cn=\"Dora\";partstat=needs-action:mailto:dora@example.test\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n";
    let (s, hs) = put(
        &w,
        &format!("{CAL}ugly.ics"),
        ugly.as_bytes(),
        &[("If-None-Match", "*")],
    )
    .await;
    assert_eq!(s, 201);
    let want = etag(ugly.as_bytes());
    // RFC 4791 5.3.4: a strong ETag in the answer is allowed because what is stored equals what was sent
    assert_eq!(header(&hs, "etag").as_deref(), Some(want.as_str()));
    let (s, hs, body) = raw_http(
        w.dav.addr,
        "GET",
        &format!("{CAL}ugly.ics"),
        &[("Authorization".to_string(), basic_header("alice", &w.tok))],
        b"",
    )
    .await;
    assert_eq!((s, body.as_slice()), (200, ugly.as_bytes()));
    assert_eq!(header(&hs, "etag").as_deref(), Some(want.as_str()));
    // the same ETag on a second read, and a conditional read is a 304
    let cond = vec![
        ("Authorization".to_string(), basic_header("alice", &w.tok)),
        ("If-None-Match".to_string(), want.clone()),
    ];
    assert_eq!(
        raw_http(w.dav.addr, "GET", &format!("{CAL}ugly.ics"), &cond, b"")
            .await
            .0,
        304
    );
    // an existing resource answers 204 to a PUT, a wrong If-Match is 412, a create over it with If-None-Match: * is 412
    assert_eq!(
        put(
            &w,
            &format!("{CAL}ugly.ics"),
            ugly.as_bytes(),
            &[("If-Match", &want)]
        )
        .await
        .0,
        204
    );
    assert_eq!(
        put(
            &w,
            &format!("{CAL}ugly.ics"),
            ugly.as_bytes(),
            &[("If-Match", "\"nope\"")]
        )
        .await
        .0,
        412
    );
    assert_eq!(
        put(
            &w,
            &format!("{CAL}ugly.ics"),
            ugly.as_bytes(),
            &[("If-None-Match", "*")]
        )
        .await
        .0,
        412
    );
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_same_bytes_again_change_nothing_and_tell_nobody_to_download_again() {
    need_pg!();
    let w = world(1000).await;
    for (coll, ext, bytes) in [(BOOK, "vcf", card(1)), (CAL, "ics", event(1))] {
        let path = format!("{coll}same.{ext}");
        let (s, hs) = put(&w, &path, &bytes, &[]).await;
        assert_eq!(s, 201);
        let e1 = header(&hs, "etag").unwrap();
        let (_, _, b) = raw_http(w.dav.addr, "REPORT", coll, &hdr(&w.tok), &sync("", None)).await;
        let token = token_of(&String::from_utf8(b).unwrap());
        // a device that uploads what the server already holds, three times
        for _ in 0..3 {
            let (s, hs) = put(&w, &path, &bytes, &[]).await;
            assert_eq!(s, 204);
            assert_eq!(header(&hs, "etag").unwrap(), e1);
        }
        let (_, _, b) = raw_http(
            w.dav.addr,
            "REPORT",
            coll,
            &hdr(&w.tok),
            &sync(&token, None),
        )
        .await;
        let body = String::from_utf8(b).unwrap();
        assert!(
            rows(&body).iter().all(|(h, _)| !h.ends_with(ext)),
            "{coll}: an unchanged PUT shows up as a change"
        );
        assert_eq!(
            token_of(&body),
            token,
            "{coll}: an unchanged PUT moved the token"
        );
    }
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_derived_birthday_has_the_same_identity_every_time_and_goes_when_its_source_does() {
    need_pg!();
    let w = world(1000).await;
    let api = start(w.db.store(), true, None).await;
    let bd = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:bd-1\r\nFN:Dora Fixture\r\nN:Fixture;Dora;;;\r\nBDAY:19900314\r\nEND:VCARD\r\n";
    assert_eq!(
        put(&w, &format!("{BOOK}bd.vcf"), bd.as_bytes(), &[])
            .await
            .0,
        201
    );
    let q = "/v1/calendar/events?user_id=alice&start=2027-03-01&end=2027-03-31&calendar=Birthdays%20(from%20contacts)";
    let (_, a) = json_http(api.addr, "GET", q, &[("x-eri-person", "alice")], None).await;
    tokio::time::sleep(std::time::Duration::from_millis(1100)).await;
    let (_, b) = json_http(api.addr, "GET", q, &[("x-eri-person", "alice")], None).await;
    assert_eq!(a, b, "two reads of the derived calendar differ");
    assert_eq!(a["events"].as_array().map(Vec::len), Some(1), "{a}");
    // the source changes: the derived event goes
    let no_bd = bd.replace("BDAY:19900314\r\n", "");
    assert_eq!(
        put(&w, &format!("{BOOK}bd.vcf"), no_bd.as_bytes(), &[])
            .await
            .0,
        204
    );
    let (_, c) = json_http(api.addr, "GET", q, &[("x-eri-person", "alice")], None).await;
    assert_eq!(c["events"].as_array().map(Vec::len), Some(0), "{c}");
    w.db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn the_changes_and_the_token_of_a_sync_answer_come_from_one_snapshot() {
    need_pg!();
    let w = world(1000).await;
    let store = w.db.store();
    let writer = {
        let (store, cal) = (store.clone(), w.cal);
        tokio::spawn(async move {
            for i in 0..150 {
                store
                    .put_object(
                        cal,
                        &format!("s{i}.ics"),
                        &event(i),
                        &eri_pim_store::dav::Cond::default(),
                        "t",
                    )
                    .await
                    .unwrap();
            }
        })
    };
    // while it writes, no answer may list a change that is newer than the token it carries (the client would never hear of it again,
    // or hear of it twice, depending on which way round it went wrong)
    let mut looked = 0;
    while !writer.is_finished() || looked < 20 {
        let v = store.sync_view("calendar", w.cal, Some(0)).await.unwrap();
        assert!(
            v.changes.iter().all(|c| c.seq <= v.head),
            "a change newer than the token"
        );
        looked += 1;
    }
    writer.await.unwrap();
    w.db.drop().await;
}
