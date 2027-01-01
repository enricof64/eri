// SPDX-License-Identifier: MPL-2.0
//! The folder fails the way real folders fail: an entry cannot be read (a permission, an I/O error, a cloud placeholder), a
//! folder is replaced by a symlink, a permission goes away between the scan and the operations. The engine must never turn
//! "cannot read" into "deleted": nothing is deleted on the server at or below such an entry, nothing is written on it or
//! through it, it is reported with its reason, and once it can be read again the folder is in step without anybody releasing
//! anything. Invented names only.

use eri_sync_core::engine::{Engine, EngineCfg, Env, RoundReport};
use eri_sync_core::plan::{Direction, PlanCfg};
use eri_sync_core::sim::memfs::MemFs;
use eri_sync_core::sim::model::{ModelHandle, ModelServer};
use eri_sync_core::sim::scenario::{ModelSim, Opts, run_scenario, run_schedule};
use eri_sync_core::sim::schedule::Schedule;
use eri_sync_core::state::MemStore;
use eri_sync_core::types::{Hash, Unreadable};
use std::cell::RefCell;
use std::rc::Rc;

struct Ids(u64);

impl Env for Ids {
    fn new_op_id(&mut self) -> String {
        self.0 += 1;
        format!("00000000-0000-4000-8000-{:012x}", self.0)
    }
    fn stamp(&mut self) -> String {
        "stamp".into()
    }
}

struct World {
    srv: Rc<RefCell<ModelServer>>,
    fs: MemFs,
    store: MemStore,
    tr: ModelHandle,
    eng: Engine,
    env: Ids,
}

const FILES: [&str; 3] = [
    "Projects/plan.txt",
    "Projects/notes.md",
    "Projects/deep/draft.txt",
];

fn put(srv: &Rc<RefCell<ModelServer>>, path: &str, data: &[u8]) {
    let (dir, name) = path.rsplit_once('/').unwrap_or(("", path));
    let mut s = srv.borrow_mut();
    let base = s
        .lookup(path)
        .map(|id| eri_sync_core::transport::PutBase::Etag(s.ritem(&s.items[&id]).etag));
    s.do_put(
        "",
        &format!("{dir}/{name}"),
        base.as_ref(),
        &Hash::of(data),
        data.len() as u64,
        data.to_vec(),
    )
    .unwrap();
}

fn world(direction: Direction) -> World {
    let srv = Rc::new(RefCell::new(ModelServer::new()));
    for d in ["Projects", "Projects/deep"] {
        srv.borrow_mut().do_mkdir("", d).unwrap();
    }
    for f in FILES {
        put(&srv, f, f.as_bytes());
    }
    let mut store = MemStore::default();
    let eng = Engine::open(
        &mut store,
        EngineCfg {
            plan: PlanCfg::default(),
            first_sync: true,
            debug: true,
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
        env: Ids(0),
    };
    assert!(w.sync().quiet);
    assert_eq!(w.fs.contents().len(), 5, "set-up: {:?}", w.fs.contents());
    // a mirror or an inbox starts from a folder in step with the server
    w.eng.cfg.plan.direction = direction;
    w
}

impl World {
    fn round(&mut self) -> RoundReport {
        let r = self
            .eng
            .round(&mut self.tr, &mut self.fs, &mut self.store, &mut self.env)
            .expect("round");
        assert!(
            self.fs.touched_unreadable.is_empty(),
            "the engine called the folder on an entry it could not read: {:?}",
            self.fs.touched_unreadable
        );
        r
    }
    fn sync(&mut self) -> RoundReport {
        let mut last = RoundReport::default();
        for _ in 0..30 {
            last = self.round();
            if last.quiet || last.guard.is_some() {
                break;
            }
        }
        last
    }
    fn on_server(&self, path: &str) -> bool {
        self.srv.borrow().lookup(path).is_some()
    }
    fn server_has_all(&self) {
        for f in FILES {
            assert!(self.on_server(f), "{f} left the server");
        }
    }
    /// Readable again, and then in step with nothing held back.
    fn heals(&mut self) {
        self.fs.heal_unreadable();
        let mut r = self.sync();
        // a file seen again is read once it has been seen unchanged (the settle rule)
        if !r.quiet || r.unreadable > 0 {
            r = self.sync();
        }
        assert!(
            r.quiet && r.unreadable == 0 && r.blocked.is_empty(),
            "{r:?}"
        );
        assert!(
            self.eng.st.quarantine.is_empty(),
            "{:?}",
            self.eng.st.quarantine
        );
        assert!(self.eng.st.parked.is_empty(), "{:?}", self.eng.st.parked);
    }
}

const SYNCING: [Direction; 3] = [
    Direction::TwoWay,
    Direction::UploadOnly,
    Direction::UploadKeep,
];

#[test]
fn a_file_that_cannot_be_read_stays_on_the_server_and_heals_by_itself() {
    for why in [Unreadable::Permission, Unreadable::Io, Unreadable::Dataless] {
        for d in SYNCING {
            let mut w = world(d);
            assert!(w.fs.make_unreadable("Projects/plan.txt", why));
            let r = w.sync();
            assert!(r.quiet, "{r:?}");
            assert_eq!(r.unreadable, 1);
            assert_eq!(
                r.blocked,
                vec![("Projects/plan.txt".to_owned(), why.why())],
                "{d:?}"
            );
            w.server_has_all();
            w.heals();
            w.server_has_all();
        }
    }
}

#[test]
fn a_folder_that_cannot_be_read_keeps_what_it_holds_and_the_servers_changes_wait() {
    for d in SYNCING {
        let mut w = world(d);
        assert!(w.fs.make_unreadable("Projects", Unreadable::Permission));
        // meanwhile another device edits a file in it and adds one
        put(&w.srv, "Projects/notes.md", b"edited elsewhere");
        put(&w.srv, "Projects/new.txt", b"new elsewhere");
        let r = w.sync();
        assert!(r.quiet, "{r:?}");
        assert_eq!(
            r.blocked,
            vec![("Projects".to_owned(), "unreadable: permission".to_owned())]
        );
        w.server_has_all();
        assert!(w.on_server("Projects/new.txt"));
        w.heals();
        w.server_has_all();
        if d == Direction::TwoWay {
            let c = w.fs.contents();
            assert_eq!(
                c["Projects/notes.md"].1,
                Some(Hash::of(b"edited elsewhere"))
            );
            assert!(c.contains_key("Projects/new.txt"));
        }
    }
}

#[test]
fn a_deletion_on_the_server_below_a_folder_that_cannot_be_read_arrives_once_it_can() {
    let mut w = world(Direction::TwoWay);
    assert!(w.fs.make_unreadable("Projects/deep", Unreadable::Io));
    w.srv
        .borrow_mut()
        .do_delete("", "Projects/deep/draft.txt", None, None, false)
        .unwrap();
    assert!(w.sync().quiet);
    assert!(
        w.eng.st.base.values().any(|b| b.name == "draft.txt"),
        "the base keeps what it cannot check"
    );
    w.heals();
    // the person's copy goes to the sync trash, as any deletion from the server does; nothing is held as "deleted on server"
    assert!(!w.fs.contents().contains_key("Projects/deep/draft.txt"));
    assert!(
        w.fs.trash
            .iter()
            .any(|(p, _)| p == "Projects/deep/draft.txt")
    );
}

#[test]
fn a_symlink_in_place_of_a_synced_folder_deletes_nothing_and_nothing_is_written_through_it() {
    for d in SYNCING {
        let mut w = world(d);
        // the folder went to another disk and a link was left in its place
        assert!(w.fs.user_symlink("Projects"));
        put(&w.srv, "Projects/new.txt", b"new elsewhere");
        let r = w.sync();
        assert!(r.quiet, "{r:?}");
        assert_eq!(
            r.unreadable, 0,
            "a link never will be synced: reported, not waited for"
        );
        assert_eq!(
            r.blocked,
            vec![("Projects".to_owned(), "unreadable: symlink".to_owned())]
        );
        w.server_has_all();
        assert!(w.on_server("Projects/new.txt"));
    }
}

#[test]
fn a_permission_taken_away_between_the_scan_and_the_upload_only_replans() {
    for d in SYNCING {
        let mut w = world(d);
        assert!(w.fs.user_write("Projects/plan.txt", b"edited here"));
        w.fs.unreadable_after_scan
            .insert("Projects/plan.txt".into(), Unreadable::Permission);
        let r = w.round();
        assert!(r.replanned >= 1 && r.done == 0, "{r:?}");
        let r = w.sync();
        assert!(r.quiet && r.unreadable == 1, "{r:?}");
        w.server_has_all();
        w.heals();
        let (_, h) = w.srv.borrow().tree()["Projects/plan.txt"];
        assert_eq!(
            h,
            Some(Hash::of(b"edited here")),
            "{d:?}: the edit goes up once it can be read"
        );
    }
}

#[test]
fn a_folder_that_cannot_be_read_during_a_resync_is_not_taken_for_deleted() {
    let mut w = world(Direction::TwoWay);
    assert!(w.fs.make_unreadable("Projects", Unreadable::Io));
    // the server's history starts again (a restore): the client resyncs with what its old base said as hints
    w.srv.borrow_mut().rebuild(false);
    let r = w.sync();
    assert!(r.quiet, "{r:?}");
    w.server_has_all();
    w.heals();
    w.server_has_all();
}

/// The same faults inside the random scenarios: every invariant, plus "no deletion on the server of what the folder could
/// not read" and "no call on it", over a few thousand seeds (more with `ERI_SIM_FS_SEEDS`).
#[test]
fn simulated_folders_that_fail_lose_nothing_and_converge_once_readable() {
    let n = std::env::var("ERI_SIM_FS_SEEDS")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(3000u64);
    let opts = Opts {
        fs_faults: true,
        suite: ("unreadable", "replay_fs_faults"),
        ..Opts::default()
    };
    let mut fails = Vec::new();
    for seed in 0..n {
        let mut srv = ModelSim::new();
        if let Err(e) = run_scenario(seed, &mut srv, &opts) {
            fails.push(e);
        }
    }
    let mut kinds = std::collections::BTreeMap::<String, u32>::new();
    for f in &fails {
        let l = f.lines().nth(1).unwrap_or_default().trim();
        let k: String = l.chars().take(14).collect();
        *kinds.entry(k).or_default() += 1;
        eprintln!("FAIL {} {l}", f.lines().next().unwrap_or_default());
    }
    assert!(
        fails.is_empty(),
        "{} of {n} seeds failed: {kinds:#?}; first:\n{}",
        fails.len(),
        fails[0]
    );
}

#[test]
fn replay_fs_faults() {
    let Some(seed) = std::env::var("ERI_SIM_SEED")
        .ok()
        .and_then(|v| v.parse::<u64>().ok())
    else {
        return;
    };
    let opts = Opts {
        fs_faults: true,
        trace: std::env::var("ERI_SIM_TRACE").is_ok(),
        ..Opts::default()
    };
    if let Err(e) = run_scenario(seed, &mut ModelSim::new(), &opts) {
        panic!("{e}");
    }
}

/// The schedule text keeps the new steps (a shrunk failure can be recorded as a file).
#[test]
fn fault_steps_survive_the_schedule_text() {
    let t = "header seed=1 i5=0 clients=ci0nf0,ci0nf1\n\
             create 0 a v1\n\
             sync 0 0,0,0 crash=- fseed=1\n\
             unreadable 0 a io 1\n\
             link 1 b\n\
             sync 0 0,0,0 crash=- fseed=2\n";
    let s = Schedule::from_text(t).unwrap();
    assert_eq!(Schedule::from_text(&s.to_text()).unwrap(), s);
    let o = run_schedule(&s, &mut ModelSim::new(), &Opts::default());
    assert!(o.bad.is_empty(), "{:#?}", o.bad);
}
