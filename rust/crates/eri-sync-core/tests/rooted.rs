// SPDX-License-Identifier: MPL-2.0
//! A client that syncs ONE FOLDER of a space (`Rooted`), driven against the model server and the in-memory folder: what
//! happens to files that LEAVE the folder (moved out by somebody else, still alive) versus files that are deleted, and what
//! happens to changes elsewhere in the space. Invented names only.

use eri_sync_core::engine::{Engine, EngineCfg, Env, RoundReport};
use eri_sync_core::plan::PlanCfg;
use eri_sync_core::rooted::Rooted;
use eri_sync_core::sim::memfs::MemFs;
use eri_sync_core::sim::model::{ModelHandle, ModelServer};
use eri_sync_core::state::MemStore;
use eri_sync_core::types::{Hash, Rid};
use std::cell::RefCell;
use std::rc::Rc;

struct E(u64);

impl Env for E {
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
    tr: Rooted<ModelHandle>,
    eng: Engine,
    env: E,
}

fn put(srv: &Rc<RefCell<ModelServer>>, path: &str, data: &[u8]) {
    srv.borrow_mut()
        .do_put(
            "",
            path,
            None,
            &Hash::of(data),
            data.len() as u64,
            data.to_vec(),
        )
        .unwrap();
}

/// A space with `Downloads/` (the synced folder) and `Archive/`, a client rooted at `Downloads`.
fn world(n_files: usize, cfg: PlanCfg) -> World {
    let srv = Rc::new(RefCell::new(ModelServer::new()));
    srv.borrow_mut().do_mkdir("", "Downloads").unwrap();
    srv.borrow_mut().do_mkdir("", "Archive").unwrap();
    for i in 0..n_files {
        put(
            &srv,
            &format!("Downloads/f{i}.pdf"),
            format!("file {i}").as_bytes(),
        );
    }
    put(&srv, "Archive/old.txt", b"old");
    let root = Rid(srv.borrow().lookup("Downloads").unwrap().to_string());
    let tr = Rooted::new(
        ModelHandle {
            srv: srv.clone(),
            client: 0,
        },
        root,
        "Downloads",
    );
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
        srv,
        fs: MemFs::new(false, false),
        store,
        tr,
        eng,
        env: E(0),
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
            if last.quiet || last.guard.is_some() || last.revoked {
                break;
            }
        }
        last
    }

    fn files(&self) -> Vec<String> {
        self.fs
            .contents()
            .into_iter()
            .filter(|(_, (d, _))| !d)
            .map(|(p, _)| p)
            .collect()
    }

    fn mv(&self, from: &str, to: &str) {
        self.srv.borrow_mut().do_move("", from, to, None).unwrap();
    }
}

#[test]
fn only_the_folder_comes_down_not_the_rest_of_the_space() {
    let mut w = world(3, PlanCfg::default());
    let r = w.sync();
    assert!(r.quiet, "{r:?}");
    assert_eq!(w.files(), ["f0.pdf", "f1.pdf", "f2.pdf"]);
    // a change elsewhere in the space is none of this client's business
    put(&w.srv, "Archive/new.txt", b"elsewhere");
    assert!(w.sync().quiet);
    assert_eq!(w.files().len(), 3);
}

#[test]
fn new_local_files_go_up_into_the_folder_not_the_space_root() {
    let mut w = world(1, PlanCfg::default());
    assert!(w.sync().quiet);
    w.fs.user_write("fresh.txt", b"hello");
    assert!(w.sync().quiet);
    assert!(w.srv.borrow().lookup("Downloads/fresh.txt").is_some());
    assert!(w.srv.borrow().lookup("fresh.txt").is_none());
}

#[test]
fn a_batch_moved_out_of_the_folder_is_not_a_mass_delete() {
    // 80 files, all filed away (moved out, alive in Archive): well past the guard (more than 50 and more than 20%)
    let mut w = world(80, PlanCfg::default());
    assert!(w.sync().quiet);
    assert_eq!(w.files().len(), 80);
    for i in 0..80 {
        w.mv(&format!("Downloads/f{i}.pdf"), &format!("Archive/f{i}.pdf"));
    }
    let r = w.sync();
    assert!(r.guard.is_none(), "the guard must not trip: {:?}", r.guard);
    assert!(r.quiet, "{r:?}");
    assert!(w.files().is_empty(), "the local copies left with the files");
    // nothing was destroyed: every local copy is in the sync trash
    assert_eq!(w.fs.trash.len(), 80);
    // and the files are alive on the server, in Archive
    assert!(w.srv.borrow().lookup("Archive/f7.pdf").is_some());
    // the marker is gone once the base entry is
    assert!(w.eng.st.left.is_empty(), "{:?}", w.eng.st.left.len());
}

#[test]
fn a_batch_deleted_on_the_server_still_trips_the_guard() {
    let mut w = world(80, PlanCfg::default());
    assert!(w.sync().quiet);
    for i in 0..80 {
        w.srv
            .borrow_mut()
            .do_delete("", &format!("Downloads/f{i}.pdf"), None, None, false)
            .unwrap();
    }
    let r = w.sync();
    assert!(r.guard.is_some(), "a real deletion of 80 files must ask");
    assert_eq!(
        w.files().len(),
        80,
        "nothing local is touched while it asks"
    );
}

#[test]
fn left_files_go_through_even_when_a_real_mass_delete_is_held_back() {
    let mut w = world(120, PlanCfg::default());
    assert!(w.sync().quiet);
    for i in 0..60 {
        w.srv
            .borrow_mut()
            .do_delete("", &format!("Downloads/f{i}.pdf"), None, None, false)
            .unwrap();
    }
    for i in 60..70 {
        w.mv(&format!("Downloads/f{i}.pdf"), &format!("Archive/f{i}.pdf"));
    }
    let r = w.sync();
    assert!(r.guard.is_some());
    // the ten that left are gone from the folder; the sixty deleted wait for a yes
    assert_eq!(w.files().len(), 110);
    assert!(!w.files().contains(&"f65.pdf".to_owned()));
    assert!(w.files().contains(&"f5.pdf".to_owned()));
}

#[test]
fn a_file_moved_back_into_the_folder_comes_again() {
    let mut w = world(2, PlanCfg::default());
    assert!(w.sync().quiet);
    w.mv("Downloads/f0.pdf", "Archive/f0.pdf");
    assert!(w.sync().quiet);
    assert_eq!(w.files(), ["f1.pdf"]);
    w.mv("Archive/f0.pdf", "Downloads/f0.pdf");
    assert!(w.sync().quiet);
    assert_eq!(w.files(), ["f0.pdf", "f1.pdf"]);
    assert!(w.eng.st.left.is_empty());
}

#[test]
fn a_file_edited_here_before_it_left_is_kept_and_uploaded_again() {
    let mut w = world(2, PlanCfg::default());
    assert!(w.sync().quiet);
    w.fs.user_write("f0.pdf", b"my edit"); // edit beats delete, also when the other side moved it away
    w.mv("Downloads/f0.pdf", "Archive/f0.pdf");
    assert!(w.sync().quiet);
    assert_eq!(
        w.fs.nodes.get("f0.pdf").map(|n| n.data.clone()),
        Some(b"my edit".to_vec())
    );
    assert!(w.srv.borrow().lookup("Downloads/f0.pdf").is_some());
}

#[test]
fn a_folder_that_left_takes_its_files_with_it() {
    let mut w = world(0, PlanCfg::default());
    w.srv.borrow_mut().do_mkdir("", "Downloads/trip").unwrap();
    put(&w.srv, "Downloads/trip/a.jpg", b"a");
    put(&w.srv, "Downloads/trip/b.jpg", b"b");
    assert!(w.sync().quiet);
    assert_eq!(w.files(), ["trip/a.jpg", "trip/b.jpg"]);
    w.mv("Downloads/trip", "Archive/trip");
    assert!(w.sync().quiet);
    assert!(w.files().is_empty());
    assert!(w.srv.borrow().lookup("Archive/trip/a.jpg").is_some());
}

#[test]
fn the_synced_folder_itself_deleted_ends_the_sync_and_deletes_nothing() {
    let mut w = world(3, PlanCfg::default());
    assert!(w.sync().quiet);
    // a client that sees the folder disappear (and all it held) must stop, not empty the local folder
    w.srv.borrow_mut().revoked.clear();
    for i in 0..3 {
        w.srv
            .borrow_mut()
            .do_delete("", &format!("Downloads/f{i}.pdf"), None, None, false)
            .unwrap();
    }
    w.srv
        .borrow_mut()
        .do_delete("", "Downloads", None, None, false)
        .unwrap();
    let r = w.sync();
    assert!(r.revoked, "{r:?}");
    assert_eq!(w.files().len(), 3, "nothing local was deleted");
}
