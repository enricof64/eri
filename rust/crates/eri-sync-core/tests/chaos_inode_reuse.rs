// SPDX-License-Identifier: MPL-2.0
//! Scenario S8 of `scripts/sync-chaos`: a freed inode number is handed to a NEW file in the same round.
//!
//! On ext4 and f2fs (Linux, the shared storage of a phone) the number of a deleted file is reused at once. The planner binds a
//! local entry to a server item by that number, so the new file must not be taken for the old item renamed and rewritten: the
//! old bytes would be replaced on the server, and a keep-everything direction would lose the promise that a local delete stays
//! a server copy. Invented names only.
//!
//! An inode number names a file only while it lives, so a match on it needs a second proof: the creation time where the
//! platform gives one, the bytes otherwise (and, for a folder, what it holds). `scripts/sync-chaos/s08-inode-reuse.sh` runs
//! this file.

use eri_sync_core::engine::{Engine, EngineCfg, Env, RoundReport};
use eri_sync_core::plan::{Direction, PlanCfg};
use eri_sync_core::sim::memfs::MemFs;
use eri_sync_core::sim::model::{ModelHandle, ModelServer};
use eri_sync_core::state::MemStore;
use eri_sync_core::types::Hash;
use std::cell::RefCell;
use std::rc::Rc;

struct Clock {
    n: u64,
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
        Some(1_800_000_000)
    }
}

const OLD: &[u8] = b"the old report, version one";
const NEW: &[u8] = b"an archive that is a different thing altogether";

type Tree = std::collections::BTreeMap<String, (bool, Option<Hash>)>;

/// One client with its own folder, a model server and a store, driven round by round.
struct World {
    srv: Rc<RefCell<ModelServer>>,
    store: MemStore,
    eng: Engine,
    tr: ModelHandle,
    fs: MemFs,
    env: Clock,
    plans: Vec<String>,
}

impl World {
    fn new(direction: Direction, no_born: bool) -> World {
        let srv = Rc::new(RefCell::new(ModelServer::new()));
        let mut store = MemStore::default();
        let eng = Engine::open(
            &mut store,
            EngineCfg {
                plan: PlanCfg {
                    direction,
                    ..PlanCfg::default()
                },
                first_sync: true,
                debug: false,
            },
        )
        .unwrap();
        let tr = ModelHandle {
            srv: srv.clone(),
            client: 0,
        };
        let mut fs = MemFs::new(false, false);
        fs.no_born = no_born;
        World {
            srv,
            store,
            eng,
            tr,
            fs,
            env: Clock { n: 0 },
            plans: Vec::new(),
        }
    }

    /// Sync until quiet; returns the plans of the rounds. Fails when it does not get quiet (a loop would otherwise pass).
    fn sync(&mut self) -> Vec<String> {
        self.plans.clear();
        let mut quiet = false;
        for _ in 0..30 {
            let r: RoundReport = self
                .eng
                .round(&mut self.tr, &mut self.fs, &mut self.store, &mut self.env)
                .expect("round");
            self.plans.extend(r.plan.iter().cloned());
            if r.quiet || r.guard.is_some() {
                quiet = true;
                break;
            }
        }
        assert!(
            quiet,
            "the folder did not settle in 30 rounds: {:#?}",
            self.plans
        );
        self.plans.clone()
    }

    fn tree(&self) -> Tree {
        self.srv.borrow().tree()
    }
}

fn run(direction: Direction, no_born: bool) -> (Vec<String>, Tree) {
    let mut w = World::new(direction, no_born);
    assert!(w.fs.user_write("old.pdf", OLD));
    w.sync();
    if direction != Direction::DownloadOnly {
        assert!(
            w.srv.borrow().lookup("old.pdf").is_some(),
            "setup: uploaded"
        );
    }

    // the person deletes the file and saves another one; the filesystem gives the new file the freed number
    let fid = w.fs.nodes["old.pdf"].fid;
    assert!(w.fs.user_delete("old.pdf"));
    assert!(w.fs.user_write("new.zip", NEW));
    w.fs.nodes.get_mut("new.zip").expect("new file").fid = fid;
    let plans = w.sync();
    (plans, w.tree())
}

fn assert_no_rename_and_overwrite(plans: &[String]) {
    assert!(
        !plans.iter().any(|p| p.contains("MoveRemote")),
        "a new file that got a reused inode number was taken for the old item renamed: {plans:#?}"
    );
}

#[test]
fn a_reused_inode_keeps_the_old_bytes_in_upload_keep() {
    for no_born in [false, true] {
        let (plans, tree) = run(Direction::UploadKeep, no_born);
        assert_no_rename_and_overwrite(&plans);
        assert_eq!(
            tree.get("old.pdf").and_then(|x| x.1),
            Some(Hash::of(OLD)),
            "a local delete stays a server copy in upload-keep (no_born {no_born})"
        );
        assert_eq!(tree.get("new.zip").and_then(|x| x.1), Some(Hash::of(NEW)));
    }
}

#[test]
fn a_reused_inode_is_a_delete_and_a_create_in_two_way() {
    for no_born in [false, true] {
        let (plans, tree) = run(Direction::TwoWay, no_born);
        assert_no_rename_and_overwrite(&plans);
        assert!(!tree.contains_key("old.pdf"), "the delete went through");
        assert_eq!(tree.get("new.zip").and_then(|x| x.1), Some(Hash::of(NEW)));
    }
}

#[test]
fn a_reused_inode_is_a_delete_and_a_create_in_upload_only() {
    for no_born in [false, true] {
        let (plans, s) = run(Direction::UploadOnly, no_born);
        assert_no_rename_and_overwrite(&plans);
        assert_eq!(s.get("new.zip").and_then(|x| x.1), Some(Hash::of(NEW)));
    }
}

#[test]
fn a_reused_inode_changes_nothing_on_the_server_in_download_only() {
    for no_born in [false, true] {
        let (plans, s) = run(Direction::DownloadOnly, no_born);
        assert_no_rename_and_overwrite(&plans);
        assert!(!s.contains_key("new.zip"), "download-only never uploads");
    }
}

/// A rename is followed as a rename, with or without a creation time: one server item, no copy, nothing sent again.
#[test]
fn a_renamed_file_and_a_renamed_folder_stay_one_item() {
    for no_born in [false, true] {
        let mut w = World::new(Direction::UploadKeep, no_born);
        assert!(w.fs.user_write("report.pdf", OLD));
        assert!(w.fs.user_mkdir("Trip"));
        assert!(w.fs.user_write("Trip/a.jpg", b"first picture"));
        assert!(w.fs.user_write("Trip/b.jpg", b"second picture"));
        w.sync();
        let before = w.srv.borrow().lookup("report.pdf").expect("uploaded");
        let dir_before = w.srv.borrow().lookup("Trip").expect("folder");
        assert!(w.fs.user_rename("report.pdf", "report-2.pdf"));
        assert!(w.fs.user_rename("Trip", "Journey"));
        let plans = w.sync();
        assert!(
            !plans.iter().any(|p| p.contains("Upload")),
            "a rename sends no bytes (no_born {no_born}): {plans:#?}"
        );
        let t = w.tree();
        assert!(
            !t.contains_key("report.pdf") && !t.contains_key("Trip"),
            "{t:?}"
        );
        assert_eq!(t.get("report-2.pdf").and_then(|x| x.1), Some(Hash::of(OLD)));
        assert!(
            t.contains_key("Journey/a.jpg") && t.contains_key("Journey/b.jpg"),
            "{t:?}"
        );
        assert_eq!(
            w.srv.borrow().lookup("report-2.pdf"),
            Some(before),
            "the same item"
        );
        assert_eq!(
            w.srv.borrow().lookup("Journey"),
            Some(dir_before),
            "the same folder"
        );
    }
}

/// A file edited in place keeps its inode and its creation time: an update of the same item, not a new one.
#[test]
fn an_edited_file_with_the_same_inode_is_an_update() {
    for no_born in [false, true] {
        let mut w = World::new(Direction::TwoWay, no_born);
        assert!(w.fs.user_write("note.txt", OLD));
        w.sync();
        let id = w.srv.borrow().lookup("note.txt").expect("uploaded");
        assert!(w.fs.user_write("note.txt", NEW));
        let plans = w.sync();
        assert!(
            !plans.iter().any(|p| p.contains("MoveRemote")),
            "{plans:#?}"
        );
        assert_eq!(
            w.tree().get("note.txt").and_then(|x| x.1),
            Some(Hash::of(NEW))
        );
        assert_eq!(w.srv.borrow().lookup("note.txt"), Some(id));
    }
}

/// A folder deleted and another created under its freed inode number: the new folder's own file, with another name or
/// other bytes, must never overwrite what the server holds of the old one.
#[test]
fn a_reused_folder_inode_never_overwrites_the_old_folders_files() {
    for no_born in [false, true] {
        let mut w = World::new(Direction::UploadKeep, no_born);
        assert!(w.fs.user_mkdir("Foo"));
        assert!(w.fs.user_write("Foo/x.jpg", OLD));
        w.sync();
        let dir_fid = w.fs.nodes["Foo"].fid;
        assert!(w.fs.user_delete("Foo"));
        assert!(w.fs.user_mkdir("Bar"));
        assert!(w.fs.user_write("Bar/x.jpg", NEW));
        w.fs.nodes.get_mut("Bar").expect("folder").fid = dir_fid;
        w.sync();
        let t = w.tree();
        assert_eq!(
            t.get("Foo/x.jpg").and_then(|x| x.1),
            Some(Hash::of(OLD)),
            "the old bytes stay (no_born {no_born}): {t:?}"
        );
        assert_eq!(
            t.get("Bar/x.jpg").and_then(|x| x.1),
            Some(Hash::of(NEW)),
            "{t:?}"
        );
    }
}

/// State written by a client that did not know creation times: the first scan of a newer one adopts in place, follows a
/// rename by its bytes, and does not take a file that merely inherited a number for the old one.
#[test]
fn a_state_without_creation_times_is_adopted_and_still_safe() {
    // G1: unchanged file at the same path
    let mut w = World::new(Direction::UploadKeep, true);
    assert!(w.fs.user_write("keep.txt", OLD));
    w.sync();
    w.fs.no_born = false;
    let plans = w.sync();
    assert!(
        !plans
            .iter()
            .any(|p| p.contains("Upload") || p.contains("Download")),
        "{plans:#?}"
    );
    assert!(
        w.store
            .state
            .base
            .values()
            .any(|b| b.name == "keep.txt" && b.born.is_some()),
        "the creation time was learned"
    );
    // and a later reuse is now told apart by it alone
    let fid = w.fs.nodes["keep.txt"].fid;
    assert!(w.fs.user_delete("keep.txt"));
    assert!(w.fs.user_write("other.bin", NEW));
    w.fs.nodes.get_mut("other.bin").expect("file").fid = fid;
    let plans = w.sync();
    assert_no_rename_and_overwrite(&plans);
    assert_eq!(
        w.tree().get("keep.txt").and_then(|x| x.1),
        Some(Hash::of(OLD))
    );

    // G2: renamed without an edit, after the upgrade
    let mut w = World::new(Direction::UploadKeep, true);
    assert!(w.fs.user_write("a.txt", OLD));
    w.sync();
    let id = w.srv.borrow().lookup("a.txt").expect("uploaded");
    w.fs.no_born = false;
    assert!(w.fs.user_rename("a.txt", "b.txt"));
    let plans = w.sync();
    assert!(!plans.iter().any(|p| p.contains("Upload")), "{plans:#?}");
    assert_eq!(w.srv.borrow().lookup("b.txt"), Some(id));

    // G3: the number reused by another file, after the upgrade
    let mut w = World::new(Direction::UploadKeep, true);
    assert!(w.fs.user_write("a.txt", OLD));
    w.sync();
    w.fs.no_born = false;
    let fid = w.fs.nodes["a.txt"].fid;
    assert!(w.fs.user_delete("a.txt"));
    assert!(w.fs.user_write("c.zip", NEW));
    w.fs.nodes.get_mut("c.zip").expect("file").fid = fid;
    let plans = w.sync();
    assert_no_rename_and_overwrite(&plans);
    let t = w.tree();
    assert_eq!(t.get("a.txt").and_then(|x| x.1), Some(Hash::of(OLD)));
    assert_eq!(t.get("c.zip").and_then(|x| x.1), Some(Hash::of(NEW)));
}
