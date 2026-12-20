// SPDX-License-Identifier: MPL-2.0
//! Nextcloud (sabre/dav) href encoding.
//!
//! Measured in F0 on every `source=nextcloud` doc_id of the live RAG index:
//! sabre leaves `A-Z a-z 0-9 _ - . ~ ( ) / : @` raw and percent-encodes every
//! other byte with LOWERCASE hex (`%c3%a9`, never `%C3%A9`). Decoding then
//! re-encoding with this rule reproduced 15,730/15,730 doc_ids byte for byte.
//! dav-server 0.12.1 encodes `( ) : @` too and uses uppercase hex: its hrefs do
//! not match, see the report.

use percent_encoding::percent_decode;

#[inline]
fn is_raw(b: u8) -> bool {
    b.is_ascii_alphanumeric()
        || matches!(
            b,
            b'_' | b'-' | b'.' | b'~' | b'(' | b')' | b'/' | b':' | b'@'
        )
}

/// Encode a decoded path (raw bytes, `/`-separated) the way Nextcloud does.
pub fn encode_path(path: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(path.len() + 8);
    for &b in path {
        if is_raw(b) {
            out.push(b as char);
        } else {
            out.push('%');
            out.push(HEX[(b >> 4) as usize] as char);
            out.push(HEX[(b & 15) as usize] as char);
        }
    }
    out
}

/// Percent-decode an href to raw bytes (any hex case accepted).
pub fn decode(href: &str) -> Vec<u8> {
    percent_decode(href.as_bytes()).collect()
}

/// Re-encode any href (whatever encoder produced it) into the Nextcloud form.
pub fn to_nextcloud(href: &str) -> String {
    encode_path(&decode(href))
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    #[test]
    fn known_forms() {
        assert_eq!(
            encode_path("/a b/Tom & Jerry.md".as_bytes()),
            "/a%20b/Tom%20%26%20Jerry.md"
        );
        assert_eq!(encode_path("caf\u{e9}".as_bytes()), "caf%c3%a9");
        assert_eq!(
            encode_path("Deeper (1)/x:y@z~".as_bytes()),
            "Deeper%20(1)/x:y@z~"
        );
        assert_eq!(encode_path("l'a+b#c%d".as_bytes()), "l%27a%2bb%23c%25d");
        assert_eq!(to_nextcloud("/x%C3%A9%28%29"), "/x%c3%a9()");
    }

    proptest! {
        #[test]
        fn roundtrip_any_bytes(v in proptest::collection::vec(any::<u8>(), 0..64)) {
            let e = encode_path(&v);
            prop_assert!(e.bytes().all(|b| (32..127).contains(&b)));
            prop_assert_eq!(decode(&e), v);
        }
        #[test]
        fn canonical_is_fixpoint(v in proptest::collection::vec(any::<u8>(), 0..64)) {
            let e = encode_path(&v);
            prop_assert_eq!(to_nextcloud(&e), e);
        }
    }
}
