// SPDX-License-Identifier: MPL-2.0
fn main() {
    // Only these commands exist for the local setup page. Listing them turns
    // every command into something a capability must grant, and the one
    // capability (capabilities/setup.json) names the `setup` window alone: a
    // page loaded from the server gets no IPC at all.
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["get_config", "save_config", "request_accessibility", "get_computer", "set_computer", "rearm_computer", "get_pending", "answer_approval", "update_state", "update_answer", "offline_overview", "offline_conversation", "offline_note", "offline_retry", "local_state", "local_detect", "local_save_source", "local_remove_source", "local_consent", "local_set_last", "local_chat", "local_stop", "local_open_server", "local_open", "local_set_budget", "local_launch_state", "local_launch_set", "local_launch_start", "local_launch_stop", "local_check_model"]),
        ),
    )
    .expect("tauri build failed");
}
