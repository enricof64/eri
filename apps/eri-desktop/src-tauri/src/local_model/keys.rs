// SPDX-License-Identifier: MPL-2.0
//! API keys (SPEC §789.7, the rules of §777): in the system's credential store, never in a file of the app, a log, an argument or the web view.
//!
//! macOS Keychain and Windows Credential Manager through `keyring` (glue in `mod.rs`). Elsewhere (Linux: the build has no Secret Service
//! backend, §789.4) a 0600 file in the app's data folder, and `status` says «file». The page can write a key and ask whether one exists; nothing
//! here returns a key to the page. Pure: the trait, the format check and the file store.

use std::collections::BTreeMap;
use std::path::PathBuf;

pub trait KeyStore: Send + Sync {
    fn get(&self, id: &str) -> Result<Option<String>, String>;
    fn set(&self, id: &str, key: &str) -> Result<(), String>;
    fn delete(&self, id: &str) -> Result<(), String>;
    /// «system» (Keychain, Credential Manager) or «file» (0600): said plainly in the window.
    fn kind(&self) -> &'static str;
}

/// 8-512 printable ASCII characters, no whitespace or control characters: the shape of every provider's key, and nothing that could break a header.
pub fn valid_key(k: &str) -> bool {
    (8..=512).contains(&k.len()) && k.bytes().all(|c| (0x21..=0x7e).contains(&c))
}

pub fn entry_name(id: &str) -> String {
    format!("apikey:{id}")
}

/// The fallback where there is no credential store: `{ "apikey:id": "…" }`, 0600.
pub struct FileStore {
    pub path: PathBuf,
}

/// Serialises the read-modify-write of every FileStore in the process (two saves must not drop each other's key).
static WRITE_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

impl FileStore {
    /// A missing file is an empty store; a file that exists but cannot be read or parsed is an ERROR, so that a later `set` never
    /// overwrites (and so destroys) the keys it could not read.
    fn read(&self) -> Result<BTreeMap<String, String>, String> {
        match std::fs::read(&self.path) {
            Ok(b) => serde_json::from_slice(&b).map_err(|e| format!("the key file is unreadable, not touched: {e}")),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(BTreeMap::new()),
            Err(e) => Err(format!("the key file cannot be read, not touched: {e}")),
        }
    }
    fn write(&self, m: &BTreeMap<String, String>) -> Result<(), String> {
        if let Some(d) = self.path.parent() {
            std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
        }
        let tmp = self.path.with_extension(format!("tmp{}", std::process::id()));
        // 0600 from the first instant (private_file): the keys are never readable by anyone else, not even for a moment
        crate::private_file::write_private(&tmp, &serde_json::to_vec(m).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
        std::fs::rename(&tmp, &self.path).map_err(|e| e.to_string())
    }
}

impl KeyStore for FileStore {
    fn get(&self, id: &str) -> Result<Option<String>, String> {
        Ok(self.read()?.get(&entry_name(id)).cloned())
    }
    fn set(&self, id: &str, key: &str) -> Result<(), String> {
        let _g = WRITE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut m = self.read()?;
        m.insert(entry_name(id), key.to_string());
        self.write(&m)
    }
    fn delete(&self, id: &str) -> Result<(), String> {
        let _g = WRITE_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let mut m = self.read()?;
        m.remove(&entry_name(id));
        self.write(&m)
    }
    fn kind(&self) -> &'static str;
}

/// 8-512 printable ASCII characters, no whitespace or control characters: the shape of every provider's key, and nothing that could break a header.
pub fn valid_key(k: &str) -> bool {
    (8..=512).contains(&k.len()) && k.bytes().all(|c| (0x21..=0x7e).contains(&c))
}

pub fn entry_name(id: &str) -> String {
    format!("apikey:{id}")
}

/// The fallback where there is no credential store: `{ "apikey:id": "…" }`, 0600.
pub struct FileStore {
    pub path: PathBuf,
}

impl FileStore {
    fn read(&self) -> BTreeMap<String, String> {
        std::fs::read(&self.path).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default()
    }
    fn write(&self, m: &BTreeMap<String, String>) -> Result<(), String> {
        if let Some(d) = self.path.parent() {
            std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
        }
        let tmp = self.path.with_extension("tmp");
        // 0600 from the first instant (private_file): the keys are never readable by anyone else, not even for a moment
        crate::private_file::write_private(&tmp, &serde_json::to_vec(m).map_err(|e| e.to_string())?).map_err(|e| e.to_string())?;
        std::fs::rename(&tmp, &self.path).map_err(|e| e.to_string())
    }
}

impl KeyStore for FileStore {
    fn get(&self, id: &str) -> Result<Option<String>, String> {
        Ok(self.read().get(&entry_name(id)).cloned())
    }
    fn set(&self, id: &str, key: &str) -> Result<(), String> {
        let mut m = self.read();
        m.insert(entry_name(id), key.to_string());
        self.write(&m)
    }
    fn delete(&self, id: &str) -> Result<(), String> {
        let mut m = self.read();
        m.remove(&entry_name(id));
        self.write(&m)
    }
    fn kind(&self) -> &'static str {
        "file"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_key_format_is_strict() {
        assert!(valid_key("sk-or-v1-abcdef0123456789") && valid_key("12345678"));
        for bad in ["short", "has space in it 12345", "tab\tin-it-12345678", "new\nline-12345678", "é-accent-12345678", &"x".repeat(513)] {
            assert!(!valid_key(bad), "{bad:?}");
        }
    }

    #[test]
    fn an_unreadable_key_file_is_kept_not_overwritten() {
        let dir = std::env::temp_dir().join(format!("eri-keys-bad-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let st = FileStore { path: dir.join("keys.json") };
        std::fs::write(&st.path, b"{ not json").unwrap();
        assert!(st.set("openrouter", "sk-or-v1-abcdef").is_err());
        assert!(st.get("openrouter").is_err());
        assert_eq!(std::fs::read(&st.path).unwrap(), b"{ not json");
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_file_store_is_private_and_forgets() {
        let dir = std::env::temp_dir().join(format!("eri-keys-test-{}", std::process::id()));
        let st = FileStore { path: dir.join("keys.json") };
        assert_eq!(st.get("openrouter").unwrap(), None);
        st.set("openrouter", "sk-or-v1-abcdef").unwrap();
        st.set("other", "sk-other-123456").unwrap();
        assert_eq!(st.get("openrouter").unwrap().as_deref(), Some("sk-or-v1-abcdef"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(std::fs::metadata(&st.path).unwrap().permissions().mode() & 0o777, 0o600);
        }
        st.delete("openrouter").unwrap();
        assert_eq!(st.get("openrouter").unwrap(), None);
        assert!(st.get("other").unwrap().is_some());
        assert_eq!(st.kind(), "file");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
