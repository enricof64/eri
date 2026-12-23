// SPDX-License-Identifier: MPL-2.0
//! The store's crypto format, byte for byte that of `brain-assist/assist/mailclient/crypto.py` (format v1):
//! HKDF-SHA256(salt `eri-mail-store/v1`, info `wrap`) of the key file -> wrap key; key id = sha256(`eri-mail-store/kid|`+wrap)[..16];
//! blob = `0x01` || nonce(12) || AES-256-GCM ciphertext, AAD = `eri-mail-store/v1` 0x1f `row` 0x1f mailbox 0x1f row id.
//! Directory names are HMAC-SHA256(store salt, `name|kind|value`)[..32] in hex. Read side, plus `seal` for the sender pins.

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::Engine;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

const FORMAT_V1: u8 = 1;

/// Why a store cannot be read. Codes are the oracle's.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum KeyError {
    Missing,
    Invalid,
    RowUnreadable,
}

pub struct MasterKey {
    wrap: [u8; 32],
    pub key_id: String,
}

fn aad(parts: &[&str]) -> Vec<u8> {
    let mut v = b"eri-mail-store/v1\x1f".to_vec();
    v.extend_from_slice(parts.join("\x1f").as_bytes());
    v
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

impl MasterKey {
    /// From the text of `MAIL_STORE_KEY_FILE`: first non-comment line, base64 (url-safe or standard), at least 32 bytes.
    pub fn from_key_text(text: &str) -> Result<MasterKey, KeyError> {
        let line = text
            .lines()
            .map(str::trim)
            .find(|l| !l.is_empty() && !l.starts_with('#'))
            .ok_or(KeyError::Invalid)?;
        let line = line.trim_end_matches('=');
        let raw = base64::engine::general_purpose::URL_SAFE_NO_PAD
            .decode(line)
            .or_else(|_| base64::engine::general_purpose::STANDARD_NO_PAD.decode(line))
            .map_err(|_| KeyError::Invalid)?;
        if raw.len() < 32 {
            return Err(KeyError::Invalid);
        }
        let mut wrap = [0u8; 32];
        hkdf::Hkdf::<Sha256>::new(Some(b"eri-mail-store/v1"), &raw)
            .expand(b"wrap", &mut wrap)
            .map_err(|_| KeyError::Invalid)?;
        let mut h = Sha256::new();
        h.update(b"eri-mail-store/kid|");
        h.update(wrap);
        Ok(MasterKey {
            wrap,
            key_id: hex(&h.finalize())[..16].to_string(),
        })
    }

    /// The mailbox data key out of its wrapped form in `keys.json`.
    pub fn unwrap(&self, mailbox: &str, wrapped: &[u8]) -> Result<Vec<u8>, KeyError> {
        if wrapped.len() < 13 + 16 || wrapped[0] != FORMAT_V1 {
            return Err(KeyError::Invalid);
        }
        let c = Aes256Gcm::new_from_slice(&self.wrap).map_err(|_| KeyError::Invalid)?;
        c.decrypt(
            Nonce::from_slice(&wrapped[1..13]),
            Payload {
                msg: &wrapped[13..],
                aad: &aad(&["wrap", mailbox]),
            },
        )
        .map_err(|_| KeyError::Invalid)
    }
}

/// `n` random bytes from the OS.
pub fn random_bytes(n: usize) -> Result<Vec<u8>, KeyError> {
    use std::io::Read;
    let mut b = vec![0u8; n];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut b))
        .map_err(|_| KeyError::Missing)?;
    Ok(b)
}

impl MasterKey {
    /// A new data key for a mailbox seen for the first time: `(wrapped, plain)`.
    pub fn new_data_key(&self, mailbox: &str) -> Result<(Vec<u8>, Vec<u8>), KeyError> {
        let data = random_bytes(32)?;
        let nonce = random_bytes(12)?;
        let c = Aes256Gcm::new_from_slice(&self.wrap).map_err(|_| KeyError::Invalid)?;
        let ct = c
            .encrypt(
                Nonce::from_slice(&nonce),
                Payload {
                    msg: &data,
                    aad: &aad(&["wrap", mailbox]),
                },
            )
            .map_err(|_| KeyError::Invalid)?;
        let mut wrapped = vec![FORMAT_V1];
        wrapped.extend_from_slice(&nonce);
        wrapped.extend_from_slice(&ct);
        Ok((wrapped, data))
    }
}

/// Decrypt one row value (`enc` column). The AAD binds it to the mailbox and the row id.
pub fn open_sealed(
    data_key: &[u8],
    mailbox: &str,
    row: &str,
    blob: &[u8],
) -> Result<Vec<u8>, KeyError> {
    if blob.len() < 13 + 16 || blob[0] != FORMAT_V1 {
        return Err(KeyError::RowUnreadable);
    }
    let c = Aes256Gcm::new_from_slice(data_key).map_err(|_| KeyError::RowUnreadable)?;
    c.decrypt(
        Nonce::from_slice(&blob[1..13]),
        Payload {
            msg: &blob[13..],
            aad: &aad(&["row", mailbox, row]),
        },
    )
    .map_err(|_| KeyError::RowUnreadable)
}

/// Encrypt one row value (format v1, random nonce from the OS). Used for the sender pins and by the writer.
pub fn seal(data_key: &[u8], mailbox: &str, row: &str, plain: &[u8]) -> Result<Vec<u8>, KeyError> {
    use std::io::Read;
    let mut nonce = [0u8; 12];
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(&mut nonce))
        .map_err(|_| KeyError::Missing)?;
    let c = Aes256Gcm::new_from_slice(data_key).map_err(|_| KeyError::Invalid)?;
    let ct = c
        .encrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: plain,
                aad: &aad(&["row", mailbox, row]),
            },
        )
        .map_err(|_| KeyError::Invalid)?;
    let mut out = vec![FORMAT_V1];
    out.extend_from_slice(&nonce);
    out.extend_from_slice(&ct);
    Ok(out)
}

/// A directory name that names nobody (`opaque_name`).
pub fn opaque_name(salt: &[u8], kind: &str, value: &str) -> String {
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(salt).expect("hmac takes any key length");
    m.update(format!("name|{kind}|{value}").as_bytes());
    hex(&m.finalize().into_bytes())[..32].to_string()
}

/// Keyed hash of a neutral column (sender hash).
pub fn mac(data_key: &[u8], value: &str) -> String {
    let mut m = <Hmac<Sha256> as Mac>::new_from_slice(data_key).expect("hmac takes any key length");
    m.update(value.trim().to_lowercase().as_bytes());
    hex(&m.finalize().into_bytes())[..24].to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn short_or_garbled_key_files_are_refused() {
        assert_eq!(
            MasterKey::from_key_text("# only a comment\n").err(),
            Some(KeyError::Invalid)
        );
        assert_eq!(
            MasterKey::from_key_text("AAAA\n").err(),
            Some(KeyError::Invalid)
        );
        assert!(
            MasterKey::from_key_text("ZXJpLW1haWwtc3Bpa2Uta2V5LWludmVudGVkLTMyLWJ5dGVzISE=\n")
                .is_ok()
        );
    }

    #[test]
    fn opaque_names_are_32_hex_and_stable() {
        let a = opaque_name(b"salt", "person", "erin");
        assert_eq!(a.len(), 32);
        assert_eq!(a, opaque_name(b"salt", "person", "erin"));
        assert_ne!(a, opaque_name(b"salt", "person", "frank"));
    }

    #[test]
    fn a_blob_that_is_not_ours_does_not_open() {
        assert_eq!(
            open_sealed(&[0u8; 32], "m", "r", &[2u8; 40]),
            Err(KeyError::RowUnreadable)
        );
        assert_eq!(
            open_sealed(&[0u8; 32], "m", "r", &[]),
            Err(KeyError::RowUnreadable)
        );
    }
}
