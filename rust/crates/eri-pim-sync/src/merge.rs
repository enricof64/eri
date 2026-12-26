// SPDX-License-Identifier: MPL-2.0
//! Reading an object as components, the three-way merge by component, and the conflict copy.
//!
//! A component is the master (key `""`) or one `RECURRENCE-ID` override (key = its value). Hashes are over the canonical text of the
//! component alone, so two objects that differ only in another component hash alike on this one.

use chrono::{DateTime, NaiveDateTime, Utc};
use eri_pim_core::content::Line;
use eri_pim_core::ical::{self, Calendar, Component, ObjectIndex};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;

/// Property that marks an object the engine must never push.
pub const NO_SYNC: &str = "X-ERI-NO-SYNC";
pub const CONFLICT_OF: &str = "X-ERI-CONFLICT-OF";

pub fn hash(b: &[u8]) -> String {
    Sha256::digest(b)
        .iter()
        .map(|x| format!("{x:02x}"))
        .collect()
}

#[derive(Debug, Clone)]
pub struct Parsed {
    /// the bytes as they came
    pub raw: Vec<u8>,
    pub cal: Calendar,
    pub index: ObjectIndex,
}

impl Parsed {
    pub fn uid(&self) -> &str {
        &self.index.uid
    }

    /// Master and overrides by key.
    pub fn components(&self) -> BTreeMap<String, Component> {
        let mut m = BTreeMap::new();
        for c in self.cal.items() {
            let key = c
                .prop("RECURRENCE-ID")
                .map(|l| l.value.trim().to_string())
                .unwrap_or_default();
            m.insert(key, c.clone());
        }
        m
    }

    pub fn component_hashes(&self) -> BTreeMap<String, String> {
        self.components()
            .into_iter()
            .map(|(k, c)| (k, comp_hash(&c)))
            .collect()
    }

    pub fn has_attendees(&self) -> bool {
        self.index.attendees > 0
    }

    pub fn no_sync(&self) -> bool {
        self.cal.items().iter().any(|c| {
            c.prop(NO_SYNC)
                .is_some_and(|l| l.value.trim().eq_ignore_ascii_case("TRUE"))
        })
    }

    /// The latest `LAST-MODIFIED` (or `DTSTAMP`) of any component, if it has one.
    pub fn last_modified(&self) -> Option<DateTime<Utc>> {
        self.cal
            .items()
            .iter()
            .filter_map(|c| c.prop("LAST-MODIFIED").or_else(|| c.prop("DTSTAMP")))
            .filter_map(|l| NaiveDateTime::parse_from_str(l.value.trim(), "%Y%m%dT%H%M%SZ").ok())
            .map(|n| n.and_utc())
            .max()
    }
}

pub fn parse(bytes: &[u8]) -> Result<Parsed, &'static str> {
    let cal = ical::parse(bytes).map_err(|_| "bad_object")?;
    let index = cal.index().map_err(|_| "bad_object")?;
    Ok(Parsed {
        raw: bytes.to_vec(),
        cal,
        index,
    })
}

fn wrap(c: &Component) -> Calendar {
    Calendar {
        root: Component {
            name: "VCALENDAR".into(),
            props: vec![Line::new("VERSION", "2.0")],
            children: vec![c.clone()],
        },
    }
}

fn comp_hash(c: &Component) -> String {
    hash(wrap(c).to_string_canonical().as_bytes())
}

pub enum Merge {
    Clean(Vec<u8>),
    Conflict,
}

/// Three-way merge by component. `base` is the per-component hashes at the last agreement.
pub fn three_way(base: &BTreeMap<String, String>, local: &Parsed, remote: &Parsed) -> Merge {
    let (lc, rc) = (local.components(), remote.components());
    let (lh, rh) = (local.component_hashes(), remote.component_hashes());
    // one side did not change in content (only its version moved): the other side's bytes go out exactly as they are, never a
    // re-serialised form
    if &rh == base {
        return Merge::Clean(local.raw.clone());
    }
    if &lh == base {
        return Merge::Clean(remote.raw.clone());
    }
    let mut keys: Vec<&String> = lc.keys().chain(rc.keys()).chain(base.keys()).collect();
    keys.sort();
    keys.dedup();
    let mut chosen: Vec<Component> = vec![];
    for k in keys {
        let (l, r, b) = (lh.get(k), rh.get(k), base.get(k));
        let pick = if l == r || (l != b && r == b) {
            lc.get(k)
        } else if r != b && l == b {
            rc.get(k)
        } else {
            return Merge::Conflict;
        };
        if let Some(c) = pick {
            chosen.push(c.clone());
        } else if k.is_empty() {
            // the master removed on one side and edited on the other
            return Merge::Conflict;
        }
    }
    if !chosen.iter().any(|c| c.prop("RECURRENCE-ID").is_none()) {
        return Merge::Conflict;
    }
    let mut root = remote.cal.root.clone();
    let mut zones: Vec<Component> = root
        .children
        .iter()
        .filter(|c| c.name == "VTIMEZONE")
        .cloned()
        .collect();
    for z in local
        .cal
        .root
        .children
        .iter()
        .filter(|c| c.name == "VTIMEZONE")
    {
        let id = z.prop("TZID").map(|l| l.value.clone());
        if !zones
            .iter()
            .any(|x| x.prop("TZID").map(|l| l.value.clone()) == id)
        {
            zones.push(z.clone());
        }
    }
    root.children = zones;
    root.children.extend(chosen);
    Merge::Clean(Calendar { root }.to_string_canonical().into_bytes())
}

/// A local-only copy of the losing side of a conflict: a new UID derived from the loser's bytes (so a re-run makes the same one),
/// the title prefixed, no attendees or organiser, marked as a copy and as never-to-be-synced.
pub fn conflict_copy(loser: &Parsed, loser_bytes: &[u8]) -> (String, Vec<u8>) {
    let new_uid = format!("{}-conflict-{}", loser.uid(), &hash(loser_bytes)[..8]);
    let mut cal = loser.cal.clone();
    for c in cal
        .root
        .children
        .iter_mut()
        .filter(|c| c.name != "VTIMEZONE")
    {
        c.props.retain(|l| {
            !matches!(
                l.name.as_str(),
                "ATTENDEE" | "ORGANIZER" | NO_SYNC | CONFLICT_OF
            )
        });
        for l in c.props.iter_mut() {
            if l.name == "UID" {
                l.value = new_uid.clone();
            }
        }
        match c.props.iter_mut().find(|l| l.name == "SUMMARY") {
            Some(s) => s.value = format!("Conflict copy: {}", s.value),
            None => c.props.push(Line::new("SUMMARY", "Conflict copy")),
        }
        c.props.push(Line::new(CONFLICT_OF, loser.uid()));
        c.props.push(Line::new(NO_SYNC, "TRUE"));
    }
    (new_uid, cal.to_string_canonical().into_bytes())
}
