// SPDX-License-Identifier: MPL-2.0
//! Entry names and content kinds.

pub const MAX_COMPONENT: usize = 255;
pub const MAX_PATH: usize = 1024;
pub const MAX_DEPTH: usize = 16;

/// Characters that change the visual ORDER of text (bidirectional overrides, embeddings, isolates and marks): `evil\u{202E}gpj.exe`
/// is shown as `evilexe.jpg`. They are not control characters, so `is_control` lets them through; a name, a title or a note that
/// carries one is refused (an honest name never needs one: the direction of a script follows from its letters).
pub fn has_bidi(s: &str) -> bool {
    s.chars().any(|c| {
        matches!(c, '\u{061C}' | '\u{200E}' | '\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2066}'..='\u{2069}')
    })
}

/// A relative path of a bundle entry: components separated by `/`, none empty, `.` or `..`, no control character, no
/// backslash, no NUL, bounded. `None` for anything else (the producer refuses the item, the gateway refuses the manifest).
pub fn clean_rel_path(s: &str) -> Option<String> {
    if s.is_empty() || s.len() > MAX_PATH || has_bidi(s) {
        return None;
    }
    let mut depth = 0;
    for c in s.split('/') {
        depth += 1;
        if c.is_empty()
            || c == "."
            || c == ".."
            || c.len() > MAX_COMPONENT
            || c.chars().any(|ch| ch.is_control() || ch == '\\')
            || c.trim() != c
            || depth > MAX_DEPTH
        {
            return None;
        }
    }
    Some(s.to_owned())
}

/// A name that may be written in a `Content-Disposition` filename or a ZIP entry: the last component of a clean path.
pub fn leaf(path: &str) -> &str {
    path.rsplit('/').next().unwrap_or(path)
}

/// The kinds a producer may declare. Only the first four may ever be shown inline.
pub const KINDS: &[&str] = &["png", "jpeg", "gif", "webp", "pdf", "other"];

pub fn inline_ok(kind: &str) -> bool {
    matches!(kind, "png" | "jpeg" | "gif" | "webp")
}

/// The content type the gateway sends for an inline kind (a fixed list: the file name never decides).
pub fn inline_type(kind: &str) -> Option<&'static str> {
    Some(match kind {
        "png" => "image/png",
        "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        _ => return None,
    })
}

/// Decided from the first bytes of the file, never from its extension.
pub fn sniff(head: &[u8]) -> &'static str {
    if head.starts_with(b"\x89PNG\r\n\x1a\n") {
        "png"
    } else if head.starts_with(&[0xff, 0xd8, 0xff]) {
        "jpeg"
    } else if head.starts_with(b"GIF87a") || head.starts_with(b"GIF89a") {
        "gif"
    } else if head.len() >= 12 && &head[..4] == b"RIFF" && &head[8..12] == b"WEBP" {
        "webp"
    } else if head.starts_with(b"%PDF-") {
        "pdf"
    } else {
        "other"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paths() {
        assert_eq!(clean_rel_path("a/b.txt").as_deref(), Some("a/b.txt"));
        for bad in [
            "", "/a", "a//b", "a/../b", "..", ".", "a/.", "a\\b", "a/\u{0}", "a/\n", " a", "a /b",
            "a/b/",
        ] {
            assert!(clean_rel_path(bad).is_none(), "{bad:?}");
        }
        assert!(clean_rel_path(&"x".repeat(256)).is_none());
        for spoof in [
            "evil\u{202E}gpj.exe",
            "a/\u{2066}b",
            "a\u{200F}b",
            "\u{061C}x",
        ] {
            assert!(clean_rel_path(spoof).is_none(), "{spoof:?}");
        }
        assert!(
            clean_rel_path("\u{05E9}\u{05DC}\u{05D5}\u{05DD}.txt").is_some(),
            "plain Hebrew is fine"
        );
        let deep = vec!["d"; 17].join("/");
        assert!(clean_rel_path(&deep).is_none());
        assert!(clean_rel_path(&vec!["d"; 16].join("/")).is_some());
    }

    #[test]
    fn sniffing_ignores_names() {
        assert_eq!(sniff(b"\x89PNG\r\n\x1a\nxxxx"), "png");
        assert_eq!(sniff(b"<svg onload=alert(1)>"), "other");
        assert_eq!(sniff(b"<html><script>"), "other");
        assert_eq!(sniff(b"RIFF\0\0\0\0WEBPVP8 "), "webp");
        assert_eq!(sniff(b"%PDF-1.7"), "pdf");
        assert!(!inline_ok("pdf"));
        assert!(!inline_ok("other"));
        assert_eq!(leaf("a/b/c.txt"), "c.txt");
    }
}
