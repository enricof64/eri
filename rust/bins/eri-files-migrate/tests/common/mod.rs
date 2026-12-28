// SPDX-License-Identifier: MPL-2.0
#![allow(dead_code)]
pub mod fakedav;
pub mod fakepl;

use eri_files_core::{Store, StoreConfig};
use eri_files_server::config::Config;
use eri_files_server::{App, router};
use std::path::PathBuf;
use std::sync::Arc;

/// The real ERI Files server, in this process, on a loopback socket, with two spaces and a device token.
pub struct Srv {
    pub url: String,
    pub token: String,
    pub dir: PathBuf,
    pub store: Arc<Store>,
    _rt: tokio::runtime::Runtime,
}

impl Drop for Srv {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.dir);
    }
}

impl Srv {
    pub fn start(spaces: &[&str]) -> Srv {
        Srv::start_with(spaces, &[])
    }

    /// Like [`Srv::start`], with more server settings (`ERI_FILES_MAX_UPLOAD_MB`, ...).
    pub fn start_with(spaces: &[&str], extra: &[(&str, &str)]) -> Srv {
        let dir = std::env::var_os("ERI_FILES_TEST_TMP")
            .map(PathBuf::from)
            .unwrap_or_else(std::env::temp_dir)
            .join(format!(
                "erif-mig-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            ));
        std::fs::create_dir_all(dir.join("vol")).unwrap();
        let vol = format!("main={}", dir.join("vol").display());
        let map = dir.join("identity.json");
        std::fs::write(&map, r#"{"owner@example.com":"owner"}"#).unwrap();
        let mapp = map.display().to_string();
        let mut settings = vec![
            ("ERI_FILES_IDENTITY_MAP_FILE", mapp.as_str()),
            ("ERI_FILES_VOLUMES", vol.as_str()),
            ("ERI_FILES_RESERVE_MB", "0"),
        ];
        settings.extend_from_slice(extra);
        let cfg = Config::from_source(&settings[..]).unwrap();
        let store = Arc::new(Store::open(cfg.volumes.clone(), StoreConfig::default()).unwrap());
        for n in spaces {
            store
                .add_space(n, "personal", "owner", "main", None)
                .unwrap();
        }
        let token = eri_files_server::auth::new_token().unwrap();
        store.add_device("migration", "owner", &token).unwrap();
        let app = Arc::new(App::new(store.clone(), cfg, Default::default()));
        let rt = tokio::runtime::Builder::new_multi_thread()
            .worker_threads(4)
            .enable_all()
            .build()
            .unwrap();
        let l = rt
            .block_on(tokio::net::TcpListener::bind("127.0.0.1:0"))
            .unwrap();
        let addr = l.local_addr().unwrap();
        let a2 = app.clone();
        rt.spawn(async move {
            let _ = axum::serve(l, router(a2, true)).await;
        });
        Srv {
            url: format!("http://{addr}"),
            token,
            dir,
            store,
            _rt: rt,
        }
    }

    /// The directory that holds a space on disk.
    pub fn space_dir(&self, space: &str) -> PathBuf {
        self.dir.join("vol").join("spaces").join(space)
    }
}
