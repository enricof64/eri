// SPDX-License-Identifier: MPL-2.0
//! The mass-delete guard as a person meets it: which sets are held (the floor of 10, the 20% share, the cap of 200, on the
//! very first round too, both sides counted), that a held set is held WHOLE, and that only an answer naming exactly that set
//! (its digest) applies it or undoes it. Driven through the engine against the model server and the in-memory folder.
//! Invented names only.

use eri_sync_core::engine::{Crash, Engine, EngineCfg, EngineErr, Env, RoundReport};
use eri_sync_core::plan::{Direction, MassAction, MassDecision, PlanCfg};
use eri_sync_core::sim::memfs::MemFs;
use eri_sync_core::sim::model::{ModelHandle, ModelServer};
use eri_sync_core::state::MemStore;
use eri_sync_core::types::Hash;
use std::cell::RefCell;
use std::rc::Rc;

struct Clock {
    n: u64,
    now: i64,
    /// Kill the process at this `before_op` checkpoint (counted from 1), once.
    crash_at: Option<u64>,
    ops: u64,
}

impl Env for Clock {
    fn checkpoint(&mut self, label: &'static str) -> Result<(), Crash> {
        if label == "before_op" {
            self.ops += 1;
            if self.crash_at == Some(self.ops) {
                self.crash_at = None;
                return Err(Crash);
            }
        }
        Ok(())
    }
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

fn data(i: usize) -> Vec<u8> {
    format!("file {i}").into_bytes()
}

fn name(i: usize) -> String {
    format!("f{i:05}.txt")
}

/// `n` files at the top of the space (and `in_dir` more inside `Box/`), synced once.
fn world_with(n: usize, in_dir: usize, direction: Direction) -> World {
    let srv = Rc::new(RefCell::new(ModelServer::new()));
    for i in 0..n {
        let d = data(i);
        srv.borrow_mut()
            .do_put("", &name(i), None, &Hash::of(&d), d.len() as u64, d)
            .unwrap();
    }
    if in_dir > 0 {
        srv.borrow_mut().do_mkdir("", "Box").unwrap();
        srv.borrow_mut().do_mkdir("", "Box/Inner").unwrap();
        for i in 0..in_dir {
            let d = data(100_000 + i);
            let p = if i % 2 == 0 {
                format!("Box/b{i}.txt")
            } else {
                format!("Box/Inner/b{i}.txt")
            };
            srv.borrow_mut()
                .do_put("", &p, None, &Hash::of(&d), d.len() as u64, d)
                .unwrap();
        }
    }
    let mut store = MemStore::default();
    let eng = Engine::open(
        &mut store,
        EngineCfg {
            plan: PlanCfg::default(),
            first_sync: true,
            debug: false,
        },
    )
    .unwrap();
    let mut w = World {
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
            crash_at: None,
            ops: 0,
        },
    };
    let r = w.sync();
    assert!(r.quiet, "the first download settles: {r:?}");
    // the direction of the folder as it is used afterwards (the first download is two-way, so there is something to guard)
    w.eng.cfg.plan.direction = direction;
    w
}

fn world(n: usize) -> World {
    world_with(n, 0, Direction::TwoWay)
}

impl World {
    fn sync(&mut self) -> RoundReport {
        let mut last = RoundReport::default();
        for _ in 0..40 {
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
    /// One pass with a person's answer (what `eri-sync once --confirm-mass-delete=D` does).
    fn answer(&mut self, digest: &str, action: MassAction) -> RoundReport {
        self.eng.cfg.plan.mass_decision = Some(MassDecision::new(digest, action));
        let r = self.sync();
        self.eng.cfg.plan.mass_decision = None;
        r
    }
    fn delete_here(&mut self, from: usize, to: usize) {
        for i in from..to {
            assert!(self.fs.user_delete(&name(i)));
        }
    }
    fn delete_on_server(&mut self, from: usize, to: usize) {
        for i in from..to {
            self.srv
                .borrow_mut()
                .do_delete("", &name(i), None, None, false)
                .unwrap();
        }
    }
    fn on_server(&self) -> usize {
        self.srv
            .borrow()
            .tree()
            .values()
            .filter(|(d, _)| !d)
            .count()
    }
    fn here(&self) -> usize {
        self.fs.contents().values().filter(|(d, _)| !d).count()
    }
}

fn digest(r: &RoundReport) -> String {
    r.mass.as_ref().expect("a held set").digest.clone()
}

/// (files in the folder, deleted here in one go, must it wait for a person?). The first deletion round of a fresh folder:
/// nothing in the 24-hour log, so only the round's own count decides.
const CASES: &[(usize, usize, bool)] = &[
    (10, 10, false),    // at the floor: a small folder emptied by hand goes through
    (40, 40, true),     // all of a small folder
    (40, 20, true),     // half of it
    (40, 8, false),     // a few (20%, under the floor)
    (300, 300, true),   // all of it
    (300, 20, false),   // 6.7%: ordinary tidying
    (300, 61, true),    // 20.3%
    (1200, 230, true),  // 19.2%, over the cap of 200
    (1200, 200, false), // 16.7%, at the cap
];

#[test]
fn the_floor_the_share_and_the_cap_decide_on_the_first_round() {
    for &(n, dels, hold) in CASES {
        let mut w = world(n);
        w.delete_here(0, dels);
        let r = w.sync();
        assert!(w.eng.st.deleted_log.is_empty() || !hold, "{n}/{dels}");
        if hold {
            assert!(r.guard.is_some(), "{n} files, {dels} deleted must wait");
            let m = r.mass.as_ref().unwrap();
            assert_eq!((m.count, m.on_server, m.here, m.known), (dels, dels, 0, n));
            assert_eq!(m.percent as usize, dels * 100 / n);
            assert_eq!(
                w.on_server(),
                n,
                "{n}/{dels}: nothing of the set leaves the server"
            );
            assert!(m.paths.len() <= 50 && m.paths.len() == dels.min(50));
        } else {
            assert!(r.guard.is_none() && r.quiet, "{n}/{dels}: {:?}", r.guard);
            assert_eq!(w.on_server(), n - dels);
        }
    }
}

#[test]
fn a_big_folder_does_not_lose_a_fifth_in_one_go() {
    let mut w = world(10_000);
    w.delete_here(0, 2_000);
    let r = w.sync();
    let m = r.mass.as_ref().expect("held");
    assert_eq!((m.count, m.percent, m.why), (2_000, 20, "cap"));
    assert_eq!(w.on_server(), 10_000);
    // the names are sorted and capped; the count tells the rest
    assert_eq!(m.paths.len(), 50);
    assert_eq!(m.paths[0].path, name(0));
    assert_eq!(m.keys.len(), 2_000);
}

#[test]
fn deletions_on_both_sides_are_counted_together_and_reported_apart() {
    let mut w = world(40);
    w.delete_here(0, 6);
    w.delete_on_server(20, 26);
    let r = w.sync();
    let m = r
        .mass
        .as_ref()
        .expect("6 + 6 of 40 is over the floor and the share");
    assert_eq!((m.count, m.on_server, m.here), (12, 6, 6));
    assert_eq!(w.on_server(), 34, "the server's own deletions are its own");
    assert_eq!(
        w.here(),
        34,
        "nothing here went to the trash: the set is held whole"
    );
    // each side alone would have gone through
    let mut w = world(40);
    w.delete_here(0, 6);
    assert!(w.sync().quiet);
}

#[test]
fn a_set_deleted_on_the_server_is_held_before_anything_goes_to_the_local_trash() {
    let mut w = world(40);
    w.delete_on_server(0, 40);
    let r = w.sync();
    let m = r.mass.as_ref().expect("held");
    assert_eq!((m.on_server, m.here), (0, 40));
    assert!(m.paths.iter().all(|p| p.side == "here"));
    assert_eq!(w.here(), 40);
}

#[test]
fn only_the_digest_of_the_held_set_confirms_it() {
    let mut w = world(40);
    w.delete_here(0, 20);
    let d = digest(&w.sync());
    // the same set planned again gives the same digest
    assert_eq!(digest(&w.sync()), d);
    // a wrong digest answers nothing
    let r = w.answer("0123456789abcdef", MassAction::Confirm);
    assert!(r.guard.is_some() && r.mass_applied.is_none());
    assert_eq!(w.on_server(), 40);
    // the right one applies exactly that set, and it is the person's: not in the 24-hour log
    let r = w.answer(&d, MassAction::Confirm);
    assert!(r.quiet && r.guard.is_none(), "{r:?}");
    assert_eq!(w.on_server(), 20);
    assert!(w.eng.st.deleted_log.is_empty());
    // the answer was for one pass: the next large set is held again
    w.delete_here(20, 40);
    assert!(w.sync().guard.is_some());
}

#[test]
fn a_set_that_changed_since_the_person_looked_is_not_confirmed() {
    let mut w = world(40);
    w.delete_here(0, 20);
    let d1 = digest(&w.sync());
    // one more file goes while the screen is open
    w.delete_here(20, 21);
    let r = w.answer(&d1, MassAction::Confirm);
    let d2 = digest(&r);
    assert_ne!(d1, d2);
    assert!(r.guard.is_some() && r.mass_applied.is_none());
    assert_eq!(w.on_server(), 40, "nothing of the grown set is applied");
    // a file that comes back changes the set too
    let mut w = world(40);
    w.delete_here(0, 20);
    let d1 = digest(&w.sync());
    assert!(w.fs.user_write(&name(3), &data(3)));
    let r = w.answer(&d1, MassAction::Confirm);
    assert!(r.mass_applied.is_none() && digest(&r) != d1);
    assert_eq!(w.on_server(), 40);
}

#[test]
fn restore_brings_back_files_deleted_here() {
    for dir in [Direction::TwoWay, Direction::UploadOnly] {
        let mut w = world_with(40, 0, dir);
        let before = w.fs.contents();
        w.delete_here(0, 30);
        let d = digest(&w.sync());
        let r = w.answer(&d, MassAction::Restore);
        assert_eq!(r.mass_applied, None, "the last round is quiet");
        assert!(r.quiet, "{dir:?}: {r:?}");
        assert_eq!(
            w.fs.contents(),
            before,
            "{dir:?}: every file is back with its bytes"
        );
        assert_eq!(w.on_server(), 40);
        assert!(w.sync().quiet);
        assert!(w.eng.st.quarantine.is_empty());
    }
}

#[test]
fn restore_sends_back_files_the_server_deleted() {
    for dir in [Direction::TwoWay, Direction::DownloadOnly] {
        let mut w = world_with(40, 0, dir);
        let before = w.fs.contents();
        w.delete_on_server(0, 30);
        let d = digest(&w.sync());
        let r = w.answer(&d, MassAction::Restore);
        assert!(r.quiet, "{dir:?}: {r:?}");
        assert_eq!(w.fs.contents(), before, "{dir:?}: nothing here was touched");
        assert_eq!(
            w.on_server(),
            40,
            "{dir:?}: the files are on the server again"
        );
        assert!(w.sync().quiet);
        assert!(
            w.eng.st.quarantine.is_empty(),
            "a restored file is not taken for one the server deleted on purpose: {:?}",
            w.eng.st.quarantine
        );
    }
}

#[test]
fn a_folder_deleted_here_counts_every_file_below_and_comes_back_whole() {
    let mut w = world_with(10, 30, Direction::TwoWay);
    let before = w.fs.contents();
    assert!(w.fs.user_delete("Box"));
    let r = w.sync();
    let m = r.mass.as_ref().expect("30 of 40 files");
    assert_eq!((m.count, m.on_server), (30, 30));
    assert_eq!(m.paths.len(), 1, "one entry: the folder");
    assert!(m.paths[0].is_dir && m.paths[0].files == 30);
    let d = m.digest.clone();
    let r = w.answer(&d, MassAction::Restore);
    assert!(r.quiet, "{r:?}");
    assert_eq!(w.fs.contents(), before);
    assert!(w.sync().quiet);
    // and confirmed, the folder goes in one deletion
    assert!(w.fs.user_delete("Box"));
    let d = digest(&w.sync());
    assert!(w.answer(&d, MassAction::Confirm).quiet);
    assert_eq!(w.on_server(), 10);
}

#[test]
fn a_resync_never_deletes_from_absence_without_a_person() {
    let mut w = world(30);
    // the server's history is reset (new ids): the client resyncs from what it remembered
    w.srv.borrow_mut().rebuild(true);
    w.delete_here(0, 1);
    let r = w.sync();
    let m = r
        .mass
        .as_ref()
        .expect("even one deletion after a resync waits");
    assert_eq!((m.count, m.why), (1, "resync"));
    assert_eq!(w.on_server(), 30);
    assert!(
        w.eng.st.resync.is_some(),
        "the resync is not done while it waits"
    );
    // restore: the file comes back from the server and the resync finishes
    let d = m.digest.clone();
    assert!(w.answer(&d, MassAction::Restore).quiet);
    assert_eq!(w.here(), 30);
    assert!(w.eng.st.resync.is_none());
    // the same with a yes
    let mut w = world(30);
    w.srv.borrow_mut().rebuild(true);
    w.delete_here(0, 2);
    let d = digest(&w.sync());
    assert!(w.answer(&d, MassAction::Confirm).quiet);
    assert_eq!(w.on_server(), 28);
    assert!(w.eng.st.resync.is_none());
}

impl World {
    /// A pass with an answer that is killed at the `k`-th operation; the process starts again from what the store holds.
    fn answer_cut(&mut self, digest: &str, action: MassAction, k: u64) {
        self.eng.cfg.plan.mass_decision = Some(MassDecision::new(digest, action));
        self.env.crash_at = Some(k);
        self.env.ops = 0;
        let mut crashed = false;
        for _ in 0..40 {
            match self
                .eng
                .round(&mut self.tr, &mut self.fs, &mut self.store, &mut self.env)
            {
                Err(EngineErr::Crash) => {
                    crashed = true;
                    break;
                }
                Ok(r) if r.quiet || r.guard.is_some() => break,
                Ok(_) => {}
                Err(e) => panic!("{e:?}"),
            }
        }
        assert!(crashed, "the pass was cut");
        let mut cfg = self.eng.cfg.clone();
        cfg.plan.mass_decision = None; // a new process: the answer is gone with the old one
        self.eng = Engine::open(&mut self.store, cfg).unwrap();
    }
}

#[test]
fn a_restore_cut_halfway_never_turns_into_deletions() {
    for k in [1, 2, 5, 17, 29, 30] {
        // files deleted here: what is not back yet is not deleted on the server by the next pass either
        let mut w = world(40);
        let before = w.fs.contents();
        w.delete_here(0, 30);
        let d = digest(&w.sync());
        w.answer_cut(&d, MassAction::Restore, k);
        let r = w.sync();
        assert_eq!(w.on_server(), 40, "k={k}: nothing deleted on the server");
        assert!(r.quiet, "k={k}: {r:?}");
        assert_eq!(w.fs.contents(), before, "k={k}: every file is back");
        // files the server deleted: what is not back yet on the server is still uploaded, not quarantined
        let mut w = world(40);
        let before = w.fs.contents();
        w.delete_on_server(0, 30);
        let d = digest(&w.sync());
        w.answer_cut(&d, MassAction::Restore, k);
        let r = w.sync();
        assert!(r.quiet, "k={k}: {r:?}");
        assert_eq!(w.fs.contents(), before, "k={k}");
        assert_eq!(
            w.on_server(),
            40,
            "k={k}: every file is on the server again"
        );
        assert!(
            w.eng.st.quarantine.is_empty(),
            "k={k}: {:?}",
            w.eng.st.quarantine
        );
    }
}

#[test]
fn a_restore_cut_halfway_in_a_mirror_keeps_the_rest_on_the_server() {
    for k in [1, 10, 29] {
        let mut w = world_with(40, 0, Direction::UploadOnly);
        w.delete_here(0, 30);
        let d = digest(&w.sync());
        w.answer_cut(&d, MassAction::Restore, k);
        let r = w.sync();
        assert!(r.guard.is_none(), "k={k}: {r:?}");
        assert_eq!(
            w.on_server(),
            40,
            "k={k}: a mirror deletes nothing it did not bring back"
        );
        assert!(w.here() >= 10 + (k as usize - 1).min(30), "k={k}");
    }
}

#[test]
fn what_the_scan_cannot_read_is_never_part_of_a_set_nor_confirmable_with_it() {
    use eri_sync_core::types::Unreadable;
    for why in [Unreadable::Io, Unreadable::Permission, Unreadable::Mount] {
        // a folder of 30 files that cannot be read is not 30 deletions
        let mut w = world_with(10, 30, Direction::TwoWay);
        assert!(w.fs.make_unreadable("Box", why));
        let r = w.sync();
        assert!(r.mass.is_none() && r.guard.is_none(), "{why:?}: {r:?}");
        assert_eq!(w.on_server(), 40);
        // with real deletions next to it, the set holds only those, and its digest confirms only those
        let mut w2 = world_with(40, 30, Direction::TwoWay);
        assert!(w2.fs.make_unreadable("Box", why));
        w2.delete_here(0, 20);
        let r = w2.sync();
        let m = r.mass.as_ref().expect("20 real deletions");
        assert_eq!(m.count, 20, "{why:?}: {m:?}");
        assert!(m.paths.iter().all(|p| !p.path.starts_with("Box")), "{m:?}");
        let d = m.digest.clone();
        w2.answer(&d, MassAction::Confirm);
        assert_eq!(
            w2.on_server(),
            50,
            "{why:?}: only the 20 went; Box keeps its 30"
        );
    }
}

/// The simulation with the guard as shipped and a person who confirms each held set: the no-delete generator keeps I8 (no
/// file nobody deleted ends in the server's trash or as `deleted_on_server`), and the ordinary generator keeps every invariant.
/// `ERI_SIM_GUARD_SEEDS` (default 2000 each).
#[test]
fn the_simulation_with_the_guard_on_keeps_its_invariants() {
    use eri_sync_core::sim::scenario::{ModelSim, Opts, run_scenario};
    let n = std::env::var("ERI_SIM_GUARD_SEEDS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(2000u64);
    for no_delete in [true, false] {
        let opts = Opts {
            guard: true,
            no_delete,
            ..Opts::default()
        };
        let mut fails = Vec::new();
        for seed in 0..n {
            let mut srv = ModelSim::new();
            if let Err(e) = run_scenario(seed, &mut srv, &opts) {
                fails.push(e);
            }
        }
        assert!(
            fails.is_empty(),
            "no_delete={no_delete}: {} of {n} seeds failed; first:\n{}",
            fails.len(),
            fails[0]
        );
    }
}
