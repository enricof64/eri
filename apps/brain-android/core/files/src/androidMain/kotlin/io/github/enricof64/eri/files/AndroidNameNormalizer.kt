// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import java.text.Normalizer

/** NFC through the platform, as the server does (`lowercase(NFC(name))`). The iOS twin is `precomposedStringWithCanonicalMapping` (Mac pass). */
object AndroidNameNormalizer : NameNormalizer {
    override fun nfc(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFC)
}
