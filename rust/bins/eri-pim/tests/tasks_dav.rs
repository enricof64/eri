// SPDX-License-Identifier: MPL-2.0
//! Tasks over CalDAV the way a task client uses them: per-list collections, create / update / complete with `If-Match`, open-task
//! queries, the RFC 4791 time-range rule, sub-tasks, a recurring task with one occurrence done, `sync-collection` with tombstones,
//! and the plain-file mirror with a rebuild. Invented data. Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_server::mirror_writer;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn h(person: &str, token: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header(person, token)),
        (
            "Content-Type".into(),
            "application/xml; charset=utf-8".into(),
        ),
    ]
}

fn ics_h(person: &str, token: &str, extra: &[(&str, &str)]) -> Vec<(String, String)> {
    let mut v = vec![
        ("Authorization".to_string(), basic_header(person, token)),
        (
            "Content-Type".to_string(),
            "text/calendar; charset=utf-8".to_string(),
        ),
    ];
    for (k, x) in extra {
        v.push((k.to_string(), x.to_string()));
    }
    v
}

fn todo(uid: &str, lines: &[&str]) -> Vec<u8> {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VTODO\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nCREATED:20261201T000000Z\r\n"
    );
    for l in lines {
        s.push_str(l);
        s.push_str("\r\n");
    }
    s.push_str("END:VTODO\r\nEND:VCALENDAR\r\n");
    s.into_bytes()
}

fn hrefs(body: &[u8]) -> Vec<String> {
    let t = String::from_utf8_lossy(body).to_string();
    let mut out = Vec::new();
    let mut rest = t.as_str();
    while let Some(i) = rest.find("<D:href>") {
        let r = &rest[i + 8..];
        let j = r.find("</D:href>").unwrap();
        out.push(r[..j].rsplit('/').next().unwrap().to_string());
        rest = &r[j..];
    }
    out
}

fn query(extra_filter: &str, range: Option<(&str, &str)>) -> Vec<u8> {
    let tr = range.map_or(String::new(), |(a, b)| {
        format!("<c:time-range start=\"{a}\" end=\"{b}\"/>")
    });
    format!("<?xml version=\"1.0\"?><c:calendar-query xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><d:getetag/></d:prop><c:filter><c:comp-filter name=\"VCALENDAR\"><c:comp-filter name=\"VTODO\">{tr}{extra_filter}</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>").into_bytes()
}

fn sync(token: &str) -> Vec<u8> {
    format!("<?xml version=\"1.0\"?><d:sync-collection xmlns:d=\"DAV:\"><d:sync-token>{token}</d:sync-token><d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop></d:sync-collection>").into_bytes()
}

fn token_of(body: &[u8]) -> String {
    let t = String::from_utf8_lossy(body).to_string();
    let i = t.find("<D:sync-token>").unwrap() + 14;
    t[i..i + t[i..].find("</D:sync-token>").unwrap()].to_string()
}

const LIST: &str = "/dav/calendars/alice/groceries/";

async fn world() -> (Db, eri_pim_store::Store, DavRun, String) {
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let (_, tok) = make_token(&store, "alice", "tasks-app").await;
    let dav = start_dav(store.clone(), 1000).await;
    // a list of its own, as a reminder app makes one
    let mk = "<?xml version=\"1.0\"?><C:mkcalendar xmlns:D=\"DAV:\" xmlns:C=\"urn:ietf:params:xml:ns:caldav\"><D:set><D:prop><D:displayname>Groceries</D:displayname><C:supported-calendar-component-set><C:comp name=\"VTODO\"/></C:supported-calendar-component-set></D:prop></D:set></C:mkcalendar>";
    let (s, _, _) = raw_http(
        dav.addr,
        "MKCALENDAR",
        LIST,
        &h("alice", &tok),
        mk.as_bytes(),
    )
    .await;
    assert_eq!(s, 201);
    (db, store, dav, tok)
}

#[tokio::test(flavor = "multi_thread")]
async fn a_task_client_session_on_its_own_list() {
    need_pg!();
    let (db, _store, dav, tok) = world().await;
    let put = |name: &str, body: Vec<u8>, extra: Vec<(&'static str, String)>| {
        let name = name.to_string();
        let tok = tok.clone();
        let addr = dav.addr;
        async move {
            let ex: Vec<(&str, &str)> = extra.iter().map(|(k, v)| (*k, v.as_str())).collect();
            let (s, hs, _) = raw_http(
                addr,
                "PUT",
                &format!("{LIST}{name}"),
                &ics_h("alice", &tok, &ex),
                &body,
            )
            .await;
            (
                s,
                hs.iter()
                    .find(|(k, _)| k == "etag")
                    .map(|(_, v)| v.clone())
                    .unwrap_or_default(),
            )
        }
    };
    let rep = |body: Vec<u8>, list: &'static str| {
        let tok = tok.clone();
        let addr = dav.addr;
        async move {
            let (s, _, b) = raw_http(addr, "REPORT", list, &h("alice", &tok), &body).await;
            (s, b)
        }
    };
    // the list says what it holds; an event does not go in, a task does not go in the calendar
    let (s, _, b) = raw_http(dav.addr, "PROPFIND", LIST, &[&h("alice", &tok)[..], &[("Depth".to_string(), "0".to_string())]].concat(),
        b"<?xml version=\"1.0\"?><d:propfind xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><c:supported-calendar-component-set/><d:displayname/></d:prop></d:propfind>").await;
    let t = String::from_utf8_lossy(&b).to_string();
    assert!(
        s == 207
            && t.contains("name=\"VTODO\"")
            && !t.contains("name=\"VEVENT\"")
            && t.contains("Groceries"),
        "{t}"
    );
    let ev = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:e1\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270110T100000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n".to_vec();
    assert_eq!(put("e1.ics", ev, vec![]).await.0, 403);
    let (s, _, _) = raw_http(
        dav.addr,
        "PUT",
        "/dav/calendars/alice/calendar/t.ics",
        &ics_h("alice", &tok, &[]),
        &todo("in-calendar", &["SUMMARY:x"]),
    )
    .await;
    assert_eq!(s, 403);
    // the first sync of the list: empty, with a token
    let (s, b) = rep(sync(""), LIST).await;
    assert_eq!(s, 207);
    let t0 = token_of(&b);
    // create: a parent with two sub-tasks, an open task due in the window, a task that was done last month, a task with no dates,
    // and a weekly one
    let ok = |r: (u16, String)| {
        assert_eq!(r.0, 201);
        r.1
    };
    ok(put(
        "milk.ics",
        todo(
            "milk",
            &[
                "SUMMARY:Buy milk",
                "DUE:20270110T120000Z",
                "PRIORITY:1",
                "STATUS:NEEDS-ACTION",
            ],
        ),
        vec![("If-None-Match", "*".into())],
    )
    .await);
    ok(put(
        "party.ics",
        todo(
            "party",
            &[
                "SUMMARY:Party shopping",
                "DTSTART:20270105T000000Z",
                "DUE:20270120T000000Z",
            ],
        ),
        vec![],
    )
    .await);
    ok(put(
        "cake.ics",
        todo(
            "cake",
            &["SUMMARY:Cake", "RELATED-TO:party", "STATUS:NEEDS-ACTION"],
        ),
        vec![],
    )
    .await);
    ok(put(
        "balloons.ics",
        todo(
            "balloons",
            &["SUMMARY:Balloons", "RELATED-TO;RELTYPE=PARENT:party"],
        ),
        vec![],
    )
    .await);
    ok(put(
        "old.ics",
        todo(
            "old",
            &[
                "SUMMARY:Old",
                "STATUS:COMPLETED",
                "COMPLETED:20261215T100000Z",
                "PERCENT-COMPLETE:100",
            ],
        ),
        vec![],
    )
    .await);
    ok(put("someday.ics", todo("someday", &["SUMMARY:Someday"]), vec![]).await);
    ok(put(
        "plants.ics",
        todo(
            "plants",
            &[
                "SUMMARY:Water the plants",
                "DTSTART:20261201T090000Z",
                "DUE:20261201T100000Z",
                "RRULE:FREQ=WEEKLY;BYDAY=TU",
            ],
        ),
        vec![],
    )
    .await);
    // a task no client would send on purpose is refused, and nothing is stored for it
    assert_eq!(
        put(
            "bad.ics",
            todo("bad", &["DUE:20270110T120000Z", "DURATION:PT1H"]),
            vec![]
        )
        .await
        .0,
        403
    );
    assert_eq!(
        put("self.ics", todo("self", &["RELATED-TO:self"]), vec![])
            .await
            .0,
        403
    );
    // the open tasks: COMPLETED is not defined
    let open = query(
        "<c:prop-filter name=\"COMPLETED\"><c:is-not-defined/></c:prop-filter>",
        None,
    );
    let (s, b) = rep(open.clone(), LIST).await;
    let mut got = hrefs(&b);
    got.sort();
    assert_eq!(s, 207);
    assert_eq!(
        got,
        vec![
            "balloons.ics",
            "cake.ics",
            "milk.ics",
            "party.ics",
            "plants.ics",
            "someday.ics"
        ],
        "open tasks"
    );
    // the sub-tasks of the party, by the parent they name
    let (_, b) = rep(query("<c:prop-filter name=\"RELATED-TO\"><c:text-match collation=\"i;octet\">party</c:text-match></c:prop-filter>", None), LIST).await;
    let mut got = hrefs(&b);
    got.sort();
    assert_eq!(got, vec!["balloons.ics", "cake.ics"]);
    // Tuesday 12 January: the weekly task has an occurrence, and so does the party (DTSTART to DUE spans it); the milk (due the
    // 10th) and the one done in December do not
    let (_, b) = rep(
        query("", Some(("20270112T000000Z", "20270113T000000Z"))),
        LIST,
    )
    .await;
    let mut got = hrefs(&b);
    got.sort();
    // (a task with only a CREATED date is inside every range after it: RFC 4791 9.9)
    assert_eq!(
        got,
        vec![
            "balloons.ics",
            "cake.ics",
            "party.ics",
            "plants.ics",
            "someday.ics"
        ],
        "the 12th: {got:?}"
    );
    // the 10th: the milk (DUE alone), the party, the undated task; the one done in December is not there
    let (_, b) = rep(
        query("", Some(("20270110T000000Z", "20270111T000000Z"))),
        LIST,
    )
    .await;
    let mut got = hrefs(&b);
    got.sort();
    assert_eq!(
        got,
        vec![
            "balloons.ics",
            "cake.ics",
            "milk.ics",
            "party.ics",
            "someday.ics"
        ],
        "the 10th: {got:?}"
    );
    // December: the completed one, by its COMPLETED date
    let (_, b) = rep(
        query("", Some(("20261215T000000Z", "20261216T000000Z"))),
        LIST,
    )
    .await;
    assert!(hrefs(&b).contains(&"old.ics".to_string()));
    // complete the milk with If-Match: 204, and it leaves the open list
    let (_, hs, _) = raw_http(
        dav.addr,
        "GET",
        &format!("{LIST}milk.ics"),
        &ics_h("alice", &tok, &[]),
        b"",
    )
    .await;
    let etag = hs.iter().find(|(k, _)| k == "etag").unwrap().1.clone();
    let done = todo(
        "milk",
        &[
            "SUMMARY:Buy milk",
            "DUE:20270110T120000Z",
            "PRIORITY:1",
            "STATUS:COMPLETED",
            "COMPLETED:20270110T090000Z",
            "PERCENT-COMPLETE:100",
        ],
    );
    assert_eq!(
        put("milk.ics", done.clone(), vec![("If-Match", etag.clone())])
            .await
            .0,
        204
    );
    // the same etag again is stale: 412
    assert_eq!(
        put("milk.ics", done.clone(), vec![("If-Match", etag)])
            .await
            .0,
        412
    );
    let (_, b) = rep(open, LIST).await;
    assert!(!hrefs(&b).contains(&"milk.ics".to_string()));
    // the bytes are the client's own
    let (_, _, b) = raw_http(
        dav.addr,
        "GET",
        &format!("{LIST}milk.ics"),
        &ics_h("alice", &tok, &[]),
        b"",
    )
    .await;
    assert_eq!(b, done);
    // one occurrence of the weekly task done: an override, the series stays; the 12th is still found, the 19th too
    let override_ = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VTODO\r\nUID:plants\r\nDTSTAMP:20261201T000000Z\r\nCREATED:20261201T000000Z\r\nSUMMARY:Water the plants\r\nDTSTART:20261201T090000Z\r\nDUE:20261201T100000Z\r\nRRULE:FREQ=WEEKLY;BYDAY=TU\r\nEND:VTODO\r\nBEGIN:VTODO\r\nUID:plants\r\nDTSTAMP:20270112T090000Z\r\nRECURRENCE-ID:20270112T090000Z\r\nSUMMARY:Water the plants\r\nDTSTART:20270112T090000Z\r\nDUE:20270112T100000Z\r\nSTATUS:COMPLETED\r\nCOMPLETED:20270112T093000Z\r\nEND:VTODO\r\nEND:VCALENDAR\r\n".to_vec();
    assert_eq!(put("plants.ics", override_, vec![]).await.0, 204);
    let (_, b) = rep(
        query("", Some(("20270119T000000Z", "20270120T000000Z"))),
        LIST,
    )
    .await;
    assert!(hrefs(&b).contains(&"plants.ics".to_string()));
    // delete one: the sync says what changed since the first token, and the deleted one as a 404
    let (s, _, _) = raw_http(
        dav.addr,
        "DELETE",
        &format!("{LIST}someday.ics"),
        &ics_h("alice", &tok, &[]),
        b"",
    )
    .await;
    assert_eq!(s, 204);
    let (s, b) = rep(sync(&t0), LIST).await;
    let t = String::from_utf8_lossy(&b).to_string();
    assert_eq!(s, 207);
    assert!(t.contains("milk.ics") && t.contains("plants.ics") && t.contains("cake.ics"));
    assert!(
        t.contains("someday.ics") && t.contains("404"),
        "the deleted task is a tombstone: {t}"
    );
    assert!(!t.contains("bad.ics") && !t.contains("self.ics"));
    // another list is not touched by any of it
    let (s, b) = rep(sync(""), "/dav/calendars/alice/tasks/").await;
    assert_eq!(s, 207);
    assert!(
        hrefs(&b)
            .iter()
            .all(|x| x.ends_with('/') || x.is_empty() || !x.ends_with(".ics"))
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn lists_and_subtasks_survive_the_plain_files_and_a_rebuild() {
    need_pg!();
    let (db, store, dav, tok) = world().await;
    for (name, body) in [
        (
            "party.ics",
            todo("party", &["SUMMARY:Party", "DUE:20270120T000000Z"]),
        ),
        (
            "cake.ics",
            todo(
                "cake",
                &[
                    "SUMMARY:Cake, with \\\\ and ; and \\n",
                    "RELATED-TO:party",
                    "PRIORITY:3",
                ],
            ),
        ),
        (
            "plants.ics",
            todo(
                "plants",
                &[
                    "DTSTART:20261201T090000Z",
                    "DUE:20261201T100000Z",
                    "RRULE:FREQ=WEEKLY;BYDAY=TU",
                ],
            ),
        ),
    ] {
        let (s, _, _) = raw_http(
            dav.addr,
            "PUT",
            &format!("{LIST}{name}"),
            &ics_h("alice", &tok, &[]),
            &body,
        )
        .await;
        assert_eq!(s, 201);
    }
    let dir = std::env::temp_dir().join(format!("eri-pim-tasks-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        mirror_writer::sync_once(&store, &dir, &dav.app.mirror, true)
            .await
            .unwrap()
    );
    // one .ics per task, as sent, in a folder per list; the list's own file for everything in it
    assert_eq!(
        std::fs::read(dir.join("calendars/alice/groceries/cake.ics")).unwrap(),
        todo(
            "cake",
            &[
                "SUMMARY:Cake, with \\\\ and ; and \\n",
                "RELATED-TO:party",
                "PRIORITY:3"
            ]
        )
    );
    let all =
        String::from_utf8(std::fs::read(dir.join("calendars/alice/groceries/_all.ics")).unwrap())
            .unwrap();
    assert_eq!(all.matches("BEGIN:VTODO").count(), 3);
    // a database lost: rebuilt from the files alone
    let fresh = Db::new(true).await;
    let files = mirror::read_dir(&dir).unwrap();
    let out = eri_pim_server::admin::rebuild(&fresh.store(), &files, false, false)
        .await
        .unwrap();
    assert!(!out.needs_attention, "{:?}", out.report_lines);
    let dav2 = start_dav(fresh.store(), 1000).await;
    let (_, tok2) = make_token(&fresh.store(), "alice", "tasks-app").await;
    // the list exists with its kind, and answers the same queries
    let (_, _, b) = raw_http(dav2.addr, "PROPFIND", LIST, &[&h("alice", &tok2)[..], &[("Depth".to_string(), "0".to_string())]].concat(),
        b"<?xml version=\"1.0\"?><d:propfind xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:caldav\"><d:prop><c:supported-calendar-component-set/></d:prop></d:propfind>").await;
    assert!(String::from_utf8_lossy(&b).contains("name=\"VTODO\""));
    let q = query(
        "<c:prop-filter name=\"RELATED-TO\"><c:text-match>party</c:text-match></c:prop-filter>",
        None,
    );
    let (_, _, b1) = raw_http(dav.addr, "REPORT", LIST, &h("alice", &tok), &q).await;
    let (_, _, b2) = raw_http(dav2.addr, "REPORT", LIST, &h("alice", &tok2), &q).await;
    assert_eq!(hrefs(&b1), hrefs(&b2));
    assert_eq!(hrefs(&b2), vec!["cake.ics"]);
    let (_, _, b) = raw_http(
        dav2.addr,
        "REPORT",
        LIST,
        &h("alice", &tok2),
        &query("", Some(("20270112T000000Z", "20270113T000000Z"))),
    )
    .await;
    assert!(
        hrefs(&b).contains(&"plants.ics".to_string()),
        "the weekly task still has its Tuesday"
    );
    let _ = std::fs::remove_dir_all(&dir);
    fresh.drop().await;
    db.drop().await;
}
