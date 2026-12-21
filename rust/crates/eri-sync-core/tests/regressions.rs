// SPDX-License-Identifier: MPL-2.0
//! Seeds the simulation once failed, shrunk to what they show, kept as named tests. Each one runs the whole scenario
//! (the seed is the reproduction) in the real planner and engine and asserts every invariant.

use eri_sync_core::sim::scenario::{ModelSim, Opts, run_scenario, run_schedule};
use eri_sync_core::sim::schedule::Schedule;

/// A recorded minimal schedule (tests/schedules/*.sched): survives changes of the generator, unlike a seed number.
fn schedule_passes(text: &str) {
    let sch = Schedule::from_text(text).expect("schedule");
    let mut srv = ModelSim::new();
    let o = run_schedule(&sch, &mut srv, &Opts::default());
    assert!(o.bad.is_empty(), "{:#?}", o.bad);
}

fn passes(seed: u64) {
    let mut srv = ModelSim::new();
    if let Err(e) = run_scenario(seed, &mut srv, &Opts::default()) {
        panic!("{e}");
    }
}

/// A file renamed by hand after the server moved and deleted it, then an epoch change: its bytes were synced once and the
/// server no longer has them, so after the resync they are quarantined (matched by content, not by the old path).
#[test]
fn renamed_file_after_an_epoch_change_is_not_uploaded_as_new() {
    passes(697);
}

/// Bytes the server deleted (its trash holds them) are never uploaded as new: `/reconcile` evidence, not a guess.
#[test]
fn a_local_file_with_server_deleted_bytes_is_quarantined() {
    for s in [590, 1009, 1170, 1419] {
        passes(s);
    }
}

/// I3: a folder the journal names again after it came back (restored, or deleted and re-created within one poll) is listed
/// again, and what it no longer holds is dropped, so the client's view of the tree equals the server's.
#[test]
fn a_folder_that_reappears_is_listed_again() {
    passes(459);
}

/// A retried operation can answer with the stored result of an item that was deleted since; nothing may be bound to it.
#[test]
fn a_retried_mkdir_whose_stored_result_is_dead_binds_nothing() {
    passes(1970);
}

/// A client in a resync holds a folder and a file in it; before the resync ends another client creates a folder with the
/// same name key. What stands at or under that name waits for the normal planner (it used to upload under a parent the
/// server does not have, forever: ParentMissing, then "stuck").
#[test]
fn resync_waits_for_a_folder_that_arrived_after_the_listing() {
    schedule_passes(include_str!("schedules/late_folder_same_key.sched"));
}

/// Both sides respell a folder (NFD to NFC): names compare up to normalisation, so that is no move (it used to plan
/// `MoveLocal` from "é" to "é" for ever).
#[test]
fn a_respelling_of_a_name_is_not_a_move() {
    schedule_passes(include_str!("schedules/nfc_spelling_move.sched"));
}

/// The person's move and the other side's move together make a cycle: the server's tree wins and the local move is undone.
#[test]
fn a_move_that_makes_a_cycle_with_the_servers_tree_yields() {
    schedule_passes(include_str!("schedules/move_cycle_server_wins.sched"));
}

/// A renamed copy (a client without file ids) of an item the server deleted is asked about, not uploaded as new.
#[test]
fn a_renamed_copy_of_a_deleted_item_is_not_uploaded_as_new() {
    schedule_passes(include_str!(
        "schedules/renamed_copy_of_a_deleted_item.sched"
    ));
}

/// A file parked in a blocked folder whose item the server deleted leaves no base entry behind (it was a ghost: I3).
#[test]
fn a_parked_item_deleted_on_the_server_leaves_no_ghost_in_the_base() {
    schedule_passes(include_str!(
        "schedules/parked_item_deleted_on_server.sched"
    ));
}

/// A create whose answer was lost is resolved by asking the server (spec 0994): the renamed file is that item. With
/// `ERI_SIM_NO_LOOKUP=1` (a server without the endpoint) this schedule fails: that is what the lookup is for.
#[test]
fn a_lost_answer_is_resolved_by_the_op_lookup() {
    if std::env::var("ERI_SIM_NO_LOOKUP").is_ok() {
        return;
    }
    schedule_passes(include_str!("schedules/lost_ack_then_rename.sched"));
}

/// A client without file ids renamed a synced file and the server deleted it: the bytes bind the file to its item (one base
/// file, one local file), so the delete wins (it used to be uploaded again: the largest cluster of the first table).
#[test]
fn an_idless_rename_followed_by_a_server_delete_does_not_resurrect() {
    schedule_passes(include_str!(
        "schedules/idless_rename_then_server_delete.sched"
    ));
}

/// The same when the old name was reused for a new file on a case-folding client: bytes decide, not the path.
#[test]
fn an_idless_rename_with_the_old_name_reused_does_not_resurrect() {
    schedule_passes(include_str!(
        "schedules/idless_rename_then_old_name_reused.sched"
    ));
}

/// An unknown outcome (a lost answer, then an epoch change: the server cannot say) is not "not applied": the renamed file is
/// held back instead of uploaded as new.
#[test]
fn an_unknown_outcome_holds_the_bytes_back() {
    schedule_passes(include_str!("schedules/lost_answer_then_rebuild.sched"));
}

/// A file renamed to the name the server now uses for the folder that holds it steps aside, then lands (it used to wait on
/// itself for ever).
#[test]
fn an_item_standing_where_its_parent_must_be_steps_aside() {
    schedule_passes(include_str!("schedules/move_aside_for_a_folder.sched"));
}

/// Names that differ only in case make a create wait for a move and the move wait for the parent: after rounds without
/// progress the operations are reported as "not synced on this device" and left alone (no loop, no loss).
#[test]
fn a_key_deadlock_ends_as_not_synced_on_this_device() {
    let sch = Schedule::from_text(include_str!("schedules/key_deadlock_is_parked.sched")).unwrap();
    let mut srv = ModelSim::new();
    let o = run_schedule(&sch, &mut srv, &Opts::default());
    assert!(o.bad.is_empty(), "{:#?}", o.bad);
    assert!(o.rep.parked > 0, "the deadlock was expected to end parked");
}

/// After a compaction the resync follows a rename by content (one item, one file) instead of uploading a twin that a later
/// deletion of the original cannot reach.
#[test]
fn a_resync_follows_a_rename_by_content() {
    schedule_passes(include_str!("schedules/resync_renamed_by_content.sched"));
}

#[test]
fn a_file_held_back_as_an_edit_stays_held_until_released() {
    schedule_passes(include_str!("schedules/held_edit_stays_held.sched"));
}

#[test]
fn a_lost_update_answer_is_resolved_by_the_lookup() {
    schedule_passes(include_str!(
        "schedules/lost_update_answer_then_server_put.sched"
    ));
}

#[test]
fn a_retried_result_is_bound_only_after_a_successful_stat() {
    schedule_passes(include_str!("schedules/retried_mkdir_stat_lost.sched"));
}

#[test]
fn the_same_place_by_name_is_not_a_move() {
    schedule_passes(include_str!("schedules/same_place_is_not_a_move.sched"));
}

#[test]
fn a_place_under_a_blocked_name_is_reported() {
    schedule_passes(include_str!("schedules/place_under_a_blocked_name.sched"));
}

#[test]
fn a_resync_follows_a_rename_by_content_when_the_server_moved_it_too() {
    schedule_passes(include_str!(
        "schedules/resync_follows_a_server_move_by_content.sched"
    ));
}

#[test]
fn a_file_renamed_onto_a_name_is_not_an_edit_of_its_item() {
    schedule_passes(include_str!(
        "schedules/renamed_onto_a_name_is_not_an_edit.sched"
    ));
}

#[test]
fn an_idless_file_replaced_by_a_renamed_one_binds_by_bytes() {
    schedule_passes(include_str!(
        "schedules/idless_replaced_by_a_renamed_file.sched"
    ));
}

/// `a` and `A` live side by side on a volume that tells cases apart: a differently-cased item that waits on a move that
/// cannot happen (its folder is a blocked name) does not keep the other one from landing.
#[test]
fn a_case_twin_waiting_on_a_parked_move_does_not_block_the_other() {
    schedule_passes(include_str!(
        "schedules/case_twin_waits_on_a_parked_move.sched"
    ));
}

#[test]
fn a_case_twin_after_a_compaction_and_server_moves_lands() {
    schedule_passes(include_str!(
        "schedules/case_twin_waits_on_a_server_move.sched"
    ));
}
