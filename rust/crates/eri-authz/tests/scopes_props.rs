// SPDX-License-Identifier: MPL-2.0
//! Properties of `eri_authz::scopes` over random registries and grants. The Python oracle
//! (`tests/scopes_golden.rs`) says Rust answers like Python on the cases it has; these say the
//! invariants of the model hold on cases nobody wrote: nothing is transitive, a deactivated
//! account sees nothing, no grant reaches a work scope, what you may write you may read, and the
//! administrator shortcut leaves the work scopes out.

use eri_authz::Registry;
use eri_authz::scopes::{Grant, Snapshot};
use proptest::prelude::*;
use serde_json::json;

const IDS: [&str; 7] = ["ann", "ben", "cy", "fam", "bot", "w-1", "w-1-agents"];

#[derive(Debug, Clone)]
struct World {
    kinds: Vec<usize>,
    active: Vec<bool>,
    admin: Vec<bool>,
    owner: Vec<Option<usize>>,
    grants: Vec<(usize, usize, bool)>,
}

fn world() -> impl Strategy<Value = World> {
    let n = IDS.len();
    (
        prop::collection::vec(0..4usize, n),
        prop::collection::vec(prop::bool::weighted(0.85), n),
        prop::collection::vec(prop::bool::weighted(0.15), n),
        prop::collection::vec(prop::option::of(0..n), n),
        prop::collection::vec((0..n, 0..n, any::<bool>()), 0..16),
    )
        .prop_map(|(kinds, active, admin, owner, grants)| World {
            kinds,
            active,
            admin,
            owner,
            grants,
        })
}

fn snapshot(w: &World, extra: Option<(usize, usize, bool)>) -> Snapshot {
    const KINDS: [&str; 4] = ["human", "shared", "agent", "work"];
    let mut users = serde_json::Map::new();
    for (i, id) in IDS.iter().enumerate() {
        users.insert(
            (*id).to_string(),
            json!({"kind": KINDS[w.kinds[i]], "active": w.active[i], "is_admin": w.admin[i],
                   "owner_id": w.owner[i].map(|o| IDS[o])}),
        );
    }
    let reg: Registry = serde_json::from_value(json!({"users": users, "primary": "ann"})).unwrap();
    let rows = w.grants.iter().copied().chain(extra);
    let grants = rows
        .map(|(s, o, member)| {
            Grant::new(
                IDS[s],
                IDS[o],
                if member { "member" } else { "reader" },
                "x",
            )
        })
        .collect();
    Snapshot::new(Some(reg), grants)
}

fn is_space_scope(s: &Snapshot, id: &str) -> bool {
    // a space scope is a work scope or the agent scope owned by one
    s.user(id)
        .is_some_and(|d| d.kind.as_deref() == Some("work"))
        || (s
            .user(id)
            .is_some_and(|d| d.kind.as_deref() == Some("agent"))
            && s.user(&s.owner_of(id))
                .is_some_and(|o| o.kind.as_deref() == Some("work")))
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(512))]

    /// Adding a grant between two other people never changes what someone else may read.
    #[test]
    fn nothing_is_transitive(w in world(), x in 0..7usize, y in 0..7usize, member in any::<bool>(), u in 0..7usize) {
        prop_assume!(x != u && !w.admin[u]);
        let before = snapshot(&w, None).scopes_of(IDS[u]);
        let after = snapshot(&w, Some((x, y, member))).scopes_of(IDS[u]);
        prop_assert_eq!(before, after);
    }

    #[test]
    fn a_deactivated_or_unknown_account_sees_nothing(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        if !w.active[u] {
            prop_assert!(s.scopes_of(IDS[u]).is_empty());
            prop_assert!(s.merge_scopes(IDS[u]).is_empty());
            prop_assert!(s.memberships(IDS[u]).is_empty());
            prop_assert!(s.expand_scopes(IDS[u]).is_empty());
        }
        prop_assert!(s.scopes_of("nobody").is_empty());
    }

    /// Only the work scope itself and the agents it owns are reachable by the one who is that scope.
    #[test]
    fn a_grant_never_reaches_a_work_scope(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        for t in s.scopes_of(IDS[u]) {
            if is_space_scope(&s, &t) {
                let own_agent = s.owner_of(&t) == IDS[u];
                prop_assert!(t == IDS[u] || own_agent, "{} reaches {t}", IDS[u]);
            }
        }
    }

    #[test]
    fn what_you_may_write_you_may_read(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        let read = s.readable_of(IDS[u]);
        for t in s.writable_of(IDS[u]) {
            prop_assert!(read.contains(&t), "{t} writable but not readable for {}", IDS[u]);
        }
    }

    #[test]
    fn the_administrator_shortcut_leaves_the_work_scopes_out(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        if s.is_admin(IDS[u]) {
            for t in s.scopes_of(IDS[u]) {
                prop_assert!(s.is_active(&t) && !is_space_scope(&s, &t), "{t}");
            }
        }
    }

    /// `expand_scopes` is the readable set, merge order first.
    #[test]
    fn expand_scopes_is_the_set_of_scopes_of(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        let mut a = s.expand_scopes(IDS[u]);
        let first = s.merge_scopes(IDS[u]);
        let set = s.scopes_of(IDS[u]);
        prop_assert_eq!(a.iter().cloned().collect::<std::collections::BTreeSet<_>>(), set.clone());
        prop_assert_eq!(a.len(), set.len());
        a.truncate(first.iter().filter(|x| set.contains(*x)).count());
        prop_assert_eq!(a, first.into_iter().filter(|x| set.contains(x)).collect::<Vec<_>>());
    }

    /// Another account's email addresses are never listed, whoever asks.
    #[test]
    fn visible_users_lists_no_foreign_emails(w in world(), u in 0..7usize) {
        let s = snapshot(&w, None);
        for v in s.visible_users(IDS[u]) {
            if v["is_self"] == json!(false) {
                prop_assert!(v.get("emails").is_none());
            }
        }
    }
}
