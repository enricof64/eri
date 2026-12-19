// SPDX-License-Identifier: MPL-2.0
//! Configuration from environment variables, read once at startup.
//!
//! Conventions shared by every ERI service, whatever the language:
//!
//! - a value is read from `NAME`; an empty value counts as unset;
//! - a secret may come from a file instead: `NAME_FILE=/run/secrets/x` wins
//!   over `NAME` (Docker/Compose secrets). The file is read once, and one
//!   trailing newline is removed (a file written by `echo` works);
//! - a switch is on for `1`, `true` or `yes` (exactly those spellings);
//! - a list is comma separated, items trimmed, empty items dropped.
//!
//! Everything goes through [`Source`], so code and tests read the same way:
//! [`Env`] is the process environment, a `HashMap`/`BTreeMap` is a fixed set.
//! Missing mandatory settings are errors: a service refuses to start
//! (fail closed) rather than falling back to something permissive.

use std::collections::{BTreeMap, HashMap};
use std::fmt;
use std::path::Path;

/// Where settings come from.
pub trait Source {
    /// The raw value of `key`, or `None` when it is not set.
    fn raw(&self, key: &str) -> Option<String>;
}

/// The process environment. A value that is not valid UTF-8 counts as unset.
#[derive(Clone, Copy, Debug, Default)]
pub struct Env;

impl Source for Env {
    fn raw(&self, key: &str) -> Option<String> {
        std::env::var(key).ok()
    }
}

impl<S: std::hash::BuildHasher> Source for HashMap<String, String, S> {
    fn raw(&self, key: &str) -> Option<String> {
        self.get(key).cloned()
    }
}

impl Source for BTreeMap<String, String> {
    fn raw(&self, key: &str) -> Option<String> {
        self.get(key).cloned()
    }
}

impl Source for [(&str, &str)] {
    fn raw(&self, key: &str) -> Option<String> {
        self.iter()
            .rev()
            .find(|(k, _)| *k == key)
            .map(|(_, v)| (*v).to_string())
    }
}

impl<const N: usize> Source for [(&str, &str); N] {
    fn raw(&self, key: &str) -> Option<String> {
        self.as_slice().raw(key)
    }
}

/// A configuration error. The message names the variable, never its value.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Error {
    pub key: String,
    pub problem: String,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.key, self.problem)
    }
}

impl std::error::Error for Error {}

fn err(key: &str, problem: impl Into<String>) -> Error {
    Error {
        key: key.to_string(),
        problem: problem.into(),
    }
}

/// `NAME`, or `None` when unset or empty.
pub fn get(src: &(impl Source + ?Sized), key: &str) -> Option<String> {
    src.raw(key).filter(|v| !v.is_empty())
}

/// `NAME`, or `default` when unset or empty.
pub fn get_or(src: &(impl Source + ?Sized), key: &str, default: &str) -> String {
    get(src, key).unwrap_or_else(|| default.to_string())
}

/// `NAME`, or an error when unset or empty.
pub fn require(src: &(impl Source + ?Sized), key: &str) -> Result<String, Error> {
    get(src, key).ok_or_else(|| err(key, "is not set"))
}

/// A secret: the content of the file named by `NAME_FILE` when that is set,
/// else `NAME`. `Ok(None)` when neither is set.
pub fn secret(src: &(impl Source + ?Sized), key: &str) -> Result<Option<String>, Error> {
    let file_key = format!("{key}_FILE");
    if let Some(path) = get(src, &file_key) {
        let text = std::fs::read_to_string(Path::new(&path))
            .map_err(|e| err(&file_key, format!("cannot read the file: {}", e.kind())))?;
        let text = text.strip_suffix('\n').unwrap_or(&text);
        let text = text.strip_suffix('\r').unwrap_or(text);
        if text.is_empty() {
            return Err(err(&file_key, "the file is empty"));
        }
        return Ok(Some(text.to_string()));
    }
    Ok(get(src, key))
}

/// A switch: on for `1`, `true` or `yes`; off otherwise (unset included).
pub fn flag(src: &(impl Source + ?Sized), key: &str) -> bool {
    matches!(src.raw(key).as_deref(), Some("1" | "true" | "yes"))
}

/// A comma separated list; items trimmed, empty items dropped.
pub fn list(src: &(impl Source + ?Sized), key: &str) -> Vec<String> {
    split_list(&src.raw(key).unwrap_or_default())
}

/// The list rule of [`list`] on a string.
pub fn split_list(value: &str) -> Vec<String> {
    value
        .split(',')
        .map(str::trim)
        .filter(|x| !x.is_empty())
        .map(str::to_string)
        .collect()
}

/// A number, or `default` when unset or empty; an error when it does not parse.
pub fn parse_or<T: std::str::FromStr>(
    src: &(impl Source + ?Sized),
    key: &str,
    default: T,
) -> Result<T, Error> {
    match get(src, key) {
        None => Ok(default),
        Some(v) => v
            .trim()
            .parse()
            .map_err(|_| err(key, "is not a valid number")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn get_treats_empty_as_unset() {
        let src = [("A", "x"), ("B", "")];
        assert_eq!(get(&src, "A").as_deref(), Some("x"));
        assert_eq!(get(&src, "B"), None);
        assert_eq!(get(&src, "C"), None);
        assert_eq!(get_or(&src, "B", "d"), "d");
        assert_eq!(require(&src, "C").unwrap_err().to_string(), "C: is not set");
    }

    #[test]
    fn flag_spellings() {
        for (v, on) in [
            ("1", true),
            ("true", true),
            ("yes", true),
            ("TRUE", false),
            ("0", false),
            ("", false),
        ] {
            assert_eq!(flag(&[("F", v)], "F"), on, "{v:?}");
        }
        assert!(!flag(&[("G", "1")], "F"));
    }

    #[test]
    fn list_trims_and_drops_empty_items() {
        assert_eq!(list(&[("L", " a, b ,,c ,")], "L"), vec!["a", "b", "c"]);
        assert!(list(&[("L", " , ")], "L").is_empty());
        assert!(list(&[("X", "a")], "L").is_empty());
    }

    #[test]
    fn numbers() {
        assert_eq!(parse_or(&[("N", " 64 ")], "N", 1u32), Ok(64));
        assert_eq!(parse_or(&[("N", "")], "N", 7u32), Ok(7));
        let e = parse_or(&[("N", "lots")], "N", 1u32).unwrap_err();
        assert_eq!(e.to_string(), "N: is not a valid number");
    }

    #[test]
    fn secret_file_wins_and_loses_one_newline() {
        let dir = std::env::temp_dir().join(format!("eri-config-test-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join("token");
        std::fs::write(&f, "s3cret\n").unwrap();
        let path = f.to_string_lossy().to_string();
        let src = [("TOKEN", "inline"), ("TOKEN_FILE", path.as_str())];
        assert_eq!(secret(&src, "TOKEN").unwrap().as_deref(), Some("s3cret"));
        assert_eq!(
            secret(&[("TOKEN", "inline")], "TOKEN").unwrap().as_deref(),
            Some("inline")
        );
        assert_eq!(secret(&[("X", "1")], "TOKEN").unwrap(), None);
        std::fs::write(&f, "\n").unwrap();
        assert!(secret(&src, "TOKEN").is_err());
        let missing = dir.join("missing").to_string_lossy().to_string();
        let e = secret(&[("TOKEN_FILE", missing.as_str())], "TOKEN").unwrap_err();
        assert_eq!(e.key, "TOKEN_FILE");
        assert!(
            !e.to_string().contains("missing"),
            "the message names the variable, not the path"
        );
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn errors_never_carry_the_value() {
        let e = parse_or(&[("N", "secret-value")], "N", 1u32).unwrap_err();
        assert!(!e.to_string().contains("secret-value"));
    }
}
