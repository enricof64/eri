// SPDX-License-Identifier: MPL-2.0
//! Versions of a set, side by side. A version is added, never replaced; the latest wins unless the caller pins one.

use std::collections::BTreeMap;

use super::pack::{Origin, Pack, load_pack};
use crate::error::{EngineError, Result};

/// (origin, owner, country, tax year, version): the identity of a set.
type Key = (Origin, String, String, u16, u32);

fn key(p: &Pack) -> Key {
    (
        p.origin,
        p.owner.clone().unwrap_or_default(),
        p.country.clone(),
        p.tax_year,
        p.version,
    )
}

/// What to look up. A shipped pack and a person's custom set are two different questions, never one silently standing in for the other.
#[derive(Debug, Clone, Copy)]
pub struct Selector<'a> {
    pub country: &'a str,
    pub tax_year: u16,
    /// a version the estimate must use (a past estimate keeps its version); none = the latest
    pub pin: Option<u32>,
    /// `Some(person)` asks for that person's custom set; `None` for the shipped pack
    pub custom_owner: Option<&'a str>,
}

#[derive(Debug, Default, Clone)]
pub struct PackSet {
    packs: BTreeMap<Key, Pack>,
}

impl PackSet {
    pub fn new() -> Self {
        Self::default()
    }

    /// Adds one validated pack; the same identity twice is refused (a correction is a new version).
    pub fn add(&mut self, p: Pack) -> Result<()> {
        let k = key(&p);
        if self.packs.contains_key(&k) {
            return Err(EngineError::new(
                "duplicate_pack",
                format!(
                    "a set for {} {} version {} already exists: a correction is a new version",
                    p.country, p.tax_year, p.version
                ),
            ));
        }
        self.packs.insert(k, p);
        Ok(())
    }

    /// Loads every document or none: one bad pack refuses the lot and names which (`path` starts with `packs[i]`).
    pub fn load_all<'a>(docs: impl IntoIterator<Item = &'a str>) -> Result<PackSet> {
        let mut set = PackSet::new();
        for (i, d) in docs.into_iter().enumerate() {
            let p = load_pack(d).map_err(|mut e| {
                e.path = Some(match e.path.take() {
                    Some(p) if !p.is_empty() => format!("packs[{i}].{p}"),
                    _ => format!("packs[{i}]"),
                });
                e
            })?;
            set.add(p).map_err(|e| e.at(format!("packs[{i}]")))?;
        }
        Ok(set)
    }

    pub fn len(&self) -> usize {
        self.packs.len()
    }

    pub fn is_empty(&self) -> bool {
        self.packs.is_empty()
    }

    /// Versions on file for a country and year, ascending.
    pub fn versions(&self, country: &str, tax_year: u16, custom_owner: Option<&str>) -> Vec<u32> {
        self.matching(country, tax_year, custom_owner)
            .into_iter()
            .map(|p| p.version)
            .collect()
    }

    fn matching(&self, country: &str, tax_year: u16, custom_owner: Option<&str>) -> Vec<&Pack> {
        self.packs
            .values()
            .filter(|p| {
                p.country == country
                    && p.tax_year == tax_year
                    && match custom_owner {
                        None => p.origin == Origin::Pack,
                        Some(o) => p.origin == Origin::Custom && p.owner.as_deref() == Some(o),
                    }
            })
            .collect()
    }

    pub fn resolve(&self, sel: &Selector<'_>) -> Result<&Pack> {
        let mut it = self
            .matching(sel.country, sel.tax_year, sel.custom_owner)
            .into_iter();
        match sel.pin {
            Some(v) => it.find(|p| p.version == v).ok_or_else(|| {
                EngineError::new(
                    "pack_version_not_found",
                    format!("version {v} of this set is not on file"),
                )
            }),
            // keys sort by version, so the last match is the latest
            None => it.last().ok_or_else(|| {
                EngineError::new(
                    "no_pack",
                    if sel.custom_owner.is_some() {
                        "no custom set for this country and year: enter one in the editor"
                    } else {
                        "no parameter set for this country and year: the custom mode is the way, never a guess"
                    },
                )
            }),
        }
    }
}
