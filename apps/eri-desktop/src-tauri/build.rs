fn main() {
    // Only these commands exist for the local setup page. Listing them turns
    // every command into something a capability must grant, and the one
    // capability (capabilities/setup.json) names the `setup` window alone: a
    // page loaded from the server gets no IPC at all.
    tauri_build::try_build(
        tauri_build::Attributes::new().app_manifest(
            tauri_build::AppManifest::new().commands(&["get_config", "save_config", "request_accessibility", "get_computer", "set_computer", "rearm_computer", "get_pending", "answer_approval", "offline_overview", "offline_conversation", "offline_note", "offline_retry"]),
        ),
    )
    .expect("tauri build failed");
}
