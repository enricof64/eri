// SPDX-License-Identifier: MPL-2.0
//! One public host serves every producer; the producer is the first path segment (`/files/<id>`, `/finance/<id>`). Each has its own
//! policy, enforced HERE when a bundle is read, whatever its manifest says: a producer that is not in the table does not exist, and a
//! bundle that breaks its producer's policy is not served. The password is required for all of them (the manifest cannot lack it).

use eri_share_core::manifest::Manifest;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Policy {
    /// Longest total life, from creation.
    pub max_life_secs: i64,
    /// May the whole bundle be downloaded as one ZIP.
    pub zip: bool,
    /// May images be shown inline.
    pub inline: bool,
}

const DAY: i64 = 86_400;

pub fn of(producer: &str) -> Option<Policy> {
    match producer {
        // 90 days: the ceiling the Files server enforces at creation and extension (`ERI_FILES_SHARE_MAX_LIFE_DAYS`, at most 90)
        "files" => Some(Policy {
            max_life_secs: 90 * DAY,
            zip: true,
            inline: true,
        }),
        // a financial report: short life, one file at a time, nothing shown inline
        "finance" => Some(Policy {
            max_life_secs: 14 * DAY,
            zip: false,
            inline: false,
        }),
        "brain" => Some(Policy {
            max_life_secs: 30 * DAY,
            zip: true,
            inline: true,
        }),
        _ => None,
    }
}

/// The bundle belongs under this prefix and respects the policy of its producer.
pub fn admits(producer: &str, m: &Manifest) -> Option<Policy> {
    let p = of(producer)?;
    (m.producer == producer && m.expires - m.created <= p.max_life_secs).then_some(p)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_table() {
        assert!(of("files").unwrap().zip && !of("finance").unwrap().zip);
        assert!(of("finance").unwrap().max_life_secs < of("files").unwrap().max_life_secs);
        assert_eq!(
            of("files").unwrap().max_life_secs,
            90 * DAY,
            "the gateway never serves a link older than the owner's maximum"
        );
        for p in ["", "s", "assets", "legal", "Files", "../files"] {
            assert!(of(p).is_none(), "{p}");
        }
    }
}
