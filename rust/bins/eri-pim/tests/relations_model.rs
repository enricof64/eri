// SPDX-License-Identifier: MPL-2.0
//! The model of phase 8 in a database (migration 0036), invented data: the family tree, aliases, commitments, photo links and the source
//! of an interaction survive the plain-file export and a rebuild; an event linked to a person (not invited) is indexed, listed for the
//! person, kept through the mirror and counted in their heatmap; and a card's `RELATED` lines are not read back as relations.
//! Needs `ERI_PIM_TEST_DSN` (see common.rs).

mod common;
use common::*;
use eri_pim_core::mirror;
use eri_pim_core::model::*;
use eri_pim_store::dav::Cond;

macro_rules! need_pg {
    () => {
        if base_dsn().is_none() {
            eprintln!("skipped: ERI_PIM_TEST_DSN is not set");
            return;
        }
    };
}

fn family(mut tree: mirror::Tree) -> mirror::Tree {
    let b = &mut tree.brain_data[0];
    let (a, c) = (b.persons[0].id, b.persons[1].id);
    let base = b.relationships.iter().map(|r| r.id).max().unwrap_or(0);
    // a grandmother edge stored as its NON-canonical half (`a` is the grandchild of `c`: the view flips it), and a friend edge with an
    // imported source
    b.relationships.push(Relationship {
        id: base + 1,
        person_id: a,
        other_id: c,
        kind: "grandchild".into(),
    });
    b.relation_meta.push(RelationMeta {
        relationship_id: base + 1,
        type_code: Some("grandchild".into()),
        side: Some("maternal".into()),
        term_gender: Some("f".into()),
        source: "manual".into(),
    });
    b.relationships.push(Relationship {
        id: base + 2,
        person_id: c,
        other_id: a,
        kind: "friend".into(),
    });
    b.relation_meta.push(RelationMeta {
        relationship_id: base + 2,
        type_code: Some("friend".into()),
        side: None,
        term_gender: None,
        source: "import".into(),
    });
    b.aliases.push(PersonAlias {
        id: 1,
        person_id: a,
        alias: "Nonna Dora".into(),
        alias_norm: "nonna dora".into(),
        kind: "label".into(),
        seen_by_person_id: Some(c),
    });
    b.aliases.push(PersonAlias {
        id: 2,
        person_id: a,
        alias: "Dodo".into(),
        alias_norm: "dodo".into(),
        kind: "nickname".into(),
        seen_by_person_id: None,
    });
    b.interactions.push(Interaction {
        id: 900,
        person_id: a,
        summary: "Called about the garden".into(),
        description: String::new(),
        happened_at: "2026-12-20".into(),
        kind: "phone".into(),
        legacy_ref: None,
    });
    b.interaction_meta.push(InteractionMeta {
        interaction_id: 900,
        source: "call_note".into(),
        occurred_at: Some("2026-12-20T09:30:00+00:00".into()),
        external_ref: Some("call-0001".into()),
        recording_consent: "none".into(),
    });
    b.commitments.push(Commitment {
        id: 1,
        person_id: a,
        interaction_id: Some(900),
        text: "Send the recipe".into(),
        direction: "owed_by_me".into(),
        due: Some("2027-01-05".into()),
        status: "proposed".into(),
        proposed_by: "agent:assistant".into(),
    });
    b.photo_links.push(PhotoLink {
        id: 1,
        person_id: a,
        provider: "immich".into(),
        provider_account: "acct-1".into(),
        provider_person_id: "pp-77".into(),
        linked_by: "person".into(),
    });
    tree
}

#[tokio::test(flavor = "multi_thread")]
async fn the_family_tree_and_the_rest_survive_export_and_rebuild() {
    need_pg!();
    let a = Db::new(true).await;
    let sa = a.store();
    sa.restore_tree(&family(golden_tree())).await.unwrap();
    let zip = eri_pim_server::admin::export_bytes(&sa).await.unwrap();
    let files = mirror::from_zip(&zip).unwrap();
    // the plain file says it, in words a person can read with any JSON viewer
    let json = files
        .iter()
        .find(|f| f.path.starts_with("brain-data/"))
        .map(|f| String::from_utf8_lossy(&f.bytes).to_string())
        .unwrap();
    for w in [
        "relation_meta",
        "\"grandchild\"",
        "\"maternal\"",
        "Nonna Dora",
        "call_note",
        "owed_by_me",
        "pp-77",
    ] {
        assert!(json.contains(w), "{w} is not in the file");
    }
    let b = Db::new(true).await;
    let sb = b.store();
    eri_pim_server::admin::rebuild(&sb, &files, false, false)
        .await
        .unwrap();
    let ta = sa.load_tree("t").await.unwrap();
    let tb = sb.load_tree("t").await.unwrap();
    assert_eq!(
        ta.brain_data, tb.brain_data,
        "rebuild(export(t)) differs from t"
    );
    // the derived views read it as a tree: one canonical edge for the grandmother, the other half derived
    let edges: i64 = b.admin.query_one("SELECT count(*) FROM pim.relation_edge WHERE type_code = 'grandparent' AND side = 'maternal' AND term_gender = 'f'", &[]).await.unwrap().get(0);
    assert_eq!(
        edges, 0,
        "the stored half is the grandchild, whose word for the elder party is not kept"
    );
    let flipped: i64 = b.admin.query_one("SELECT count(*) FROM pim.relation_edge WHERE type_code = 'grandparent' AND side = 'maternal'", &[]).await.unwrap().get(0);
    assert_eq!(flipped, 1);
    let both: i64 = b.admin.query_one("SELECT count(*) FROM pim.relation_edge_both WHERE type_code IN ('grandparent', 'grandchild')", &[]).await.unwrap().get(0);
    assert_eq!(both, 2);
    // the ids go on above what was restored
    b.admin.execute("INSERT INTO pim.person_alias (person_id, alias, alias_norm) SELECT person_id, 'x', 'x' FROM pim.person_alias LIMIT 1", &[]).await.unwrap();
    a.drop().await;
    b.drop().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn a_mirror_with_phase_8_data_is_refused_by_a_database_without_it() {
    need_pg!();
    let a = Db::new(true).await;
    // an older schema: 0036 not applied
    a.admin.batch_execute("DROP VIEW pim.relation_edge_both; DROP VIEW pim.relation_edge; DROP TABLE pim.photo_link, pim.commitment, pim.interaction_day, pim.event_person_link, pim.person_alias").await.unwrap();
    let r = a.store().restore_tree(&family(golden_tree())).await;
    assert!(r.is_err(), "the family tree must not be dropped silently");
    a.drop().await;
}

const CARD: &str = "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:card-dora\r\nFN:Dora Fixture\r\nN:Fixture;Dora;;;\r\nRELATED;TYPE=kin;X-ERI-RELATION=grandparent:urn:eri:person:card-someone-else\r\nEND:VCARD\r\n";

fn event(uid: &str, linked: &[&str], start: &str) -> Vec<u8> {
    let mut s = format!(
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Fixture//EN\r\nBEGIN:VEVENT\r\nUID:{uid}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:{start}\r\nDTEND:{start}\r\nSUMMARY:Lunch\r\n"
    );
    for l in linked {
        s.push_str(&format!("X-ERI-LINKED-PERSON:urn:eri:person:{l}\r\n"));
    }
    s.push_str("END:VEVENT\r\nEND:VCALENDAR\r\n");
    s.into_bytes()
}

#[tokio::test(flavor = "multi_thread")]
async fn an_event_linked_to_a_person_is_indexed_listed_kept_and_counted() {
    need_pg!();
    let a = Db::new(true).await;
    let st = a.store();
    st.provision_scope("alice").await.unwrap();
    let book = st.default_book("alice").await.unwrap().unwrap();
    let cal = st
        .calendar_at("alice", "alice", "calendar")
        .await
        .unwrap()
        .unwrap()
        .id;
    st.put_card_dav(
        book,
        "alice",
        "dora.vcf",
        CARD.as_bytes(),
        &Cond::default(),
        "t",
    )
    .await
    .unwrap();
    let person: i64 = a
        .admin
        .query_one(
            "SELECT person_id FROM pim.card WHERE uid = 'card-dora'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    // the card's RELATED line is data of the card: it made no relation (the family tree is the brain data, not the card)
    assert_eq!(
        a.admin
            .query_one("SELECT count(*) FROM pim.relationship", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    for (i, start) in ["20270301T120000Z", "20270301T180000Z", "20270415T120000Z"]
        .iter()
        .enumerate()
    {
        st.put_object(
            cal,
            &format!("e{i}.ics"),
            &event(&format!("lunch-{i}"), &["card-dora", "card-nobody"], start),
            &Cond::default(),
            "t",
        )
        .await
        .unwrap();
    }
    // a card nobody has links nobody; the property stays in the bytes
    let links: i64 = a
        .admin
        .query_one(
            "SELECT count(*) FROM pim.event_person_link WHERE person_id = $1",
            &[&person],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(links, 3);
    // the micro calendar: the events of March
    let march = st
        .events_linked_to(person, "2027-03-01T00:00:00Z", "2027-04-01T00:00:00Z")
        .await
        .unwrap();
    assert_eq!(
        march.iter().map(|e| e.uid.as_str()).collect::<Vec<_>>(),
        vec!["lunch-0", "lunch-1"]
    );
    // the heatmap
    st.refresh_interaction_days(person).await.unwrap();
    st.set_photo_days(person, &[("2027-03-01".into(), 3)])
        .await
        .unwrap();
    let rows = st.interaction_days(person).await.unwrap();
    let on = |d: &str, k: &str| {
        rows.iter()
            .find(|r| r.day.to_string() == d && r.kind == k)
            .map(|r| r.n)
    };
    assert_eq!(
        (
            on("2027-03-01", "event"),
            on("2027-03-01", "photo"),
            on("2027-04-15", "event")
        ),
        (Some(2), Some(3), Some(1))
    );
    // an edit that removes the link, and a delete, take the rows away; a repair makes them again from the bytes
    st.put_object(
        cal,
        "e0.ics",
        &event("lunch-0", &[], "20270301T120000Z"),
        &Cond::default(),
        "t",
    )
    .await
    .unwrap();
    assert_eq!(
        a.admin
            .query_one("SELECT count(*) FROM pim.event_person_link", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        2
    );
    st.delete_object(cal, "e1.ics", None, "t").await.unwrap();
    assert_eq!(
        a.admin
            .query_one("SELECT count(*) FROM pim.event_person_link", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        1
    );
    a.admin
        .execute("DELETE FROM pim.event_person_link", &[])
        .await
        .unwrap();
    assert_eq!(st.reindex_event_links().await.unwrap(), 1);
    assert_eq!(
        a.admin
            .query_one("SELECT count(*) FROM pim.event_person_link", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        1
    );
    // the same events through the plain-file mirror and a rebuild: the bytes are kept, so the links come back
    let zip = eri_pim_server::admin::export_bytes(&st).await.unwrap();
    let b = Db::new(true).await;
    eri_pim_server::admin::rebuild(&b.store(), &mirror::from_zip(&zip).unwrap(), false, false)
        .await
        .unwrap();
    assert_eq!(
        b.admin
            .query_one("SELECT count(*) FROM pim.event_person_link", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        1
    );
    let (ra, rb): (Vec<u8>, Vec<u8>) = (
        a.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'lunch-2'", &[])
            .await
            .unwrap()
            .get(0),
        b.admin
            .query_one("SELECT raw FROM pim.cal_object WHERE uid = 'lunch-2'", &[])
            .await
            .unwrap()
            .get(0),
    );
    assert_eq!(ra, rb);
    assert!(
        String::from_utf8(rb)
            .unwrap()
            .contains("X-ERI-LINKED-PERSON:urn:eri:person:card-dora")
    );
    // and a rebuild never reads the card's RELATED line as a relation
    assert_eq!(
        b.admin
            .query_one("SELECT count(*) FROM pim.relationship", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        0
    );
    a.drop().await;
    b.drop().await;
}
