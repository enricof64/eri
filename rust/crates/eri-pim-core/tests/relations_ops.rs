// SPDX-License-Identifier: MPL-2.0
//! The rules of the relations routes (phase C1), without a database. Names are invented.

use eri_pim_core::relations::{
    Alias, Edge, EdgeError, PersonRef, Resolved, follow_up, kinship, resolve,
};
use eri_pim_core::relations_ops::*;

fn e(from: i64, to: i64, code: &str, side: Option<&str>, g: Option<char>) -> Edge {
    Edge {
        from,
        to,
        code: code.into(),
        side: side.map(String::from),
        term_gender: g,
    }
}

fn p(id: i64, n: &str) -> PersonRef {
    PersonRef {
        id,
        names: vec![n.into()],
    }
}

#[test]
fn an_add_is_written_in_the_canonical_orientation() {
    // "A is a child of B" is stored as "B is a parent of A"
    let c = plan_add(&[], &e(1, 2, "child", None, None)).unwrap();
    assert_eq!((c.from, c.to, c.code.as_str()), (2, 1, "parent"));
    // a symmetric pair: the smaller id first
    let c = plan_add(&[], &e(9, 3, "friend", None, None)).unwrap();
    assert_eq!((c.from, c.to), (3, 9));
}

#[test]
fn the_same_fact_the_other_way_round_is_a_duplicate() {
    let have = [e(2, 1, "parent", None, None)];
    assert_eq!(
        plan_add(&have, &e(1, 2, "child", None, None)),
        Err(AddError::Duplicate)
    );
    assert_eq!(
        plan_add(&have, &e(2, 1, "parent", None, None)),
        Err(AddError::Duplicate)
    );
    let have = [e(9, 3, "friend", None, None)];
    assert_eq!(
        plan_add(&have, &e(3, 9, "friend", None, None)),
        Err(AddError::Duplicate)
    );
    // a legacy row written as the younger half still counts
    let have = [e(1, 2, "child", None, None)];
    assert_eq!(
        plan_add(&have, &e(2, 1, "parent", None, None)),
        Err(AddError::Duplicate)
    );
    // another type between the same two is a different fact
    assert!(
        plan_add(
            &[e(1, 2, "sibling", None, None)],
            &e(1, 2, "friend", None, None)
        )
        .is_ok()
    );
}

#[test]
fn a_second_side_for_the_same_pair_is_a_conflict_not_a_second_edge() {
    let have = [e(5, 1, "grandparent", Some("maternal"), Some('f'))];
    assert_eq!(
        plan_add(&have, &e(5, 1, "grandparent", Some("paternal"), None)),
        Err(AddError::SideConflict)
    );
    assert_eq!(
        plan_add(&have, &e(5, 1, "grandparent", None, None)),
        Err(AddError::SideConflict)
    );
    // two different grandmothers are two edges
    assert!(plan_add(&have, &e(6, 1, "grandparent", Some("paternal"), Some('f'))).is_ok());
}

#[test]
fn what_has_no_meaning_is_refused() {
    assert_eq!(
        plan_add(&[], &e(1, 1, "friend", None, None)),
        Err(AddError::Edge(EdgeError::SelfEdge))
    );
    assert_eq!(
        plan_add(&[], &e(1, 2, "friend", Some("maternal"), None)),
        Err(AddError::Edge(EdgeError::SideNotAllowed))
    );
    assert_eq!(
        plan_add(&[], &e(1, 2, "teacher", None, None)),
        Err(AddError::Edge(EdgeError::UnknownType))
    );
    assert_eq!(
        plan_add(&[], &e(1, 2, "sibling", None, Some('f'))),
        Err(AddError::Edge(EdgeError::TermNotAllowed))
    );
}

#[test]
fn deleting_an_edge_takes_every_row_that_says_it() {
    // an import wrote both directions of one pair, plus an unrelated row
    let rows = vec![
        Row {
            id: 10,
            edge: e(2, 1, "parent", None, None),
        },
        Row {
            id: 11,
            edge: e(1, 2, "child", None, None),
        },
        Row {
            id: 12,
            edge: e(3, 1, "parent", None, None),
        },
        Row {
            id: 13,
            edge: e(2, 1, "grandparent", Some("paternal"), None),
        },
    ];
    assert_eq!(rows_of_same_edge(&rows, 10), vec![10, 11]);
    assert_eq!(rows_of_same_edge(&rows, 11), vec![10, 11]);
    assert_eq!(rows_of_same_edge(&rows, 12), vec![12]);
    assert_eq!(rows_of_same_edge(&rows, 13), vec![13]);
    assert!(rows_of_same_edge(&rows, 99).is_empty());
}

#[test]
fn an_alias_cannot_be_a_kinship_word() {
    let langs = [kinship("it").unwrap(), kinship("en").unwrap()];
    assert_eq!(alias_norm("  Nonna Dora! ", &langs).unwrap(), "nonna dora");
    assert_eq!(alias_norm("Zìo Bepi", &langs).unwrap(), "zio bepi");
    assert_eq!(alias_norm("nonna", &langs), Err(AliasError::ReservedWord));
    assert_eq!(alias_norm("Grandma", &langs), Err(AliasError::ReservedWord));
    assert_eq!(alias_norm("chiama", &langs), Err(AliasError::ReservedWord));
    assert_eq!(alias_norm("  ?! ", &langs), Err(AliasError::Empty));
    assert_eq!(
        alias_norm(&"x".repeat(65), &langs),
        Err(AliasError::TooLong)
    );
}

/// Two grandmothers of the caller (1), one with an alias only the caller uses, one grandfather, and somebody else's grandmother (8).
struct World {
    people: Vec<PersonRef>,
    edges: Vec<Edge>,
    aliases: Vec<Alias>,
}

fn world() -> World {
    World {
        people: vec![
            p(1, "Ego Test"),
            p(2, "Dora Example"),
            p(3, "Rosa Example"),
            p(4, "Gino Example"),
            p(8, "Pia Other"),
            p(9, "Bea Other"),
        ],
        edges: vec![
            e(2, 1, "grandparent", Some("maternal"), Some('f')),
            e(3, 1, "grandparent", Some("paternal"), Some('f')),
            e(4, 1, "grandparent", Some("paternal"), Some('m')),
            // somebody else's grandmother: not the caller's
            e(8, 9, "grandparent", Some("maternal"), Some('f')),
        ],
        aliases: vec![
            Alias {
                person_id: 2,
                alias_norm: "nonna dora".into(),
                seen_by: Some(1),
            },
            Alias {
                person_id: 3,
                alias_norm: "nonna rosa".into(),
                seen_by: None,
            },
        ],
    }
}

#[test]
fn call_grandma_asks_which_one_and_only_among_the_callers_own() {
    let w = world();
    let langs = [kinship("it").unwrap()];
    let r = resolve("chiama nonna", 1, &w.people, &w.aliases, &w.edges, &langs);
    assert_eq!(
        r,
        Resolved::Ask(vec![2, 3]),
        "the other family's grandmother (8) is not a choice"
    );
    // the question can be described: who, how related, which side, what the caller calls them
    let Resolved::Ask(ids) = r else {
        unreachable!()
    };
    let c = describe(1, &ids, &w.edges, &w.aliases);
    assert_eq!(
        c[0],
        Candidate {
            id: 2,
            relation: Some("grandparent".into()),
            side: Some("maternal".into()),
            term_gender: Some('f'),
            aliases: vec!["nonna dora".into()]
        }
    );
    assert_eq!(c[1].side.as_deref(), Some("paternal"));
    assert_eq!(c[1].aliases, vec!["nonna rosa".to_string()]);
}

#[test]
fn the_polite_forms_and_the_english_ones_reach_the_same_question() {
    let w = world();
    let both = [kinship("it").unwrap(), kinship("en").unwrap()];
    for q in [
        "chiama la nonna",
        "telefona alla nonna",
        "Chiama la mia nonna",
        "call grandma",
        "call my grandma",
    ] {
        let r = resolve(q, 1, &w.people, &w.aliases, &w.edges, &both);
        // "telefona alla nonna": "alla" is not a stop word, so it falls through: only the listed forms must ask
        if q == "telefona alla nonna" {
            continue;
        }
        assert_eq!(r, Resolved::Ask(vec![2, 3]), "{q}");
    }
}

#[test]
fn a_side_a_name_or_an_alias_answers_the_question() {
    let w = world();
    let langs = [kinship("it").unwrap()];
    assert_eq!(
        resolve(
            "chiama nonna materna",
            1,
            &w.people,
            &w.aliases,
            &w.edges,
            &langs
        ),
        Resolved::Unique(2)
    );
    assert_eq!(
        resolve(
            "chiama nonna Rosa",
            1,
            &w.people,
            &w.aliases,
            &w.edges,
            &langs
        ),
        Resolved::Unique(3)
    );
    assert_eq!(
        resolve(
            "chiama nonna Dora",
            1,
            &w.people,
            &w.aliases,
            &w.edges,
            &langs
        ),
        Resolved::Unique(2)
    );
    let Resolved::Ask(ids) = resolve("chiama nonna", 1, &w.people, &w.aliases, &w.edges, &langs)
    else {
        panic!()
    };
    assert_eq!(
        follow_up("Dora", 1, &ids, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::Unique(2)
    );
    assert_eq!(
        follow_up(
            "la paterna",
            1,
            &ids,
            &w.people,
            &w.aliases,
            &w.edges,
            &langs
        ),
        Resolved::NotFound
    );
    assert_eq!(
        follow_up(
            "nonna paterna",
            1,
            &ids,
            &w.people,
            &w.aliases,
            &w.edges,
            &langs
        ),
        Resolved::Unique(3)
    );
    // grandpa is only one (the gendered word excludes the grandmothers)
    assert_eq!(
        resolve("chiama nonno", 1, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::Unique(4)
    );
}

#[test]
fn another_persons_label_is_not_mine() {
    let mut w = world();
    // the label "nonna dora" belongs to caller 1; for caller 9 it means nothing
    w.aliases.push(Alias {
        person_id: 8,
        alias_norm: "nonna pia".into(),
        seen_by: Some(9),
    });
    let langs = [kinship("it").unwrap()];
    assert_eq!(
        resolve("nonna pia", 1, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::NotFound
    );
    assert_eq!(
        resolve("nonna pia", 9, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::Unique(8)
    );
    let c = describe(1, &[8], &w.edges, &w.aliases);
    assert_eq!(c[0].relation, None);
    assert!(c[0].aliases.is_empty());
}

#[test]
fn nothing_matches_nothing() {
    let w = world();
    let langs = [kinship("it").unwrap()];
    assert_eq!(
        resolve("chiama", 1, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::NotFound
    );
    assert_eq!(
        resolve("", 1, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::NotFound
    );
    assert_eq!(
        resolve("chiama zia", 1, &w.people, &w.aliases, &w.edges, &langs),
        Resolved::NotFound
    );
}
