// SPDX-License-Identifier: MPL-2.0
//! Test helpers (compiled for tests only): throw-away directories, no external crate.

use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static N: AtomicU64 = AtomicU64::new(0);

/// A fresh empty directory under the system temp dir (`ERI_FILES_TEST_TMP` overrides it).
pub fn tmpdir(tag: &str) -> PathBuf {
    let base = std::env::var_os("ERI_FILES_TEST_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    let p = base.join(format!(
        "erif-{tag}-{}-{}-{}",
        std::process::id(),
        crate::time::now_ns(),
        N.fetch_add(1, Ordering::Relaxed)
    ));
    std::fs::create_dir_all(&p).expect("create test dir");
    p
}
