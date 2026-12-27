// SPDX-License-Identifier: MPL-2.0
//! Calendars and tasks beyond the request patterns: paging a long calendar, recurrence exceptions that survive the plain-file
//! mirror and a rebuild, ONE source of birthdays, and attendees as data on every write path.
//! Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_server::mirror_writer;
use eri_pim_store::dav::Cond;
use serde_json::{Value, json};

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn corpus(name: &str) -> Vec<u8> {
    std::fs::read(
        repo_root()
            .join("rust/crates/eri-pim-core/tests/corpus")
            .join(name),
    )
    .unwrap()
}

fn auth_h(person: &str, token: &str) -> Vec<(String, String)> {
    vec![
        ("Authorization".into(), basic_header(person, token)),
        ("Content-Type".into(), "application/xml".into()),
    ]
}

fn event(i: usize) -> Vec<u8> {
    format!("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:bulk-{i:04}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261224T090000Z\r\nDTEND:20261224T100000Z\r\nSUMMARY:Item {i}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n").into_bytes()
}

async fn events(addr: std::net::SocketAddr, who: &str, q: &str) -> Value {
    json_http(
        addr,
        "GET",
        &format!("/v1/calendar/events?{q}"),
        &[("x-eri-person", who)],
        None,
    )
    .await
    .1
}

#[tokio::test(flavor = "multi_thread")]
async fn a_long_calendar_is_paged_and_resumable() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap();
    let (_, tok) = make_token(&store, "alice", "phone").await;
    for i in 0..60 {
        store
            .put_object(
                cal.id,
                &format!("b-{i:04}.ics"),
                &event(i),
                &Cond::default(),
                "t",
            )
            .await
            .unwrap();
    }
    let dav = start_dav(store.clone(), 25).await;
    let h = auth_h("alice", &tok);
    let body = |t: &str| {
        format!(
            "<?xml version=\"1.0\"?><D:sync-collection xmlns:D=\"DAV:\"><D:sync-token>{t}</D:sync-token><D:sync-level>1</D:sync-level><D:prop><D:getetag/></D:prop></D:sync-collection>"
        )
    };
    let (mut token, mut seen, mut pages) = (String::new(), 0, 0);
    loop {
        let (s, _, b) = raw_http(
            dav.addr,
            "REPORT",
            "/dav/calendars/alice/calendar/",
            &h,
            body(&token).as_bytes(),
        )
        .await;
        assert_eq!(s, 207);
        let t = String::from_utf8(b).unwrap();
        seen += t.matches(".ics</D:href>").count();
        let i = t.rfind("<D:sync-token>").unwrap() + 14;
        token = t[i..].split("</D:sync-token>").next().unwrap().to_string();
        pages += 1;
        if !t.contains("507 Insufficient Storage") || pages > 6 {
            break;
        }
    }
    assert_eq!((pages, seen), (3, 60));
    // a change after the last page comes back alone
    store
        .put_object(cal.id, "b-0003.ics", &event(1003), &Cond::default(), "t")
        .await
        .unwrap();
    let (_, _, b) = raw_http(
        dav.addr,
        "REPORT",
        "/dav/calendars/alice/calendar/",
        &h,
        body(&token).as_bytes(),
    )
    .await;
    assert_eq!(
        String::from_utf8(b)
            .unwrap()
            .matches(".ics</D:href>")
            .count(),
        1
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn recurrence_exceptions_survive_the_mirror_and_a_rebuild() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store.clone(), 1000).await;
    let api = start(store.clone(), true, None).await;
    db.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.ok();
    let weekly = corpus("ev_weekly_exceptions.ics");
    let (s, _, _) = raw_http(
        dav.addr,
        "PUT",
        "/dav/calendars/alice/calendar/yoga.ics",
        &auth_h("alice", &tok),
        &weekly,
    )
    .await;
    assert_eq!(s, 201);
    let (s, _, _) = raw_http(
        dav.addr,
        "PUT",
        "/dav/calendars/alice/tasks/todo.ics",
        &auth_h("alice", &tok),
        &corpus("todo_simple.ics"),
    )
    .await;
    assert_eq!(s, 201);
    let q = "start=2026-10-01&end=2027-01-01&user_id=alice";
    let before = events(api.addr, "alice", q).await;
    assert_eq!(
        before["count"],
        json!(11),
        "the series with its exceptions: {before}"
    );
    // the files, exactly the bytes sent
    let dir = std::env::temp_dir().join(format!("eri-pim-cal-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        mirror_writer::sync_once(&store, &dir, &dav.app.mirror, true)
            .await
            .unwrap()
    );
    assert_eq!(
        std::fs::read(dir.join("calendars/alice/calendar/yoga.ics")).unwrap(),
        weekly,
        "one .ics per object, as sent"
    );
    assert!(
        String::from_utf8(std::fs::read(dir.join("calendars/alice/calendar/_all.ics")).unwrap())
            .unwrap()
            .contains("RECURRENCE-ID")
    );
    assert!(
        String::from_utf8(std::fs::read(dir.join("calendars/alice/tasks/_all.ics")).unwrap())
            .unwrap()
            .contains("BEGIN:VTODO")
    );
    // a database lost: rebuild from the files into a new one, the same answers
    let fresh = Db::new(true).await;
    let files = mirror::read_dir(&dir).unwrap();
    let out = eri_pim_server::admin::rebuild(&fresh.store(), &files, false, false)
        .await
        .unwrap();
    assert!(!out.needs_attention, "{:?}", out.report_lines);
    fresh.admin.execute("UPDATE brain_settings SET value = '{\"value\": true}'::jsonb WHERE key = 'pim.enabled'", &[]).await.unwrap();
    let api2 = start(fresh.store(), true, None).await;
    let after = events(api2.addr, "alice", q).await;
    assert_eq!(
        after["events"], before["events"],
        "the same occurrences, exceptions included"
    );
    assert_eq!(
        store.load_tree("t").await.unwrap().collections,
        fresh.store().load_tree("t").await.unwrap().collections
    );
    let _ = std::fs::remove_dir_all(&dir);
    fresh.drop().await;
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn birthdays_come_from_one_source_and_never_triple() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    store.provision_scope("alice").await.unwrap();
    // Bruno (id 2) has a birthday on his card. The old world had THREE records of it: the card, a special date and a yearly
    // reminder, and a generated birthday calendar besides. Only the card counts.
    db.admin.batch_execute(
        "INSERT INTO pim.special_date (person_id, label, on_date, yearly) SELECT 2, 'birthday', bday, true FROM pim.card WHERE person_id = 2;
         INSERT INTO pim.reminder (person_id, title, initial_date, frequency_type, frequency_number) SELECT 2, 'Bruno''s birthday', bday, 'year', 1 FROM pim.card WHERE person_id = 2;
         INSERT INTO pim.calendar (owner_scope, slug, display_name, source, components) VALUES ('alice', 'old-birthdays', 'Old birthday feed', 'import', '{VEVENT}')",
    )
    .await
    .unwrap();
    let api = start(store.clone(), true, None).await;
    // the window of three years: one birthday event per year per person with a birthday, nothing more
    let all = events(
        api.addr,
        "alice",
        "start=2026-12-23&end=2029-12-24&user_id=alice",
    )
    .await;
    let b: Vec<&Value> = all["events"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| {
            e["calendar"] == "Birthdays (from contacts)"
                && e["summary"].as_str().unwrap().contains("Bruno")
        })
        .collect();
    assert_eq!(
        b.len(),
        4,
        "23 Dec 2026, 2027, 2028 and 2029 once each: {b:?}"
    );
    let names: Vec<&str> = all["events"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["summary"].as_str().unwrap().contains("Bruno"))
        .map(|e| e["calendar"].as_str().unwrap())
        .collect();
    assert!(
        names.iter().all(|n| *n == "Birthdays (from contacts)"),
        "no other calendar carries a Bruno birthday: {names:?}"
    );
    // the same day, the one-day window: exactly one for Bruno and one for Émilie (whose birthday is the same day)
    let day = events(
        api.addr,
        "alice",
        "start=2026-12-23&end=2026-12-24&user_id=alice",
    )
    .await;
    assert_eq!(
        day["events"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|e| e["uid"].as_str().unwrap().starts_with("birthday-"))
            .count(),
        2
    );
    // the Brain's birthday list reads the same source
    let (_, today) = json_http(
        api.addr,
        "GET",
        "/v1/crm/birthdays-today?tag=",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    assert_eq!(today["count"], json!(2));
    // `all=1` lists every card with a birthday (today or not), with the month and the day as numbers; without it nothing changes
    let (_, every) = json_http(
        api.addr,
        "GET",
        "/v1/crm/birthdays-today?tag=&all=1",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    let rows = every["birthdays"].as_array().unwrap();
    assert!(rows.len() >= 2, "{every}");
    assert!(
        rows.iter()
            .all(|r| r["month"].is_u64() && r["day"].is_u64()),
        "{every}"
    );
    assert!(today["birthdays"][0].get("month").is_none());
    // the reminders list (merged with the birthdays on the app's screen) does not list the old yearly birthday record again,
    // but still lists a reminder that is not a birthday
    db.admin.execute("INSERT INTO pim.reminder (person_id, title, initial_date, frequency_type, frequency_number) VALUES (2, 'Return the book', '2027-01-15', 'one_time', 1)", &[]).await.unwrap();
    let (_, rem) = json_http(
        api.addr,
        "GET",
        "/v1/crm/reminders?days=400",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    let titles: Vec<&str> = rem["reminders"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["title"].as_str().unwrap())
        .collect();
    assert!(!titles.iter().any(|t| t.contains("birthday")), "{titles:?}");
    assert!(titles.contains(&"Return the book"), "{titles:?}");
    // the derived calendar is listed once, read-only
    let (_, cals) = json_http(
        api.addr,
        "GET",
        "/v1/calendar/calendars",
        &[("x-eri-person", "alice")],
        None,
    )
    .await;
    let derived: Vec<&Value> = cals["calendars"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["read_only_reason"] == "derived")
        .collect();
    assert_eq!(derived.len(), 1);
    assert_eq!(derived[0]["writable"], json!(false));
    // and it cannot be written to
    let (s, _) = json_http(api.addr, "POST", "/v1/calendar/events", &[("x-eri-person", "alice")], Some(&json!({"summary": "x", "start": "2026-12-30T10:00", "calendar": "Birthdays (from contacts)", "user_id": "alice"}))).await;
    assert_eq!(
        s, 404,
        "the derived calendar is not a stored calendar: nothing can be added to it"
    );
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn attendees_are_data_on_every_write_path() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let (_, tok) = make_token(&store, "alice", "phone").await;
    let dav = start_dav(store.clone(), 1000).await;
    let api = start(store.clone(), true, None).await;
    let invite = corpus("ev_attendees_alarm.ics");
    let has = |b: &[u8]| {
        let t = String::from_utf8_lossy(b).to_string();
        t.contains("ATTENDEE;CN=Outside Person")
            && t.contains("ORGANIZER;CN=Alice Example")
            && !t.contains("METHOD")
            && !t.contains("SCHEDULE-STATUS")
    };
    // 1. a device writes it
    let (s, hs, b) = raw_http(
        dav.addr,
        "PUT",
        "/dav/calendars/alice/calendar/invite.ics",
        &auth_h("alice", &tok),
        &invite,
    )
    .await;
    assert_eq!(s, 201);
    assert!(
        hs.iter().all(|(k, _)| !k.contains("schedule"))
            && !String::from_utf8_lossy(&b).contains("schedule")
    );
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap();
    let stored = store
        .object_row(cal.id, "invite.ics")
        .await
        .unwrap()
        .unwrap()
        .raw;
    assert_eq!(stored, invite, "stored exactly, attendees and all");
    let r = db
        .admin
        .query_one(
            "SELECT has_attendees FROM pim.cal_object WHERE href = 'invite.ics'",
            &[],
        )
        .await
        .unwrap();
    assert!(r.get::<_, bool>(0));
    // 2. the Brain edits the event: the attendees stay as they were
    let (s, _) = json_http(
        api.addr,
        "PATCH",
        "/v1/calendar/events/ev-0009@example.test",
        &[("x-eri-person", "alice")],
        Some(&json!({"summary": "Renamed", "user_id": "alice"})),
    )
    .await;
    assert_eq!(s, 200);
    assert!(has(&store
        .object_row(cal.id, "invite.ics")
        .await
        .unwrap()
        .unwrap()
        .raw));
    // 3. a rebuild (the import path of the files) restores it and sends nothing
    let zip = eri_pim_server::admin::export_bytes(&store).await.unwrap();
    let fresh = Db::new(true).await;
    let out = eri_pim_server::admin::rebuild(
        &fresh.store(),
        &mirror::from_zip(&zip).unwrap(),
        false,
        false,
    )
    .await
    .unwrap();
    assert!(!out.needs_attention);
    let cal2 = fresh
        .store()
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap();
    assert!(has(&fresh
        .store()
        .object_row(cal2.id, "invite.ics")
        .await
        .unwrap()
        .unwrap()
        .raw));
    // 4. a scheduling message is not an object, on any path
    for (m, p) in [("PUT", "/dav/calendars/alice/calendar/m.ics")] {
        let body = String::from_utf8_lossy(&invite).replace(
            "BEGIN:VCALENDAR\r\n",
            "BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\n",
        );
        assert_eq!(
            raw_http(dav.addr, m, p, &auth_h("alice", &tok), body.as_bytes())
                .await
                .0,
            403
        );
    }
    // 5. the scheduling endpoints do not exist
    for p in [
        "/dav/calendars/alice/inbox/",
        "/dav/calendars/alice/outbox/",
        "/dav/principals/alice/schedule-inbox/",
    ] {
        let st = raw_http(
            dav.addr,
            "POST",
            p,
            &auth_h("alice", &tok),
            b"BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\nEND:VCALENDAR\r\n",
        )
        .await
        .0;
        assert!(st == 404 || st == 405 || st == 403, "{p}: {st}");
    }
    fresh.drop().await;
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn an_edit_made_from_a_stale_card_is_refused_not_written_over_a_device() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    seed_golden(&db, &store).await;
    let before = store.person("alice", 1).await.unwrap().unwrap();
    let etag = before.card_etag.clone().unwrap();
    // a phone writes the card after the Brain read it
    let book = store.default_book("alice").await.unwrap().unwrap();
    let mut raw = String::from_utf8(before.card_raw.clone().unwrap()).unwrap();
    raw = raw.replace("END:VCARD", "NOTE:written by the phone\r\nEND:VCARD");
    let href = format!(
        "{}.vcf",
        eri_pim_core::vcard::parse(raw.as_bytes())
            .unwrap()
            .index("")
            .uid
            .unwrap()
    );
    store
        .put_card_dav(
            book,
            "alice",
            &href,
            raw.as_bytes(),
            &Cond::default(),
            "device:1",
        )
        .await
        .unwrap();
    // the Brain's edit, made from the card it read, must not land
    let stale = String::from_utf8(before.card_raw.clone().unwrap())
        .unwrap()
        .replace("FN:Anna Rossi", "FN:Anna R.");
    let uid = eri_pim_core::vcard::parse(stale.as_bytes())
        .unwrap()
        .index("")
        .uid
        .unwrap();
    let r = store
        .update_person(
            "alice",
            1,
            None,
            Some((&uid, stale.as_bytes())),
            Some(&etag),
        )
        .await;
    assert!(
        matches!(r, Err(eri_pim_store::StoreError::Conflict)),
        "{r:?}"
    );
    let now = store.person("alice", 1).await.unwrap().unwrap();
    assert!(
        String::from_utf8(now.card_raw.unwrap())
            .unwrap()
            .contains("written by the phone"),
        "the phone's edit is still there"
    );
    // read again, edit from the new card: accepted
    let fresh = now.card_etag.unwrap();
    let ok = String::from_utf8(
        store
            .person("alice", 1)
            .await
            .unwrap()
            .unwrap()
            .card_raw
            .unwrap(),
    )
    .unwrap()
    .replace("FN:Anna Rossi", "FN:Anna R.");
    store
        .update_person("alice", 1, None, Some((&uid, ok.as_bytes())), Some(&fresh))
        .await
        .unwrap();
    db.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn concurrent_edits_of_one_event_are_each_a_write_or_a_refusal_never_a_silent_overwrite() {
    need_pg!();
    let db = Db::new(true).await;
    let store = db.store();
    store.provision_scope("alice").await.unwrap();
    let cal = store
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap();
    store
        .put_object(cal.id, "one.ics", &event(1), &Cond::default(), "t")
        .await
        .unwrap();
    let api = start(store.clone(), true, None).await;
    let mut joins = Vec::new();
    for i in 0..12 {
        let addr = api.addr;
        joins.push(tokio::spawn(async move {
            json_http(
                addr,
                "PATCH",
                "/v1/calendar/events/bulk-0001",
                &[("x-eri-person", "alice")],
                Some(&json!({"description": format!("edit-{i}"), "user_id": "alice"})),
            )
            .await
        }));
    }
    let (mut ok_n, mut conflicts) = (0, 0);
    for j in joins {
        let (s, b) = j.await.unwrap();
        match s {
            200 => ok_n += 1,
            409 => {
                conflicts += 1;
                assert_eq!(
                    b["detail"]
                        .as_str()
                        .map(|d| d.contains("changed meanwhile")),
                    Some(true),
                    "{b}"
                );
            }
            other => panic!("unexpected {other}: {b}"),
        }
    }
    assert!(ok_n >= 1 && ok_n + conflicts == 12);
    // every success is exactly one write: the object was created once, then written once per success, and nothing else wrote it
    let r = db.admin.query_one("SELECT count(*) FROM pim.change_log WHERE collection_kind = 'calendar' AND href = 'one.ics'", &[]).await.unwrap();
    assert_eq!(r.get::<_, i64>(0), 1 + ok_n);
    let raw = store
        .object_row(cal.id, "one.ics")
        .await
        .unwrap()
        .unwrap()
        .raw;
    assert!(
        String::from_utf8(raw)
            .unwrap()
            .contains("DESCRIPTION:edit-")
    );
    db.drop().await;
}
