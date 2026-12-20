// SPDX-License-Identifier: MPL-2.0
//! Name keys: uniqueness per folder is on `casefold(NFC(name))`; the name itself
//! is never rewritten (it is part of the RAG doc_id).

use unicode_normalization::UnicodeNormalization;

/// `casefold(NFC(name))`. Rust has no full Unicode casefold in std; `to_lowercase`
/// after NFC is the spike approximation (differs only on a handful of code points
/// such as German sharp s; see report).
pub fn name_key(name: &str) -> String {
    name.nfc().collect::<String>().to_lowercase()
}

/// The key of the instant filename search: NFKD, combining marks dropped, lower-cased (`Café` and
/// `cafe\u{301}` and `CAFE` all become `cafe`; `ß` becomes `ss`). It only ever LOOKS names up: it is
/// not unique, never a path component, and never rewrites a name.
pub fn search_key(name: &str) -> String {
    use unicode_normalization::char::is_combining_mark;
    let mut out = String::with_capacity(name.len());
    for c in name.nfkd().filter(|c| !is_combining_mark(*c)) {
        if c == 'ß' {
            out.push_str("ss");
        } else {
            out.extend(c.to_lowercase());
        }
    }
    out
}

/// Bump when `search_key` changes: the stored keys are recomputed at the next start.
pub const SEARCH_KEY_VERSION: &str = "1";

pub fn is_nfc(name: &str) -> bool {
    unicode_normalization::is_nfc(name)
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;

    #[test]
    fn nfc_nfd_and_case_collide() {
        assert_eq!(name_key("caf\u{e9}.md"), name_key("cafe\u{301}.md"));
        assert_eq!(name_key("Report.PDF"), name_key("report.pdf"));
        assert_ne!(name_key("a.pdf"), name_key("b.pdf"));
    }

    #[test]
    fn search_key_ignores_case_diacritics_and_normalization_form() {
        assert_eq!(search_key("Caf\u{e9}"), "cafe");
        assert_eq!(search_key("cafe\u{301}"), "cafe");
        assert_eq!(search_key("CAF\u{c9}"), "cafe");
        assert_eq!(search_key("Stra\u{df}e"), "strasse");
        assert_eq!(search_key("\u{fb01}le"), "file");
        assert_ne!(search_key("a.pdf"), search_key("b.pdf"));
    }

    proptest! {
        #[test]
        fn search_key_is_idempotent(s in "\\PC{0,24}") {
            let k = search_key(&s);
            prop_assert_eq!(search_key(&k), k);
        }

        #[test]
        fn key_is_idempotent(s in "\\PC{0,24}") {
            let k = name_key(&s);
            prop_assert_eq!(name_key(&k), k);
        }
        #[test]
        fn key_ignores_normalization_form(s in "\\PC{0,24}") {
            let nfd: String = s.nfd().collect();
            prop_assert_eq!(name_key(&nfd), name_key(&s));
        }
    }
}
