// SPDX-License-Identifier: MPL-2.0
//! Scenario S8 of `scripts/sync-chaos`: a freed inode number is handed to a NEW file in the same round.
//!
//! On ext4 and f2fs (Linux, the shared storage of a phone) the number of a deleted file is reused at once. The planner binds a
//! local entry to a server item by that number, so the new file must not be taken for the old item renamed and rewritten: the
//! old bytes would be replaced on the server, and a keep-everything direction would lose the promise that a local delete stays
//! a server copy. Invented names only.
//!
//! The test states the intended behaviour, so it FAILS until the binding needs a second proof. It is `#[ignore]`d for that
//! reason (a normal `cargo test` stays green); `scripts/sync-chaos/s08-inode-reuse.sh` runs it with `--ignored`, and the
//! runner lists S8 in `known-failing.txt` until the fix is in main. Remove the `#[ignore]` with that entry.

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

fn run(direction: Direction) -> (Vec<String>, Tree) {
    let srv = Rc::new(RefCell::new(ModelServer::new()));
    let mut store = MemStore::default();
    let mut eng = Engine::open(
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
    let mut tr = ModelHandle {
        srv: srv.clone(),
        client: 0,
    };
    let mut fs = MemFs::new(false, false);
    let mut env = Clock { n: 0 };
    assert!(fs.user_write("old.pdf", OLD));
    let mut plans = Vec::new();
    let mut sync = |fs: &mut MemFs, plans: &mut Vec<String>| {
        for _ in 0..30 {
            let r: RoundReport = eng
                .round(&mut tr, fs, &mut store, &mut env)
                .expect("round");
            plans.extend(r.plan.iter().cloned());
            if r.quiet || r.guard.is_some() {
                break;
            }
        }
    };
    sync(&mut fs, &mut plans);
    if direction != Direction::DownloadOnly {
        assert!(srv.borrow().lookup("old.pdf").is_some(), "setup: uploaded");
    }
    plans.clear();

    // the person deletes the file and saves another one; the filesystem gives the new file the freed number
    let fid = fs.nodes["old.pdf"].fid;
    assert!(fs.user_delete("old.pdf"));
    assert!(fs.user_write("new.zip", NEW));
    fs.nodes.get_mut("new.zip").expect("new file").fid = fid;
    sync(&mut fs, &mut plans);
    let t = srv.borrow().tree();
    (plans, t)
}

fn assert_no_rename_and_overwrite(plans: &[String]) {
    assert!(
        !plans.iter().any(|p| p.contains("MoveRemote")),
        "a new file that got a reused inode number was taken for the old item renamed: {plans:#?}"
    );
}

#[test]
#[ignore = "known failing (M1): runs under scripts/sync-chaos until the inode binding needs a second proof"]
fn a_reused_inode_keeps_the_old_bytes_in_upload_keep() {
    let (plans, s) = run(Direction::UploadKeep);
    assert_no_rename_and_overwrite(&plans);
    let tree = s;
    assert_eq!(
        tree.get("old.pdf").and_then(|x| x.1.clone()),
        Some(Hash::of(OLD)),
        "a local delete stays a server copy in upload-keep"
    );
    assert_eq!(
        tree.get("new.zip").and_then(|x| x.1.clone()),
        Some(Hash::of(NEW))
    );
}

#[test]
#[ignore = "known failing (M1): see the first test"]
fn a_reused_inode_is_a_delete_and_a_create_in_two_way() {
    let (plans, s) = run(Direction::TwoWay);
    assert_no_rename_and_overwrite(&plans);
    let tree = s;
    assert!(!tree.contains_key("old.pdf"), "the delete went through");
    assert_eq!(
        tree.get("new.zip").and_then(|x| x.1.clone()),
        Some(Hash::of(NEW))
    );
}

#[test]
#[ignore = "known failing (M1): see the first test"]
fn a_reused_inode_is_a_delete_and_a_create_in_upload_only() {
    let (plans, s) = run(Direction::UploadOnly);
    assert_no_rename_and_overwrite(&plans);
    assert_eq!(
        s.get("new.zip").and_then(|x| x.1.clone()),
        Some(Hash::of(NEW))
    );
}

#[test]
#[ignore = "known failing (M1): see the first test"]
fn a_reused_inode_changes_nothing_on_the_server_in_download_only() {
    let (plans, s) = run(Direction::DownloadOnly);
    assert_no_rename_and_overwrite(&plans);
    assert!(
        !s.contains_key("new.zip"),
        "download-only never uploads"
    );
}
