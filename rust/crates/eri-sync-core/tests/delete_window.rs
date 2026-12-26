// SPDX-License-Identifier: MPL-2.0
//! The cumulative mass-delete guard: a slow trickle of deletions (a small folder, or a process that removes a few files every round)
//! is held to the same percentage as a burst, counted over the last 24 hours. Invented names only.

use eri_sync_core::engine::{Engine, EngineCfg, Env, RoundReport};
use eri_sync_core::plan::PlanCfg;
use eri_sync_core::sim::memfs::MemFs;
use eri_sync_core::sim::model::{ModelHandle, ModelServer};
use eri_sync_core::state::MemStore;
use eri_sync_core::types::Hash;
use std::cell::RefCell;
use std::rc::Rc;

struct Clock {
    n: u64,
    now: i64,
}

impl Env for Clock {
    fn new_op_id(&mut self) -> String {
        self.n += 1;
        format!("00000000-0000-4000-8000-{:012x}", self.n)
    }
    fn stamp(&mut self) -> String {
        "stamp".into()
    }
    fn now_secs(&mut self) -> Option<i64> {
        Some(self.now)
    }
}

struct World {
    srv: Rc<RefCell<ModelServer>>,
    fs: MemFs,
    store: MemStore,
    tr: ModelHandle,
    eng: Engine,
    env: Clock,
}

fn world(n_files: usize, cfg: PlanCfg) -> World {
    let srv = Rc::new(RefCell::new(ModelServer::new()));
    for i in 0..n_files {
        let data = format!("file {i}");
        srv.borrow_mut()
            .do_put(
                "",
                &format!("f{i}.txt"),
                None,
                &Hash::of(data.as_bytes()),
                data.len() as u64,
                data.into_bytes(),
            )
            .unwrap();
    }
    let mut store = MemStore::default();
    let eng = Engine::open(
        &mut store,
        EngineCfg {
            plan: cfg,
            first_sync: true,
            debug: false,
        },
    )
    .unwrap();
    World {
        tr: ModelHandle {
            srv: srv.clone(),
            client: 0,
        },
        srv,
        fs: MemFs::new(false, false),
        store,
        eng,
        env: Clock {
            n: 0,
            now: 1_800_000_000,
        },
    }
}

impl World {
    fn sync(&mut self) -> RoundReport {
        let mut last = RoundReport::default();
        for _ in 0..30 {
            last = self
                .eng
                .round(&mut self.tr, &mut self.fs, &mut self.store, &mut self.env)
                .expect("round");
            if last.quiet || last.guard.is_some() {
                break;
            }
        }
        last
    }
    fn delete_here(&mut self, from: usize, to: usize) {
        for i in from..to {
            assert!(self.fs.user_delete(&format!("f{i}.txt")));
        }
    }
    fn on_server(&self) -> usize {
        (0..30)
            .filter(|i| self.srv.borrow().lookup(&format!("f{i}.txt")).is_some())
            .count()
    }
}

#[test]
fn a_trickle_of_deletions_over_a_day_trips_the_guard_and_the_window_slides() {
    let mut w = world(30, PlanCfg::default());
    assert!(w.sync().quiet);
    assert_eq!(w.on_server(), 30);
    // 4 + 4: 8 of 30 in a day is under the window floor, both go through
    w.delete_here(0, 4);
    assert!(w.sync().quiet);
    w.env.now += 3600;
    w.delete_here(4, 8);
    assert!(w.sync().quiet);
    assert_eq!(w.on_server(), 22);
    // 4 more: 12 of 30 in 24 hours is over 20%: it asks, and nothing more leaves the server
    w.env.now += 3600;
    w.delete_here(8, 12);
    let r = w.sync();
    assert!(
        r.guard
            .as_deref()
            .is_some_and(|g| g.contains("last 24 hours")),
        "{:?}",
        r.guard
    );
    assert_eq!(w.on_server(), 22, "held back, not applied");
    // a day later the first deletions are out of the window: the same four are fine now
    w.env.now += 25 * 3600;
    let r = w.sync();
    assert!(r.guard.is_none(), "{:?}", r.guard);
    assert_eq!(w.on_server(), 18);
}

#[test]
fn deletions_a_person_confirmed_are_not_held_against_the_next_ones() {
    let mut w = world(
        30,
        PlanCfg {
            confirm_mass: true,
            ..PlanCfg::default()
        },
    );
    assert!(w.sync().quiet);
    w.delete_here(0, 12);
    assert!(w.sync().quiet);
    assert!(
        w.eng.st.deleted_log.is_empty(),
        "a confirmed batch is not logged"
    );
}
