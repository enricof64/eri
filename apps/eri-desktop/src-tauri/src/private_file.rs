// SPDX-License-Identifier: AGPL-3.0-only
//! Files that hold something private (API keys, the offline copy, the budget, the llama-server log): created with the
//! owner-only mode FROM THE START (security audit V7, desktop). `std::fs::write` followed by `set_permissions` leaves a window in
//! which the file is world-readable under the usual umask 022; `OpenOptions::mode(0o600)` has no such window. No dependency on
//! Tauri: the module is tested alone.
//!
//! Windows: no ACL is written; the files live in the per-user app data folder, whose inherited ACL already limits them to the
//! owner, SYSTEM and Administrators.

use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::path::Path;

/// Opens `path` for writing (created or truncated), mode 0600 on Unix from the first instant, and narrowed to 0600 when the file
/// already existed with a wider mode.
pub fn create_private(path: &Path) -> io::Result<File> {
    let mut o = OpenOptions::new();
    o.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        o.mode(0o600);
    }
    let f = o.open(path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        f.set_permissions(std::fs::Permissions::from_mode(0o600))?;
    }
    Ok(f)
}

pub fn write_private(path: &Path, bytes: &[u8]) -> io::Result<()> {
    let mut f = create_private(path)?;
    f.write_all(bytes)?;
    f.flush()
}

#[cfg(all(test, unix))]
mod tests {
    use super::*;
    use std::os::unix::fs::PermissionsExt;

    fn dir(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!("eri-private-{tag}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn a_new_file_is_owner_only_even_under_a_permissive_umask() {
        extern "C" {
            fn umask(m: u32) -> u32;
        }
        let d = dir("new");
        let p = d.join("keys.tmp");
        // SAFETY: umask only changes the process's file-creation mask; restored below.
        let old = unsafe { umask(0o000) };
        let r = write_private(&p, b"secret");
        unsafe { umask(old) };
        r.unwrap();
        assert_eq!(std::fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(std::fs::read(&p).unwrap(), b"secret");
    }

    #[test]
    fn an_existing_wide_file_is_narrowed_and_truncated() {
        let d = dir("old");
        let p = d.join("offline.tmp");
        std::fs::write(&p, "a long old content").unwrap();
        std::fs::set_permissions(&p, std::fs::Permissions::from_mode(0o644)).unwrap();
        write_private(&p, b"new").unwrap();
        assert_eq!(std::fs::metadata(&p).unwrap().permissions().mode() & 0o777, 0o600);
        assert_eq!(std::fs::read(&p).unwrap(), b"new");
    }
}
