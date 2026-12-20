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

    proptest! {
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
