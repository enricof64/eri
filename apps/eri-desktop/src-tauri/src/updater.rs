// SPDX-License-Identifier: AGPL-3.0-only
//! Automatic updates (SPEC §762) with `tauri-plugin-updater`.
//!
//! The feed is the project's GitHub Releases: the release workflow publishes, per product and platform, a tiny manifest
//! `latest-<product>-<target>-<arch>.json` on the fixed pre-release `desktop-latest` (a fixed URL: `/releases/latest` ignores
//! pre-releases and the Android tags `v1.0.N` live in the same repository). The updater fills `{{target}}` and `{{arch}}`
//! itself, so one product's two platforms never share a file and never race. The bundle is verified against the public key in
//! `tauri.conf.json` (`plugins.updater.pubkey`); the private key is a CI secret and never in the repository.
//!
//! Behaviour: a quiet check shortly after start and then daily; when a newer version exists a dialog asks «Update and restart»
//! or «Later» (never installs unasked); the app menu has «Check for Updates…» which also says when there is nothing new or the
//! feed cannot be reached. `"auto_update": false` in `config.json` stops the background checks (the menu item still works).
//! Debug builds never check.

use tauri::{AppHandle, Manager, Url};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};
use tauri_plugin_updater::UpdaterExt;

const FEED_BASE: &str = "https://github.com/enricof64/eri/releases/download/desktop-latest";
const FIRST_CHECK_S: u64 = 45;
const EVERY_S: u64 = 24 * 3600;

/// `latest-<product>-{{target}}-{{arch}}.json` on the fixed release; the braces are the plugin's own placeholders.
pub fn feed_url(product_key: &str) -> Result<Url, String> {
    if product_key.is_empty() || !product_key.bytes().all(|c| c.is_ascii_lowercase()) {
        return Err("bad product key".into());
    }
    Url::parse(&format!("{FEED_BASE}/latest-{product_key}-{{{{target}}}}-{{{{arch}}}}.json")).map_err(|e| e.to_string())
}

/// Asked once per version per run: after «Later» the same version is not offered again until the next start.
pub fn should_offer(already_offered: Option<&str>, found: &str) -> bool {
    already_offered != Some(found)
}

pub fn auto_enabled(app: &AppHandle) -> bool {
    app.state::<crate::State>().cfg.lock().unwrap().auto_update
}

/// Starts the background loop (once). A no-op in debug builds.
pub fn start(app: &AppHandle) {
    if cfg!(debug_assertions) {
        return;
    }
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut offered: Option<String> = None;
        tokio_sleep(FIRST_CHECK_S).await;
        loop {
            if auto_enabled(&app) {
                let _ = check(&app, false, &mut offered).await;
            }
            tokio_sleep(EVERY_S).await;
        }
    });
}

async fn tokio_sleep(s: u64) {
    tauri::async_runtime::spawn_blocking(move || std::thread::sleep(std::time::Duration::from_secs(s))).await.ok();
}

/// The menu item: a check the person asked for, with an answer either way.
pub fn check_now(app: &AppHandle) {
    let app = app.clone();
    tauri::async_runtime::spawn(async move {
        let mut offered = None;
        match check(&app, true, &mut offered).await {
            Ok(true) => {}
            Ok(false) => say(&app, MessageDialogKind::Info, "You are up to date."),
            Err(e) => say(&app, MessageDialogKind::Warning, &format!("Could not check for updates: {e}")),
        }
    });
}

fn say(app: &AppHandle, kind: MessageDialogKind, text: &str) {
    app.dialog().message(text).title(crate::product(app).name).kind(kind).show(|_| {});
}

/// Ok(true) = an update exists (offered); Ok(false) = none.
async fn check(app: &AppHandle, asked: bool, offered: &mut Option<String>) -> Result<bool, String> {
    let feed = feed_url(crate::product(app).key)?;
    let updater = app.updater_builder().endpoints(vec![feed]).map_err(|e| e.to_string())?.build().map_err(|e| e.to_string())?;
    let Some(update) = updater.check().await.map_err(|e| e.to_string())? else { return Ok(false) };
    if !asked && !should_offer(offered.as_deref(), &update.version) {
        return Ok(true);
    }
    *offered = Some(update.version.clone());
    let (tx, rx) = tauri::async_runtime::channel::<bool>(1);
    let name = crate::product(app).name;
    app.dialog()
        .message(format!("{name} {} is available (you have {}).", update.version, update.current_version))
        .title("Update available")
        .kind(MessageDialogKind::Info)
        .buttons(MessageDialogButtons::OkCancelCustom("Update and restart".into(), "Later".into()))
        .show(move |yes| {
            let _ = tx.try_send(yes);
        });
    let mut rx = rx;
    if rx.recv().await == Some(true) {
        update.download_and_install(|_, _| {}, || {}).await.map_err(|e| e.to_string())?;
        app.restart();
    }
    Ok(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_feed_is_per_product_on_the_fixed_release_and_keeps_the_placeholders() {
        let u = feed_url("chat").unwrap().to_string();
        assert!(u.starts_with("https://github.com/enricof64/eri/releases/download/desktop-latest/latest-chat-"));
        assert!(u.contains("target") && u.contains("arch") && u.ends_with(".json"));
        for bad in ["", "../x", "Chat", "a b", "chat/../x"] {
            assert!(feed_url(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_version_is_offered_once_per_run() {
        assert!(should_offer(None, "0.3.0"));
        assert!(!should_offer(Some("0.3.0"), "0.3.0"));
        assert!(should_offer(Some("0.3.0"), "0.3.1"));
    }
}
