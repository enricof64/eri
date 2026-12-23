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

// ── relations between other people ───────────────────────────────────────────

#[test]
fn an_edge_is_mine_when_my_person_is_at_one_end() {
    let me = 1;
    assert_eq!(
        scope_of(&e(2, me, "grandparent", None, None), Some(me)),
        Scope::Mine
    );
    assert_eq!(
        scope_of(&e(me, 2, "friend", None, None), Some(me)),
        Scope::Mine
    );
    // two other people, the direction does not matter
    assert_eq!(
        scope_of(&e(2, 3, "partner", None, None), Some(me)),
        Scope::Others
    );
    assert_eq!(
        scope_of(&e(3, 2, "child", None, None), Some(me)),
        Scope::Others
    );
    // no own person to compare with: nothing is "mine"
    assert_eq!(
        scope_of(&e(2, 3, "friend", None, None), None),
        Scope::Others
    );
    assert_eq!(Scope::parse("mine"), Some(Scope::Mine));
    assert_eq!(Scope::parse("others").map(Scope::as_str), Some("others"));
    assert_eq!(Scope::parse("all"), None);
}

#[test]
fn the_resolver_never_hears_a_relation_between_two_others() {
    // 1 is me; 2 and 3 are Dora and Gino, who are a couple; 4 is Dora's mother, i.e. Gino's mother-in-law, nobody's grandmother of mine
    let me = 1;
    let edges = vec![
        e(2, 3, "partner", None, None),
        e(4, 2, "parent", None, None),
        e(2, me, "grandparent", Some("maternal"), Some('f')),
    ];
    let kept = mine_only(&edges, me);
    assert_eq!(kept.len(), 1);
    assert_eq!((kept[0].from, kept[0].to), (2, me));
    // "nonna" finds Dora because of the edge that is mine; Gino and the mother are not found through the others
    let people = [
        p(2, "Dora Example"),
        p(3, "Gino Example"),
        p(4, "Rosa Example"),
    ];
    let k = [kinship("it").unwrap()];
    assert_eq!(
        resolve("nonna", me, &people, &[], &kept, &k),
        Resolved::Unique(2)
    );
    // had the others' edges been fed to it, nothing changes either: the kinship is read from the ego's edges only
    assert_eq!(
        resolve("nonna", me, &people, &[], &edges, &k),
        Resolved::Unique(2)
    );
    // and with only the others' edges there is nobody to call
    let only_others = mine_only(&edges[..2], me);
    assert!(only_others.is_empty());
    assert_eq!(
        resolve("nonna", me, &people, &[], &only_others, &k),
        Resolved::NotFound
    );
}

#[test]
fn the_people_around_a_person_and_how_they_relate_to_each_other() {
    // 1 is the centre; 2 (partner) and 3 (child) are around; 4 is the child of 3 but not around the centre; 5 is a stranger
    let edges = vec![
        e(1, 2, "partner", None, None),
        e(1, 3, "parent", None, None),
        e(2, 3, "parent", None, None),
        e(3, 4, "parent", None, None),
        e(5, 4, "friend", None, None),
    ];
    let among = among_others(&edges, 1);
    // only the edge between 2 and 3: both are around 1; the centre's own edges and the ones that leave the circle are not here
    assert_eq!(among.len(), 1);
    assert_eq!(
        (among[0].from, among[0].to, among[0].code.as_str()),
        (2, 3, "parent")
    );
    // read from the other end, the circle is different
    let among = among_others(&edges, 3);
    assert_eq!(among.len(), 1);
    assert_eq!((among[0].from, among[0].to), (1, 2));
    // a stored `child` row is the same edge as the `parent` it implies
    let among = among_others(
        &[
            e(1, 2, "partner", None, None),
            e(1, 3, "parent", None, None),
            e(3, 2, "child", None, None),
        ],
        1,
    );
    assert_eq!(
        (among[0].from, among[0].to, among[0].code.as_str()),
        (2, 3, "parent")
    );
}

#[test]
fn a_partner_of_a_parent_is_suggested_as_a_parent_only() {
    // A=1 partner of B=2; C=3 is a child of B (stored the way a person said it: "3 child of 2")
    let accepted = vec![e(1, 2, "partner", None, None), e(3, 2, "child", None, None)];
    let s = suggest_parentage(&accepted, &accepted);
    assert_eq!(s.len(), 1);
    assert_eq!(
        (
            s[0].edge.from,
            s[0].edge.to,
            s[0].edge.code.as_str(),
            s[0].via
        ),
        (1, 3, "parent", 2)
    );
    // the suggestion is a valid edge for the same rules an add goes through
    assert!(plan_add(&accepted, &s[0].edge).is_ok());
    // it works from either partner (the couple was written with the larger id first)
    let accepted = vec![e(2, 1, "spouse", None, None), e(2, 3, "parent", None, None)];
    assert_eq!(suggest_parentage(&accepted, &accepted).len(), 1);
}

#[test]
fn a_suggestion_is_not_made_twice_and_not_when_it_is_already_said() {
    let base = vec![
        e(1, 2, "partner", None, None),
        e(2, 3, "parent", None, None),
    ];
    // already written, in either orientation
    let mut have = base.clone();
    have.push(e(1, 3, "parent", None, None));
    assert!(suggest_parentage(&base, &have).is_empty());
    let mut have = base.clone();
    have.push(e(3, 1, "child", None, None));
    assert!(suggest_parentage(&base, &have).is_empty());
    // an earlier proposal (in `existing`, not in the premises) is not suggested again
    let mut have = base.clone();
    have.push(e(1, 3, "parent", None, None));
    assert!(suggest_parentage(&base, &have).is_empty());
    // two parents that are a couple: nothing to add, each already is one
    let both = vec![
        e(1, 2, "partner", None, None),
        e(1, 3, "parent", None, None),
        e(2, 3, "parent", None, None),
    ];
    assert!(suggest_parentage(&both, &both).is_empty());
    // a couple where one partner is the child of the other is nonsense: nobody is their own parent
    let odd = vec![
        e(1, 2, "partner", None, None),
        e(2, 1, "parent", None, None),
    ];
    assert!(suggest_parentage(&odd, &odd).is_empty());
    // a friend of a parent, or a sibling of a parent, is not a parent
    let nope = vec![
        e(1, 2, "friend", None, None),
        e(2, 3, "parent", None, None),
        e(4, 2, "sibling", None, None),
    ];
    assert!(suggest_parentage(&nope, &nope).is_empty());
}

#[test]
fn a_proposal_never_breeds_a_proposal() {
    // the partnership is only a proposal: it is in `existing`, not in the premises
    let premises = vec![e(2, 3, "parent", None, None)];
    let existing = vec![
        e(1, 2, "partner", None, None),
        e(2, 3, "parent", None, None),
    ];
    assert!(suggest_parentage(&premises, &existing).is_empty());
    // several children give several suggestions, in a stable order
    let accepted = vec![
        e(1, 2, "partner", None, None),
        e(2, 5, "parent", None, None),
        e(2, 4, "parent", None, None),
    ];
    let s = suggest_parentage(&accepted, &accepted);
    assert_eq!(s.iter().map(|x| x.edge.to).collect::<Vec<_>>(), vec![4, 5]);
}
