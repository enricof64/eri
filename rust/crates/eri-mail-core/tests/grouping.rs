// SPDX-License-Identifier: MPL-2.0
//! Conversation grouping, ported from `brain-assist/tests/test_mail_m2a_threads.py` (the oracle's executable specification).
mod common;
use common::*;
use proptest::prelude::*;
use std::collections::BTreeSet;

fn ids(n: usize) -> Vec<String> {
    (1..=n).map(|i| format!("<i-{i}@example.test>")).collect()
}

#[test]
fn a_reply_chain_is_one_conversation_in_any_arrival_order() {
    let r = ids(2);
    let msgs = |_: ()| {
        vec![
            env("i:1", 0).subject("Plan").0,
            env("i:2", 5).subject("Re: Plan").irt(&r[0]).refs(&r[..1]).0,
            env("i:3", 9).subject("Re: Plan").irt(&r[1]).refs(&r).0,
        ]
    };
    for order in [
        [0, 1, 2],
        [0, 2, 1],
        [1, 0, 2],
        [1, 2, 0],
        [2, 0, 1],
        [2, 1, 0],
    ] {
        let w = store("perm");
        let m = msgs(());
        for i in order {
            w.upsert(&m[i], None).unwrap();
        }
        assert_eq!(
            groups(&w),
            BTreeSet::from([set(&["i:1", "i:2", "i:3"])]),
            "{order:?}"
        );
        let (n, mx): (i64, i64) = w
            .meta
            .query_row("SELECT COUNT(*), MAX(n) FROM conv", [], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .unwrap();
        assert_eq!((n, mx), (1, 3));
    }
}

#[test]
fn two_chains_joined_by_a_late_message_are_merged() {
    let w = store("merge");
    w.upsert(&env("i:a1", 0).subject("Alpha").0, None).unwrap();
    w.upsert(&env("i:b1", 1).subject("Beta").0, None).unwrap();
    assert_eq!(groups(&w).len(), 2);
    let refs = vec![
        "<i-a1@example.test>".to_string(),
        "<i-b1@example.test>".to_string(),
    ];
    w.upsert(
        &env("i:j", 2)
            .subject("Re: both")
            .irt("<i-a1@example.test>")
            .refs(&refs)
            .0,
        None,
    )
    .unwrap();
    assert_eq!(groups(&w), BTreeSet::from([set(&["i:a1", "i:b1", "i:j"])]));
    let n = |t: &str| {
        w.meta
            .query_row(&format!("SELECT COUNT(*) FROM {t}"), [], |r| {
                r.get::<_, i64>(0)
            })
            .unwrap()
    };
    assert_eq!((n("conv"), n("conv_ctr")), (1, 1));
}

#[test]
fn a_gmail_thread_id_is_trusted_and_never_regrouped_by_headers() {
    let w = store("gmail");
    w.upsert(&env("g:1", 0).thread("T1").subject("One").0, None)
        .unwrap();
    w.upsert(
        &env("g:2", 0)
            .thread("T2")
            .subject("Two")
            .irt("<g-1@example.test>")
            .refs(&["<g-1@example.test>".to_string()])
            .0,
        None,
    )
    .unwrap();
    assert_eq!(groups(&w), BTreeSet::from([set(&["g:1"]), set(&["g:2"])]));
}

#[test]
fn the_subject_fallback_needs_a_reply_prefix_a_shared_correspondent_and_a_window() {
    let w = store("subject");
    let ann = |id: &str, min: i64, subj: &str| {
        env(id, min)
            .subject(subj)
            .from("Ann", "ann@example.test")
            .no_mid()
            .0
    };
    w.upsert(&ann("i:1", 0, "Invoice 42"), None).unwrap();
    // a bare subject from a stranger never joins
    w.upsert(
        &env("i:2", 10)
            .subject("Invoice 42")
            .from("Bob", "bob@example.test")
            .no_mid()
            .0,
        None,
    )
    .unwrap();
    // a reply from a stranger with no shared correspondent does not join either
    w.upsert(
        &env("i:3", 20)
            .subject("Re: Invoice 42")
            .from("Carl", "carl@example.test")
            .to(&["dora@example.test"])
            .no_mid()
            .0,
        None,
    )
    .unwrap();
    assert_eq!(groups(&w).len(), 3);
    // a reply from the first correspondent, inside the window, joins the FIRST message's conversation
    w.upsert(&ann("i:4", 30, "Re: Invoice 42"), None).unwrap();
    assert!(groups(&w).contains(&set(&["i:1", "i:4"])));
    // 40 days later it is a new conversation
    w.upsert(&ann("i:5", 40 * 1440, "Re: Invoice 42"), None)
        .unwrap();
    assert!(groups(&w).contains(&set(&["i:5"])));
}

#[test]
fn the_owner_reply_in_sent_joins_the_conversation_it_answers() {
    let w = store("sent");
    w.upsert(&env("i:1", 0).subject("Question").0, None)
        .unwrap();
    w.upsert(
        &env("i:2", 3)
            .subject("Re: Question")
            .from("Owner", "owner@example.test")
            .to(&["ann@example.test"])
            .containers(&["SENT"])
            .irt("<i-1@example.test>")
            .refs(&["<i-1@example.test>".to_string()])
            .0,
        None,
    )
    .unwrap();
    assert_eq!(groups(&w), BTreeSet::from([set(&["i:1", "i:2"])]));
    let (own_last, n): (i64, i64) = w
        .meta
        .query_row("SELECT own_last, n FROM conv", [], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .unwrap();
    assert_eq!((own_last, n), (1, 2)); // the last word is the owner's: not "needs reply"
}

#[test]
fn a_reupsert_of_a_stored_message_never_regroups_it() {
    let w = store("resync");
    let m = env("i:1", 0).subject("Plan").0;
    w.upsert(&m, None).unwrap();
    let r1 = w.upsert(&m, None).unwrap();
    assert_eq!(r1, 1);
    assert_eq!(groups(&w).len(), 1);
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(24))]
    /// Random forests group identically whatever the arrival order, and equal the connected components of the parent forest.
    #[test]
    fn random_forests_group_the_same_whatever_the_arrival_order(
        spec in (4usize..12).prop_flat_map(|n| (
            prop::collection::vec((any::<u32>(), 0u8..3, any::<bool>()), n),
            Just((0..n).collect::<Vec<usize>>()).prop_shuffle(),
            Just((0..n).collect::<Vec<usize>>()).prop_shuffle(),
        ))
    ) {
        let (nodes, order_a, order_b) = spec;
        let n = nodes.len();
        let mut parents: Vec<Option<usize>> = vec![];
        let mut msgs = vec![];
        for (i, (roll, subj, full)) in nodes.iter().enumerate() {
            let par = if i > 0 && roll % 10 < 8 { Some((roll / 10) as usize % i) } else { None };
            let mut chain = vec![];
            let mut p = par;
            while let Some(x) = p {
                chain.insert(0, format!("<i-{x}@example.test>"));
                p = parents[x];
            }
            parents.push(par);
            let refs: Vec<String> = if *full { chain.clone() } else { chain.last().cloned().into_iter().collect() };
            let irt = par.map(|x| format!("<i-{x}@example.test>")).unwrap_or_default();
            msgs.push(env(&format!("i:{i}"), i as i64).subject(&format!("s{subj}")).irt(&irt).refs(&refs).0);
        }
        let mut want: Option<BTreeSet<BTreeSet<String>>> = None;
        for order in [order_a, order_b] {
            let w = store("prop");
            for i in order { w.upsert(&msgs[i], None).unwrap(); }
            let g = groups(&w);
            prop_assert_eq!(g.iter().map(BTreeSet::len).sum::<usize>(), n);
            if let Some(prev) = &want { prop_assert_eq!(&g, prev); }
            want = Some(g);
        }
        let mut comp: std::collections::BTreeMap<usize, BTreeSet<String>> = Default::default();
        for i in 0..n {
            let mut r = i;
            while let Some(p) = parents[r] { r = p; }
            comp.entry(r).or_default().insert(format!("i:{i}"));
        }
        prop_assert_eq!(want.unwrap(), comp.into_values().collect::<BTreeSet<_>>());
    }
}
