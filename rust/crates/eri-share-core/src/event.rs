// SPDX-License-Identifier: MPL-2.0
//! One access event: a line of `events/<hash>.jsonl`, written by the gateway and read by the producer's server. The writer is
//! the PUBLIC side, so the reader treats a line as hostile: a size bound, a fixed set of fields and kinds.

use serde::{Deserialize, Serialize};

pub const MAX_LINE: usize = 512;
pub const KINDS: &[&str] = &[
    "view",
    "unlock_ok",
    "unlock_fail",
    "download",
    "zip",
    "report",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Event {
    pub ts: i64,
    pub kind: String,
    /// The entry index of a `download`.
    pub n: Option<u32>,
    /// A network prefix (IPv4 /24, IPv6 /48), never a full address.
    pub client: String,
}

impl Event {
    pub fn line(&self) -> String {
        let mut s = serde_json::to_string(self).unwrap_or_default();
        s.push('\n');
        s
    }

    /// `None` for anything that is not a well-formed event.
    pub fn parse(line: &str) -> Option<Event> {
        if line.len() > MAX_LINE {
            return None;
        }
        let e: Event = serde_json::from_str(line.trim_end()).ok()?;
        let ok = KINDS.contains(&e.kind.as_str())
            && e.ts > 0
            && e.client.len() <= 64
            && e.client
                .bytes()
                .all(|b| b.is_ascii_hexdigit() || matches!(b, b'.' | b':' | b'/'));
        ok.then_some(e)
    }
}

/// The prefix kept of a client address.
pub fn client_prefix(ip: std::net::IpAddr) -> String {
    match ip {
        std::net::IpAddr::V4(a) => {
            let o = a.octets();
            format!("{}.{}.{}.0/24", o[0], o[1], o[2])
        }
        std::net::IpAddr::V6(a) => {
            let s = a.segments();
            format!("{:x}:{:x}:{:x}::/48", s[0], s[1], s[2])
        }
    }
}

/// The file name of the events of a share: a hash, so the id never names a file and a listing of the directory is no list of
/// ids.
pub fn file_name(id: &str) -> String {
    format!("{}.jsonl", crate::ids::short(id))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn roundtrip_and_hostile_lines() {
        let e = Event {
            ts: 5,
            kind: "download".into(),
            n: Some(2),
            client: "10.0.0.0/24".into(),
        };
        assert_eq!(Event::parse(&e.line()).unwrap(), e);
        assert!(Event::parse("{\"ts\":1,\"kind\":\"x\",\"n\":null,\"client\":\"1\"}").is_none());
        assert!(
            Event::parse("{\"ts\":1,\"kind\":\"view\",\"n\":null,\"client\":\"<script>\"}")
                .is_none()
        );
        assert!(Event::parse(&"x".repeat(1000)).is_none());
        assert!(
            Event::parse("{\"ts\":1,\"kind\":\"view\",\"n\":null,\"client\":\"1\",\"x\":1}")
                .is_none()
        );
    }

    #[test]
    fn prefixes() {
        assert_eq!(
            client_prefix("203.0.113.77".parse().unwrap()),
            "203.0.113.0/24"
        );
        assert_eq!(
            client_prefix("2001:db8:1:2::9".parse().unwrap()),
            "2001:db8:1::/48"
        );
    }
}
