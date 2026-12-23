// SPDX-License-Identifier: MPL-2.0
//! Invented fixtures and test doubles. Every name, number, address and text here is made up (`example.test`,
//! `example.invalid`, 000 numbers). The doubles RECORD what the connectors ask for; they never open a socket.
#![allow(dead_code)]

use eri_pim_import::bundle::{Bundle, Mapping, Target};
use eri_pim_import::transport::{Method, Request, Response, Transport, TransportError};
use eri_pim_store::import::{
    CollRef, ItemState, Op, ProvRec, RowData, Snapshot, hash_bytes, person_hash,
};
use std::cell::RefCell;
use std::collections::BTreeMap;

pub const ORIGIN: &str = "http://dav.example.test";
pub const CRM_ORIGIN: &str = "http://crm.example.test";

pub fn vcard(uid: &str, first: &str, last: &str, tel: &str, email: &str, extra: &str) -> String {
    format!(
        "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nFN:{first} {last}\r\nN:{last};{first};;;\r\nTEL;TYPE=CELL:{tel}\r\nEMAIL:{email}\r\n{extra}END:VCARD\r\n"
    )
}

pub fn card_fixtures() -> Vec<(String, String)> {
    vec![
        (
            "anna.vcf".into(),
            vcard(
                "uid-anna",
                "Anna",
                "Rossi",
                "+39 345 000 0001",
                "anna@example.test",
                "BDAY:1985-03-14\r\nPHOTO;VALUE=uri:http://crm.example.test/avatars/default/anna.png\r\nX-CUSTOM:keep-me\r\n",
            ),
        ),
        (
            "bruno.vcf".into(),
            vcard(
                "uid-bruno",
                "Bruno",
                "Bianchi",
                "+39 345 000 0002",
                "bruno@example.test",
                "",
            ),
        ),
        (
            "clara.vcf".into(),
            vcard(
                "uid-clara",
                "Clara",
                "Verdi",
                "+39 345 000 0003",
                "clara@example.test",
                "PHOTO;ENCODING=b;TYPE=JPEG:/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP\r\n",
            ),
        ),
        (
            "dario.vcf".into(),
            vcard(
                "uid-dario",
                "Dario",
                "Neri",
                "+39 345 000 0004",
                "dario@example.test",
                "BDAY:1990-07-01\r\n",
            ),
        ),
        (
            "old.vcf".into(),
            "BEGIN:VCARD\r\nVERSION:2.1\r\nFN:Old Card\r\nTEL:0000\r\nEND:VCARD\r\n".into(),
        ),
        (
            "nouid.vcf".into(),
            "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:No Uid\r\nEND:VCARD\r\n".into(),
        ),
    ]
}

pub fn big_photo_card() -> (String, String) {
    let b64 = "QUJD".repeat(100_000); // ~300 KB decoded, above the 256 KiB cap
    (
        "big.vcf".into(),
        vcard(
            "uid-big",
            "Gina",
            "Grande",
            "+39 345 000 0009",
            "gina@example.test",
            &format!("PHOTO;ENCODING=b;TYPE=JPEG:{b64}\r\n"),
        ),
    )
}

pub fn event(uid: &str, summary: &str, extra: &str) -> String {
    format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\n{extra}BEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261224T100000Z\r\nDTEND:20261224T110000Z\r\nSUMMARY:{summary}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    )
}

/// events with attendees and an organiser, all at `example.invalid`: the corpus of the privacy test
pub fn invited_events(n: usize) -> Vec<(String, String)> {
    (0..n)
        .map(|i| {
            let raw = format!(
                "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VEVENT\r\nUID:inv-{i}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20261225T{:02}0000Z\r\nDTEND:20261225T{:02}3000Z\r\nSUMMARY:Invented meeting {i}\r\nORGANIZER;CN=Org Anizer:mailto:organizer{i}@example.invalid\r\nATTENDEE;CN=Guest One;ROLE=REQ-PARTICIPANT;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:guest1-{i}@example.invalid\r\nATTENDEE;CN=Guest Two;PARTSTAT=ACCEPTED:mailto:guest2-{i}@example.invalid\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n",
                i % 20,
                i % 20
            );
            (format!("inv-{i}.ics"), raw)
        })
        .collect()
}

pub fn calendar_fixtures() -> Vec<(String, String)> {
    let mut v = vec![
        ("plain.ics".to_string(), event("ev-plain", "Plain lunch", "")),
        ("method.ics".into(), event("ev-method", "Had a METHOD", "METHOD:REQUEST\r\n")),
        (
            "weekly.ics".into(),
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VEVENT\r\nUID:ev-weekly\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;TZID=Europe/Rome:20261019T090000\r\nDTEND;TZID=Europe/Rome:20261019T100000\r\nRRULE:FREQ=WEEKLY;COUNT=20\r\nEXDATE;TZID=Europe/Rome:20261102T090000\r\nSUMMARY:Weekly stand-up\r\nBEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT10M\r\nDESCRIPTION:x\r\nEND:VALARM\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n".into(),
        ),
        (
            "allday.ics".into(),
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VEVENT\r\nUID:ev-allday\r\nDTSTAMP:20261201T000000Z\r\nDTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101\r\nSUMMARY:New year eve\r\nATTACH;ENCODING=BASE64;VALUE=BINARY:QUJDREVGRw==\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n".into(),
        ),
        (
            "todo.ics".into(),
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VTODO\r\nUID:td-1\r\nDTSTAMP:20261201T000000Z\r\nSUMMARY:Buy invented bread\r\nSTATUS:NEEDS-ACTION\r\nEND:VTODO\r\nEND:VCALENDAR\r\n".into(),
        ),
        (
            "journal.ics".into(),
            "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VJOURNAL\r\nUID:jr-1\r\nDTSTAMP:20261201T000000Z\r\nSUMMARY:Invented diary\r\nEND:VJOURNAL\r\nEND:VCALENDAR\r\n".into(),
        ),
    ];
    v.extend(invited_events(4));
    v
}

// ── a recording, in-memory DAV server ──────────────────────────────────────────────────────────────────────────────────

/// (collection path, display name, is book, components, items: (name, raw))
pub type Coll = (
    String,
    String,
    bool,
    Vec<&'static str>,
    Vec<(String, String)>,
);

pub struct FakeDav {
    pub log: RefCell<Vec<(Method, String)>>,
    pub collections: Vec<Coll>,
}

fn ms(responses: &str) -> Response {
    Response {
        status: 207,
        body: format!("<?xml version=\"1.0\"?><d:multistatus xmlns:d=\"DAV:\" xmlns:c=\"urn:ietf:params:xml:ns:carddav\" xmlns:cal=\"urn:ietf:params:xml:ns:caldav\">{responses}</d:multistatus>").into_bytes(),
    }
}

fn esc(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

fn prop_resp(href: &str, props: &str) -> String {
    format!(
        "<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
    )
}

impl FakeDav {
    pub fn standard() -> FakeDav {
        let mut main = card_fixtures();
        main.push(big_photo_card());
        FakeDav {
            log: RefCell::new(vec![]),
            collections: vec![
                ("/dav/addressbooks/alice/main/".into(), "Main".into(), true, vec![], main),
                // a second, small book: one UID twice (it must not overwrite the first), one new
                ("/dav/addressbooks/alice/extra/".into(), "Extra".into(), true, vec![], vec![
                    ("anna2.vcf".into(), vcard("uid-anna", "Anna", "Rossi", "+39 345 000 0001", "anna@example.test", "")),
                    ("elisa.vcf".into(), vcard("uid-elisa", "Elisa", "Gallo", "+39 345 000 0005", "elisa@example.test", "")),
                ]),
                ("/dav/calendars/alice/personal/".into(), "Personal".into(), false, vec!["VEVENT", "VTODO", "VJOURNAL"], calendar_fixtures()),
                ("/dav/calendars/alice/birthdays/".into(), "Birthdays".into(), false, vec!["VEVENT"], vec![("b.ics".into(), event("bd-1", "Anna's birthday", ""))]),
                ("/dav/calendars/alice/tasks/".into(), "Shared tasks".into(), false, vec!["VTODO"], vec![(
                    "t.ics".into(),
                    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:VTODO\r\nUID:td-shared\r\nDTSTAMP:20261201T000000Z\r\nSUMMARY:Shared invented task\r\nEND:VTODO\r\nEND:VCALENDAR\r\n".into(),
                )]),
            ],
        }
    }

    fn comp_of(&self, path: &str) -> Option<&Coll> {
        self.collections
            .iter()
            .find(|c| c.0.trim_end_matches('/') == path.trim_end_matches('/'))
    }
}

impl Transport for FakeDav {
    fn send(&self, r: &Request) -> Result<Response, TransportError> {
        let path = r
            .url
            .strip_prefix(ORIGIN)
            .ok_or_else(|| TransportError("off_origin".into()))?
            .to_string();
        self.log.borrow_mut().push((r.method, r.url.clone()));
        let depth = r
            .headers
            .iter()
            .find(|(k, _)| k == "Depth")
            .map_or("0", |(_, v)| v.as_str())
            .to_string();
        let body = String::from_utf8_lossy(&r.body).to_string();
        match r.method {
            Method::Propfind => {
                let p = path.trim_end_matches('/');
                if p.is_empty() || p == "/dav" {
                    return Ok(ms(&prop_resp(
                        "/dav/",
                        "<d:current-user-principal><d:href>/dav/principals/alice/</d:href></d:current-user-principal>",
                    )));
                }
                if p == "/dav/principals/alice" {
                    return Ok(ms(&prop_resp(
                        "/dav/principals/alice/",
                        "<c:addressbook-home-set><d:href>/dav/addressbooks/alice/</d:href></c:addressbook-home-set><cal:calendar-home-set><d:href>/dav/calendars/alice/</d:href></cal:calendar-home-set>",
                    )));
                }
                if p == "/dav/addressbooks/alice" || p == "/dav/calendars/alice" {
                    let book = p.contains("addressbooks");
                    let mut s = prop_resp(
                        &format!("{p}/"),
                        "<d:resourcetype><d:collection/></d:resourcetype>",
                    );
                    for c in self.collections.iter().filter(|c| c.2 == book) {
                        s.push_str(&prop_resp(&c.0, &self.coll_props(c)));
                    }
                    return Ok(ms(&s));
                }
                let Some(c) = self.comp_of(p) else {
                    return Ok(Response {
                        status: 404,
                        body: vec![],
                    });
                };
                if depth == "0" {
                    return Ok(ms(&prop_resp(&c.0, &self.coll_props(c))));
                }
                let mut s = prop_resp(&c.0, "<d:resourcetype><d:collection/></d:resourcetype>");
                for (name, raw) in &c.4 {
                    s.push_str(&prop_resp(
                        &format!("{}{name}", c.0),
                        &format!(
                            "<d:getetag>\"{}\"</d:getetag><d:resourcetype/>",
                            &hash_bytes(raw.as_bytes())[..16]
                        ),
                    ));
                }
                Ok(ms(&s))
            }
            Method::Report => {
                let Some(c) = self.comp_of(path.trim_end_matches('/')) else {
                    return Ok(Response {
                        status: 404,
                        body: vec![],
                    });
                };
                let tag = if c.2 {
                    "c:address-data"
                } else {
                    "cal:calendar-data"
                };
                let mut s = String::new();
                for (name, raw) in &c.4 {
                    if body.contains(&format!("{}{name}<", c.0)) {
                        s.push_str(&prop_resp(
                            &format!("{}{name}", c.0),
                            &format!(
                                "<d:getetag>\"{}\"</d:getetag><{tag}>{}</{tag}>",
                                &hash_bytes(raw.as_bytes())[..16],
                                esc(raw)
                            ),
                        ));
                    }
                }
                Ok(ms(&s))
            }
            Method::Get => Ok(Response {
                status: 405,
                body: vec![],
            }),
        }
    }
}

impl FakeDav {
    fn coll_props(&self, c: &Coll) -> String {
        let rt = if c.2 {
            "<d:resourcetype><d:collection/><c:addressbook/></d:resourcetype>"
        } else {
            "<d:resourcetype><d:collection/><cal:calendar/></d:resourcetype>"
        };
        let comps: String =
            c.3.iter()
                .map(|x| format!("<cal:comp name=\"{x}\"/>"))
                .collect();
        let set = if c.3.is_empty() {
            String::new()
        } else {
            format!(
                "<cal:supported-calendar-component-set>{comps}</cal:supported-calendar-component-set>"
            )
        };
        format!("{rt}<d:displayname>{}</d:displayname>{set}", esc(&c.1))
    }
}

// ── a recording CRM ────────────────────────────────────────────────────────────────────────────────────────────────────

pub struct FakeCrm {
    pub log: RefCell<Vec<(Method, String)>>,
}

fn j(v: serde_json::Value) -> Response {
    Response {
        status: 200,
        body: v.to_string().into_bytes(),
    }
}

impl Transport for FakeCrm {
    fn send(&self, r: &Request) -> Result<Response, TransportError> {
        self.log.borrow_mut().push((r.method, r.url.clone()));
        let rest = r
            .url
            .strip_prefix(CRM_ORIGIN)
            .ok_or_else(|| TransportError("off_origin".into()))?;
        let (path, _q) = rest.split_once('?').unwrap_or((rest, ""));
        let page = |rows: Vec<serde_json::Value>| {
            j(serde_json::json!({"data": rows, "meta": {"last_page": 1, "total": rows.len()}}))
        };
        let field = |ty: &str, v: &str| serde_json::json!({"contact_field_type": {"type": ty}, "content": v});
        let contact = |id: i64,
                       uuid: &str,
                       first: &str,
                       last: &str,
                       tel: &str,
                       mail: &str,
                       bd: Option<&str>| {
            serde_json::json!({
                "id": id, "uuid": uuid, "first_name": first, "last_name": last, "nickname": null, "description": format!("{first} is an invented person"),
                "information": {"career": {"job": "Tester", "company": "Example Co"},
                                "dates": {"birthdate": {"date": bd.map(|d| format!("{d}T00:00:00Z")), "is_year_unknown": false}},
                                "avatar": {"url": "http://crm.example.test/avatars/default/x.png"}},
                "contactFields": [field("phone", tel), field("email", mail)],
                "tags": [{"name": "notifica-compleanno"}, {"name": "friend"}]
            })
        };
        Ok(match path {
            "/api/contacts" => page(vec![
                contact(
                    1,
                    "uid-anna",
                    "Anna",
                    "Rossi",
                    "+39 345 000 0001",
                    "anna@example.test",
                    Some("1985-03-14"),
                ),
                // linked by key (no uuid), with a birthdate the card lacks
                contact(
                    2,
                    "other-uuid",
                    "Bruno",
                    "Bianchi",
                    "345 000 0002",
                    "bruno@example.test",
                    Some("1979-12-23"),
                ),
                contact(
                    3,
                    "uid-clara",
                    "Clara",
                    "Verdi",
                    "+39 345 000 0003",
                    "clara@example.test",
                    None,
                ),
                // no card anywhere
                contact(
                    7,
                    "crm-only-7",
                    "Ugo",
                    "Solo",
                    "+39 345 000 0006",
                    "ugo@example.test",
                    None,
                ),
            ]),
            "/api/contacts/1/notes" => page(vec![
                serde_json::json!({"id": 11, "body": "<p>He likes invented tea.</p>", "is_favorited": false, "created_at": "2026-11-01T10:00:00Z", "updated_at": "2026-11-01T10:00:00Z"}),
                serde_json::json!({"id": 12, "body": "Wrote to me on WhatsApp about the invented trip.", "is_favorited": true, "created_at": "2026-11-02T10:00:00Z", "updated_at": "2026-11-02T10:00:00Z"}),
                serde_json::json!({"id": 13, "body": "[eri-fact:a1b2c3d4e5f6] #sensibile fonte=chat data=2026-11-03\nInvented medical fact.", "is_favorited": false, "created_at": "2026-11-03T10:00:00Z", "updated_at": "2026-11-03T10:00:00Z"}),
                serde_json::json!({"id": 14, "body": "[eri-fact:0123456789ab] #lavoro fonte=chat data=2026-11-04\nInvented work fact.", "is_favorited": false, "created_at": "2026-11-04T10:00:00Z", "updated_at": "2026-11-04T10:00:00Z"}),
            ]),
            "/api/contacts/1/activities" => page(vec![
                serde_json::json!({"id": 21, "summary": "Invented coffee", "description": "", "happened_at": "2026-10-10T00:00:00Z"}),
            ]),
            "/api/contacts/1/reminders" => page(vec![
                serde_json::json!({"id": 31, "title": "Send greetings to Anna", "initial_date": "2026-03-14T00:00:00Z", "frequency_type": "year", "frequency_number": 1, "next_expected_date": "2027-03-14T00:00:00Z"}),
                serde_json::json!({"id": 32, "title": "Call about the invented key", "initial_date": "2026-12-30T00:00:00Z", "frequency_type": "one_time", "frequency_number": 1, "next_expected_date": "2026-12-30T00:00:00Z"}),
            ]),
            p if p.starts_with("/api/contacts/") => page(vec![]),
            _ => Response {
                status: 404,
                body: vec![],
            },
        })
    }
}

pub fn mapping() -> Mapping {
    let mut m = Mapping {
        source_id: "src-a".into(),
        scope: "alice".into(),
        ..Default::default()
    };
    m.owners.insert("alice".into(), "alice".into());
    // the two address books land in one target; the main one wins a UID collision
    m.books.insert(
        "/dav/addressbooks/alice/main/".into(),
        Target {
            slug: "contacts".into(),
            priority: 0,
            ..Default::default()
        },
    );
    m.books.insert(
        "/dav/addressbooks/alice/extra/".into(),
        Target {
            slug: "contacts".into(),
            priority: 1,
            ..Default::default()
        },
    );
    m
}

pub fn pull_all() -> (Bundle, Bundle, FakeDav, FakeCrm) {
    use eri_pim_import::{crm::CrmConnector, dav::DavConnector, transport::Auth};
    let dav = FakeDav::standard();
    let crm = FakeCrm {
        log: RefCell::new(vec![]),
    };
    let b1 = DavConnector {
        source_id: "src-a".into(),
        base: ORIGIN.into(),
        start: "/dav/".into(),
        auth: Auth::Basic {
            user: "alice".into(),
            pass: "pw".into(),
        },
    }
    .pull(&dav, "2026-12-23T00:00:00Z")
    .unwrap();
    let b2 = CrmConnector {
        source_id: "src-a".into(),
        base: CRM_ORIGIN.into(),
        auth: Auth::Bearer("tok".into()),
    }
    .pull(&crm, "2026-12-23T00:00:00Z")
    .unwrap();
    (b1, b2, dav, crm)
}

// ── an in-memory target: the effect of `apply` on a snapshot ────────────────────────────────────────────────────────────

/// What the store would leave behind, for the plan's second run. (The SQL is tested against a real database in
/// `bins/eri-pim/tests/import_pg.rs`; this proves the planner's idempotency and its use of the journal.)
pub fn apply_to_snapshot(snap: &mut Snapshot, ops: &[Op]) {
    let mut next_id = 1000i64;
    let mut person_ids: BTreeMap<String, i64> = BTreeMap::new();
    for op in ops {
        match op {
            Op::EnsureCollection { c, components, .. } => {
                snap.collections.insert(c.clone(), components.clone());
            }
            Op::UpsertPerson {
                key,
                id,
                description,
                ..
            } => {
                let id = id.unwrap_or_else(|| {
                    next_id += 1;
                    next_id
                });
                person_ids.insert(key.clone(), id);
                snap.taken.person.insert(id);
                let h = person_hash(description);
                snap.prov.insert(
                    ("person".into(), key.clone()),
                    ProvRec {
                        source_hash: h.clone(),
                        target_hash: h.clone(),
                        target_ref: id.to_string(),
                        coll: None,
                    },
                );
                snap.current.insert(("person".into(), key.clone()), h);
            }
            Op::PutItem {
                c,
                key,
                uid,
                href,
                raw,
                source_hash,
                ..
            } => {
                let kind = if c.book { "card" } else { "object" };
                let etag = eri_pim_core::etag(raw);
                snap.items.insert(
                    (c.clone(), uid.clone()),
                    ItemState {
                        href: href.clone(),
                        etag: etag.clone(),
                    },
                );
                snap.prov.insert(
                    (kind.into(), key.clone()),
                    ProvRec {
                        source_hash: source_hash.clone(),
                        target_hash: etag.clone(),
                        target_ref: href.clone(),
                        coll: Some(c.clone()),
                    },
                );
                snap.current.insert((kind.into(), key.clone()), etag);
            }
            Op::RemoveItem { c, key, .. } => {
                let kind = if c.book { "card" } else { "object" };
                snap.prov.remove(&(kind.to_string(), key.clone()));
                snap.current.remove(&(kind.to_string(), key.clone()));
                snap.items.retain(|(cc, _), v| {
                    !(cc == c && v.href == key.rsplit('/').next().unwrap_or(""))
                });
            }
            Op::PutRow {
                key,
                id,
                data,
                source_hash,
                ..
            } => {
                let kind = data.kind();
                let h = data.hash();
                let rid = id.unwrap_or_else(|| {
                    next_id += 1;
                    next_id
                });
                match data {
                    RowData::Note { .. } => {
                        snap.taken.note.insert(rid);
                    }
                    RowData::Interaction { .. } => {
                        snap.taken.interaction.insert(rid);
                    }
                    RowData::Reminder { .. } => {
                        snap.taken.reminder.insert(rid);
                    }
                    _ => {}
                }
                snap.prov.insert(
                    (kind.into(), key.clone()),
                    ProvRec {
                        source_hash: source_hash.clone(),
                        target_hash: h.clone(),
                        target_ref: rid.to_string(),
                        coll: None,
                    },
                );
                snap.current.insert((kind.into(), key.clone()), h);
            }
            Op::Adopt {
                kind,
                key,
                coll,
                target_ref,
                source_hash,
                target_hash,
            } => {
                snap.prov.insert(
                    (kind.clone(), key.clone()),
                    ProvRec {
                        source_hash: source_hash.clone(),
                        target_hash: target_hash.clone(),
                        target_ref: target_ref.clone(),
                        coll: coll.clone(),
                    },
                );
                snap.current
                    .insert((kind.clone(), key.clone()), target_hash.clone());
            }
        }
    }
}

pub fn coll(book: bool, slug: &str) -> CollRef {
    CollRef {
        book,
        scope: "alice".into(),
        slug: slug.into(),
    }
}
