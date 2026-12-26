// SPDX-License-Identifier: MPL-2.0
//! argon2id with one fixed parameter set (19 MiB, 2 passes, 1 lane, the OWASP minimum). The parameters are checked on the
//! PHC string BEFORE verifying: a manifest cannot make the gateway burn more memory than this.

use crate::ids::random_bytes;
use argon2::{Algorithm, Argon2, Params, PasswordHasher, PasswordVerifier, Version};
use std::sync::OnceLock;

pub const PHC_PREFIX: &str = "$argon2id$v=19$m=19456,t=2,p=1$";
pub const MIN_LEN: usize = 12;
pub const MAX_LEN: usize = 256;

fn engine() -> Argon2<'static> {
    // the constants are valid: this cannot fail
    let p = Params::new(19456, 2, 1, None).unwrap_or_default();
    Argon2::new(Algorithm::Argon2id, Version::V0x13, p)
}

/// A password an owner chose: long enough, and bounded.
pub fn check_policy(pw: &str) -> Result<(), &'static str> {
    if pw.chars().count() < MIN_LEN {
        return Err("the password must have at least 12 characters");
    }
    if pw.len() > MAX_LEN {
        return Err("the password is too long");
    }
    if pw.chars().any(char::is_control) {
        return Err("the password has control characters");
    }
    Ok(())
}

pub fn hash_password(pw: &str) -> Result<String, String> {
    let salt = random_bytes::<16>().map_err(|e| e.to_string())?;
    engine()
        .hash_password_with_salt(pw.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|e| e.to_string())
}

/// The PHC string has the fixed parameters (nothing else is ever verified).
pub fn phc_ok(phc: &str) -> bool {
    phc.starts_with(PHC_PREFIX) && phc.len() < 200 && phc.is_ascii()
}

pub fn verify_password(pw: &str, phc: &str) -> bool {
    if !phc_ok(phc) || pw.len() > MAX_LEN {
        return false;
    }
    engine().verify_password(pw.as_bytes(), phc).is_ok()
}

/// The hash of an unguessable password: verifying against it costs what a real verification costs, and always fails.
pub fn dummy_hash() -> &'static str {
    static D: OnceLock<String> = OnceLock::new();
    D.get_or_init(|| {
        let pw = crate::ids::new_password().unwrap_or_else(|_| "unreachable-password".into());
        hash_password(&pw).unwrap_or_default()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_and_salt() {
        let a = hash_password("correct horse battery").unwrap();
        let b = hash_password("correct horse battery").unwrap();
        assert_ne!(a, b, "a fresh salt each time");
        assert!(verify_password("correct horse battery", &a));
        assert!(!verify_password("correct horse batterz", &a));
        assert!(phc_ok(&a));
    }

    #[test]
    fn foreign_parameters_are_refused() {
        let heavy = "$argon2id$v=19$m=4194304,t=10,p=8$c29tZXNhbHRzb21l$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
        assert!(!verify_password("x", heavy));
        assert!(!verify_password("x", ""));
        assert!(!verify_password("x", "plain"));
    }

    #[test]
    fn dummy_never_matches() {
        assert!(phc_ok(dummy_hash()));
        assert!(!verify_password("", dummy_hash()));
        assert!(!verify_password("anything at all 123", dummy_hash()));
    }

    #[test]
    fn policy() {
        assert!(check_policy("short").is_err());
        assert!(check_policy("twelve chars").is_ok());
        assert!(check_policy(&"x".repeat(300)).is_err());
        assert!(check_policy("abcdefghijkl\u{0}").is_err());
    }
}
