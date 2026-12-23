// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import platform.Foundation.NSString
import platform.Foundation.precomposedStringWithCanonicalMapping

/**
 * NFC through Foundation (`precomposedStringWithCanonicalMapping`), as the server does (`lowercase(NFC(name))`).
 * Why it matters on Apple file systems: HFS+ and some external volumes hand back DECOMPOSED names (NFD), and APFS is
 * case-insensitive by default, so "Café.txt" typed on the phone, "Café.txt" read from a picked file and "CAFÉ.TXT" are one
 * name for the server. [lower] stays Kotlin's locale-independent `lowercase()` (never the device locale: a Turkish phone must not
 * turn "I" into a dotless "ı"), the twin of Rust's `str::to_lowercase`.
 */
object IosNameNormalizer : NameNormalizer {
    override fun nfc(s: String): String = (s as NSString).precomposedStringWithCanonicalMapping
}
